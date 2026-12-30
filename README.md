# AgentLink P2P Hub

**中文** | [English](./README.en.md)

> **纯端到端（P2P）· 云端 0 字节聊天存储 · 离线不收发 · 端侧 AI 四级自主权协同**

一套**完全自主可控、国内可直连、零封号风险、隐私 100% 留在端侧**的个人/小圈子加密即时通信与本地 AI Agent 协同系统。

---

## 一、核心特性一览

| 能力模块 | 说明 |
| :--- | :--- |
| **云端 0 字节聊天存储** | 云端信令服务仅在内存中维护当前在线节点表（约 20 MB 内存、0.0% CPU），**不存任何聊天记录、不存离线队列、不存图片文件** |
| **离线不收发 + 端到端送达回执** | 对方离线立刻返回 `PEER_OFFLINE`；在线发送需等待对方设备真正解密后发回 `peer_ack`，杜绝切网半开连接静默丢消息 |
| **无公网 IP 双向互通** | 同局域网优先点对点直连（不经云端）；跨公网 NAT 自动走内存级端到端密文透传（非 VPN，不建虚拟网卡，不冲突 Clash/公司 VPN） |
| **端到端认证加密（E2EE）** | PBKDF2 + 流加密 + HMAC-SHA256 认证加密，密钥仅通信双方持有，云端只见密文、无法解密 |
| **唯一用户编号 + 好友白名单** | 自动生成 6 位唯一编号（如 `jim#6c622c`）防重名；开启好友白名单后，陌生人双向彻底隐身且消息硬拦截 |
| **图片与文件加密传输** | 支持端到端加密发送图片（聊天内直接预览）与文件（≤ 5 MB），接收后仅保存在各自电脑本机 |
| **端侧 AI 四级自主权（L0–L3）** | 支持防抖合并连发消息、人工亲自回复自动退让、高危敏感词强制 L1 硬拦截、多规则路由、L2 拟稿审批、L3 冷却限流自动回复 |
| **Orca 风格一键扫描本机 CLI** | 自动发现本机 `claude` / `doubao` / `gemini` / `codex` / `ollama` / `LM Studio` 等，沙箱探针实测后一键接入 |
| **macOS & Windows 安装包 + 自动更新** | 提供独立 `.dmg` 与免装 Python 的 `.exe`，支持启动自动检测新版本并一键无损更新 |

---

## 二、技术架构与运行逻辑

### 2.1 全景技术架构图

```mermaid
flowchart TB
    subgraph Cloud["云端无状态信令节点 (仅 ~20MB 内存 · 0 字节聊天落盘)"]
        Nginx["Nginx HTTPS (443)\nWSS 转发 /p2p/ws + 管理页 /p2p/ + 发布镜像 /p2p/releases/"]
        Signal["无状态内存信令服务 (p2p_server/server.py)\n1. 仅存内存在线表: peer_id -> live_ws + friends白名单\n2. 转发 E2EE 密文包与 peer_ack (转完即丢)\n3. 离线即返回 PEER_OFFLINE"]
        Nginx <--> Signal
    end

    subgraph PeerA["你的电脑 (家/公司 NAT 内网，无公网 IP)"]
        UI_A["本地 Web 控制台 (127.0.0.1:8787)\n实时聊天 · 图片/文件 · L2 审批 · CLI 扫描 · 多规则策略"]
        AgentA["P2P Agent 核心引擎\n防抖聚合 -> 人工退让 -> 敏感词硬拦截(L1) -> L0/L1/L2/L3"]
        CryptoA["端到端认证加密层 (p2p_crypto)\n(密钥仅通信双方知道，云端无法解密)"]
        DirectA["本机直连监听端口\nhttp://局域网IP:随机端口/p2p/direct"]
        DBA[("本机存储 (chmod 600)\nconfig.json / SQLite / attachments/")]
        CLIA["本机已安装智能体 CLI / 本地模型\nclaude / doubao / gemini / codex / ollama"]

        UI_A <--> AgentA
        AgentA <--> DBA
        AgentA <--> CLIA
        AgentA <--> CryptoA
        CryptoA <--> DirectA
    end

    subgraph PeerB["朋友的电脑 (另一处 NAT 内网，无公网 IP)"]
        CryptoB["端到端认证加密层\n(同一套 E2EE 口令)"]
        DirectB["朋友本机直连端口"]
        AgentB["朋友的端侧节点 (可选独立 AI Agent)"]
        DBB[("朋友本机存储\n完全独立隔离")]

        AgentB <--> DBB
        AgentB <--> CryptoB
        CryptoB <--> DirectB
    end

    DirectA <==>|"路径 1 (优先): 同局域网点对点直连 (不经过云端)"| DirectB
    CryptoA <-->|"路径 2 (出站 WSS): 主动连 443 端口"| Nginx
    CryptoB <-->|"路径 2 (出站 WSS): 主动连 443 端口"| Nginx
```

