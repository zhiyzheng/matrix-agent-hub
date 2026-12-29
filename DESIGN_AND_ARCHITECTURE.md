# Matrix Agent Hub — 产品设计、架构设计与交接开发文档

> **文档目的**：完整沉淀本项目从背景分析、技术选型、安全威胁模型、产品设计到参考实现的所有上下文与设计细节，供后续开发 Agent 直接接手或从零重构开发，确保无信息遗漏。

---

## 一、项目背景与核心问题定义

### 1.1 我们要解决什么问题？
构建一套**用户拥有完全控制权、国内可直连、零封号风险、开机即用**的个人/小圈子即时通信（IM）与 AI Agent 协同体系，实现以下核心闭环：

> **其他人正常给我的个人账号发消息 → 端侧 Agent 在后台拦截与过滤 → 部分低风险消息自动以我本人名义回复 → 中等风险消息处理后拟好草稿等我确认再发出 → 高风险/亲密关系消息保持静默由我亲自回复。**

### 1.2 为什么不直接用现有主流 IM？（选型复盘）

| 平台/方案 | 架构形态 | 是否允许透明接管个人私聊并代发 | 境内直连 | 结论与取舍 |
| :--- | :--- | :--- | :--- | :--- |
| **微信（个人号）** | 强中心化、强封闭 | **否**（无官方个人 API，逆向/Hook/RPA 封号风险极高） | 是 | 放弃作为主力底座；即便用 `微信 → Beeper → Cloudflare Workers → MCP → Dots` 链路，第一步「微信个人号桥接」仍是最脆弱、高风控的卡点 |
| **Telegram** | 中心化、相对开放 | **是**（官方 Business API 需 Premium 约 \$4–\$5/月，限 1v1；MTProto Userbot 免费但需保管 `.session` 且注意风控） | 需特殊网络 | 技术可行，适合海外/能稳定访问的用户，不适合国内直连小圈子 |
| **飞书 / 钉钉** | 中心化、企业向 | **否**（常规 Bot 默认以机器人身份回复；`user_access_token` 仅解决“代发”，官方限制普通应用静默监听所有个人 1v1 私聊） | 是 | 仅适合做“助手机器人/审批台”，无法透明接管个人私聊 |
| **QQ 官方机器人** | 中心化 | 限制较严（侧重群/频道） | 是 | 不适合个人私聊代管 |
| **纯手机端 P2P（Tox/Jami）** | 去中心化直连 | 是 | 视网络 | **硬伤**：双方必须同时在线、移动端息屏断连/耗电、NAT 穿透难、多端同步与群聊复杂度爆炸 |
| **推荐方案：集中式 Matrix Homeserver + 端侧分布式 Agent** | 联邦制 / 可迁移 | **是（原生支持，Agent 就是一等客户端，零封号风险）** | **是**（国内云服务器/NAS 自建） | **综合最优**：服务器只做“加密邮局”，Agent 与隐私留在每个用户自己的端侧 |

### 1.3 为什么“只需要 1 个域名”？
Matrix ID 格式为 `@alice:yourdomain.com`，类似电子邮件 `alice@qq.com`：
- **只有建服者一个人**需要准备 1 个域名（用于账号门牌号、`.well-known` 联邦服务发现、申请受信任的 HTTPS SSL 证书、未来换服务器不换号）。
- **所有朋友都无需申请域名**，直接注册在你的域名下（`@bob:yourdomain.com`、`@charlie:yourdomain.com`）即可，也可以从免费公共服务器（如 `@dave:matrix.org`）跨服互通。
- 若服务器在中国大陆境内并走公网域名，按规定域名需完成 **ICP 备案**。

---

## 二、总体架构设计

### 2.1 核心设计哲学：传输层与智能层彻底解耦
> **「中心化加密邮局（Shared Homeserver）+ 端侧去中心化 Agent（Local CLI Agent）」**

