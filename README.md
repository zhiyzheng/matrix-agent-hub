# AgentLink P2P Hub（原 Matrix Agent Hub）

一套**纯端到端（P2P）、云端零消息存储、在线直连、离线不收发**的个人/小圈子加密聊天与端侧 AI Agent 协同系统。

> **核心原则**：
> - **云端 0 字节聊天落盘**：京东云仅运行约 20MB 内存的无状态信令服务（负责在线节点发现 + NAT 受限时内存级密文透传），不存任何聊天记录、不存离线队列、不存媒体文件。
> - **离线即不收发**：对方不在线直接返回 `PEER_OFFLINE`，绝不暂存。
> - **端侧 AI 四级自主权 + Orca 风格一键扫描本机 CLI**：完整保留 L0/L1/L2/L3 策略、高危敏感词硬拦截、防抖合并、人工亲自回复自动退让、以及 `claude` / `doubao` / `gemini` / `ollama` 一键扫描与沙箱实测。

详细架构说明见 [DESIGN_AND_ARCHITECTURE.md](./DESIGN_AND_ARCHITECTURE.md)。

---

## 一、目录结构

```text
Matrix_IM/
├── DESIGN_AND_ARCHITECTURE.md       # P2P 零存储架构设计文档
├── README.md                        # 快速上手与部署文档
├── p2p_server/                      # 京东云无状态内存信令服务（零外部依赖，~20MB 内存）
│   ├── server.py                    # asyncio RFC 6455 WSS + 状态页 /p2p/
│   └── p2p-signaling.service        # systemd 服务（MemoryMax=128M）
├── client/                          # 端侧 P2P 节点 + AI Agent + 本地聊天与配置台
│   ├── run.py                       # 统一启动入口
│   ├── config.example.json          # P2P 配置模板
│   └── matrix_agent/                # 核心模块（p2p_crypto / p2p_transport / agent / cli_adapters / policy / storage / web_panel）
├── scripts/
│   └── build_macos_app.sh           # 一键构建 macOS .app 与 .dmg 安装包
└── tests/                           # 单元测试、E2EE 加密测试、双节点 P2P 端到端集成测试
```

---

## 二、端侧安装与使用（macOS / Windows / Linux）

### macOS 一键打包与安装
```bash
./scripts/build_macos_app.sh
# 产出 dist/Matrix Agent Hub.app 和 dist/MatrixAgentHub-macOS.dmg
```
双击打开应用后，自动在后台启动端侧节点并打开本地控制台：**http://127.0.0.1:8787**

1. **P2P 节点与信令设置**：填入信令地址（`wss://ai-biao.com/p2p/ws`）、圈子准入口令、本机 Peer ID（如 `jim`）、以及双方约定的端到端加密口令（E2EE Passphrase）。
2. **CLI 扫描与接入**：点击「重新扫描本机 CLI」→ 测试调用 `claude` / `doubao` / `ollama` → 一键加入并设为默认。
3. **P2P 实时聊天与 L2 审批台**：在左侧看到在线好友即可端到端加密直连聊天；收到消息时按 L0/L1/L2/L3 策略自动处理，L2 草稿可直接在网页一键批准发送或修改发送。

### 命令行直接启动（跨平台 macOS / Windows / Linux）
```bash
python3 client/run.py --scan              # 扫描本机 CLI
python3 client/run.py                     # 启动 P2P 节点与本地控制台
python3 client/run.py --install-autostart # 生成开机自启配置
```

---

## 三、运行自动化测试

```bash
python3 -m unittest discover -s tests -v
```
