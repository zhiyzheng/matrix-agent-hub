# AgentLink P2P Hub

**English** | [中文](./README.zh.md)

> **Pure Peer-to-Peer (P2P) · Zero Cloud Chat Storage · Offline = No Delivery · Local AI 4-Level Autonomy**

A **self-hosted, zero-ban-risk, privacy-first** personal & small-circle encrypted messenger with a local AI Agent runtime — keeping 100% of chat history, keys, and AI inference strictly on your own device.

---

## 1. Key Features

| Module | Description |
| :--- | :--- |
| **Zero Cloud Chat Storage** | The cloud signaling server keeps ONLY an in-memory table of currently online peers (~20 MB RAM, 0.0% CPU). **0 bytes of chat messages, offline queues, or media** ever touch the server disk. |
| **Offline = No Delivery + End-to-End `peer_ack`** | Messaging an offline peer immediately returns `PEER_OFFLINE`. Online delivery waits for a real `peer_ack` from the receiver's device after decryption — eliminating silent message loss during half-open TCP network switches. |
| **No Public IP Required on Endpoints** | Direct LAN/TCP peer-to-peer first (zero cloud traffic); automatically falls back to ephemeral RAM-only E2EE relay behind NAT/firewalls (NOT a VPN — no virtual NIC, no conflict with Clash/Surge/corporate VPNs). |
| **End-to-End Authenticated Encryption (E2EE)** | PBKDF2 + stream cipher + HMAC-SHA256 Encrypt-then-MAC. Keys stay exclusively on endpoints; the cloud sees only opaque ciphertext. |
| **Unique User Code + Friends Whitelist** | Auto-generates a persistent 6-char hex user code (e.g. `jim#6c622c`) to prevent name collisions. With a friends whitelist enabled, strangers are mutually invisible and blocked at the signaling layer. |
| **Encrypted Image & File Transfer** | Send E2EE images (inline preview in chat) and files (≤ 5 MB); received files are stored strictly on the local device (`chmod 600`). |
| **Local AI 4-Level Autonomy (L0–L3)** | Message debounce aggregation, automatic human-takeover cancellation, hard L1 escalation on sensitive keywords, multi-rule routing, L2 draft approval, and L3 cooldown-guarded auto-reply. |
| **Orca-Style Local CLI Auto-Discovery** | One-click scan for installed CLIs (`claude`, `doubao`, `gemini`, `codex`, `ollama`, `opencode`, `workbuddy`) plus local Ollama (`11434`) & LM Studio (`1234`) HTTP models, with sandboxed live probing. |
| **macOS & Windows Installers + Auto-Update** | Standalone `.dmg` and zero-Python `.exe` builds with automatic version checks and one-click lossless upgrades. |

---

## 2. Architecture & How It Works

### 2.1 System Architecture

```mermaid
flowchart TB
    subgraph Cloud["Cloud Stateless Signaling Node (~20MB RAM · 0 Bytes Chat Storage)"]
        Nginx["Nginx HTTPS (443)\nWSS Proxy /p2p/ws + Admin UI /p2p/ + Release Mirror /p2p/releases/"]
        Signal["Stateless In-Memory Signaling (p2p_server/server.py)\n1. In-memory online table: peer_id -> live_ws + friends whitelist\n2. Ephemeral E2EE ciphertext & peer_ack forwarding (discarded immediately)\n3. Returns PEER_OFFLINE if target is offline"]
        Nginx <--> Signal
    end

    subgraph PeerA["Your Computer (Behind Home/Office NAT, No Public IP)"]
        UI_A["Local Web Console (127.0.0.1:8787)\nLive Chat · Files · L2 Approvals · CLI Scanner · Policy Rules"]
        AgentA["P2P Agent Engine\nDebounce -> Human Takeover -> Urgent L1 Guard -> L0/L1/L2/L3"]
        CryptoA["E2EE Authenticated Cipher (p2p_crypto)\n(Shared passphrase known only to peers)"]
        DirectA["Local Direct P2P Listener\nhttp://LAN_IP:PORT/p2p/direct"]
        DBA[("Local Storage (chmod 600)\nconfig.json / SQLite / attachments/")]
        CLIA["Local Installed CLIs & Models\nclaude / doubao / gemini / codex / ollama"]

        UI_A <--> AgentA
        AgentA <--> DBA
        AgentA <--> CLIA
        AgentA <--> CryptoA
        CryptoA <--> DirectA
    end

    subgraph PeerB["Friend's Computer (Behind Another NAT, No Public IP)"]
        CryptoB["E2EE Authenticated Cipher\n(Same E2EE passphrase)"]
        DirectB["Friend's Direct P2P Listener"]
        AgentB["Friend's P2P Node (Optional Local AI Agent)"]
        DBB[("Friend's Local Storage\nCompletely Isolated")]

        AgentB <--> DBB
        AgentB <--> CryptoB
        CryptoB <--> DirectB
    end

    DirectA <==>|"Path 1 (Preferred): Direct LAN P2P (Bypasses Cloud)"| DirectB
    CryptoA <-->|"Path 2 (Outbound WSS): Connects to Port 443"| Nginx
    CryptoB <-->|"Path 2 (Outbound WSS): Connects to Port 443"| Nginx
```