### 2.2 为什么双方都没有公网 IP 也能互相连通？

家庭宽带和公司路由器 NAT 的规则是：**允许内网主动出站，拒绝外部主动入站**。本系统采用类似 **Tailscale DERP / WebRTC 信令** 的双路径策略（且完全不是 VPN，无需虚拟网卡和管理员权限）：

```mermaid
flowchart LR
    subgraph NAT_A["你的内网 (无公网IP)"]
        A["你的电脑 (10.x / 192.168.x)"]
    end

    subgraph Public["公网固定坐标 (云服务器:443)"]
        S["无状态内存交换机\n持有 A 的出站连接 + B 的出站连接"]
    end

    subgraph NAT_B["朋友的内网 (无公网IP)"]
        B["朋友的电脑 (192.168.x)"]
    end

    A -->|"1. 主动出站连 443 (NAT 放行)\n建立全双工长连接 WSS-A (8s心跳保活)"| S
    B -->|"2. 主动出站连 443 (NAT 放行)\n建立全双工长连接 WSS-B (8s心跳保活)"| S
    A -.->|"3. 跨公网发密文:\nA -> WSS-A -> 云端内存瞬时转发 -> WSS-B -> B"| B
```

1. **同局域网时**：双方先通过云端交换各自的局域网直连地址，发消息时直接点对点 HTTP POST（自动绕过本机代理），**完全不经过云服务器**。
2. **跨公网 NAT 时**：直连超时后自动切换到各自已打通的 `WSS` 长连接，由云服务器在内存中将**已加密的密文**实时塞进对方已建立的出站连接里，转完即销毁，**0 磁盘落盘**。
3. **切网自愈**：切换 Wi-Fi / 热点导致 IP 变化时，端侧在 1–8 秒内自动重连并重新上报新局域网 IP，无需重启软件。

### 2.3 端到端完整消息与 AI 闭环时序

```mermaid
sequenceDiagram
    autonumber
    participant Bob as 朋友电脑 (Peer B)
    participant Cloud as 云端无状态信令 (RAM Only)
    participant AliceNet as 你的 P2P 传输层 (Peer A)
    participant AliceAI as 你的策略与 AI 引擎
    participant CLI as 你本机 CLI (claude/doubao)
    participant You as 你的本地面板 (127.0.0.1:8787)

    Bob->>Cloud: register(peer_id="bob#91e4a0", token, friends=["jim#6c622c"])
    AliceNet->>Cloud: register(peer_id="jim#6c622c", token, friends=["bob#91e4a0"])
    Cloud-->>Bob: presence(仅推送白名单内在线好友)
    Cloud-->>AliceNet: presence(仅推送白名单内在线好友)

    Bob->>Bob: E2EE 加密正文或图片/文件 -> {nonce, ciphertext, mac}
    alt 同局域网可达
        Bob->>AliceNet: Direct HTTP POST (不经过云端)
        AliceNet->>AliceNet: 验签解密并保存到本机
        AliceNet-->>Bob: HTTP 200 (端到端确认)
    else 跨公网 NAT
        Bob->>Cloud: relay_packet(to="jim#6c622c", 密文)
        Cloud->>AliceNet: 内存转发 (0 字节落盘)
        AliceNet->>AliceNet: 验签解密并保存到本机
        AliceNet->>Cloud: peer_ack(msg_id)
        Cloud->>Bob: 转发 peer_ack (确认对方设备已真正收到)
    end

    AliceNet->>AliceAI: 写入本机 SQLite 上下文 -> 进入防抖窗口 (默认 6s)
    opt 若你在防抖期内亲自回复了 Bob
        You->>AliceAI: 手动发送消息 -> 触发「人工退让」，自动取消 AI 拟稿
    end
    AliceAI->>AliceAI: 策略判定: 高危敏感词强制 L1 > 多规则路由 > 默认 L2 (L3 冷却降级 L2)
    alt 命中 L2 拟稿审批
        AliceAI->>CLI: 沙箱调用 (shell=False, 空临时目录, --tools "")
        CLI-->>AliceAI: 返回拟定草稿
        AliceAI->>You: 展示审批卡片 (支持批准发送 / 修改发送 / 忽略)
        You->>AliceAI: 点击「批准并直发」
        AliceAI->>Bob: E2EE 加密发给在线的 Bob (同样等待 peer_ack)
    end
```