- **Homeserver（你一人维护）**：仅负责账号认证、加密消息路由、离线暂存、媒体文件存储与多端同步。**不跑别人的 AI，不碰别人的 Prompt 和 Token。**
- **端侧 Agent（每个用户自己跑）**：运行在用户自己的 Mac / PC / NAS / 个人容器上，**仅需向 Homeserver 发起出站 HTTPS 长轮询**（`/_matrix/client/v3/sync`），朋友端侧**不需要域名、公网 IP 或内网穿透**。
- **长期演进目标（去中心化终局形态）**：
  - 根身份与域名解耦（密码学 Root Key / DID 为根，域名仅作可替换别名）。
  - 分层子密钥（Delegated Sub-keys）：主根密钥锁在手机安全芯片/Passkey，Agent 仅持有可随时吊销的受限子密钥。
  - 直连优先 + 哑中继兜底（参考 Tailscale + Nostr/DIDComm），加密标准演进至 MLS（RFC 9420），信封区分 `Human-Signed` 与 `Agent-Signed` 双轨载荷。

### 2.2 系统逻辑架构图

```mermaid
flowchart TB
    subgraph Server["你的服务器（只做加密邮局，不跑别人的 AI）"]
        Proxy["Caddy / Nginx (HTTPS 443 / 8448)<br/>自动 TLS + .well-known 发现"]
        HS["Matrix Homeserver<br/>(Conduit 轻量版 / Synapse)"]
        DB[("RocksDB / PostgreSQL<br/>+ 可选对象存储 OSS/R2")]
        Proxy --> HS
        HS <--> DB
    end

    subgraph You["你的领地"]
        YPhone["你的手机 (Element)"]
        YAgent["你的端侧 Agent<br/>(策略路由 / 审批台 / CLI 调用)"]
        YPanel["本地 Web 配置台<br/>(127.0.0.1:8787)"]
        YCLI["你的本地 CLI<br/>(ollama / claude / gemini / codex / workbuddy / doubao)"]
        YPanel -.->|"读写 config.json"| YAgent
        YAgent <--> YCLI
    end

    subgraph FriendA["朋友 A 的端侧（Mac / PC / NAS）"]
        APhone["朋友 A 手机 (Element)"]
        AAgent["朋友 A 的端侧 Agent"]
        ACLI["朋友 A 自己的本地 CLI / LLM"]
        AAgent <--> ACLI
    end

    YPhone <-->|"HTTPS (E2EE)"| Proxy
    YAgent <-->|"出站长轮询 (Client API)"| Proxy
    APhone <-->|"HTTPS (E2EE)"| Proxy
    AAgent <-->|"出站长轮询 (Client API)"| Proxy
```

### 2.3 物理部署架构图（Homeserver 侧）

```mermaid
flowchart TB
    Internet["公网用户 / 手机 Element App / 端侧 Agent"]
    DNS["域名解析 (例如 chat.yourdomain.com)"]

    subgraph Host["单台云服务器（2核2G 起步）或家庭 NAS（Docker Compose）"]
        Caddy["caddy:2-alpine<br/>监听 80 / 443 / 8448<br/>自动签发续期 Let's Encrypt"]
        Conduit["matrixconduit/matrix-conduit:latest<br/>内部端口 6167<br/>邀请口令注册 + 20MB 上传限制"]
        Vol1[("conduit_data 卷<br/>(RocksDB 数据与媒体)")]
        Vol2[("caddy_data / caddy_config 卷")]
        Caddy -->|"/_matrix/*"| Conduit
        Conduit <--> Vol1
        Caddy <--> Vol2
    end

    Internet --> DNS --> Caddy
```

**存储与媒体成本控制策略**：
- 纯文字聊天记录体积极小（几十人一年通常仅数百 MB）。
- 真正占用硬盘和带宽的是图片、语音、视频、文档。
- 生产优化手段：
  1. 限制单文件上传大小（默认 `CONDUIT_MAX_REQUEST_SIZE=20000000`，即 20MB）。
  2. 配置媒体自动清理保留策略（如 30/90 天）。
  3. 用户规模扩大后，将媒体卸载至低成本对象存储（S3 / Cloudflare R2 / 阿里云 OSS / 腾讯云 COS）。

---

## 三、产品设计（Product Design）

### 3.1 四级自主权策略（Autonomy Levels）

消息路由绝不是简单的“开/关”二元开关，而是基于 **对象（Who）、内容与意图（What）、上下文（Context）、置信度（Confidence）** 的四级策略引擎：

