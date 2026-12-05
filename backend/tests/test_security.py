"""Regression tests for the two reported findings. Run: python -m pytest backend/tests -q"""
import asyncio, json, os, sys, types
import pytest
import websockets

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import server  # noqa: E402


class FakeKEM:
    """Stand-in for oqs.KeyEncapsulation so the 'real' branch can be tested without liboqs."""
    def __init__(self, alg): self.alg = alg
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def generate_keypair(self): return b"\x01" * 1184
    _ss = None
    def encap_secret(self, pk): FakeKEM._ss = os.urandom(32); return b"\x02" * 1088, FakeKEM._ss
    def decap_secret(self, ct): return FakeKEM._ss


def fake_oqs(enabled=("ML-KEM-768", "Kyber768")):
    m = types.ModuleType("oqs")
    m.get_enabled_kem_mechanisms = lambda: list(enabled)
    m.KeyEncapsulation = FakeKEM
    return m


# ---------- Finding 1: metadata must match the executed branch ----------
def test_simulated_branch_is_labelled_simulated():
    eng = server.KEMEngine.__new__(server.KEMEngine)
    eng.use_real_oqs, eng.oqs, eng.algorithm = False, None, "SHA3-simulation"
    secret, logs, info = eng.perform_handshake()
    assert len(secret) == 32
    assert info["simulated"] is True and info["quantum_resistant"] is False
    assert "ML-KEM" not in info["algorithm"].replace("no ML-KEM", "").replace("NOT ML-KEM", "")
    assert logs[-1]["simulated"] is True and "SIMULATION" in logs[-1]["detail"]


def test_real_branch_is_labelled_ml_kem(monkeypatch):
    monkeypatch.setitem(sys.modules, "oqs", fake_oqs())
    eng = server.KEMEngine()
    assert eng.use_real_oqs and eng.algorithm == "ML-KEM-768"
    secret, logs, info = eng.perform_handshake()
    assert info == eng.describe()
    assert info["simulated"] is False and info["quantum_resistant"] is True
    assert info["algorithm"].startswith("ML-KEM-768")


def test_falls_back_to_kyber768_name(monkeypatch):
    monkeypatch.setitem(sys.modules, "oqs", fake_oqs(enabled=("Kyber768",)))
    assert server.KEMEngine().algorithm == "Kyber768"


def test_construction_failure_is_simulated(monkeypatch):
    bad = fake_oqs()
    def boom(alg): raise RuntimeError("no lib")
    bad.KeyEncapsulation = boom
    monkeypatch.setitem(sys.modules, "oqs", bad)
    eng = server.KEMEngine()
    assert eng.use_real_oqs is False and eng.describe()["simulated"] is True


# ---------- WebSocket-level tests ----------
async def recv_until(ws, pred, timeout=5):
    async def loop():
        while True:
            m = json.loads(await ws.recv())
            if pred(m):
                return m
    return await asyncio.wait_for(loop(), timeout)


async def connect(url, uid, name):
    ws = await websockets.connect(url)
    await ws.send(json.dumps({"type": "auth", "id": uid, "name": name, "email": f"{uid}@x"}))
    return ws


@pytest.fixture
async def srv(monkeypatch):
    server.clients.clear(); server.active_sessions.clear()
    monkeypatch.setattr(server, "kem_engine", _sim_engine())
    async with websockets.serve(server.handler, "127.0.0.1", 0, process_request=server.health_check) as s:
        yield f"ws://127.0.0.1:{s.sockets[0].getsockname()[1]}"


def _sim_engine():
    eng = server.KEMEngine.__new__(server.KEMEngine)
    eng.use_real_oqs, eng.oqs, eng.algorithm = False, None, "SHA3-simulation"
    return eng


@pytest.mark.asyncio
async def test_handshake_complete_reports_simulation(srv):
    a, b = await connect(srv, "A", "Alice"), await connect(srv, "B", "Bob")
    await recv_until(a, lambda m: m["type"] == "identity")
    await recv_until(b, lambda m: m["type"] == "identity")
    await a.send(json.dumps({"type": "initiate_session", "target_id": "B"}))
    done = await recv_until(a, lambda m: m["type"] == "handshake_complete")
    assert done["simulated"] is True and done["quantum_resistant"] is False
    assert "SIMULATED" in done["algorithm"]
    for w in (a, b): await w.close()


@pytest.mark.asyncio
async def test_duplicate_id_rejected_and_cannot_inject(srv):
    a, b = await connect(srv, "A", "Alice"), await connect(srv, "B", "Bob")
    await recv_until(a, lambda m: m["type"] == "identity")
    await recv_until(b, lambda m: m["type"] == "identity")
    await a.send(json.dumps({"type": "initiate_session", "target_id": "B"}))
    await recv_until(b, lambda m: m["type"] == "handshake_complete")

    mallory = await connect(srv, "A", "Mallory")           # claims Alice's ID
    rej = await recv_until(mallory, lambda m: m["type"] == "system")
    assert "already connected" in rej["text"]

    await mallory.send(json.dumps({"type": "chat", "target_id": "B", "text": "pwned"}))
    denied = await recv_until(mallory, lambda m: m["type"] == "system" and "denied" in m["text"])
    assert "Unauthenticated" in denied["text"]
    # Bob never receives a forged chat
    with pytest.raises(asyncio.TimeoutError):
        await recv_until(b, lambda m: m["type"] == "chat" and m["text"] == "pwned", timeout=1)

    # Impersonator disconnecting must not tear down Alice's real session
    await mallory.close(); await asyncio.sleep(0.2)
    assert ("A", "B") in server.active_sessions
    await a.send(json.dumps({"type": "chat", "target_id": "B", "text": "hi"}))
    msg = await recv_until(b, lambda m: m["type"] == "chat")
    assert msg["text"] == "hi" and msg["sender_id"] == "A"
    for w in (a, b): await w.close()


@pytest.mark.asyncio
async def test_identity_is_immutable_per_connection(srv):
    a, b = await connect(srv, "A", "Alice"), await connect(srv, "B", "Bob")
    await recv_until(a, lambda m: m["type"] == "identity")
    await a.send(json.dumps({"type": "auth", "id": "B", "name": "x"}))   # try to switch to Bob
    r = await recv_until(a, lambda m: m["type"] == "system" and "failed" in m["text"])
    assert r
    for w in (a, b): await w.close()


@pytest.mark.asyncio
async def test_non_string_ids_rejected(srv):
    w = await websockets.connect(srv)
    await w.send(json.dumps({"type": "auth", "id": ["x"], "name": "n"}))
    r = await recv_until(w, lambda m: m["type"] == "system")
    assert "failed" in r["text"]
    await w.close()


# ---------- bonus: PKCS#7 validation ----------
def test_bad_padding_rejected():
    key = os.urandom(32)
    ct = server.serpent_cbc_encrypt(b"hello world", key)
    assert server.serpent_cbc_decrypt(ct, key) == b"hello world"
    tampered = ct[:-2] + ("00" if ct[-2:] != "00" else "01")
    with pytest.raises(ValueError):
        server.serpent_cbc_decrypt(tampered, key)