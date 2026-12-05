# CryptoChat PQ-SC — Post-Quantum Secure Channel

Prototype secure messaging channel demonstrating **ML-KEM (ML-KEM-768 / Kyber768)** key encapsulation paired with **Serpent-256-CBC** encryption, a real-time cryptographic telemetry console, and an interactive Serpent + ML-KEM visualizer.

## Architecture

```
┌──────────────┐     WebSocket (ws://localhost:8765)     ┌──────────────┐
│  Client A    │ ◄──────────────────────────────────────►│  Client B    │
│  (Next.js 16)│              ┌──────────┐               │  (Next.js 16)│
│  Port 3000   │ ◄───────────►│  Python  │◄─────────────►│  Port 3000   │
└──────────────┘              │  Server  │               └──────────────┘
                              │  :8765   │
                              └──────────┘
                   ML-KEM-768 / Kyber768 + Serpent-256-CBC
```

## Security Model

- **Server-mediated encryption (not true E2EE):** Key encapsulation (`KEMEngine`), session key storage (`active_sessions`), and Serpent-256-CBC encryption/decryption currently run on the Python server, so this is **NOT true end-to-end encryption**. Plaintext messages are sent over the WebSocket to the server, encrypted/decrypted there, and broadcast as raw ciphertext (`network` events) to demonstrate transit encryption.
- **ML-KEM fallback simulation:** When `liboqs` (`liboqs-python`) with `ML-KEM-768` or `Kyber768` is installed, the server runs real post-quantum key encapsulation. Without `liboqs`, the server falls back to a SHA3 hash-derived simulation (`SIMULATED (SHA3 hash-derived, no ML-KEM)`), which provides **no post-quantum security** and is clearly labelled in the UI (`"Simulated – not post-quantum"` header badge, amber connection pill, and amber `HANDSHAKE (SIMULATED)` engine log entries). Set `REQUIRE_REAL_KEM=1` to fail closed and refuse simulated handshakes.
- **Optional Supabase token verification:** By default (`REQUIRE_AUTH_TOKEN=0`), WebSocket `auth` accepts client-supplied IDs (one active connection per user ID, immutable per socket). Set `REQUIRE_AUTH_TOKEN=1` with `SUPABASE_URL` and `SUPABASE_ANON_KEY` to verify Supabase access tokens server-side.

## Environment Variables

### Backend (`backend/server.py`)

| Variable | Default | Description |
|----------|---------|-------------|
| `PORT` | `8765` | TCP port the WebSocket/HTTP health-check server binds to (`0.0.0.0:$PORT`). |
| `REQUIRE_REAL_KEM` | `0` | Set to `1` to refuse handshakes when `liboqs` (`ML-KEM-768`/`Kyber768`) is unavailable. |
| `REQUIRE_AUTH_TOKEN` | `0` | Set to `1` to verify Supabase `access_token` on WebSocket `auth` and derive identity from the verified token. |
| `SUPABASE_URL` | `""` | Supabase project URL used when `REQUIRE_AUTH_TOKEN=1`. |
| `SUPABASE_ANON_KEY` | `""` | Supabase anonymous/public API key sent as `apikey` when verifying tokens via `/auth/v1/user`. |

### Frontend (`frontend/.env.local`)

Copy `frontend/.env.example` to `frontend/.env.local`:

| Variable | Example | Description |
|----------|---------|-------------|
| `NEXT_PUBLIC_SUPABASE_URL` | `https://your-supabase-project.supabase.co` | Supabase project URL (leaving placeholder/empty enables Local Mock Auth mode). |
| `NEXT_PUBLIC_SUPABASE_ANON_KEY` | `your-dummy-supabase-anon-key` | Supabase anonymous/public key. |
| `NEXT_PUBLIC_WS_URL` | `ws://localhost:8765` | Backend WebSocket endpoint (`wss://...` in production). |

## Supabase Setup

1. Create a project in [Supabase](https://supabase.com/) and enable Email/Password authentication under **Authentication → Providers**.
2. Copy `frontend/.env.example` to `frontend/.env.local` and fill in `NEXT_PUBLIC_SUPABASE_URL` and `NEXT_PUBLIC_SUPABASE_ANON_KEY`.
3. *(Optional)* To enforce JWT verification on the WebSocket server, export `REQUIRE_AUTH_TOKEN=1`, `SUPABASE_URL`, and `SUPABASE_ANON_KEY` before starting `backend/server.py`.
4. **Local Mock Mode:** If Supabase env variables are omitted or left as placeholders, the frontend automatically runs in Local Mock Mode with pre-seeded accounts (`alice@cryptochat.pq`, `bob@cryptochat.pq`, `charlie@cryptochat.pq` — password `password123`) and in-memory sign-up.

## Quick Start

### 1. Backend (Python WebSocket Server)

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
# Optional for real ML-KEM-768 / Kyber768 (requires liboqs C library):
# pip install liboqs-python
python server.py
```

To run backend security tests:

```bash
cd backend
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest tests -q --asyncio-mode=auto
```

### 2. Frontend (Next.js 16)

```bash
cd frontend
cp .env.example .env.local   # Edit with your Supabase & WS URL if needed
npm install
npm run dev
```

### 3. Usage & Testing Flow

1. Start the backend (`python backend/server.py`) and frontend (`cd frontend && npm run dev`).
2. Open **two browser tabs** at `http://localhost:3000` and sign in as two different users.
3. Select an online peer from the **Online Peers** list.
4. Click **"Negotiate Session Key"** to manually initiate the handshake (`initiate_session`).
5. Once established, send messages and inspect the key exchange, hex ciphertext transit, and Serpent encrypt/decrypt events in the **Engine** tab.

## Views & Visualizer Modes

| View | Description |
|------|-------------|
| **Messages** | 1:1 peer chat gated behind manual session key negotiation, displaying a green `Secured` badge for real ML-KEM or an amber `Simulated – not post-quantum` badge for SHA3 fallback. |
| **Engine** | Real-time cryptographic event monitor showing key previews, full 256-bit shared secrets, network transit hex, and amber `HANDSHAKE (SIMULATED)` markers when simulated. |
| **Visualizer** | Dual interactive cryptographic sandbox:<br>• **Serpent Block Cipher:** Multi-block Serpent-256-CBC encrypt/decrypt pipeline with random 16-byte IV, PKCS#7 padding validation, block selector & round stepper, and 64-hex / `0x01`-padded key schedule.<br>• **ML-KEM Key Exchange:** Step-by-step toy mod-17 LWE handshake (`keygen` → `encap` → `decap`) with **Matrix Math** equations, **Lattice Grid** SVG vector visualization, and explicit key-match/noise-failure verification. |

## Tech Stack

- **Frontend:** Next.js 16 (App Router), React 19, Tailwind CSS v4, Framer Motion, `lucide-react`, `@supabase/supabase-js`
- **Backend:** Python 3.10+, `websockets>=12.0,<17`, `asyncio`
- **Crypto:** `ML-KEM-768` / `Kyber768` (via `liboqs-python`, or SHA3 simulation fallback) + pure-Python `Serpent-256-CBC`