| 等级 | 名称 | Agent 行为 | 典型适用场景 |
| :--- | :--- | :--- | :--- |
| **L0** | 仅观察与归档（Silent） | 不回复、不打扰；仅做日志记录或摘要提取 | 活跃大群、系统通知、非紧急抄送 |
| **L1** | 强制人工接管（Escalate） | 绝不代替发声，保持静默，由用户在 Element 亲自回复 | 老板/核心客户、直系亲属、情绪冲突、财务/合同/验证码等高危敏感词 |
| **L2** | 拟稿待审批（Draft & Approve / HITL） | 后台调用 CLI 处理并生成草稿，**先不回复对方**，推送到用户私有 **「🤖 Agent 审批台」** 房间；等用户确认后再发出 | 一般工作咨询、约时间、不确定事实的请求、默认兜底规则 |
| **L3** | 全自动闭环（Autonomous） | 冷却限流通过后，直接调用 CLI 生成并回复对方，同时向审批台写入审计日志 | 标准化 FAQ、测试账号、熟人低风险日常闲聊 |

**硬性安全优先级**：
1. 命中 `urgent_keywords_escalate_to_L1`（如 `转钱`、`借钱`、`验证码`、`密码`、`合同`、`报警`）→ **最高优先级强制降级为 L1，禁止调用任何 CLI**。
2. 命中 `sender_overrides` → 使用指定等级。
3. 其他 → 使用 `default_level`（默认 `L2`）。
4. `L3` 处于 `auto_reply_cooldown_seconds` 冷却期内时 → **自动降级为 `L2` 审批**，防止刷屏或 Token 失控。

### 3.2 审批台交互协议（私有 Matrix 房间）

端侧 Agent 首次启动时若未配置 `approval_room_id`，自动创建一个 `private_chat` 私有房间 **`🤖 Agent 审批台`**（仅用户本人可见），支持以下指令：

- `!ok <ID>`：直接将草稿发送给原发件人所在房间。
- `!edit <ID> <新内容>`：按修改后的内容发送给原发件人。
- `!no <ID>`：忽略该草稿（留给用户亲自去原聊天窗口回复）。
- `!list`：查看当前所有待审批草稿。
- `!status`：查看 Agent 运行状态、当前 CLI 适配器、默认策略和待审批数量。

### 3.3 端侧消息处理完整流水线（目标架构 7 步）

后续重构开发建议按如下完整 Pipeline 实现（当前 MVP 已实现 3/4/6 步的基础版本）：

1. **消息防抖与意图聚合（Debounce & Turn-taking）**：等待对方停顿 5–10 秒，将连发碎片消息合并为完整语义后再触发推理，避免机械秒回。
2. **上下文、记忆与权限加载（Scoped Memory）**：拉取近期聊天与该联系人画像，严格限制在“该联系人有权获知的信息范围”内。
3. **安全审查与防注入（Prompt Injection Defense）**：外部消息属于不可信输入；高危词与权限动作由代码层硬拦截。
4. **多步推理与工具执行（Action & CLI/MCP）**：调用本地 CLI（或未来 MCP 工具）生成草稿或查日历/资料。
5. **风格对齐、隐私脱敏与身份透明性（Persona & Redaction）**：按对象调整语气，避免泄露无关日程隐私；可配置是否标注 `[由 AI 助手代复]`。
6. **审批门控与发送（Approval Gate & Dispatch）**：按 L0–L3 决定直接发送还是进入审批队列。
7. **回复后闭环动作（Post-Reply Side Effects）**：写入长期记忆、创建跟进提醒、保留审计日志。

### 3.4 本地 Web 配置面板（Orca 风格）

运行在 `http://127.0.0.1:8787`，仅监听本机回环地址，直接读写 `client/config.json`：
- **视觉风格**：深色中性灰（`#0c0f14` 背景、`#11151d` 左侧栏、`#151a24` 卡片）、等宽字体命令标签、语义化状态徽章（绿色=可实现/已就绪、黄色=已安装/待实测、红色=未安装）。
- **三大功能视图**：
  1. **CLI 适配器与校验**：自动扫描本机 `PATH` 中的 CLI（预置 `echo`、`ollama`、`claude`、`gemini`、`codex`、`workbuddy`、`doubao` 及任意自定义 CLI），支持点击「测试调用」执行真实非交互测试，明确区分**可直接接入**与**无法直接接入（超时/空输出/报错）**。
  2. **策略与路由规则**：配置默认等级、自动回复冷却时间、高危敏感词、指定联系人覆盖规则。
  3. **Matrix 连接配置**：配置 Homeserver 地址、Matrix ID、Access Token、审批房间 ID、同步超时、是否自动接受邀请。

