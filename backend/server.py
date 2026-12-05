#!/usr/bin/env python3
"""
CryptoChat PQ-SC — Hybrid Post-Quantum Secure Channel
Backend WebSocket Server
"""

import asyncio
import websockets
import websockets.http11
import json
import os
import hashlib
import hmac
import urllib.request
import struct
import time
import traceback

# Monkeypatch websockets HTTP parser to allow HEAD requests (for Render health checks)
_original_request_parse = websockets.http11.Request.parse

def make_wrapped_read_line(original_read_line):
    def wrapped_read_line(limit):
        line = yield from original_read_line(limit)
        if line.startswith(b"HEAD "):
            line = b"GET " + line[5:]
        return line
    return wrapped_read_line

@classmethod
def custom_request_parse(cls, read_line):
    wrapped = make_wrapped_read_line(read_line)
    return (yield from _original_request_parse(wrapped))

websockets.http11.Request.parse = custom_request_parse

# ═══════════════════════════════════════════════════════════════
# SERPENT BLOCK CIPHER — Pure Python Reference Implementation
# 128-bit block, 256-bit key, 32 rounds
# ═══════════════════════════════════════════════════════════════

SBOX = [
    [3,8,15,1,10,6,5,11,14,13,4,2,7,0,9,12],
    [15,12,2,7,9,0,5,10,1,11,14,8,6,13,3,4],
    [8,6,7,9,3,12,10,15,13,1,14,4,0,11,5,2],
    [0,15,11,8,12,9,6,3,13,1,2,4,10,7,5,14],
    [1,15,8,3,12,0,11,6,2,5,4,10,9,14,7,13],
    [15,5,2,11,4,10,9,12,0,3,14,8,13,6,7,1],
    [7,2,12,5,8,4,6,11,14,9,1,15,13,3,10,0],
    [1,13,15,0,14,8,2,11,7,4,12,10,9,3,5,6],
]

SBOX_INV = []
for box in SBOX:
    inv = [0] * 16
    for i, v in enumerate(box):
        inv[v] = i
    SBOX_INV.append(inv)

PHI = 0x9E3779B9

def _rotl32(v, n):
    return ((v << n) | (v >> (32 - n))) & 0xFFFFFFFF

def _rotr32(v, n):
    return ((v >> n) | (v << (32 - n))) & 0xFFFFFFFF

def _apply_sbox(sbox_idx, nibbles_32bit_words):
    """Apply S-box to four 32-bit words in bitslice fashion."""
    box = SBOX[sbox_idx % 8]
    w0, w1, w2, w3 = nibbles_32bit_words
    r0, r1, r2, r3 = 0, 0, 0, 0
    for bit in range(32):
        inp = ((w0 >> bit) & 1) | (((w1 >> bit) & 1) << 1) | \
              (((w2 >> bit) & 1) << 2) | (((w3 >> bit) & 1) << 3)
        out = box[inp]
        r0 |= ((out >> 0) & 1) << bit
        r1 |= ((out >> 1) & 1) << bit
        r2 |= ((out >> 2) & 1) << bit
        r3 |= ((out >> 3) & 1) << bit
    return [r0, r1, r2, r3]

def _apply_sbox_inv(sbox_idx, nibbles_32bit_words):
    box = SBOX_INV[sbox_idx % 8]
    w0, w1, w2, w3 = nibbles_32bit_words
    r0, r1, r2, r3 = 0, 0, 0, 0
    for bit in range(32):
        inp = ((w0 >> bit) & 1) | (((w1 >> bit) & 1) << 1) | \
              (((w2 >> bit) & 1) << 2) | (((w3 >> bit) & 1) << 3)
        out = box[inp]
        r0 |= ((out >> 0) & 1) << bit
        r1 |= ((out >> 1) & 1) << bit
        r2 |= ((out >> 2) & 1) << bit
        r3 |= ((out >> 3) & 1) << bit
    return [r0, r1, r2, r3]