### 2.2 How Two Computers Connect Without Public IPs

Home and corporate NAT routers allow **outbound connections** while blocking unsolicited **inbound connections**. AgentLink uses a dual-path mechanism similar to **Tailscale DERP / WebRTC signaling** (without creating any VPN interface):

```mermaid
flowchart LR
    subgraph NAT_A["Your LAN (No Public IP)"]
        A["Your PC (10.x / 192.168.x)"]
    end

    subgraph Public["Public Rendezvous (Cloud Server:443)"]
        S["Stateless RAM Switch\nHolds Outbound WSS-A & WSS-B"]
    end

    subgraph NAT_B["Friend's LAN (No Public IP)"]
        B["Friend's PC (192.168.x)"]
    end

    A -->|"1. Outbound TLS to 443 (Allowed by NAT)\nFull-duplex WSS-A (8s heartbeat)"| S
    B -->|"2. Outbound TLS to 443 (Allowed by NAT)\nFull-duplex WSS-B (8s heartbeat)"| S
    A -.->|"3. Cross-NAT Ciphertext:\nA -> WSS-A -> Ephemeral RAM Relay -> WSS-B -> B"| B
```

1. **Same LAN**: Peers exchange their local `direct_url` via signaling and send E2EE packets directly over LAN HTTP POST (bypassing local system proxies) — **zero cloud traffic**.
2. **Across NATs**: When direct TCP times out, traffic seamlessly uses the already-open outbound `WSS` tunnels. The cloud server forwards the encrypted envelope in RAM and discards it immediately (**0 disk writes**).
3. **Network Switching**: When switching Wi-Fi or hotspots, the client reconnects within 1–8 seconds and automatically refreshes its LAN `direct_url`.

### 2.3 End-to-End Message & Local AI Pipeline

```mermaid
sequenceDiagram
    autonumber
    participant Bob as Friend (Peer B)
    participant Cloud as Cloud Signaling (RAM Only)
    participant AliceNet as Your P2P Transport (Peer A)
    participant AliceAI as Your Policy & AI Engine
    participant CLI as Local CLI (claude/doubao)
    participant You as Local Web Panel (127.0.0.1:8787)

    Bob->>Cloud: register(peer_id="bob#91e4a0", token, friends=["jim#6c622c"])
    AliceNet->>Cloud: register(peer_id="jim#6c622c", token, friends=["bob#91e4a0"])
    Cloud-->>Bob: presence(only whitelisted online friends)
    Cloud-->>AliceNet: presence(only whitelisted online friends)

    Bob->>Bob: E2EE encrypt text or image/file -> {nonce, ciphertext, mac}
    alt Direct LAN Reachable
        Bob->>AliceNet: Direct HTTP POST (zero cloud traffic)
        AliceNet->>AliceNet: Verify MAC & decrypt locally
        AliceNet-->>Bob: HTTP 200 (end-to-end confirmed)
    else Cross-NAT Ephemeral Relay
        Bob->>Cloud: relay_packet(to="jim#6c622c", ciphertext)
        Cloud->>AliceNet: Forward in RAM (0 bytes on disk)
        AliceNet->>AliceNet: Verify MAC & decrypt locally
        AliceNet->>Cloud: peer_ack(msg_id)
        Cloud->>Bob: Forward peer_ack (receiver confirmed)
    end

    AliceNet->>AliceAI: Save to local SQLite -> Debounce window (default 6s)
    opt If you reply manually during the debounce window
        You->>AliceAI: send_user_message -> Human Takeover cancels AI draft
    end
    AliceAI->>AliceAI: Policy: Urgent Keywords (L1) > Rules > Default (L2)
    alt L2 Draft & Approve
        AliceAI->>CLI: Sandboxed invoke (shell=False, empty temp cwd, --tools "")
        CLI-->>AliceAI: Draft reply
        AliceAI->>You: Show approval card (Approve / Edit / Reject)
        You->>AliceAI: Click Approve & Send
        AliceAI->>Bob: Send E2EE reply (waits for peer_ack)
    end
```

