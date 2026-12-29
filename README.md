# Matrix Agent Hub

一套**完全自主可控、国内可直连、零封号风险、隐私留在端侧**的个人/小圈子即时通信（IM）与端侧 AI Agent 协同系统。

> **核心闭环**：朋友正常给你的个人 Matrix 账号发消息 → 你本机后台运行的端侧 Agent 按策略拦截分流（L0 静默 / L1 强制人工 / L2 拟稿推至手机审批台 / L3 冷却内自动回复）→ 调用本机已安装的智能体 CLI 或本地模型（Claude / Gemini / Codex / Ollama 等）→ 经你确认后以你本人名义自然发出。

详细架构与威胁模型见 [DESIGN_AND_ARCHITECTURE.md](./DESIGN_AND_ARCHITECTURE.md)。

---

## 一、目录结构

```text
Matrix_IM/
├── DESIGN_AND_ARCHITECTURE.md       # 产品与架构设计文档
├── README.md                        # 本快速上手与部署指南
├── homeserver/                      # 云端加密邮局（京东云等任意 Linux 服务器一键部署）
│   ├── docker-compose.yml           # Conduit + Caddy 自动 HTTPS 编排
│   ├── Caddyfile                    # 自动 TLS + .well-known 发现 + 长轮询代理
│   ├── .env.example                 # 环境变量模板
│   └── start.sh                     # 一键校验与启动脚本
├── client/                          # 端侧 Agent + Orca 风格本地 Web 配置台（零外部依赖可直跑）
│   ├── run.py                       # 统一启动入口
│   ├── pyproject.toml               # Python 项目配置（可选 [e2e] 扩展）
│   ├── config.example.json          # 配置模板
│   ├── matrix_agent/
│   │   ├── agent.py                 # Matrix 同步、防抖聚合、人工退让、审批台指令/Reaction
│   │   ├── cli_adapters.py          # 一键扫描本机 CLI/Ollama/LM Studio + 沙箱安全执行
│   │   ├── config.py                # 原子写入 (chmod 600) + 配置热重载
│   │   ├── matrix_transport.py      # Matrix Client-Server v3 传输层
│   │   ├── policy.py                # 四级自主权策略引擎 + 多规则路由 + L3 冷却降级
│   │   ├── storage.py               # SQLite 持久化（草稿、按房间隔离上下文、审计日志）
│   │   ├── web_panel.py             # 本地 Web 配置台 (127.0.0.1:8787)
│   │   └── main.py                  # CLI 入口（支持 --scan / --install-autostart 等）
│   └── autostart/                   # systemd / launchd / Windows 自启模板
└── tests/                           # 单元测试、安全注入测试、全链路端到端集成测试
```

---

## 二、云端部署指南（京东云 / 任意 2核2G 云服务器）

仅需**建服者 1 人**部署一次，所有朋友均无需域名或服务器。

1. **准备工作**：
   - 1 台京东云轻量云主机 / 云主机（2核 2G 即可，Ubuntu/Debian/CentOS 均可，安装 Docker & Docker Compose）。
   - 1 个域名（如 `chat.yourdomain.com`，中国大陆节点按规定需完成 ICP 备案），添加 A 记录指向云服务器公网 IP。
   - 云服务器安全组放行 **TCP 80、443**（如关闭联邦则无需放行 8448）。

2. **拉取代码并启动**：
   ```bash
   git clone <你的 GitHub 仓库地址>
   cd Matrix_IM/homeserver
   cp .env.example .env
   vim .env   # 填入你的 MATRIX_DOMAIN、ACME_EMAIL 和高强度 REGISTRATION_TOKEN
   chmod +x start.sh
   ./start.sh
   ```

3. **验证服务正常**：
   ```bash
   curl -s https://chat.yourdomain.com/_matrix/client/versions
   ```
   返回包含 `"versions":["v1.1",...]` 即部署成功。

---

## 三、手机端注册与使用

1. 手机安装 **Element** App。
2. 注册时将 Homeserver 改为 `https://chat.yourdomain.com`，输入 `.env` 中设置的 `REGISTRATION_TOKEN` 邀请口令注册账号（如 `@alice:chat.yourdomain.com`）。
3. 朋友使用同样的域名和邀请口令注册即可互加好友聊天。

---

## 四、端侧安装与使用（Mac / Linux / Windows）

端侧**零外部依赖即可直接运行**（需要 Python 3.10+），只需出站 HTTPS 连接你的云端 Homeserver，**无需公网 IP 或内网穿透**。

### 1. 一键扫描本机已安装的 CLI（命令行快速体验）
```bash
python3 client/run.py --scan
```

### 2. 启动端侧 Agent + 本地 Web 配置台
```bash
python3 client/run.py
```
启动后，浏览器打开：**http://127.0.0.1:8787**（仅监听本机回环地址，外部不可访问）：

1. **Matrix 连接与登录**：在「Matrix 连接与登录」页输入 Homeserver 地址、用户名和密码，点击「登录并自动保存设备 Token」（Agent 作为独立设备登录，不冲突手机登录态），首次连接会自动创建私有房间 **`🤖 Agent 审批台`**。
2. **CLI 扫描与接入**：切换到「CLI 扫描与接入」，点击「重新扫描本机 CLI」→ 点「测试调用」验证输出与耗时 → 点「加入并设为默认」。支持自动发现本机 `claude`、`gemini`、`codex`、`ollama`（含 HTTP 11434 零冷启动模型）、`LM Studio`、`workbuddy`、`doubao` 及自定义 CLI / OpenAI 兼容接口。
3. **策略与多规则路由**：配置默认等级（推荐 `L2`）、防抖窗口（默认 6 秒）、高危敏感词（强制 `L1` 绝不调用 AI）、按联系人/房间/正则分配专属 CLI 与 Prompt，可用「在线路由试跑模拟器」即时验证规则。保存即热生效。

### 3. 审批台快捷指令（在手机 Element 的「🤖 Agent 审批台」中）
- 直接对草稿消息点 **👍 / ✅**：立即以你本人名义发给对方
- 直接对草稿消息点 **👎 / ❌**：忽略草稿
- `!ok <草稿ID>`：批准发送
- `!edit <草稿ID> <修改后的内容>`：修改后发送
- `!no <草稿ID>`：忽略草稿
- `!list`：查看当前待审批列表
- `!status`：查看 Agent 状态

### 4. 配置开机自启
```bash
python3 client/run.py --install-autostart
```
按终端输出的命令加载即可（自动识别 macOS `launchd` / Linux `systemd` / Windows 启动脚本）。

---

## 五、运行自动化测试

```bash
python3 -m unittest discover -s tests -v
```
测试覆盖：
- 四级策略引擎、高危敏感词硬拦截、多规则正则路由、L3 冷却降级
- SQLite 持久化、跨房间上下文严格隔离
- 本机真实 CLI 扫描、命令注入防御（`shell=False`）、ANSI 清洗、HTTP Ollama/OpenAI 适配器
- **完整端到端联调**：内置模拟 Matrix Client-Server v3 服务器，实测独立设备登录、自动创建审批台、自动接受邀请、防抖合并连发消息、人工亲自回复自动退让、L1/L2/L3 全闭环、`!ok`/`!edit`/`!no` 与 👍/👎 Reaction 审批、以及 Web 配置台所有 REST API 与配置热重载。