def _linear_transform(state):
    x0, x1, x2, x3 = state
    x0 = _rotl32(x0, 13)
    x2 = _rotl32(x2, 3)
    x1 = (x1 ^ x0 ^ x2) & 0xFFFFFFFF
    x3 = (x3 ^ x2 ^ ((x0 << 3) & 0xFFFFFFFF)) & 0xFFFFFFFF
    x1 = _rotl32(x1, 1)
    x3 = _rotl32(x3, 7)
    x0 = (x0 ^ x1 ^ x3) & 0xFFFFFFFF
    x2 = (x2 ^ x3 ^ ((x1 << 7) & 0xFFFFFFFF)) & 0xFFFFFFFF
    x0 = _rotl32(x0, 5)
    x2 = _rotl32(x2, 22)
    return [x0, x1, x2, x3]

def _linear_transform_inv(state):
    x0, x1, x2, x3 = state
    x2 = _rotr32(x2, 22)
    x0 = _rotr32(x0, 5)
    x2 = (x2 ^ x3 ^ ((x1 << 7) & 0xFFFFFFFF)) & 0xFFFFFFFF
    x0 = (x0 ^ x1 ^ x3) & 0xFFFFFFFF
    x3 = _rotr32(x3, 7)
    x1 = _rotr32(x1, 1)
    x3 = (x3 ^ x2 ^ ((x0 << 3) & 0xFFFFFFFF)) & 0xFFFFFFFF
    x1 = (x1 ^ x0 ^ x2) & 0xFFFFFFFF
    x2 = _rotr32(x2, 3)
    x0 = _rotr32(x0, 13)
    return [x0, x1, x2, x3]

def _serpent_keyschedule(key_bytes):
    """Generate 33 x 4 = 132 round sub-keys from up to 32-byte key."""
    key_bytes = key_bytes[:32]
    if len(key_bytes) < 32:
        padded = bytearray(key_bytes) + b'\x01' + b'\x00' * (31 - len(key_bytes))
        key_bytes = bytes(padded[:32])

    w = []
    for i in range(8):
        w.append(int.from_bytes(key_bytes[i*4:(i+1)*4], 'little'))

    for i in range(8, 140):
        val = w[i-8] ^ w[i-5] ^ w[i-3] ^ w[i-1] ^ PHI ^ (i - 8)
        w.append(_rotl32(val & 0xFFFFFFFF, 11))

    subkeys = []
    for i in range(33):
        group = [w[8 + 4*i + j] for j in range(4)]
        sbox_idx = (35 - i) % 8
        sk = _apply_sbox(sbox_idx, group)
        subkeys.append(sk)
    return subkeys

def _bytes_to_state(block):
    return [int.from_bytes(block[i*4:(i+1)*4], 'little') for i in range(4)]

def _state_to_bytes(state):
    return b''.join(w.to_bytes(4, 'little') for w in state)

def serpent_encrypt_block(block, subkeys):
    """Encrypt a single 16-byte block."""
    state = _bytes_to_state(block)
    for r in range(32):
        state = [(state[j] ^ subkeys[r][j]) & 0xFFFFFFFF for j in range(4)]
        state = _apply_sbox(r % 8, state)
        if r < 31:
            state = _linear_transform(state)
        else:
            state = [(state[j] ^ subkeys[32][j]) & 0xFFFFFFFF for j in range(4)]
    return _state_to_bytes(state)

def serpent_decrypt_block(block, subkeys):
    """Decrypt a single 16-byte block."""
    state = _bytes_to_state(block)
    for r in range(31, -1, -1):
        if r < 31:
            state = _linear_transform_inv(state)
        else:
            state = [(state[j] ^ subkeys[32][j]) & 0xFFFFFFFF for j in range(4)]
        state = _apply_sbox_inv(r % 8, state)
        state = [(state[j] ^ subkeys[r][j]) & 0xFFFFFFFF for j in range(4)]
    return _state_to_bytes(state)