### 3.5 端侧 CLI 适配器规范与可行性判定

**接入前提**：只要某款 App 的 CLI 支持**非交互式单次输出**（接收 Prompt → 在 stdout 打印回复 → 自动退出），即可即插即用。若仅支持全屏交互式 TUI 且无 `-p` 等单次参数，则无法直接作为子进程调用，需改用其 HTTP API 写薄封装脚本接入。

| 适配器名称 | 推荐命令模板 | `input_mode` | 备注 |
| :--- | :--- | :--- | :--- |
| `echo` | `["python3", "-c", "..."]` | `stdin` | 内置模拟测试，零成本验证流程 |
| `ollama` | `["ollama", "run", "qwen2.5:7b"]` | `stdin` | 本地开源模型，无网络/Token 费用 |
| `claude` | `["claude", "-p", "{prompt}"]` | `arg` | Claude Code 非交互单次模式 |
| `gemini` | `["gemini", "-p", "{prompt}"]` | `arg` | Gemini CLI 非交互单次模式 |
| `codex` | `["codex", "exec", "{prompt}"]` | `arg` | Codex CLI 非交互执行模式 |
| `workbuddy` | `["workbuddy", "-p", "{prompt}"]` | `arg` | 需实测本机版本非交互参数 |
| `doubao` | `["doubao", "-p", "{prompt}"]` | `arg` | 需实测本机版本非交互参数；若无则走豆包 HTTP API 封装 |

---

## 四、安全架构与威胁模型

| 威胁面 | 风险说明 | 架构级防御措施 |
| :--- | :--- | :--- |
| **Prompt Injection / 代理人困惑** | 外部消息夹带恶意指令，诱导 Agent 泄露其他联系人聊天或调用敏感工具 | 1. 确定性策略引擎置于 LLM 之外，敏感词硬拦截；2. Scoped Memory 跨联系人物理隔离；3. 禁止未经授权的跨人转发 |
| **命令注入（CLI 调用）** | 消息内容包含 `; rm -rf` 等 Shell 元字符 | **严格使用 `subprocess.run(cmd_list, shell=False)`**，通过 `stdin` 或参数列表传值，绝不拼接 Shell 字符串 |
| **经济型 DoS（Denial of Wallet）** | 恶意刷消息疯狂触发 LLM/CLI 推理耗尽 Token | 冷却限流（`auto_reply_cooldown_seconds`）、白名单优先、未来增加未认证流量准入漏斗 |
| **Homeserver / Token 泄露** | `access_token` 或 `.session` 等同于账号完整登录态 | 凭证仅存用户端侧 `config.json`，不提交 Git；建议未来支持可吊销子设备 Token 与 Passkey |
| **端到端加密（E2EE）边界** | 当前 MVP 纯标准库客户端**仅处理未加密 `m.text` 房间** | 生产版本须引入 `matrix-nio` + `olm`/`vodozemac`，让 Agent 作为经过设备验证的受信任客户端在端侧解密 |
| **配置面板暴露风险** | Web 面板可读写配置并执行本地 CLI | 默认**仅绑定 `127.0.0.1`**，绝不对公网 `0.0.0.0` 暴露 |

---

## 五、现有参考实现清单与 API 规范

### 5.1 目录结构
```text
matrix-agent-hub/
├── DESIGN_AND_ARCHITECTURE.md       # 本文档（完整设计与交接规范）
├── README.md                        # 快速上手文档
├── homeserver/
│   ├── docker-compose.yml           # Conduit + Caddy 一键编排
│   ├── Caddyfile                    # 自动 HTTPS + .well-known 发现
│   ├── .env.example                 # 环境变量模板
│   └── start.sh                     # 一键启动脚本
└── client/
    ├── agent_client.py              # 零依赖 Matrix 端侧 Agent 客户端
    ├── config_panel.py              # 零依赖本地 Web 配置与 CLI 校验面板
    ├── config.example.json          # 配置模板
    └── autostart/
        ├── matrix-agent.service     # Linux systemd 用户服务
        ├── com.matrix.agent.plist   # macOS launchd 开机自启
        └── start_agent.bat          # Windows 启动脚本
```

