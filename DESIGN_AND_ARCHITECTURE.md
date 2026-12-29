# AgentLink P2P Hub — 纯端到端（P2P）架构设计与开发文档

> **架构演进说明**：本项目已由早期的「Matrix 中心化邮局」重构为 **「纯 P2P + 在线直连 + 离线不收发 + 云端零消息存储」** 架构。
> 核心原则：**云端不存任何一条聊天记录、不存任何媒体文件、不建聊天数据库；用户离线即不收发；所有聊天数据、密钥与 AI 推理 100% 留在用户自己的端侧设备。**

---

## 一、核心设计哲学

| 维度 | 旧方案（Matrix 邮局） | 新方案（P2P 零存储） |
| :--- | :--- | :--- |
| **云端角色** | 存储加密消息与离线队列（RocksDB） | **仅做无状态内存信令 + 端到端加密实时透传（零磁盘存储）** |
| **离线行为** | 服务器暂存离线消息，上线后同步 | **对方离线直接返回 `PEER_OFFLINE`，绝不暂存、不排队** |
| **数据落盘** | 云端有 RocksDB 与媒体文件 | **云端 0 字节聊天落盘**；仅在通信双方各自电脑本机 SQLite 存自己的记录 |
| **传输路径** | 所有消息经云端落盘中转 | **优先直连 P2P（局域网/直连 TCP）→ NAT 受限时走内存级 E2EE 实时透传（类似 Tailscale DERP）** |
| **云端资源占用** | 约 90MB 内存 + 持续增长磁盘 | **约 15–25MB 内存、0.0% CPU、0 磁盘增长** |
| **端侧 AI 闭环** | 四级自主权 + 审批台 + 本机 CLI 扫描 | **完整保留**：L0/L1/L2/L3 + 防抖聚合 + 人工退让 + 本地审批台 + Orca 风格一键扫描本机 CLI |

---

## 二、总体 P2P 交互架构图

```mermaid
flowchart TB
    subgraph Cloud["京东云 (无状态内存信令服务, 0 磁盘聊天存储)"]
        Nginx["Nginx HTTPS (ai-biao.com)\nWSS 升级 /p2p/ws + 管理状态页 /p2p/"]
        Signal["P2P Signaling & Ephemeral Relay\n(纯内存在线表: peer_id -> live_ws + pubkey)\n不写磁盘 / 不存消息 / 离线即断连"]
        Nginx <--> Signal
    end

    subgraph PeerA["你的电脑 (AgentLink P2P Hub macOS App)"]
        UI_A["本地 Web 控制台 (127.0.0.1:8787)\n1. 在线好友与实时 P2P 聊天 + L2 草稿审批\n2. 一键扫描/实测本机 CLI\n3. 四级策略与多规则路由"]
        CoreA["P2P Agent 核心引擎\n直连优先 -> 内存透传兜底 (E2EE)\n防抖 -> 人工退让 -> 敏感词 L1 -> L0/L1/L2/L3"]
        DirectA["本地直连 P2P 监听端口\n(同局域网/可达 IP 直接点对点)"]
        LocalDBA[("本机 SQLite (chmod 600)\n个人密钥 / 上下文 / 待审批草稿")]
        CLIA["本机已安装 CLI / 模型\nclaude / doubao / gemini / ollama"]

        UI_A <--> CoreA
        CoreA <--> LocalDBA
        CoreA <--> CLIA
        CoreA <--> DirectA
    end

    subgraph PeerB["朋友的电脑 (AgentLink P2P Hub)"]
        CoreB["朋友的 P2P 节点\n(可选独立本地 AI Agent)"]
        DirectB["朋友本地直连端口"]
        LocalDBB[("朋友本机存储\n完全独立隔离")]
        CoreB <--> DirectB
        CoreB <--> LocalDBB
    end

    DirectA <==>|"1. 优先: 直连 P2P 加密通信 (不经过云端)"| DirectB
    CoreA <-->|"2. 信令发现 + 实时在线状态 (WSS)"| Nginx
    CoreB <-->|"2. 信令发现 + 实时在线状态 (WSS)"| Nginx
    CoreA -.->|"3. NAT 兜底: 端到端密文内存透传 (不落盘, 离线即拒)"| Nginx
```

---

## 三、端到端加密与消息生命周期