def serpent_cbc_encrypt(plaintext_bytes, key_bytes):
    """Encrypt with Serpent-256-CBC. Returns IV || ciphertext as hex string."""
    subkeys = _serpent_keyschedule(key_bytes)
    iv = os.urandom(16)
    # PKCS7 padding
    pad_len = 16 - (len(plaintext_bytes) % 16)
    plaintext_bytes += bytes([pad_len]) * pad_len
    ciphertext = iv
    prev = iv
    for i in range(0, len(plaintext_bytes), 16):
        block = bytes(a ^ b for a, b in zip(plaintext_bytes[i:i+16], prev))
        enc_block = serpent_encrypt_block(block, subkeys)
        ciphertext += enc_block
        prev = enc_block
    return ciphertext.hex()

def serpent_cbc_decrypt(hex_ciphertext, key_bytes):
    """Decrypt Serpent-256-CBC from hex string. Returns plaintext bytes."""
    data = bytes.fromhex(hex_ciphertext)
    subkeys = _serpent_keyschedule(key_bytes)
    iv = data[:16]
    ct = data[16:]
    plaintext = b''
    prev = iv
    for i in range(0, len(ct), 16):
        block = ct[i:i+16]
        dec_block = serpent_decrypt_block(block, subkeys)
        plaintext += bytes(a ^ b for a, b in zip(dec_block, prev))
        prev = block
    # Remove PKCS7 padding
    if not ct or len(ct) % 16 != 0 or len(plaintext) == 0:
        raise ValueError("invalid ciphertext length")
    pad_len = plaintext[-1]
    if not (1 <= pad_len <= 16) or plaintext[-pad_len:] != bytes([pad_len]) * pad_len:
        raise ValueError("invalid padding")
    return plaintext[:-pad_len]

# ═══════════════════════════════════════════════════════════════
# ML-KEM (KYBER-768) KEY ENCAPSULATION
# ═══════════════════════════════════════════════════════════════