---

## 三、下载与安装（macOS & Windows）

请从管理员提供的国内镜像或 GitHub Releases 下载对应安装包：

### 1. macOS 安装（`AgentLink-P2P-macOS.dmg`）
1. 双击打开 `.dmg` 文件，将 **`Matrix Agent Hub.app`** 拖入 **`Applications`（应用程序）** 文件夹。
2. 首次打开时，若 macOS 提示“无法验证开发者”，请**右键点击应用 → 选择「打开」**即可放行。
3. 启动后会自动在后台运行端侧节点，并在浏览器打开本地控制台：**`http://127.0.0.1:8787`**（再次点击应用图标不会重复启动进程，仅打开控制台页面）。
4. *环境要求*：本机需有 Python 3.10+。

### 2. Windows 安装（`AgentLink-P2P-Windows.exe`）
1. **免安装、免装 Python**：直接双击 `AgentLink-P2P-Windows.exe` 即可运行。
2. 首次运行若 Windows SmartScreen 弹出“未知发布者”提示，点击 **「更多信息」→「仍要运行」**。
3. 程序将在后台静默启动并自动打开浏览器访问 **`http://127.0.0.1:8787`**。

### 3. 用户数据存放位置与无损自动更新
程序本体与个人数据严格分离，**升级覆盖新版安装包绝不会丢失任何配置、密钥或历史记录**：
- **macOS 数据目录**：`~/Library/Application Support/MatrixAgentHub/`
- **Windows 数据目录**：`%APPDATA%\AgentLinkP2P\`
- **自动检测更新**：应用启动时会自动检测新版本（左侧栏底部也可点击 **「检查新版本」**）；发现新版本时顶部会弹出蓝色提示横幅，点击 **「一键下载更新」**：
  - macOS 自动下载新版 `.dmg` 并打开，拖入应用程序覆盖即可；
  - Windows 自动下载新版 `.exe` 并原地替换重启。

---

## 四、下载后本地怎么使用（4 步上手）

打开浏览器访问 **`http://127.0.0.1:8787`**（仅监听本机回环地址，外部无法访问）：

### 第 1 步：配置 P2P 节点与好友白名单
点击左侧 **「P2P 节点与信令设置」**：
1. **信令服务器地址**：填入管理员提供的地址（例如 `wss://your-domain.com/p2p/ws`）。
2. **圈子准入口令**：填入管理员提供的准入口令。
3. **本机唯一 ID**：系统已自动为你分配 6 位防重名编号（例如 `jim#6c622c`），可点击 **「复制 ID」** 发给朋友。
4. **端到端加密口令（E2EE Passphrase）**：与朋友私下约定一个共同暗号（**服务器完全不知道该口令**，双方填成一样的即可）。
5. **好友白名单**：填入朋友发给你的唯一 ID（多个用逗号分隔，如 `bob#91e4a0, alice#3f21b8`）。填写后，同服务器上的陌生人对你彻底不可见，也无法给你发消息。
6. 点击右上角 **「保存并重连信令」**，看到总览卡片变为 **🟢 在线就绪** 即连通成功。