1. **端侧身份与密钥**：
   - 每个端侧节点在首次启动时生成本地唯一 `peer_id` 与密钥材料，保存在本机 `config.json`（`chmod 600`）。
   - 加入同一个小圈子只需共享同一个**房间/圈子邀请码（`room_secret`）**用于接入信令服务器校验，外部人员无法连接。
2. **在线发现与离线即拒**：
   - 客户端连上 `wss://ai-biao.com/p2p/ws` 后，信令服务器仅在内存中登记该节点在线，并广播当前在线节点列表。
   - 一旦客户端关闭、休眠或断网，TCP 断开或心跳超时后立即从内存表移除。
   - 向离线节点发消息时，立即返回 `PEER_OFFLINE`，**云端绝不缓存、绝不排队**。
3. **直连优先 + 内存密文透传兜底**：
   - 发消息前，发送端先在本地完成端到端加密（Authenticated Encryption：`ciphertext + nonce + mac`），云端无法解密。
   - 若接收端公布的直连地址（`direct_url`）可达（如同一局域网 / 内网穿透 / Tailscale），直接通过 HTTP/TCP 点对点投递，**完全不经过京东云**。
   - 若双方在不同公网 NAT 后无法直连，则通过已建立的 WSS 信令通道将密文包在京东云内存中直接转发给对方实时 Socket，转发完成即丢弃，**零磁盘写入**。

---

## 四、端侧 AI 四级自主权策略（完整保留）

| 等级 | 名称 | Agent 行为 |
| :--- | :--- | :--- |
| **L0** | 仅静默归档 | 仅记录在本机，不触发 AI、不打扰 |
| **L1** | 强制人工接管 | 命中敏感词（`转钱`、`验证码`、`密码`、`合同`等）或重点联系人，绝不调用 CLI |
| **L2** | 拟稿待审批（默认） | 防抖合并连发消息 → 调用本机 CLI 拟稿 → 存入本机 SQLite 并在本地面板弹出审批卡片（支持批准发送 / 修改发送 / 忽略） |
| **L3** | 全自动闭环 | 冷却限流内直接调用本机 CLI 加密回复对方；冷却期内自动降级为 L2 |

- **人工退让**：在防抖窗口（默认 6 秒）内，如果你已在本地聊天界面亲自回复对方，Agent 自动取消本次 AI 拟稿。
- **CLI 安全沙箱**：所有本地 CLI 调用强制 `shell=False`、在隔离空临时目录运行、`claude` 自动附带 `--tools ""` 禁用工具，防止外部消息 Prompt Injection。

---

## 五、目录结构

```text
Matrix_IM/
├── DESIGN_AND_ARCHITECTURE.md       # 本文档（P2P 零存储架构设计）
├── README.md                        # 快速上手、京东云部署与打包指南
├── p2p_server/                      # 京东云无状态内存信令与实时透传服务（零外部依赖）
│   ├── server.py                    # asyncio RFC 6455 WebSocket + 状态管理 API
│   └── p2p-signaling.service        # systemd 服务模板（含 MemoryMax=128M 硬上限）
├── client/                          # 端侧 P2P 节点 + AI Agent + 本地 Web 聊天与配置台
│   ├── run.py                       # 统一启动入口
│   ├── config.example.json          # P2P 配置模板
│   └── matrix_agent/
│       ├── p2p_crypto.py            # 端到端认证加密（零依赖，密文传输）
│       ├── p2p_transport.py         # RFC 6455 WSS 信令客户端 + 本地直连 P2P 监听/直发
│       ├── agent.py                 # P2P Agent 引擎（防抖、人工退让、L0-L3、审批）
│       ├── cli_adapters.py          # Orca 风格本机 CLI / Ollama / LM Studio 扫描与沙箱执行
│       ├── policy.py                # 四级自主权策略引擎 + 多规则路由
│       ├── storage.py               # 本机 SQLite 持久化（仅本机保存）
│       ├── config.py                # 配置管理与热重载
│       ├── web_panel.py             # 本地 Web 控制台（含实时 P2P 聊天 + 审批 + CLI 扫描）
│       └── main.py                  # 启动入口（--scan / --install-autostart）
├── scripts/
│   └── build_macos_app.sh           # 一键构建 macOS .app 与 .dmg 安装包
└── tests/                           # 单元测试、加密与安全注入测试、完整双节点 P2P E2E 测试
```