class KEMEngine:
    """Wrapper for ML-KEM key encapsulation (real liboqs, or a clearly-labelled simulation)."""

    # Prefer the FIPS 203 name; fall back to the pre-standard Kyber name on older liboqs.
    PREFERRED_ALGORITHMS = ("ML-KEM-768", "Kyber768")

    def __init__(self):
        self.use_real_oqs = False
        self.oqs = None
        self.algorithm = "SHA3-simulation"
        try:
            import oqs
            enabled = set(oqs.get_enabled_kem_mechanisms())
            for name in self.PREFERRED_ALGORITHMS:
                if name in enabled:
                    # Verify the mechanism really constructs before trusting it.
                    with oqs.KeyEncapsulation(name):
                        pass
                    self.oqs = oqs
                    self.algorithm = name
                    self.use_real_oqs = True
                    break
            if not self.use_real_oqs:
                print("[KEM] liboqs loaded but no ML-KEM-768/Kyber768 mechanism enabled — SIMULATION mode")
        except Exception as exc:
            print(f"[KEM] liboqs not available ({exc.__class__.__name__}) — SIMULATION mode (NOT post-quantum)")
        if self.use_real_oqs:
            print(f"[KEM] liboqs loaded — using real {self.algorithm}")

    def describe(self):
        """Machine-readable description of what the handshake path will actually do."""
        if self.use_real_oqs:
            return {
                "simulated": False,
                "quantum_resistant": True,
                "kem": self.algorithm,
                "algorithm": f"{self.algorithm} \u2192 Serpent-256-CBC",
            }
        return {
            "simulated": True,
            "quantum_resistant": False,
            "kem": "SIMULATED (SHA3 hash-derived, no ML-KEM)",
            "algorithm": "SIMULATED (SHA3 hash-derived, no ML-KEM) \u2192 Serpent-256-CBC",
        }

    def perform_handshake(self):
        """
        Perform a complete handshake.
        Returns: (shared_secret, handshake_log, info)
        `info` is describe(): it always reflects the branch that actually ran.
        """
        log_entries = []
        ts = time.time()
        info = self.describe()

        if self.use_real_oqs:
            with self.oqs.KeyEncapsulation(self.algorithm) as bob, \
                 self.oqs.KeyEncapsulation(self.algorithm) as alice:
                bob_pk = bob.generate_keypair()
                log_entries.append({
                    "event": "kem_keygen",
                    "detail": f"Bob's Public Key generated ({len(bob_pk)} bytes)",
                    "pk_preview": bob_pk[:32].hex() + "...",
                    "timestamp": ts
                })

                ciphertext, shared_secret_alice = alice.encap_secret(bob_pk)
                log_entries.append({
                    "event": "kem_encap",
                    "detail": f"Alice encapsulated shared secret ({len(ciphertext)} bytes ciphertext)",
                    "ct_preview": ciphertext[:32].hex() + "...",
                    "timestamp": time.time()
                })

                shared_secret_bob = bob.decap_secret(ciphertext)

            match = hmac.compare_digest(shared_secret_alice, shared_secret_bob)
            if not match:
                # Never register a session key the two sides do not agree on.
                raise RuntimeError("KEM decapsulation mismatch")
            shared_secret = shared_secret_alice
            log_entries.append({
                "event": "kem_decap",
                "detail": f"Bob decapsulated \u2014 Secrets match: {match}",
                "secret_preview": shared_secret.hex(),
                "key_length": len(shared_secret) * 8,
                "timestamp": time.time()
            })

        else:
            # Simulation: hash-derived values. No KEM, no post-quantum security.
            seed = os.urandom(32)
            bob_pk = hashlib.sha3_512(b"bob_pk_" + seed).digest()
            log_entries.append({
                "event": "kem_keygen",
                "detail": f"Bob's Public Key generated ({len(bob_pk)} bytes) [simulated]",
                "pk_preview": bob_pk[:32].hex() + "...",
                "timestamp": ts
            })

            ciphertext = hashlib.sha3_512(b"ciphertext_" + seed).digest()
            shared_secret = hashlib.sha3_256(b"shared_secret_" + seed).digest()
            log_entries.append({
                "event": "kem_encap",
                "detail": f"Alice encapsulated shared secret ({len(ciphertext)} bytes ciphertext) [simulated]",
                "ct_preview": ciphertext[:32].hex() + "...",
                "timestamp": time.time()
            })

            log_entries.append({
                "event": "kem_decap",
                "detail": "Bob decapsulated \u2014 Secrets match: True [simulated]",
                "secret_preview": shared_secret.hex(),
                "key_length": len(shared_secret) * 8,
                "timestamp": time.time()
            })

        if info["simulated"]:
            detail = "256-bit shared secret derived by SIMULATION (not ML-KEM, not quantum-resistant)"
        else:
            detail = f"256-bit Shared Secret established via {info['kem']}"
        log_entries.append({
            "event": "handshake_complete",
            "detail": detail,
            "simulated": info["simulated"],
            "timestamp": time.time()
        })

        return shared_secret, log_entries, info


# ═══════════════════════════════════════════════════════════════
# WEBSOCKET SERVER — Secure Routing Node with Scoped Sessions
# ═══════════════════════════════════════════════════════════════

kem_engine = KEMEngine()

clients = {}        # websocket -> {"id": str, "name": str, "email": str, "authenticated": bool}
active_sessions = {} # tuple(user_id_1, user_id_2) -> bytes (session_key)

# ── Configuration ──────────────────────────────────────────────
# Fail closed: refuse handshakes when real ML-KEM (liboqs) is unavailable.
REQUIRE_REAL_KEM = os.environ.get("REQUIRE_REAL_KEM", "0") == "1"
# Verify Supabase access tokens on `auth` (identity then comes from the token, not the client).
REQUIRE_AUTH_TOKEN = os.environ.get("REQUIRE_AUTH_TOKEN", "0") == "1"
SUPABASE_URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
SUPABASE_ANON_KEY = os.environ.get("SUPABASE_ANON_KEY", "")

MAX_ID_LEN = 128
MAX_NAME_LEN = 64

def find_ws_by_id(user_id):
    """Return the single authenticated websocket registered for user_id (or None)."""
    for ws, info in clients.items():
        if info.get("authenticated") and info.get("id") == user_id:
            return ws
    return None