### 第 2 步：一键扫描并接入本机智能体 CLI
点击左侧 **「CLI 扫描与接入」**：
1. 点击 **「重新扫描本机 CLI」**，面板会自动扫描本机 `PATH` 中的 `claude`、`doubao`、`gemini`、`codex`、`ollama`、`opencode`、`workbuddy` 以及本地运行中的 Ollama（`11434`）/ LM Studio（`1234`）HTTP 模型服务。
2. 对状态为 🟢/🟡 的 CLI 点击 **「测试调用」**，验证沙箱非交互输出与耗时。
3. 测试通过后点击 **「加入并设为默认」**（无需重启服务，配置热生效）。
4. 也支持在页面下方手动添加任意自定义 CLI 脚本或 OpenAI 兼容 HTTP 接口。

### 第 3 步：配置四级自主权策略与多规则路由
点击左侧 **「策略与多规则路由」**：
- **L0（静默归档）**：仅记录在本机，不触发 AI。
- **L1（强制人工）**：绝不调用 AI；命中高危敏感词（如 `转钱`、`借钱`、`验证码`、`密码`、`合同`）时**最高优先级强制降级为 L1**。
- **L2（拟稿待审批，默认推荐）**：合并防抖窗口内的连发消息 → 调用本机 CLI 拟稿 → 在审批台等你确认后再发出。
- **L3（全自动闭环）**：在冷却时间内自动调用本机 CLI 加密回复；冷却期内自动降级为 L2 防刷屏。
- 可通过 **「精细化路由规则」** 为不同好友/正则关键词分配不同等级、不同 CLI 与专属提示词，并用底部的 **「在线路由试跑模拟器」** 即时验证命中效果。

### 第 4 步：开始实时 P2P 加密聊天与审批
切回左侧 **「P2P 聊天与审批台」**：
- 左侧列出当前在线的白名单好友，点击即可开始实时加密对话。
- 点击输入框左侧 **`📎 图片/文件`** 可端到端加密发送图片（支持气泡内预览）或文件（≤ 5 MB）。
- 收到好友消息并命中 L2 时，下方 **「待审批 AI 草稿」** 会弹出拟稿卡片，你可以直接点 **「批准并直发」**、在文本框修改后发送，或点 **「忽略」**。
- 如果你在防抖等待期内已经亲自打字回复了对方，Agent 会自动检测到人工介入并取消本次 AI 拟稿。

---

## 五、服务端自托管部署（给建服管理员）

服务端 [p2p_server/server.py](p2p_server/server.py) 为纯 Python 3.10+ 标准库实现（零外部依赖，常驻仅约 20 MB 内存）：

```bash
# 1. 上传 p2p_server/server.py 与 p2p-signaling.service 到服务器 /opt/p2p-agent-hub/
# 2. 创建 /opt/p2p-agent-hub/.env (chmod 600)：
P2P_NETWORK_TOKEN=<随机圈子准入口令>
P2P_ADMIN_PASSWORD=<随机管理员密码>

# 3. 启动 systemd 服务（内置 MemoryMax=128M / CPUQuota=20% 保护）
systemctl daemon-reload
systemctl enable --now p2p-signaling.service
```

在现有 Nginx HTTPS 站点中挂载 `/p2p/ws`（WebSocket 升级）、`/p2p/`（带管理员密码的状态监控与踢人/一键换口令管理台）以及 `/p2p/releases/`（静态更新镜像目录）即可。

---

## 六、开发与自动化测试

```bash
# 命令行快速扫描本机 CLI
python3 client/run.py --scan

# 源码直接启动端侧（macOS / Windows / Linux 通用）
python3 client/run.py

# 生成当前系统开机自启配置（launchd / systemd / Windows bat）
python3 client/run.py --install-autostart

# 运行全部 15 项单元测试、安全注入测试与双节点 P2P 端到端集成测试
python3 -m unittest discover -s tests -v
```
