"""Zero-dependency Orca-style local Web Config & CLI Verification Panel (127.0.0.1:8787)."""

from __future__ import annotations

import json
import threading
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .agent import MatrixAgent
from .cli_adapters import invoke_adapter, scan_local_clis
from .config import ConfigManager
from .matrix_transport import MatrixError, MatrixHttpClient
from .policy import PolicyEngine
from .storage import Storage

HTML_PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Matrix Agent Hub — 本地配置与 CLI 控制台</title>
  <style>
    :root {
      --bg: #0c0f14;
      --sidebar: #11151d;
      --card: #151a24;
      --card-hover: #1a202c;
      --border: #232a38;
      --text: #e6edf3;
      --muted: #8b949e;
      --accent: #3b82f6;
      --accent-hover: #2563eb;
      --green: #22c55e;
      --yellow: #eab308;
      --red: #ef4444;
      --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      background: var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "PingFang SC", "Microsoft YaHei", sans-serif;
      display: flex;
      min-height: 100vh;
    }
    aside {
      width: 240px;
      background: var(--sidebar);
      border-right: 1px solid var(--border);
      padding: 20px 14px;
      display: flex;
      flex-direction: column;
      gap: 6px;
      flex-shrink: 0;
    }
    .brand {
      padding: 6px 10px 16px;
      border-bottom: 1px solid var(--border);
      margin-bottom: 10px;
    }
    .brand h1 { font-size: 16px; margin: 0 0 4px; letter-spacing: 0.2px; }
    .brand p { font-size: 12px; color: var(--muted); margin: 0; font-family: var(--mono); }
    .nav-btn {
      background: transparent;
      border: 1px solid transparent;
      color: var(--muted);
      text-align: left;
      padding: 10px 12px;
      border-radius: 8px;
      cursor: pointer;
      font-size: 14px;
      transition: all 0.15s;
    }
    .nav-btn:hover { background: var(--card); color: var(--text); }
    .nav-btn.active { background: var(--card); border-color: var(--border); color: var(--text); font-weight: 600; }
    main {
      flex: 1;
      padding: 24px 32px;
      max-width: 1120px;
      overflow-y: auto;
    }
    .view { display: none; }
    .view.active { display: block; }
    h2 { margin: 0 0 6px; font-size: 20px; }
    .subtitle { color: var(--muted); font-size: 13px; margin: 0 0 20px; }
    .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 14px; margin-bottom: 20px; }
    .card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 16px;
      margin-bottom: 16px;
    }
    .stat-label { font-size: 12px; color: var(--muted); margin-bottom: 6px; }
    .stat-value { font-size: 16px; font-weight: 600; font-family: var(--mono); word-break: break-all; }
    .badge {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      padding: 2px 8px;
      border-radius: 999px;
      font-size: 12px;
      font-family: var(--mono);
      border: 1px solid transparent;
    }
    .badge.green { background: rgba(34,197,94,0.12); color: var(--green); border-color: rgba(34,197,94,0.3); }
    .badge.yellow { background: rgba(234,179,8,0.12); color: var(--yellow); border-color: rgba(234,179,8,0.3); }
    .badge.red { background: rgba(239,68,68,0.12); color: var(--red); border-color: rgba(239,68,68,0.3); }
    .badge.blue { background: rgba(59,130,246,0.12); color: #60a5fa; border-color: rgba(59,130,246,0.3); }
    .btn {
      background: var(--card-hover);
      color: var(--text);
      border: 1px solid var(--border);
      padding: 7px 13px;
      border-radius: 7px;
      cursor: pointer;
      font-size: 13px;
      transition: all 0.15s;
    }
    .btn:hover { border-color: #3b465c; background: #202736; }
    .btn.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
    .btn.primary:hover { background: var(--accent-hover); }
    .btn.danger { color: #fca5a5; border-color: rgba(239,68,68,0.35); }
    .btn.sm { padding: 4px 10px; font-size: 12px; }
    .row { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
    .between { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
    label { display: block; font-size: 12px; color: var(--muted); margin: 10px 0 5px; }
    input, select, textarea {
      width: 100%;
      background: #0d1118;
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 7px;
      padding: 8px 10px;
      font-size: 13px;
      font-family: inherit;
    }
    textarea { font-family: var(--mono); min-height: 76px; resize: vertical; }
    code {
      font-family: var(--mono);
      background: #0d1118;
      border: 1px solid var(--border);
      padding: 2px 6px;
      border-radius: 5px;
      font-size: 12px;
      color: #c9d1d9;
    }
    .cli-item {
      border: 1px solid var(--border);
      border-radius: 9px;
      padding: 14px;
      margin-bottom: 10px;
      background: #121620;
    }
    .test-box {
      margin-top: 10px;
      padding: 10px;
      border-radius: 7px;
      background: #0b0e13;
      border: 1px solid var(--border);
      font-family: var(--mono);
      font-size: 12px;
      white-space: pre-wrap;
      display: none;
    }
    .log-box {
      background: #0a0d12;
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 12px;
      height: 260px;
      overflow-y: auto;
      font-family: var(--mono);
      font-size: 12px;
      line-height: 1.6;
    }
    .toast {
      position: fixed;
      right: 22px;
      bottom: 22px;
      background: #1e293b;
      border: 1px solid #334155;
      color: #f8fafc;
      padding: 10px 16px;
      border-radius: 8px;
      font-size: 13px;
      display: none;
      z-index: 999;
    }
    .two-col { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
    @media (max-width: 780px) {
      body { flex-direction: column; }
      aside { width: 100%; flex-direction: row; overflow-x: auto; }
      .two-col { grid-template-columns: 1fr; }
    }
  </style>
</head>
<body>
  <aside>
    <div class="brand">
      <h1>Matrix Agent Hub</h1>
      <p>127.0.0.1 · Local Only</p>
    </div>
    <button class="nav-btn active" onclick="switchView('overview', this)">总览与审批台</button>
    <button class="nav-btn" onclick="switchView('clis', this)">CLI 扫描与接入</button>
    <button class="nav-btn" onclick="switchView('policy', this)">策略与多规则路由</button>
    <button class="nav-btn" onclick="switchView('matrix', this)">Matrix 连接与登录</button>
  </aside>

  <main>
    <!-- 1. Overview -->
    <section id="view-overview" class="view active">
      <div class="between">
        <div>
          <h2>运行总览与待审批台</h2>
          <p class="subtitle">所有配置保存后自动热加载，无需重启后台服务。</p>
        </div>
        <button class="btn" onclick="refreshOverview()">刷新状态</button>
      </div>
      <div class="grid" id="status-cards"></div>

      <div class="card">
        <div class="between" style="margin-bottom:10px;">
          <strong>待审批草稿（L2）</strong>
          <span class="subtitle" style="margin:0;">可在手机「🤖 Agent 审批台」或此处直接批准/编辑发送</span>
        </div>
        <div id="drafts-list"><span style="color:var(--muted);font-size:13px;">加载中...</span></div>
      </div>

      <div class="card">
        <div class="between" style="margin-bottom:8px;">
          <strong>实时运行日志</strong>
          <button class="btn sm" onclick="loadLogs()">刷新日志</button>
        </div>
        <div class="log-box" id="logs-box"></div>
      </div>
    </section>

    <!-- 2. CLI Scanner -->
    <section id="view-clis" class="view">
      <div class="between">
        <div>
          <h2>本机 CLI 一键扫描与接入</h2>
          <p class="subtitle">自动扫描 PATH 与本机 Ollama / LM Studio 服务，沙箱探针实测后一键加入配置。</p>
        </div>
        <button class="btn primary" onclick="scanClis()">重新扫描本机 CLI</button>
      </div>
      <div id="cli-list"></div>

      <div class="card">
        <strong>添加自定义 CLI 或 HTTP OpenAI 接口</strong>
        <div class="two-col">
          <div>
            <label>适配器名称（英文标识，如 my-llm）</label>
            <input id="custom-name" placeholder="my-llm" />
          </div>
          <div>
            <label>调用模式</label>
            <select id="custom-mode" onchange="toggleCustomMode()">
              <option value="arg">CLI 参数模式 (arg, 使用 {prompt})</option>
              <option value="stdin">CLI 标准输入模式 (stdin)</option>
              <option value="http_openai">HTTP OpenAI 兼容接口</option>
              <option value="http_ollama">HTTP Ollama 接口</option>
            </select>
          </div>
        </div>
        <div id="custom-cli-fields">
          <label>命令 JSON 数组（例如 ["doubao", "-p", "{prompt}"]）</label>
          <input id="custom-cmd" value='["mycli", "-p", "{prompt}"]' />
        </div>
        <div id="custom-http-fields" style="display:none;">
          <div class="two-col">
            <div>
              <label>Endpoint URL</label>
              <input id="custom-endpoint" placeholder="http://127.0.0.1:11434/api/chat" />
            </div>
            <div>
              <label>模型名 (Model)</label>
              <input id="custom-model" placeholder="qwen2.5:7b" />
            </div>
          </div>
          <label>API Key（本地服务可留空）</label>
          <input id="custom-apikey" type="password" placeholder="可选" />
        </div>
        <div style="margin-top:12px;">
          <button class="btn primary" onclick="addCustomAdapter()">保存并加入配置</button>
        </div>
      </div>
    </section>

    <!-- 3. Policy & Multi-Rule -->
    <section id="view-policy" class="view">
      <div class="between">
        <div>
          <h2>四级自主权策略与多规则路由</h2>
          <p class="subtitle">优先级：高危敏感词(强制 L1) &gt; 有序规则列表(rules) &gt; 默认策略(L2)。L3 冷却期内自动降级为 L2。</p>
        </div>
        <button class="btn primary" onclick="savePolicyConfig()">保存策略配置</button>
      </div>

      <div class="card">
        <div class="two-col">
          <div>
            <label>默认自主权等级</label>
            <select id="pol-default">
              <option value="L0">L0 — 仅静默归档</option>
              <option value="L1">L1 — 强制人工接管</option>
              <option value="L2">L2 — 拟稿待审批（推荐）</option>
              <option value="L3">L3 — 全自动闭环回复</option>
            </select>
          </div>
          <div>
            <label>默认激活 CLI 适配器</label>
            <select id="pol-adapter"></select>
          </div>
          <div>
            <label>消息防抖聚合窗口（秒，0 表示关闭）</label>
            <input id="pol-debounce" type="number" min="0" max="60" />
          </div>
          <div>
            <label>L3 自动回复冷却时间（秒）</label>
            <input id="pol-cooldown" type="number" min="0" max="3600" />
          </div>
          <div>
            <label>上下文记忆条数（按房间隔离）</label>
            <input id="pol-context" type="number" min="0" max="50" />
          </div>
          <div>
            <label>代发回复前缀（可选，如 [AI助手] ）</label>
            <input id="pol-prefix" placeholder="留空表示无前缀" />
          </div>
        </div>
        <label>高危敏感词（逗号分隔，命中即强制 L1 且绝不调用 CLI）</label>
        <input id="pol-keywords" />
        <label>默认系统提示词 (System Prompt)</label>
        <textarea id="pol-sysprompt"></textarea>
      </div>

      <div class="card">
        <div class="between" style="margin-bottom:10px;">
          <strong>精细化路由规则（按联系人 / 房间 / 正则分配等级与 CLI）</strong>
          <button class="btn sm" onclick="addRuleRow()">+ 新增规则</button>
        </div>
        <div id="rules-container"></div>
      </div>

      <div class="card">
        <strong>在线路由试跑模拟器</strong>
        <div class="two-col">
          <div>
            <label>模拟发件人 Matrix ID</label>
            <input id="sim-sender" value="@friend:chat.example.com" />
          </div>
          <div>
            <label>模拟房间 ID</label>
            <input id="sim-room" value="!room1:chat.example.com" />
          </div>
        </div>
        <label>模拟收到消息内容</label>
        <input id="sim-text" value="明天下午三点有空一起喝咖啡吗？" />
        <div style="margin-top:10px;" class="row">
          <button class="btn primary" onclick="runRouteSim()">试跑路由判定</button>
          <span id="sim-result" style="font-size:13px;font-family:var(--mono);"></span>
        </div>
      </div>
    </section>

    <!-- 4. Matrix Connection -->
    <section id="view-matrix" class="view">
      <div class="between">
        <div>
          <h2>Matrix 连接与独立设备登录</h2>
          <p class="subtitle">推荐使用账号密码登录，为端侧 Agent 注册独立 Device ID，避免与手机 Element 冲突。</p>
        </div>
        <button class="btn primary" onclick="saveMatrixConfig()">保存连接配置</button>
      </div>

      <div class="card">
        <strong>方式一：账号密码一键登录（推荐）</strong>
        <div class="two-col">
          <div>
            <label>Homeserver 地址</label>
            <input id="login-hs" placeholder="https://chat.yourdomain.com" />
          </div>
          <div>
            <label>用户名或 Matrix ID</label>
            <input id="login-user" placeholder="alice 或 @alice:chat.yourdomain.com" />
          </div>
        </div>
        <label>密码（仅用于向你的 Homeserver 换取独立设备 Token，不会明文保存密码）</label>
        <input id="login-pass" type="password" />
        <div style="margin-top:12px;">
          <button class="btn primary" onclick="doMatrixLogin()">登录并自动保存设备 Token</button>
        </div>
      </div>

      <div class="card">
        <strong>方式二：手动连接参数</strong>
        <div class="two-col">
          <div>
            <label>Homeserver URL</label>
            <input id="mx-hs" />
          </div>
          <div>
            <label>Matrix User ID</label>
            <input id="mx-uid" />
          </div>
          <div>
            <label>Device ID</label>
            <input id="mx-device" />
          </div>
          <div>
            <label>私有审批台房间 ID（留空则首次启动自动创建）</label>
            <input id="mx-approval" />
          </div>
          <div>
            <label>长轮询超时 (ms)</label>
            <input id="mx-timeout" type="number" />
          </div>
          <div>
            <label>自动接受房间邀请</label>
            <select id="mx-autojoin">
              <option value="true">是（自动加入）</option>
              <option value="false">否</option>
            </select>
          </div>
        </div>
        <label>Access Token</label>
        <input id="mx-token" type="password" />
      </div>
    </section>
  </main>

  <div class="toast" id="toast"></div>

<script>
let currentConfig = null;
let lastScanItems = [];

function toast(msg) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.style.display = 'block';
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => el.style.display = 'none', 3200);
}

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

function switchView(name, btn) {
  document.querySelectorAll('.view').forEach(v => v.classList.remove('active'));
  document.querySelectorAll('.nav-btn').forEach(b => b.classList.remove('active'));
  document.getElementById('view-' + name).classList.add('active');
  if (btn) btn.classList.add('active');
  if (name === 'overview') refreshOverview();
  if (name === 'clis') scanClis();
  if (name === 'policy' || name === 'matrix') loadConfigIntoForms();
}

async function api(path, method = 'GET', body = null) {
  const opts = { method, headers: {} };
  if (body !== null) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(path, opts);
  const data = await res.json();
  if (!res.ok && !data.error) throw new Error('HTTP ' + res.status);
  return data;
}

async function loadConfigIntoForms() {
  currentConfig = await api('/api/config');
  const m = currentConfig.matrix || {};
  const p = currentConfig.policy || {};
  const c = currentConfig.cli || {};

  document.getElementById('mx-hs').value = m.homeserver || '';
  document.getElementById('login-hs').value = m.homeserver || '';
  document.getElementById('mx-uid').value = m.user_id || '';
  document.getElementById('mx-device').value = m.device_id || '';
  document.getElementById('mx-token').value = m.access_token || '';
  document.getElementById('mx-approval').value = m.approval_room_id || '';
  document.getElementById('mx-timeout').value = m.sync_timeout_ms ?? 30000;
  document.getElementById('mx-autojoin').value = String(m.auto_join_invites !== false);

  document.getElementById('pol-default').value = p.default_level || 'L2';
  document.getElementById('pol-debounce').value = p.debounce_seconds ?? 6;
  document.getElementById('pol-cooldown').value = p.auto_reply_cooldown_seconds ?? 30;
  document.getElementById('pol-context').value = p.context_messages ?? 10;
  document.getElementById('pol-prefix').value = p.reply_prefix || '';
  document.getElementById('pol-keywords').value = (p.urgent_keywords_escalate_to_L1 || []).join(', ');
  document.getElementById('pol-sysprompt').value = c.system_prompt || '';

  const sel = document.getElementById('pol-adapter');
  sel.innerHTML = '';
  Object.keys(c.adapters || {}).forEach(k => {
    const opt = document.createElement('option');
    opt.value = k;
    opt.textContent = k;
    if (k === c.active_adapter) opt.selected = true;
    sel.appendChild(opt);
  });

  renderRules(p.rules || []);
}

function renderRules(rules) {
  const box = document.getElementById('rules-container');
  const adapters = Object.keys((currentConfig?.cli?.adapters) || {});
  if (!rules.length) {
    box.innerHTML = '<span style="color:var(--muted);font-size:13px;">暂无自定义规则，将全部按默认策略执行。</span>';
    return;
  }
  box.innerHTML = rules.map((r, i) => `
    <div class="cli-item" data-rule-idx="${i}">
      <div class="between" style="margin-bottom:8px;">
        <input class="r-name" style="max-width:260px;" value="${esc(r.name || '')}" placeholder="规则名称" />
        <button class="btn sm danger" onclick="deleteRule(${i})">删除</button>
      </div>
      <div class="two-col">
        <div><label>匹配发件人 (可选)</label><input class="r-sender" value="${esc(r.match_sender || '')}" placeholder="@boss:chat.example.com" /></div>
        <div><label>匹配房间 ID (可选)</label><input class="r-room" value="${esc(r.match_room_id || '')}" placeholder="!room:chat.example.com" /></div>
        <div><label>匹配消息正则 (可选)</label><input class="r-regex" value="${esc(r.match_regex || '')}" placeholder="开会|周报" /></div>
        <div>
          <label>执行等级</label>
          <select class="r-level">
            ${['L0','L1','L2','L3'].map(lv => `<option value="${lv}" ${r.level===lv?'selected':''}>${lv}</option>`).join('')}
          </select>
        </div>
        <div>
          <label>指定 CLI (留空则用默认)</label>
          <select class="r-adapter">
            <option value="">(沿用默认 CLI)</option>
            ${adapters.map(a => `<option value="${esc(a)}" ${r.adapter===a?'selected':''}>${esc(a)}</option>`).join('')}
          </select>
        </div>
        <div><label>专属提示词 (可选)</label><input class="r-prompt" value="${esc(r.system_prompt || '')}" placeholder="留空则沿用默认提示词" /></div>
      </div>
    </div>
  `).join('');
}

function collectRulesFromDOM() {
  const nodes = document.querySelectorAll('#rules-container [data-rule-idx]');
  return Array.from(nodes).map((n, idx) => ({
    id: 'rule-' + (idx + 1),
    name: n.querySelector('.r-name').value.trim() || ('规则 ' + (idx + 1)),
    enabled: true,
    match_sender: n.querySelector('.r-sender').value.trim(),
    match_room_id: n.querySelector('.r-room').value.trim(),
    match_regex: n.querySelector('.r-regex').value.trim(),
    level: n.querySelector('.r-level').value,
    adapter: n.querySelector('.r-adapter').value,
    system_prompt: n.querySelector('.r-prompt').value.trim(),
  }));
}

function addRuleRow() {
  const rules = collectRulesFromDOM();
  rules.push({ name: '新规则', enabled: true, match_sender: '', match_room_id: '', match_regex: '', level: 'L2', adapter: '', system_prompt: '' });
  renderRules(rules);
}

function deleteRule(idx) {
  const rules = collectRulesFromDOM();
  rules.splice(idx, 1);
  renderRules(rules);
}

async function savePolicyConfig() {
  if (!currentConfig) await loadConfigIntoForms();
  currentConfig.policy.default_level = document.getElementById('pol-default').value;
  currentConfig.policy.debounce_seconds = Number(document.getElementById('pol-debounce').value || 0);
  currentConfig.policy.auto_reply_cooldown_seconds = Number(document.getElementById('pol-cooldown').value || 0);
  currentConfig.policy.context_messages = Number(document.getElementById('pol-context').value || 0);
  currentConfig.policy.reply_prefix = document.getElementById('pol-prefix').value;
  currentConfig.policy.urgent_keywords_escalate_to_L1 = document.getElementById('pol-keywords').value
    .split(/[,，]/).map(s => s.trim()).filter(Boolean);
  currentConfig.policy.rules = collectRulesFromDOM();
  currentConfig.cli.active_adapter = document.getElementById('pol-adapter').value;
  currentConfig.cli.system_prompt = document.getElementById('pol-sysprompt').value;
  await api('/api/config', 'POST', currentConfig);
  toast('策略配置已保存并热生效');
}

async function saveMatrixConfig() {
  if (!currentConfig) await loadConfigIntoForms();
  currentConfig.matrix.homeserver = document.getElementById('mx-hs').value.trim();
  currentConfig.matrix.user_id = document.getElementById('mx-uid').value.trim();
  currentConfig.matrix.device_id = document.getElementById('mx-device').value.trim();
  currentConfig.matrix.access_token = document.getElementById('mx-token').value.trim();
  currentConfig.matrix.approval_room_id = document.getElementById('mx-approval').value.trim();
  currentConfig.matrix.sync_timeout_ms = Number(document.getElementById('mx-timeout').value || 30000);
  currentConfig.matrix.auto_join_invites = document.getElementById('mx-autojoin').value === 'true';
  await api('/api/config', 'POST', currentConfig);
  toast('Matrix 连接配置已保存');
}

async function doMatrixLogin() {
  const homeserver = document.getElementById('login-hs').value.trim();
  const username = document.getElementById('login-user').value.trim();
  const password = document.getElementById('login-pass').value;
  if (!homeserver || !username || !password) return toast('请填完整 Homeserver、用户名和密码');
  try {
    const res = await api('/api/matrix-login', 'POST', { homeserver, username, password });
    if (res.ok) {
      toast('登录成功！已保存独立设备 Token (' + res.device_id + ')');
      document.getElementById('login-pass').value = '';
      await loadConfigIntoForms();
    } else {
      toast('登录失败：' + (res.error || '未知错误'));
    }
  } catch (e) {
    toast('登录异常：' + e.message);
  }
}

async function runRouteSim() {
  const sender = document.getElementById('sim-sender').value.trim();
  const room_id = document.getElementById('sim-room').value.trim();
  const text = document.getElementById('sim-text').value.trim();
  const res = await api('/api/route-test', 'POST', { sender, room_id, text });
  document.getElementById('sim-result').textContent =
    `[${res.level}] CLI=${res.adapter || '无'} | ${res.reason}`;
}

async function scanClis() {
  const list = document.getElementById('cli-list');
  list.innerHTML = '<div class="card">正在扫描本机 PATH 与本地模型端口...</div>';
  const res = await api('/api/scan');
  lastScanItems = res.items || [];
  list.innerHTML = lastScanItems.map((it, idx) => {
    const badgeClass = it.status === 'ready' ? 'green' : (it.status === 'installed' ? 'yellow' : 'red');
    const badgeText = it.status === 'ready' ? '已就绪' : (it.status === 'installed' ? '已安装·待实测' : '未安装');
    const cmdPreview = it.input_mode.startsWith('http_')
      ? `${it.input_mode} -> ${it.endpoint} (${it.model})`
      : JSON.stringify(it.command);
    return `
      <div class="cli-item">
        <div class="between">
          <div class="row">
            <strong>${esc(it.display_name)}</strong>
            <span class="badge ${badgeClass}">${badgeText}</span>
            ${it.active ? '<span class="badge blue">当前默认</span>' : ''}
            ${it.configured ? '<span class="badge">已加入配置</span>' : ''}
          </div>
          <div class="row">
            ${it.installed ? `<button class="btn sm" onclick="testCli(${idx})">测试调用</button>` : ''}
            ${it.installed ? `<button class="btn sm primary" onclick="addScannedCli(${idx}, true)">加入并设为默认</button>` : ''}
            ${it.installed && !it.configured ? `<button class="btn sm" onclick="addScannedCli(${idx}, false)">仅加入</button>` : ''}
          </div>
        </div>
        <div style="margin-top:8px;font-size:12px;color:var(--muted);">
          <div>命令/接口：<code>${esc(cmdPreview)}</code></div>
          ${it.path ? `<div style="margin-top:4px;">路径：<code>${esc(it.path)}</code> ${it.version ? '· ' + esc(it.version) : ''}</div>` : ''}
          <div style="margin-top:4px;">说明：${esc(it.note || it.reason)}</div>
        </div>
        <div class="test-box" id="test-box-${idx}"></div>
      </div>
    `;
  }).join('');
}

async function testCli(idx) {
  const it = lastScanItems[idx];
  const box = document.getElementById('test-box-' + idx);
  box.style.display = 'block';
  box.textContent = '正在沙箱中执行真实探针测试...';
  const payload = {
    command: it.command,
    input_mode: it.input_mode,
    endpoint: it.endpoint || '',
    model: it.model || '',
    prompt: '请只回复两个字：正常',
    timeout_seconds: 30,
  };
  const res = await api('/api/test-cli', 'POST', payload);
  if (res.ok) {
    box.style.borderColor = 'rgba(34,197,94,0.4)';
    box.textContent = `✅ 测试成功 (${res.elapsed_ms}ms)\n输出：${res.output}`;
  } else {
    box.style.borderColor = 'rgba(239,68,68,0.4)';
    box.textContent = `❌ 测试失败 (${res.status}, ${res.elapsed_ms}ms)\n错误：${res.error}`;
  }
}

async function addScannedCli(idx, setDefault) {
  const it = lastScanItems[idx];
  if (!currentConfig) await loadConfigIntoForms();
  const entry = {
    display_name: it.display_name,
    command: it.command || [],
    input_mode: it.input_mode,
    sandbox: true,
  };
  if (it.endpoint) entry.endpoint = it.endpoint;
  if (it.model) entry.model = it.model;
  currentConfig.cli.adapters[it.name] = entry;
  if (setDefault) currentConfig.cli.active_adapter = it.name;
  await api('/api/config', 'POST', currentConfig);
  toast(setDefault ? `已加入 ${it.name} 并设为默认 CLI` : `已加入 ${it.name}`);
  scanClis();
}

function toggleCustomMode() {
  const mode = document.getElementById('custom-mode').value;
  const isHttp = mode.startsWith('http_');
  document.getElementById('custom-cli-fields').style.display = isHttp ? 'none' : 'block';
  document.getElementById('custom-http-fields').style.display = isHttp ? 'block' : 'none';
}

async function addCustomAdapter() {
  const name = document.getElementById('custom-name').value.trim();
  const mode = document.getElementById('custom-mode').value;
  if (!name) return toast('请填写适配器名称');
  if (!currentConfig) await loadConfigIntoForms();
  const entry = { display_name: `自定义 (${name})`, input_mode: mode, sandbox: true };
  if (mode.startsWith('http_')) {
    entry.endpoint = document.getElementById('custom-endpoint').value.trim();
    entry.model = document.getElementById('custom-model').value.trim();
    const key = document.getElementById('custom-apikey').value.trim();
    if (key) entry.api_key = key;
  } else {
    try {
      entry.command = JSON.parse(document.getElementById('custom-cmd').value);
    } catch {
      return toast('命令必须是合法的 JSON 字符串数组');
    }
  }
  currentConfig.cli.adapters[name] = entry;
  await api('/api/config', 'POST', currentConfig);
  toast(`自定义适配器 ${name} 已保存`);
  scanClis();
}

async function refreshOverview() {
  const st = await api('/api/status');
  const cards = [
    { label: 'Matrix 连接状态', value: st.connected ? '🟢 已连接' : ('🟡 ' + (st.last_error || '未连接')) },
    { label: '当前账号', value: st.user_id || '未登录' },
    { label: '激活 CLI / 默认策略', value: `${st.active_adapter || '-'} · ${st.default_level || 'L2'}` },
    { label: '待审批草稿', value: `${st.pending_drafts_count || 0} 条` },
  ];
  document.getElementById('status-cards').innerHTML = cards.map(c => `
    <div class="card" style="margin-bottom:0;">
      <div class="stat-label">${esc(c.label)}</div>
      <div class="stat-value">${esc(c.value)}</div>
    </div>
  `).join('');

  const dRes = await api('/api/drafts');
  const drafts = dRes.drafts || [];
  const dBox = document.getElementById('drafts-list');
  if (!drafts.length) {
    dBox.innerHTML = '<span style="color:var(--muted);font-size:13px;">当前没有待审批草稿。</span>';
  } else {
    dBox.innerHTML = drafts.map(d => `
      <div class="cli-item">
        <div class="between">
          <strong>#${esc(d.draft_id)} · 来自 ${esc(d.sender)}</strong>
          <span class="badge blue">${esc(d.adapter_name)}</span>
        </div>
        <div style="font-size:12px;color:var(--muted);margin:6px 0;">收到：${esc(d.incoming_text)}</div>
        <textarea id="draft-edit-${esc(d.draft_id)}" style="margin:6px 0;">${esc(d.draft_text)}</textarea>
        <div class="row">
          <button class="btn sm primary" onclick="approveDraft('${esc(d.draft_id)}')">批准并发送</button>
          <button class="btn sm danger" onclick="rejectDraft('${esc(d.draft_id)}')">忽略</button>
        </div>
      </div>
    `).join('');
  }
  await loadLogs();
}

async function approveDraft(id) {
  const edited = document.getElementById('draft-edit-' + id)?.value;
  const res = await api('/api/drafts/' + encodeURIComponent(id) + '/approve', 'POST', { text: edited });
  toast(res.message || (res.ok ? '已发送' : '发送失败'));
  refreshOverview();
}

async function rejectDraft(id) {
  const res = await api('/api/drafts/' + encodeURIComponent(id) + '/reject', 'POST', {});
  toast(res.message || '已忽略');
  refreshOverview();
}

async function loadLogs() {
  const res = await api('/api/logs');
  const logs = res.logs || [];
  const box = document.getElementById('logs-box');
  box.innerHTML = logs.map(l => {
    const t = new Date(l.ts * 1000).toLocaleTimeString();
    const color = l.level === 'ERROR' ? '#f87171' : (l.level === 'WARN' ? '#facc15' : '#93c5fd');
    return `<div><span style="color:#64748b;">[${t}]</span> <span style="color:${color};">${esc(l.level)}</span> ${esc(l.message)}</div>`;
  }).join('') || '<span style="color:var(--muted);">暂无日志</span>';
  box.scrollTop = box.scrollHeight;
}

loadConfigIntoForms().then(refreshOverview);
</script>
</body>
</html>
"""


class WebPanelServer:
    """Localhost-only HTTP server serving the Orca-style config panel and JSON API."""

    def __init__(
        self,
        config_manager: ConfigManager,
        storage: Storage,
        agent: MatrixAgent | None = None,
        *,
        host: str = "127.0.0.1",
        port: int = 8787,
    ) -> None:
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError(f"Refusing to bind config panel to non-loopback host: {host}")
        self.config_manager = config_manager
        self.storage = storage
        self.agent = agent
        self.policy = PolicyEngine()
        self.host = host
        self.port = port
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def _build_handler(self) -> type[BaseHTTPRequestHandler]:
        panel = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _send_json(self, data: Any, status: int = 200) -> None:
                raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _send_html(self, html: str, status: int = 200) -> None:
                raw = html.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _read_json(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length", "0") or "0")
                if length <= 0:
                    return {}
                raw = self.rfile.read(length).decode("utf-8")
                return json.loads(raw) if raw.strip() else {}

            def do_GET(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                path = parsed.path

                if path == "/" or path == "/index.html":
                    self._send_html(HTML_PAGE)
                    return

                if path == "/api/config":
                    self._send_json(panel.config_manager.get())
                    return

                if path == "/api/scan":
                    cfg = panel.config_manager.get()
                    self._send_json({"items": scan_local_clis(cfg)})
                    return

                if path == "/api/status":
                    if panel.agent:
                        self._send_json(panel.agent.get_status())
                    else:
                        cfg = panel.config_manager.get()
                        self._send_json(
                            {
                                "running": False,
                                "connected": False,
                                "user_id": cfg.get("matrix", {}).get("user_id", ""),
                                "homeserver": cfg.get("matrix", {}).get("homeserver", ""),
                                "active_adapter": cfg.get("cli", {}).get("active_adapter", ""),
                                "default_level": cfg.get("policy", {}).get("default_level", "L2"),
                                "pending_drafts_count": len(panel.storage.list_drafts("pending")),
                                "last_error": "仅配置台模式运行中",
                            }
                        )
                    return

                if path == "/api/logs":
                    logs = panel.agent.get_logs(120) if panel.agent else []
                    self._send_json({"logs": logs})
                    return

                if path == "/api/drafts":
                    qs = urllib.parse.parse_qs(parsed.query)
                    status = qs.get("status", ["pending"])[0]
                    self._send_json({"drafts": panel.storage.list_drafts(status=status, limit=50)})
                    return

                self._send_json({"error": "Not Found"}, status=HTTPStatus.NOT_FOUND)

            def do_POST(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                path = parsed.path

                try:
                    body = self._read_json()
                except Exception as exc:
                    self._send_json({"ok": False, "error": f"无效 JSON: {exc}"}, status=400)
                    return

                if path == "/api/config":
                    saved = panel.config_manager.save(body)
                    self._send_json({"ok": True, "config": saved})
                    return

                if path == "/api/test-cli":
                    adapter_cfg = {
                        "command": body.get("command", []),
                        "input_mode": body.get("input_mode", "stdin"),
                        "endpoint": body.get("endpoint", ""),
                        "model": body.get("model", ""),
                        "api_key": body.get("api_key", ""),
                    }
                    prompt = str(body.get("prompt") or "请只回复两个字：正常")
                    timeout = int(body.get("timeout_seconds", 30) or 30)
                    res = invoke_adapter(adapter_cfg, prompt, timeout_seconds=timeout)
                    self._send_json(res)
                    return

                if path == "/api/route-test":
                    cfg = panel.config_manager.get()
                    dec = panel.policy.evaluate(
                        cfg,
                        sender=str(body.get("sender", "")),
                        room_id=str(body.get("room_id", "")),
                        text=str(body.get("text", "")),
                        dry_run=True,
                    )
                    self._send_json(dec.to_dict())
                    return

                if path == "/api/matrix-login":
                    hs = str(body.get("homeserver", "")).strip()
                    user = str(body.get("username", "")).strip()
                    pw = str(body.get("password", ""))
                    if not hs or not user or not pw:
                        self._send_json({"ok": False, "error": "缺少 homeserver / username / password"}, status=400)
                        return
                    try:
                        cli = MatrixHttpClient(hs)
                        res = cli.login_password(user, pw)
                        cfg = panel.config_manager.get()
                        cfg["matrix"]["homeserver"] = hs.rstrip("/")
                        cfg["matrix"]["user_id"] = str(res.get("user_id", user))
                        cfg["matrix"]["access_token"] = str(res.get("access_token", ""))
                        cfg["matrix"]["device_id"] = str(res.get("device_id", ""))
                        panel.config_manager.save(cfg)
                        self._send_json(
                            {
                                "ok": True,
                                "user_id": cfg["matrix"]["user_id"],
                                "device_id": cfg["matrix"]["device_id"],
                            }
                        )
                    except MatrixError as exc:
                        self._send_json({"ok": False, "error": str(exc)}, status=400)
                    return

                if path.startswith("/api/drafts/") and path.endswith("/approve"):
                    draft_id = urllib.parse.unquote(path[len("/api/drafts/") : -len("/approve")])
                    edited = body.get("text")
                    if not panel.agent:
                        self._send_json({"ok": False, "message": "Agent 未运行，无法发送"}, status=400)
                        return
                    ok, msg = panel.agent.approve_draft(draft_id, edited_text=edited)
                    self._send_json({"ok": ok, "message": msg}, status=200 if ok else 400)
                    return

                if path.startswith("/api/drafts/") and path.endswith("/reject"):
                    draft_id = urllib.parse.unquote(path[len("/api/drafts/") : -len("/reject")])
                    if panel.agent:
                        ok, msg = panel.agent.reject_draft(draft_id)
                    else:
                        ok = panel.storage.resolve_draft(draft_id, "rejected")
                        msg = f"已忽略草稿 #{draft_id}" if ok else "未找到草稿"
                    self._send_json({"ok": ok, "message": msg}, status=200 if ok else 400)
                    return

                self._send_json({"error": "Not Found"}, status=HTTPStatus.NOT_FOUND)

        return Handler

    def start(self) -> int:
        self._httpd = ThreadingHTTPServer((self.host, self.port), self._build_handler())
        actual_port = int(self._httpd.server_address[1])
        self.port = actual_port
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="matrix-web-panel", daemon=True)
        self._thread.start()
        return actual_port

    def stop(self) -> None:
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