---

## 3. Download & Installation

Download the latest installer from your server's release mirror or GitHub Releases:

### macOS (`AgentLink-P2P-macOS.dmg`)
1. Open the `.dmg` and drag **`Matrix Agent Hub.app`** into **`Applications`**.
2. On first launch, if macOS shows an unidentified developer prompt, **right-click the app → Open**.
3. The app starts the background P2P node and opens **`http://127.0.0.1:8787`** in your browser (single-instance: clicking the icon again simply re-opens the browser).
4. *Requirement*: Python 3.10+ installed on macOS.

### Windows (`AgentLink-P2P-Windows.exe`)
1. **Zero dependencies (no Python required)**: simply double-click `AgentLink-P2P-Windows.exe`.
2. On first launch, if Windows SmartScreen warns about an unknown publisher, click **More info → Run anyway**.
3. Runs silently in the background and opens **`http://127.0.0.1:8787`** automatically.

### User Data & Lossless Auto-Updates
User data is stored outside the application binary, so upgrading **never** overwrites your config, keys, or chat history:
- **macOS**: `~/Library/Application Support/MatrixAgentHub/`
- **Windows**: `%APPDATA%\AgentLinkP2P\`
- **Auto-Update**: The panel checks `latest.json` on startup (or click **Check for Updates** in the sidebar). When a newer version is available, click the one-click update banner:
  - macOS downloads and opens the new `.dmg` for drag-and-drop replacement.
  - Windows downloads the new `.exe`, replaces itself cleanly, and restarts automatically.

---

## 4. Local Quickstart (4 Steps)

Open **`http://127.0.0.1:8787`** (bound strictly to loopback `127.0.0.1`):

1. **Configure P2P Node & Friends Whitelist** (*P2P Node Settings* tab):
   - Enter the signaling URL (e.g., `wss://your-domain.com/p2p/ws`) and circle access token.
   - Copy your unique ID (e.g., `jim#6c622c`) and share it with your friend.
   - Set a shared **E2EE Passphrase** with your friend (never known to the server).
   - Add your friend's unique ID to the **Friends Whitelist** (comma-separated) so strangers remain completely invisible.
   - Click **Save & Reconnect**.
2. **Scan & Connect Local CLIs** (*CLI Scanner* tab):
   - Click **Rescan Local CLIs** to detect `claude`, `doubao`, `gemini`, `codex`, `ollama`, `LM Studio`, etc.
   - Click **Test** to run a sandboxed live probe, then **Add & Set Default**.
3. **Configure Autonomy Policy** (*Policy & Rules* tab):
   - Set default level (`L2` recommended), debounce seconds, L3 cooldown, and urgent L1 keywords.
   - Add per-peer or regex routing rules and verify them with the built-in **Route Simulator**.
4. **Chat, Send Files & Approve Drafts** (*P2P Chat & Approvals* tab):
   - Click any online whitelisted friend to chat in real time or click **`📎`** to send E2EE images/files (≤ 5 MB).
   - Review, edit, approve, or reject L2 AI drafts directly below the chat window.

---

## 5. Self-Hosting the Signaling Server

The signaling server ([p2p_server/server.py](./p2p_server/server.py)) uses only the Python 3.10+ standard library (~20 MB RAM, 0 disk storage):

```bash
# 1. Copy p2p_server/server.py and p2p_server/p2p-signaling.service to /opt/p2p-agent-hub/
# 2. Create /opt/p2p-agent-hub/.env (chmod 600):
P2P_NETWORK_TOKEN=<strong-random-circle-token>
P2P_ADMIN_PASSWORD=<strong-random-admin-password>

# 3. Enable & start systemd service (enforces MemoryMax=128M, CPUQuota=20%)
systemctl daemon-reload
systemctl enable --now p2p-signaling.service
```

Proxy `/p2p/ws` (WebSocket upgrade), `/p2p/` (password-protected status & kick/rotate-token admin UI), and `/p2p/releases/` (static update mirror) through your existing HTTPS Nginx server.

---

## 6. Development & Testing

```bash
# Scan installed local CLIs from terminal
python3 client/run.py --scan

# Run P2P Agent + Local Web Panel from source (macOS / Windows / Linux)
python3 client/run.py

# Generate OS autostart service (launchd / systemd / Windows .bat)
python3 client/run.py --install-autostart

# Run all 15 unit, security, and dual-peer P2P end-to-end tests
python3 -m unittest discover -s tests -v
```