def _fetch_supabase_user(token):
    req = urllib.request.Request(
        f"{SUPABASE_URL}/auth/v1/user",
        headers={"apikey": SUPABASE_ANON_KEY, "Authorization": f"Bearer {token}"},
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))

async def verify_supabase_token(token):
    """Return {"id","email","name"} for a valid Supabase access token, else None."""
    if not (SUPABASE_URL and SUPABASE_ANON_KEY and isinstance(token, str) and token):
        return None
    try:
        user = await asyncio.get_running_loop().run_in_executor(None, _fetch_supabase_user, token)
    except Exception:
        return None
    uid, email = user.get("id"), user.get("email")
    if not uid:
        return None
    meta = user.get("user_metadata") or {}
    name = meta.get("full_name") or (email.split("@")[0] if email else uid)
    return {"id": uid, "email": email, "name": name}

async def send_to(ws, message):
    """Send a message to a specific client."""
    try:
        await ws.send(json.dumps(message))
    except websockets.exceptions.ConnectionClosed:
        pass

async def broadcast_all(message):
    """Send a message to ALL connected clients."""
    msg = json.dumps(message)
    for ws in list(clients.keys()):
        try:
            await ws.send(msg)
        except websockets.exceptions.ConnectionClosed:
            pass

async def broadcast_users_list():
    """Broadcast the list of currently authenticated online users to everyone."""
    users = [
        {"id": info["id"], "name": info["name"], "email": info["email"]}
        for ws, info in clients.items()
        if info.get("authenticated")
    ]
    await broadcast_all({
        "type": "users_list",
        "users": users
    })

async def perform_handshake_between(ws_a, ws_b):
    """Perform the key-establishment handshake between two specific clients."""
    user_a = clients[ws_a]
    user_b = clients[ws_b]
    info = kem_engine.describe()

    if info["simulated"] and REQUIRE_REAL_KEM:
        refuse = {
            "type": "system",
            "text": "\u26a0 Handshake refused: real ML-KEM (liboqs) is unavailable on this server."
        }
        await send_to(ws_a, refuse)
        return

    label = "SIMULATED handshake (NOT ML-KEM)" if info["simulated"] else f"{info['kem']} handshake"
    init_msg = {
        "type": "system",
        "text": f"Initiating {label} between {user_a['name']} and {user_b['name']}..."
    }
    await send_to(ws_a, init_msg)
    await send_to(ws_b, init_msg)

    try:
        shared_secret, log_entries, info = kem_engine.perform_handshake()
    except Exception as exc:
        print(f"[!] Handshake failed: {exc}")
        fail = {"type": "system", "text": "\u26a0 Handshake failed. No session was established."}
        await send_to(ws_a, fail)
        await send_to(ws_b, fail)
        return
    session_key = shared_secret[:32]  # 256 bits

    # Both parties must still be the same registered connections.
    if clients.get(ws_a, {}).get("id") != user_a["id"] or clients.get(ws_b, {}).get("id") != user_b["id"]:
        return
    active_sessions[(user_a["id"], user_b["id"])] = session_key
    active_sessions[(user_b["id"], user_a["id"])] = session_key

    for entry in log_entries:
        log_msg = {"type": "engine_log", **entry}
        await send_to(ws_a, log_msg)
        await send_to(ws_b, log_msg)
        await asyncio.sleep(0.1)

    if info["simulated"]:
        success_text = "\u26a0 Session key established by SIMULATION \u2014 NOT ML-KEM, NOT quantum-resistant (demo only)"
    else:
        success_text = f"\u2713 Quantum-Resistant Secure Channel Established via {info['kem']}"
    success_msg = {"type": "system", "text": success_text}
    await send_to(ws_a, success_msg)
    await send_to(ws_b, success_msg)

    common = {
        "algorithm": info["algorithm"],
        "simulated": info["simulated"],
        "quantum_resistant": info["quantum_resistant"],
    }
    await send_to(ws_a, {"type": "handshake_complete", "peer_id": user_b["id"],
                         "peer_name": user_b["name"], **common})
    await send_to(ws_b, {"type": "handshake_complete", "peer_id": user_a["id"],
                         "peer_name": user_a["name"], **common})