### 5.2 `config.json` Schema
```json
{
  "matrix": {
    "homeserver": "https://chat.example.com",
    "user_id": "@alice:chat.example.com",
    "access_token": "REPLACE_WITH_YOUR_ACCESS_TOKEN",
    "approval_room_id": "",
    "auto_join_invites": true,
    "sync_timeout_ms": 30000
  },
  "policy": {
    "default_level": "L2",
    "sender_overrides": {
      "@boss:chat.example.com": "L1",
      "@assistant-test:chat.example.com": "L3"
    },
    "urgent_keywords_escalate_to_L1": ["转钱", "借钱", "验证码", "密码", "合同", "报警"],
    "auto_reply_cooldown_seconds": 30
  },
  "cli": {
    "active_adapter": "echo",
    "timeout_seconds": 60,
    "system_prompt": "你是用户的个人通信助手。请基于收到的消息，用简洁、礼貌、自然的中文拟定回复，不要编造你不知道的事实。",
    "adapters": {
      "echo": {
        "command": ["python3", "-c", "import sys; msg = sys.stdin.read().strip(); print(f'[本地模拟回复] 已收到：{msg}')"],
        "input_mode": "stdin"
      }
    }
  }
}
```

### 5.3 依赖的 Matrix Client-Server API（v3）
- `GET /_matrix/client/v3/account/whoami` — 校验登录态
- `GET /_matrix/client/v3/sync?timeout=<ms>&since=<token>` — 长轮询接收消息与邀请（首次无游标时跳过历史老消息，避免重发刷屏）
- `PUT /_matrix/client/v3/rooms/{roomId}/send/m.room.message/{txnId}` — 发送文本消息
- `POST /_matrix/client/v3/rooms/{roomId}/join` — 自动接受邀请
- `POST /_matrix/client/v3/createRoom` — 自动创建私有审批台房间

### 5.4 本地 Web 配置面板 HTTP API（`127.0.0.1:8787`）
- `GET /` — 返回单页 Web 配置台 HTML
- `GET /api/config` — 读取 `config.json`（不存在时回退 `config.example.json`）
- `POST /api/config` — 写入并持久化 `config.json`
- `GET /api/scan` — 扫描 `KNOWN_CLIS` 与自定义适配器，返回 `{name, display_name, binary, command, input_mode, configured, installed, path, version, status, reason, note}`
- `POST /api/test-cli` — 入参 `{command, input_mode, prompt, timeout_seconds}`，真实执行并返回 `{ok, status, output, error, elapsed_ms}`

---

## 六、后续重构 / 开发 Agent 演进路线图

接手的开发 Agent 建议按以下优先级迭代：

### P0（核心增强）
1. **多规则 CLI + 专属提示词路由**：将当前“全局 1 个 `active_adapter` + 1 个 `system_prompt`”升级为 `rules[]` 数组，支持按**联系人 / 房间 ID / 关键词正则**分别指定 `level (L0-L3)` + `adapter` + `system_prompt`，并在 Web 面板提供完整的增删改查与「在线路由试跑」。
2. **消息防抖聚合（Debounce）**：对同一房间的连续消息增加 5–10 秒合并窗口，再一次性送入 CLI 推理。
3. **待审批草稿持久化**：将当前内存态 `pending` 迁至本地 SQLite，避免客户端重启丢失未审批草稿。

### P1（安全与体验）
4. **端到端加密（E2EE）支持**：引入 `matrix-nio` / `vodozemac` 支持加密房间收发与设备交叉验证。
5. **审批交互升级**：支持 Matrix Reaction 快捷审批（如点 👍 发送、点 👎 忽略）或更友好的结构化卡片。
6. **多平台开机自启一键安装脚本**：提供自动生成 `systemd` / `launchd` / Windows 启动项的 CLI 命令，并在面板里展示运行状态与实时日志。

### P2（生态扩展）
7. **MCP / 工具调用接入**：将日历、本地知识库、Todo 等封装为 MCP Server 供本地 CLI 统一调用。
8. **外部通道桥接（Adapter）**：对 Telegram / Email / Slack 等开放通道提供合规 Bridge 插件，统一汇聚至个人 Matrix Homeserver。