async def handler(websocket):
    """Handle individual WebSocket connections."""
    # Register as unauthenticated first
    clients[websocket] = {"authenticated": False}
    print("[+] New connection established (awaiting authentication)")

    try:
        async for raw_message in websocket:
            try:
                data = json.loads(raw_message)
            except json.JSONDecodeError:
                continue

            msg_type = data.get("type")

            # 1. Handle Auth
            if msg_type == "auth":
                existing = clients.get(websocket, {})
                if REQUIRE_AUTH_TOKEN:
                    verified = await verify_supabase_token(data.get("token"))
                    if not verified:
                        await send_to(websocket, {"type": "system", "text": "Authentication failed: invalid or missing token."})
                        continue
                    user_id, user_name, user_email = verified["id"], verified["name"], verified["email"]
                else:
                    user_id = data.get("id")
                    user_name = data.get("name")
                    user_email = data.get("email")

                if (not isinstance(user_id, str) or not isinstance(user_name, str)
                        or not user_id or not user_name
                        or len(user_id) > MAX_ID_LEN or len(user_name) > MAX_NAME_LEN
                        or not (user_email is None or isinstance(user_email, str))):
                    await send_to(websocket, {"type": "system", "text": "Authentication failed: missing or invalid parameters."})
                    continue

                # Identity is immutable for the life of a connection.
                if existing.get("authenticated") and existing.get("id") != user_id:
                    await send_to(websocket, {"type": "system", "text": "Authentication failed: connection is already bound to another identity."})
                    continue

                # One live connection per identity: never let a second socket claim an active ID.
                owner = find_ws_by_id(user_id)
                if owner is not None and owner is not websocket:
                    print(f"[!] Rejected duplicate registration for id {user_id!r}")
                    await send_to(websocket, {"type": "system", "text": "Authentication failed: this identity is already connected."})
                    continue

                clients[websocket] = {
                    "id": user_id,
                    "name": user_name,
                    "email": user_email,
                    "authenticated": True
                }

                print(f"[+] User Authenticated: {user_name} ({user_email})")
                await send_to(websocket, {
                    "type": "identity",
                    "id": user_id,
                    "name": user_name,
                    "email": user_email
                })
                await send_to(websocket, {
                    "type": "system",
                    "text": f"Successfully authenticated as {user_name}."
                })
                await broadcast_users_list()
                continue

            # Check if this client is authenticated before executing other commands
            client_info = clients.get(websocket)
            if not client_info or not client_info.get("authenticated"):
                await send_to(websocket, {"type": "system", "text": "⚠ Unauthenticated access denied."})
                continue

            # 2. Handle Handshake Request
            if msg_type == "initiate_session":
                target_id = data.get("target_id")
                # Find target's websocket
                target_ws = find_ws_by_id(target_id)

                if not target_ws:
                    await send_to(websocket, {"type": "system", "text": "Target user is offline or not found."})
                    continue

                if target_ws == websocket:
                    await send_to(websocket, {"type": "system", "text": "Cannot initiate a secure channel with yourself."})
                    continue

                await perform_handshake_between(websocket, target_ws)
                continue

            # 3. Handle Scoped server-mediated chat
            if msg_type == "chat":
                plaintext = data.get("text", "")
                if not isinstance(plaintext, str):
                    continue
                target_id = data.get("target_id")
                sender = clients[websocket]

                if not isinstance(target_id, str) or not target_id:
                    await send_to(websocket, {"type": "system", "text": "Recipient selection required."})
                    continue

                session_key = active_sessions.get((sender["id"], target_id))
                if session_key is None:
                    await send_to(websocket, {"type": "system", "text": "⚠ No active secure session with this peer. Initiate handshake first."})
                    continue

                # Find target's websocket
                target_ws = find_ws_by_id(target_id)

                # Step 1: Encrypt plaintext using Serpent-CBC with the session key
                plaintext_bytes = plaintext.encode("utf-8")
                hex_ciphertext = serpent_cbc_encrypt(plaintext_bytes, session_key)

                # Log encryption event
                encrypt_log = {
                    "type": "engine_log",
                    "event": "serpent_encrypt",
                    "detail": f"Encrypted {len(plaintext_bytes)} bytes → {len(hex_ciphertext)//2} bytes ciphertext",
                    "hex": hex_ciphertext,
                    "sender": sender["name"],
                    "timestamp": time.time()
                }
                await send_to(websocket, encrypt_log)
                if target_ws:
                    await send_to(target_ws, encrypt_log)

                # Step 2: Broadcast raw ciphertext to ALL clients (network transit simulator)
                # This proves to the whole network/third parties that ciphertext is flying,
                # but only A and B possess the session key to decrypt it.
                await broadcast_all({
                    "type": "network",
                    "text": hex_ciphertext,
                    "sender": sender["name"],
                    "timestamp": time.time()
                })

                # Step 3: Decrypt and deliver to sender and target only
                decrypted = serpent_cbc_decrypt(hex_ciphertext, session_key)
                decrypt_log = {
                    "type": "engine_log",
                    "event": "serpent_decrypt",
                    "detail": f"Decrypted {len(hex_ciphertext)//2} bytes → {len(decrypted)} bytes plaintext",
                    "hex": hex_ciphertext,
                    "timestamp": time.time()
                }

                chat_payload = {
                    "type": "chat",
                    "text": decrypted.decode("utf-8"),
                    "sender": sender["name"],
                    "sender_id": sender["id"],
                    "target_id": target_id,
                    "timestamp": time.time()
                }

                # Send decrypted chat and log to sender
                await send_to(websocket, decrypt_log)
                await send_to(websocket, {**chat_payload, "is_self": True})

                # Send decrypted chat and log to target (if online)
                if target_ws:
                    await send_to(target_ws, decrypt_log)
                    await send_to(target_ws, {**chat_payload, "is_self": False})

    except websockets.exceptions.ConnectionClosed:
        pass
    except Exception as e:
        print(f"[!] Error in handler: {e}")
        traceback.print_exc()
    finally:
        # Cleanup
        disconnected_user = clients.get(websocket)
        if websocket in clients:
            del clients[websocket]

        if disconnected_user and disconnected_user.get("authenticated"):
            user_name = disconnected_user["name"]
            user_id = disconnected_user["id"]
            print(f"[-] {user_name} disconnected")

            # Remove associated sessions
            sessions_to_remove = [k for k in active_sessions.keys() if user_id in k]
            for k in sessions_to_remove:
                if k in active_sessions:
                    del active_sessions[k]

            await broadcast_all({
                "type": "system",
                "text": f"{user_name} went offline."
            })
            await broadcast_users_list()


from http import HTTPStatus

def health_check(connection, request):
    # Intercept non-websocket HTTP requests (like HEAD or health checks) to keep Render healthy,
    # while allowing real WebSocket upgrade requests to pass through.
    is_websocket = "upgrade" in request.headers and request.headers["upgrade"].lower() == "websocket"
    if not is_websocket:
        return connection.respond(HTTPStatus.OK, "OK\n")
    return None

PORT = int(os.environ.get("PORT", 8765))

async def main():
    print("=" * 60)
    print("  CryptoChat PQ-SC — Quantum-Resistant Secure Channel Server")
    print(f"  {kem_engine.algorithm} + Serpent-256-CBC [P2P Auth Mode]" if kem_engine.use_real_oqs else "  SIMULATION MODE (no liboqs) + Serpent-256-CBC \u2014 NOT post-quantum")
    print("=" * 60)
    print(f"  Listening on ws://0.0.0.0:{PORT}")
    print("=" * 60)

    async with websockets.serve(handler, "0.0.0.0", PORT, process_request=health_check):
        await asyncio.Future()  # Run forever


if __name__ == "__main__":
    asyncio.run(main())