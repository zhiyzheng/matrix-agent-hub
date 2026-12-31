"""Zero-dependency Orca-style local Web Chat, Approval & CLI Config Panel (127.0.0.1:8787)."""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import threading
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import __version__
from .agent import P2PAgent
from .cli_adapters import invoke_adapter, scan_local_clis
from .config import ConfigManager, format_unique_peer_id, generate_user_code
from .policy import PolicyEngine
from .storage import Storage
from .updater import check_for_update, download_and_launch_update

HTML_PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>AgentLink P2P Hub — 端到端聊天与本地 AI 控制台</title>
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
    .brand { padding: 6px 10px 16px; border-bottom: 1px solid var(--border); margin-bottom: 10px; }
    .brand h1 { font-size: 16px; margin: 0 0 4px; }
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
    }
    .nav-btn:hover { background: var(--card); color: var(--text); }
    .nav-btn.active { background: var(--card); border-color: var(--border); color: var(--text); font-weight: 600; }
    main { flex: 1; padding: 24px 30px; max-width: 1180px; overflow-y: auto; }
    .view { display: none; }
    .view.active { display: block; }
    h2 { margin: 0 0 6px; font-size: 20px; }
    .subtitle { color: var(--muted); font-size: 13px; margin: 0 0 18px; }
    .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 12px; margin-bottom: 18px; }
    .card { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 16px; margin-bottom: 16px; }
    .stat-label { font-size: 12px; color: var(--muted); margin-bottom: 6px; }
    .stat-value { font-size: 15px; font-weight: 600; font-family: var(--mono); word-break: break-all; }
    .badge {
      display: inline-flex; align-items: center; gap: 5px;
      padding: 2px 8px; border-radius: 999px; font-size: 12px; font-family: var(--mono);
      border: 1px solid var(--border);
    }
    .badge.green { background: rgba(34,197,94,0.12); color: var(--green); border-color: rgba(34,197,94,0.3); }
    .badge.yellow { background: rgba(234,179,8,0.12); color: var(--yellow); border-color: rgba(234,179,8,0.3); }
    .badge.red { background: rgba(239,68,68,0.12); color: var(--red); border-color: rgba(239,68,68,0.3); }
    .badge.blue { background: rgba(59,130,246,0.12); color: #60a5fa; border-color: rgba(59,130,246,0.3); }
    .btn {
      background: var(--card-hover); color: var(--text); border: 1px solid var(--border);
      padding: 7px 13px; border-radius: 7px; cursor: pointer; font-size: 13px;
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
      width: 100%; background: #0d1118; color: var(--text);
      border: 1px solid var(--border); border-radius: 7px; padding: 8px 10px; font-size: 13px; font-family: inherit;
    }
    textarea { font-family: var(--mono); min-height: 70px; resize: vertical; }
    code { font-family: var(--mono); background: #0d1118; border: 1px solid var(--border); padding: 2px 6px; border-radius: 5px; font-size: 12px; }
    .cli-item { border: 1px solid var(--border); border-radius: 9px; padding: 14px; margin-bottom: 10px; background: #121620; }
    .test-box { margin-top: 10px; padding: 10px; border-radius: 7px; background: #0b0e13; border: 1px solid var(--border); font-family: var(--mono); font-size: 12px; white-space: pre-wrap; display: none; }
    .log-box { background: #0a0d12; border: 1px solid var(--border); border-radius: 8px; padding: 12px; height: 210px; overflow-y: auto; font-family: var(--mono); font-size: 12px; line-height: 1.6; }
    .chat-layout { display: grid; grid-template-columns: 240px 1fr; gap: 14px; }
    .peer-list { border: 1px solid var(--border); border-radius: 10px; background: #121620; padding: 10px; min-height: 360px; }
    .peer-item { padding: 9px 10px; border-radius: 7px; cursor: pointer; margin-bottom: 6px; border: 1px solid transparent; }
    .peer-item:hover { background: var(--card-hover); }
    .peer-item.active { background: rgba(59,130,246,0.14); border-color: rgba(59,130,246,0.35); }
    .chat-box { border: 1px solid var(--border); border-radius: 10px; background: #121620; padding: 14px; display: flex; flex-direction: column; height: 390px; }
    .chat-msgs { flex: 1; overflow-y: auto; padding-right: 6px; margin-bottom: 10px; display: flex; flex-direction: column; gap: 8px; }
    .msg { max-width: 78%; padding: 8px 12px; border-radius: 10px; font-size: 13px; line-height: 1.5; white-space: pre-wrap; }
    .msg.me { align-self: flex-end; background: #1d4ed8; color: #fff; }
    .msg.them { align-self: flex-start; background: #1e2433; border: 1px solid var(--border); }
    .msg img { max-width: 240px; max-height: 220px; border-radius: 7px; display: block; margin-top: 6px; cursor: pointer; }
    .msg a.file-link { color: #93c5fd; text-decoration: underline; display: inline-block; margin-top: 4px; font-family: var(--mono); font-size: 12px; }
    .update-banner { display:none; background: rgba(59,130,246,0.14); border: 1px solid rgba(59,130,246,0.4); border-radius: 9px; padding: 10px 14px; margin-bottom: 14px; }
    .modal-backdrop {
      display: none; position: fixed; inset: 0; background: rgba(4, 7, 12, 0.78);
      backdrop-filter: blur(4px); z-index: 1000; align-items: center; justify-content: center; padding: 20px;
    }
    .modal-backdrop.open { display: flex; }
    .img-lightbox {
      display: none; position: fixed; inset: 0; background: rgba(4, 7, 12, 0.88);
      backdrop-filter: blur(4px); z-index: 1200; align-items: center; justify-content: center;
      padding: 24px; cursor: zoom-out;
    }
    .img-lightbox.open { display: flex; }
    .img-lightbox img {
      max-width: 92vw; max-height: 90vh; border-radius: 10px;
      box-shadow: 0 20px 60px rgba(0,0,0,0.7); object-fit: contain;
    }
    .modal-box {
      width: 100%; max-width: 620px; background: #141923; border: 1px solid #2b3548;
      border-radius: 14px; padding: 22px 24px; box-shadow: 0 20px 60px rgba(0,0,0,0.55);
    }
    .step-dots { display: flex; gap: 6px; margin-bottom: 14px; }
    .step-dot { height: 4px; flex: 1; border-radius: 99px; background: #232a38; }
    .step-dot.active { background: var(--accent); }
    .step-dot.done { background: var(--green); }
    .guide-list { margin: 10px 0; padding-left: 18px; color: #c9d1d9; font-size: 13px; line-height: 1.75; }
    .two-col { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
    .toast { position: fixed; right: 22px; bottom: 22px; background: #1e293b; border: 1px solid #334155; color: #f8fafc; padding: 10px 16px; border-radius: 8px; font-size: 13px; display: none; z-index: 999; }
    @media (max-width: 820px) {
      body { flex-direction: column; }
      aside { width: 100%; flex-direction: row; overflow-x: auto; }
      .chat-layout, .two-col { grid-template-columns: 1fr; }
    }
  </style>
</head>
<body>
  <aside>
    <div class="brand">
      <h1>AgentLink P2P</h1>
      <p>P2P · Zero Cloud Storage</p>
    </div>
    <button class="nav-btn active" onclick="switchView('chat', this)">P2P 聊天与审批台</button>
    <button class="nav-btn" onclick="switchView('clis', this)">CLI 扫描与接入</button>
    <button class="nav-btn" onclick="switchView('policy', this)">智能回复与安全规则</button>
    <button class="nav-btn" onclick="switchView('p2p', this)">P2P 节点与信令设置</button>
    <div style="margin-top:auto;padding-top:14px;border-top:1px solid var(--border);display:flex;flex-direction:column;gap:8px;">
      <div id="ver-label" style="font-size:12px;color:var(--muted);font-family:var(--mono);">v0.4.0</div>
      <button class="btn sm" style="width:100%;" onclick="openOnboarding(0)">✨ 新手引导</button>
      <button class="btn sm" style="width:100%;" onclick="checkUpdate(false)">检查新版本</button>
    </div>
  </aside>

  <main>
    <div id="update-banner" class="update-banner between">
      <div id="update-text" style="font-size:13px;"></div>
      <button class="btn sm primary" id="update-btn" onclick="applyUpdate()">一键下载更新</button>
    </div>
    <!-- 1. P2P Chat & Approval -->
    <section id="view-chat" class="view active">
      <div class="between">
        <div>
          <h2>P2P 实时聊天与 L2 审批台</h2>
          <p class="subtitle">仅在线端到端加密收发，对方离线即不发送、云端 0 字节存储。</p>
        </div>
        <div class="row">
          <button class="btn" onclick="openOnboarding(0)">✨ 新手引导</button>
          <button class="btn" onclick="refreshChatAndStatus()">刷新状态</button>
        </div>
      </div>
      <div class="grid" id="status-cards"></div>

      <div class="chat-layout" style="margin-bottom:16px;">
        <div class="peer-list">
          <div class="between" style="margin-bottom:8px;">
            <span style="font-size:12px;color:var(--muted);">好友列表</span>
            <button class="btn sm" onclick="copyMyIdQuick()" title="复制我的唯一 ID 发给好友">📋 复制我的ID</button>
          </div>
          <div class="row" style="gap:6px;margin-bottom:10px;flex-wrap:nowrap;">
            <input id="quick-add-friend" placeholder="输入好友ID 如 Fan#8a9312" style="padding:6px 8px;font-size:12px;" onkeydown="if(event.key==='Enter') quickAddFriend()" />
            <button class="btn sm primary" style="white-space:nowrap;" onclick="quickAddFriend()">+ 添加</button>
          </div>
          <div id="peers-container"></div>
        </div>
        <div class="chat-box">
          <div class="between" style="padding-bottom:8px;border-bottom:1px solid var(--border);margin-bottom:10px;">
            <strong id="chat-title">请选择左侧在线好友</strong>
            <span id="chat-peer-badge" class="badge">离线不收发</span>
          </div>
          <div class="chat-msgs" id="chat-msgs"></div>
          <div class="row">
            <input type="file" id="chat-file" style="display:none;" onchange="sendFile(this)" />
            <button class="btn" onclick="document.getElementById('chat-file').click()" title="发送图片或文件（<=5MB，端到端加密）">📎 图片/文件</button>
            <input id="chat-input" style="flex:1;" placeholder="输入消息回车发送，或直接 Cmd/Ctrl+V 粘贴截屏图片发出..." onkeydown="if(event.key==='Enter') sendChat()" onpaste="handleChatPaste(event)" />
            <button class="btn primary" onclick="sendChat()">发送</button>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="between" style="margin-bottom:10px;">
          <strong>待审批 AI 草稿（L2）</strong>
          <span class="subtitle" style="margin:0;">本地 SQLite 持久化，批准后直发在线对方</span>
        </div>
        <div id="drafts-list"></div>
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
          <p class="subtitle">自动扫描 PATH 与本机 Ollama / LM Studio，沙箱实测后一键加入配置。</p>
        </div>
        <button class="btn primary" onclick="scanClis()">重新扫描本机 CLI</button>
      </div>
      <div id="cli-list"></div>

      <div class="card">
        <strong>添加自定义 CLI 或 HTTP OpenAI 接口</strong>
        <div class="two-col">
          <div><label>适配器名称</label><input id="custom-name" placeholder="my-llm" /></div>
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
          <label>命令 JSON 数组（如 ["doubao", "-p", "{prompt}"]）</label>
          <input id="custom-cmd" value='["mycli", "-p", "{prompt}"]' />
        </div>
        <div id="custom-http-fields" style="display:none;">
          <div class="two-col">
            <div><label>Endpoint URL</label><input id="custom-endpoint" placeholder="http://127.0.0.1:11434/api/chat" /></div>
            <div><label>模型名</label><input id="custom-model" placeholder="qwen2.5:7b" /></div>
          </div>
          <label>API Key（可选）</label><input id="custom-apikey" type="password" />
        </div>
        <div style="margin-top:12px;"><button class="btn primary" onclick="addCustomAdapter()">保存并加入配置</button></div>
      </div>
    </section>

    <!-- 3. Policy -->
    <section id="view-policy" class="view">
      <div class="between">
        <div>
          <h2>智能回复规则与防误发保护</h2>
          <p class="subtitle">决定谁的消息必须由你亲自回、谁的让 AI 先写好草稿等你点头、以及不同话题交给哪个 AI 助手来起草。</p>
        </div>
        <button class="btn primary" onclick="savePolicyConfig()">保存设置</button>
      </div>

      <div class="card" style="border-color:rgba(59,130,246,0.35);background:#121824;">
        <strong style="font-size:14px;">🧭 收到好友消息后，系统是如何一层层做判断的？（严格按从上到下顺序执行）</strong>
        <div style="margin-top:10px;display:flex;flex-direction:column;gap:8px;font-size:13px;line-height:1.65;color:#c9d1d9;">
          <div style="padding:8px 10px;border-radius:7px;background:#0d1118;border-left:3px solid #60a5fa;">
            <strong>预处理 · 合并连发 &amp; 人工优先退让：</strong>好友连续发多句话时，先等待几秒合并成完整语义；如果等待期间<strong>你已经亲自回复了对方</strong>，AI 会立即自动取消，绝不抢话。
          </div>
          <div style="padding:8px 10px;border-radius:7px;background:#0d1118;border-left:3px solid #ef4444;">
            <strong>第 1 层（最高优先级）· 敏感词硬拦截：</strong>先检查消息是否包含下方设置的敏感词（如转钱、验证码、合同等）。<strong>只要命中，立刻强制交给你亲自回复，绝不调用任何 AI，也不会走后面的提示词逻辑。</strong>
          </div>
          <div style="padding:8px 10px;border-radius:7px;background:#0d1118;border-left:3px solid #eab308;">
            <strong>第 2 层 · 专属规则逐条匹配：</strong>未触发敏感词时，从上到下依次检查你设定的「专属处理规则」（按指定好友或话题关键词）。<strong>命中第一条符合条件的规则即停止往下找</strong>，并按该规则指定的“处理方式 + AI 助手 + 说话风格”执行。
          </div>
          <div style="padding:8px 10px;border-radius:7px;background:#0d1118;border-left:3px solid #22c55e;">
            <strong>第 3 层 · 兜底默认规则：</strong>如果所有专属规则都没命中，则统一使用下方的「默认处理方式」（推荐：AI 拟稿等你确认）和「默认 AI 助手」。
          </div>
          <div style="padding:8px 10px;border-radius:7px;background:#0d1118;border-left:3px solid #a855f7;">
            <strong>第 4 层 · 防刷屏冷静期保护：</strong>即使某条规则允许「AI 直接自动回复」，若同一好友在冷静期内连续发消息，也会<strong>自动降级为“先写草稿等你确认”</strong>，防止误刷屏。
          </div>
        </div>
      </div>

      <div class="card">
        <strong style="display:block;margin-bottom:6px;">基础安全与默认处理方式</strong>
        <div class="two-col">
          <div>
            <label>未命中专属规则时的默认处理方式</label>
            <select id="pol-default">
              <option value="L0">静默记录（不回复、不打扰）</option>
              <option value="L1">始终由我亲自回复（绝不调用 AI）</option>
              <option value="L2">AI 写好草稿，等我确认后再发（推荐）</option>
              <option value="L3">AI 直接自动回复（冷静期内自动转为待确认）</option>
            </select>
          </div>
          <div><label>默认使用的 AI 助手</label><select id="pol-adapter"></select></div>
          <div><label>合并好友连发消息的等待时间（秒，0 表示不等待）</label><input id="pol-debounce" type="number" min="0" max="60" /></div>
          <div><label>自动回复冷静期（秒，防止同一人连续触发刷屏）</label><input id="pol-cooldown" type="number" min="0" max="3600" /></div>
          <div><label>参考近期聊天记录条数（仅限当前好友，彼此隔离）</label><input id="pol-context" type="number" min="0" max="50" /></div>
          <div><label>AI 代发消息前缀（可选，如 [AI助手] ）</label><input id="pol-prefix" placeholder="留空表示像本人一样直接发出" /></div>
        </div>
        <label>🛡️ 敏感词拦截名单（逗号分隔；消息里出现任意一个词，立刻强制人工回复，绝不发给 AI）</label>
        <input id="pol-keywords" />
        <label>默认 AI 说话风格与注意事项</label>
        <textarea id="pol-sysprompt"></textarea>
      </div>

      <div class="card">
        <div class="between" style="margin-bottom:10px;">
          <div>
            <strong>专属处理规则（按从上到下顺序优先匹配）</strong>
            <div style="font-size:12px;color:var(--muted);margin-top:2px;">可为不同好友或不同话题，分别指定“谁来回、用哪个 AI、什么语气”。</div>
          </div>
          <div class="row">
            <button class="btn sm" onclick="addPresetRule('vip')">+ 老板/家人必亲自回</button>
            <button class="btn sm" onclick="addPresetRule('code')">+ 技术问题交给专业 AI</button>
            <button class="btn sm" onclick="addPresetRule('auto')">+ 熟人闲聊自动回</button>
            <button class="btn sm primary" onclick="addRuleRow()">+ 新增空白规则</button>
          </div>
        </div>
        <div id="rules-container"></div>
      </div>

      <div class="card">
        <strong>🧪 规则效果试跑（发之前先测一下会怎么处理，不会真发消息）</strong>
        <div class="two-col">
          <div><label>模拟发消息的好友 ID</label><input id="sim-sender" value="bob" /></div>
          <div><label>模拟对方发来的话</label><input id="sim-text" value="明天下午三点一起喝咖啡吗？" /></div>
        </div>
        <div style="margin-top:10px;" class="row">
          <button class="btn primary" onclick="runRouteSim()">测试会走哪一层规则</button>
          <span id="sim-result" style="font-size:13px;font-family:var(--mono);"></span>
        </div>
      </div>
    </section>

    <!-- 4. P2P Node Settings -->
    <section id="view-p2p" class="view">
      <div class="between">
        <div>
          <h2>P2P 节点与信令设置</h2>
          <p class="subtitle">仅通过京东云无状态信令发现当前在线节点；双方共享同一个「端到端加密口令」确保云端无法窥探。</p>
        </div>
        <button class="btn primary" onclick="saveP2PConfig()">保存并重连信令</button>
      </div>
      <div class="card">
        <div class="two-col">
          <div><label>信令服务器地址 (WSS / WS)</label><input id="p2p-url" placeholder="wss://ai-biao.com/p2p/ws" /></div>
          <div><label>圈子准入口令 (Network Token)</label><input id="p2p-token" type="password" /></div>
          <div>
            <label>本机唯一 ID（自动带 6 位唯一编号，防重名）</label>
            <div class="row">
              <input id="p2p-id" style="flex:1;" placeholder="jim#a3f92c" />
              <button class="btn sm" onclick="copyMyId()">复制 ID</button>
            </div>
          </div>
          <div><label>昵称 (Display Name)</label><input id="p2p-name" /></div>
          <div><label>端到端加密口令 (E2EE Passphrase，双方须一致)</label><input id="p2p-key" type="password" /></div>
          <div>
            <label>优先直连 P2P (局域网/可达 IP 不经云端)</label>
            <select id="p2p-direct">
              <option value="true">是（优先直连，NAT 受限时自动内存密文透传）</option>
              <option value="false">否（仅走内存密文透传）</option>
            </select>
          </div>
        </div>
        <label>好友白名单（逗号分隔的 Peer ID，例如 bob, charlie；填写后仅可见并接收名单内好友，陌生人完全不可见）</label>
        <input id="p2p-friends" placeholder="留空表示同圈子所有人可见；填 bob 则只看得到 bob" />
      </div>
    </section>
  </main>

  <div class="toast" id="toast"></div>

  <!-- Image Lightbox Modal (click anywhere or press Esc to close) -->
  <div class="img-lightbox" id="img-lightbox" onclick="closeImageModal()">
    <img id="img-lightbox-src" src="" alt="预览图片" />
  </div>

  <!-- Interactive Onboarding Wizard Modal -->
  <div class="modal-backdrop" id="onboarding-modal">
    <div class="modal-box">
      <div class="between" style="margin-bottom:10px;">
        <strong id="ob-title" style="font-size:17px;">欢迎使用 AgentLink P2P Hub</strong>
        <button class="btn sm" onclick="closeOnboarding(false)">关闭</button>
      </div>
      <div class="step-dots" id="ob-dots"></div>
      <div id="ob-body" style="min-height:175px;"></div>
      <div class="between" style="margin-top:18px;padding-top:14px;border-top:1px solid var(--border);">
        <button class="btn sm" id="ob-prev" onclick="stepOnboarding(-1)">上一步</button>
        <div class="row">
          <button class="btn sm" id="ob-jump" onclick="jumpFromOnboarding()">前往该页面配置</button>
          <button class="btn sm primary" id="ob-next" onclick="stepOnboarding(1)">下一步</button>
        </div>
      </div>
    </div>
  </div>

<script>
let currentConfig = null;
let lastScanItems = [];
let selectedPeer = '';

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
async function api(path, method = 'GET', body = null) {
  const opts = { method, headers: {} };
  if (body !== null) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(path, opts);
  return await res.json();
}
function switchView(name, btn) {
  document.querySelectorAll('.view').forEach(v => v.classList.remove('active'));
  document.querySelectorAll('.nav-btn').forEach(b => b.classList.remove('active'));
  document.getElementById('view-' + name).classList.add('active');
  if (btn) btn.classList.add('active');
  if (name === 'chat') refreshChatAndStatus();
  if (name === 'clis') scanClis();
  if (name === 'policy' || name === 'p2p') loadConfigIntoForms();
}

async function loadConfigIntoForms() {
  currentConfig = await api('/api/config');
  const p2p = currentConfig.p2p || {};
  const p = currentConfig.policy || {};
  const c = currentConfig.cli || {};

  document.getElementById('p2p-url').value = p2p.signaling_url || '';
  document.getElementById('p2p-token').value = p2p.network_token || '';
  document.getElementById('p2p-id').value = p2p.peer_id || '';
  document.getElementById('p2p-name').value = p2p.display_name || '';
  document.getElementById('p2p-key').value = p2p.e2ee_passphrase || '';
  document.getElementById('p2p-direct').value = String(p2p.prefer_direct !== false);
  document.getElementById('p2p-friends').value = (p2p.friends || []).join(', ');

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
    opt.value = k; opt.textContent = k;
    if (k === c.active_adapter) opt.selected = true;
    sel.appendChild(opt);
  });
  renderRules(p.rules || []);
}

async function saveP2PConfig() {
  if (!currentConfig) await loadConfigIntoForms();
  currentConfig.p2p.signaling_url = document.getElementById('p2p-url').value.trim();
  currentConfig.p2p.network_token = document.getElementById('p2p-token').value.trim();
  currentConfig.p2p.peer_id = document.getElementById('p2p-id').value.trim();
  currentConfig.p2p.display_name = document.getElementById('p2p-name').value.trim() || currentConfig.p2p.peer_id;
  currentConfig.p2p.e2ee_passphrase = document.getElementById('p2p-key').value.trim();
  currentConfig.p2p.prefer_direct = document.getElementById('p2p-direct').value === 'true';
  currentConfig.p2p.friends = document.getElementById('p2p-friends').value.split(/[,，]/).map(s=>s.trim()).filter(Boolean);
  await api('/api/config', 'POST', currentConfig);
  toast('P2P 配置已保存，正在重连信令节点...');
  setTimeout(refreshChatAndStatus, 800);
}

async function refreshChatAndStatus() {
  const st = await api('/api/status');
  const cards = [
    { label: '信令状态 (零存储)', value: st.connected ? '🟢 在线就绪' : ('🟡 ' + (st.last_error || '未连接')) },
    { label: '本机 Peer ID', value: st.peer_id || '未设置' },
    { label: '在线好友 / 激活 CLI', value: `${Math.max(0, (st.online_peers_count || 0) - 1)} 人在线 · ${st.active_adapter}` },
    { label: '待审批草稿 (L2)', value: `${st.pending_drafts_count || 0} 条` },
  ];
  document.getElementById('status-cards').innerHTML = cards.map(c => `
    <div class="card" style="margin-bottom:0;"><div class="stat-label">${esc(c.label)}</div><div class="stat-value">${esc(c.value)}</div></div>
  `).join('');

  const onlineList = (st.online_peers || []).filter(p => p.peer_id !== st.peer_id);
  const onlineMap = Object.fromEntries(onlineList.map(p => [p.peer_id, p]));
  const whitelist = (currentConfig?.p2p?.friends || []).filter(f => f && f !== st.peer_id);
  const allIds = Array.from(new Set([...onlineList.map(p => p.peer_id), ...whitelist]));

  const pBox = document.getElementById('peers-container');
  if (!allIds.length) {
    pBox.innerHTML = '<div style="color:var(--muted);font-size:12px;line-height:1.6;">还没有好友，请在上方输入好友唯一 ID 点「+ 添加」，或点右上角复制你的 ID 发给好友。</div>';
  } else {
    pBox.innerHTML = allIds.map(pid => {
      const p = onlineMap[pid];
      const isOnline = Boolean(p);
      const inWl = whitelist.includes(pid);
      return `
        <div class="peer-item ${selectedPeer===pid?'active':''}" onclick="selectPeer('${esc(pid)}')">
          <div class="between" style="flex-wrap:nowrap;gap:4px;">
            <div style="font-weight:600;font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">
              ${isOnline ? '🟢' : '⚪'} ${esc(p?.display_name || pid)}
            </div>
            ${inWl ? `<button class="btn sm" style="padding:1px 6px;font-size:11px;opacity:0.7;" title="从白名单移除" onclick="event.stopPropagation(); quickRemoveFriend('${esc(pid)}')">×</button>` : ''}
          </div>
          <div style="font-size:11px;color:var(--muted);font-family:var(--mono);">
            ${esc(pid)} · ${isOnline ? (p.direct_url ? '直连可用' : '密文透传') : '当前离线'}
          </div>
        </div>
      `;
    }).join('');
    if (!selectedPeer && onlineList.length) selectPeer(onlineList[0].peer_id);
  }
  if (selectedPeer) await loadChatMessages();
  await loadDrafts();
  await loadLogs();
}

function selectPeer(pid) {
  selectedPeer = pid;
  document.getElementById('chat-title').textContent = '与 ' + pid + ' 实时 P2P 加密对话';
  document.getElementById('chat-peer-badge').className = 'badge green';
  document.getElementById('chat-peer-badge').textContent = 'E2EE · 在线直连';
  loadChatMessages();
}

async function loadChatMessages() {
  if (!selectedPeer) return;
  const res = await api('/api/messages?peer=' + encodeURIComponent(selectedPeer));
  const box = document.getElementById('chat-msgs');
  const msgs = res.messages || [];
  box.innerHTML = msgs.map(m => {
    let attHtml = '';
    if (m.attachment_file) {
      const url = '/api/attachments/' + encodeURIComponent(m.attachment_file);
      const sizeKb = Math.max(1, Math.round((m.attachment_size || 0) / 1024));
      if ((m.attachment_mime || '').startsWith('image/')) {
        attHtml = `<img src="${url}" alt="${esc(m.attachment_name)}" title="点击查看大图" onclick="openImageModal('${url}')" />`;
      } else {
        attHtml = `<a class="file-link" href="${url}" download="${esc(m.attachment_name)}">📎 ${esc(m.attachment_name)} (${sizeKb} KB)</a>`;
      }
    }
    return `<div class="msg ${m.is_self ? 'me' : 'them'}">${esc(m.body)}${attHtml}</div>`;
  }).join('') || '<div style="color:var(--muted);font-size:12px;">暂无本机历史消息（仅保存于你的本机 SQLite）</div>';
  box.scrollTop = box.scrollHeight;
}

async function sendBlobAsFile(file, fallbackName = 'screenshot.png') {
  if (!file) return;
  if (!selectedPeer) return toast('请先选择左侧在线好友');
  if (file.size > 5 * 1024 * 1024) return toast('单文件不能超过 5 MB');
  const fname = file.name && file.name !== 'image.png'
    ? file.name
    : `screenshot_${new Date().toISOString().replace(/[-:T.Z]/g, '').slice(0, 14)}.png`;
  toast('正在端到端加密发送 ' + fname + ' ...');
  const reader = new FileReader();
  reader.onload = async () => {
    const dataUrl = String(reader.result || '');
    const b64 = dataUrl.includes(',') ? dataUrl.split(',', 2)[1] : dataUrl;
    const res = await api('/api/send-file', 'POST', {
      peer_id: selectedPeer,
      filename: fname,
      mime: file.type || 'image/png',
      data_b64: b64,
      caption: '',
    });
    if (res.ok) {
      toast('图片/文件已发送 (via ' + res.via + ')');
      await loadChatMessages();
    } else {
      toast('❌ ' + (res.error || '发送失败'));
    }
  };
  reader.readAsDataURL(file);
}

async function sendFile(inputEl) {
  const file = inputEl.files && inputEl.files[0];
  inputEl.value = '';
  if (file) await sendBlobAsFile(file, file.name || 'file.bin');
}

function handleChatPaste(ev) {
  const items = ev.clipboardData && ev.clipboardData.items;
  if (!items) return;
  for (let i = 0; i < items.length; i++) {
    const it = items[i];
    if (it.kind === 'file' && (it.type || '').startsWith('image/')) {
      const file = it.getAsFile();
      if (file) {
        ev.preventDefault();
        sendBlobAsFile(file, 'screenshot.png');
        return;
      }
    }
  }
}

function openImageModal(url) {
  document.getElementById('img-lightbox-src').src = url;
  document.getElementById('img-lightbox').classList.add('open');
}
function closeImageModal() {
  document.getElementById('img-lightbox').classList.remove('open');
  document.getElementById('img-lightbox-src').src = '';
}
document.addEventListener('keydown', e => {
  if (e.key === 'Escape') closeImageModal();
});

function copyMyId() {
  const val = document.getElementById('p2p-id').value.trim();
  if (!val) return;
  navigator.clipboard?.writeText(val).then(() => toast('已复制唯一 ID：' + val)).catch(() => toast(val));
}

function copyMyIdQuick() {
  const val = (currentConfig?.p2p?.peer_id || '').trim();
  if (!val) return toast('尚未加载本机 ID');
  navigator.clipboard?.writeText(val).then(() => toast('已复制我的唯一 ID：' + val + '（直接发给好友即可）')).catch(() => toast(val));
}

async function quickAddFriend() {
  const inp = document.getElementById('quick-add-friend');
  const fid = inp.value.trim();
  if (!fid) return toast('请输入好友的唯一 ID，例如 Fan#8a9312');
  const res = await api('/api/friends/add', 'POST', { peer_id: fid });
  if (res.ok) {
    inp.value = '';
    toast('✅ 已添加好友 ' + fid + '（双方互加后在线即自动亮绿灯）');
    await loadConfigIntoForms();
    setTimeout(refreshChatAndStatus, 600);
  } else {
    toast('❌ ' + (res.error || '添加失败'));
  }
}

async function quickRemoveFriend(fid) {
  const res = await api('/api/friends/remove', 'POST', { peer_id: fid });
  if (res.ok) {
    toast('已移除好友 ' + fid);
    await loadConfigIntoForms();
    setTimeout(refreshChatAndStatus, 600);
  }
}

let latestUpdateInfo = null;
async function checkUpdate(silent = true) {
  try {
    const res = await api('/api/check-update');
    document.getElementById('ver-label').textContent = 'v' + (res.current_version || '0.4.0');
    if (res.ok && res.has_update) {
      latestUpdateInfo = res;
      document.getElementById('update-text').textContent =
        `🚀 发现新版本 v${res.latest_version}（当前 v${res.current_version}）：${res.notes || '包含体验与安全更新'}`;
      document.getElementById('update-banner').style.display = 'flex';
    } else if (!silent) {
      toast(res.ok ? `当前已是最新版本 (v${res.current_version})` : (res.error || '检查更新失败'));
    }
  } catch (e) {
    if (!silent) toast('检查更新失败：' + e.message);
  }
}

async function applyUpdate() {
  if (!latestUpdateInfo || !latestUpdateInfo.download_url) return;
  const btn = document.getElementById('update-btn');
  btn.disabled = true;
  btn.textContent = '正在下载...';
  try {
    const res = await api('/api/download-update', 'POST', {
      download_url: latestUpdateInfo.download_url,
      latest_version: latestUpdateInfo.latest_version,
    });
    toast(res.message || res.error || '完成');
  } finally {
    btn.disabled = false;
    btn.textContent = '一键下载更新';
  }
}

async function sendChat() {
  const input = document.getElementById('chat-input');
  const text = input.value.trim();
  if (!selectedPeer) return toast('请先选择左侧在线好友');
  if (!text) return;
  input.value = '';
  const res = await api('/api/send', 'POST', { peer_id: selectedPeer, text });
  if (res.ok) {
    toast('已发送 (via ' + res.via + ')');
    await loadChatMessages();
  } else {
    toast('❌ ' + (res.error || '发送失败'));
  }
}

async function loadDrafts() {
  const dRes = await api('/api/drafts');
  const drafts = dRes.drafts || [];
  const dBox = document.getElementById('drafts-list');
  if (!drafts.length) {
    dBox.innerHTML = '<span style="color:var(--muted);font-size:13px;">当前没有待审批草稿。</span>';
    return;
  }
  dBox.innerHTML = drafts.map(d => `
    <div class="cli-item">
      <div class="between">
        <strong>#${esc(d.draft_id)} · 来自 ${esc(d.sender)}</strong>
        <span class="badge blue">${esc(d.adapter_name)}</span>
      </div>
      <div style="font-size:12px;color:var(--muted);margin:6px 0;">收到：${esc(d.incoming_text)}</div>
      <textarea id="draft-edit-${esc(d.draft_id)}" style="margin:6px 0;">${esc(d.draft_text)}</textarea>
      <div class="row">
        <button class="btn sm primary" onclick="approveDraft('${esc(d.draft_id)}')">批准并直发</button>
        <button class="btn sm danger" onclick="rejectDraft('${esc(d.draft_id)}')">忽略</button>
      </div>
    </div>
  `).join('');
}

async function approveDraft(id) {
  const edited = document.getElementById('draft-edit-' + id)?.value;
  const res = await api('/api/drafts/' + encodeURIComponent(id) + '/approve', 'POST', { text: edited });
  toast(res.message || (res.ok ? '已发送' : '发送失败'));
  refreshChatAndStatus();
}
async function rejectDraft(id) {
  const res = await api('/api/drafts/' + encodeURIComponent(id) + '/reject', 'POST', {});
  toast(res.message || '已忽略');
  refreshChatAndStatus();
}

async function loadLogs() {
  const res = await api('/api/logs');
  const box = document.getElementById('logs-box');
  box.innerHTML = (res.logs || []).map(l => {
    const t = new Date(l.ts * 1000).toLocaleTimeString();
    const color = l.level === 'ERROR' ? '#f87171' : (l.level === 'WARN' ? '#facc15' : '#93c5fd');
    return `<div><span style="color:#64748b;">[${t}]</span> <span style="color:${color};">${esc(l.level)}</span> ${esc(l.message)}</div>`;
  }).join('') || '<span style="color:var(--muted);">暂无日志</span>';
  box.scrollTop = box.scrollHeight;
}

// ---- Policy & Rules ----
function renderRules(rules) {
  const box = document.getElementById('rules-container');
  const adapters = Object.keys((currentConfig?.cli?.adapters) || {});
  if (!rules.length) {
    box.innerHTML = '<span style="color:var(--muted);font-size:13px;">暂无自定义规则。</span>';
    return;
  }
  box.innerHTML = rules.map((r, i) => `
    <div class="cli-item" data-rule-idx="${i}">
      <div class="between" style="margin-bottom:8px;">
        <input class="r-name" style="max-width:260px;" value="${esc(r.name || '')}" placeholder="规则名称" />
        <button class="btn sm danger" onclick="deleteRule(${i})">删除</button>
      </div>
      <div class="two-col">
        <div><label>指定哪位好友（留空表示所有人）</label><input class="r-sender" value="${esc(r.match_sender || '')}" placeholder="如 boss#12ab34" /></div>
        <div><label>消息包含哪些话题词（用 | 分隔，留空表示不限话题）</label><input class="r-regex" value="${esc(r.match_regex || '')}" placeholder="如 开会|周报|日程" /></div>
        <div>
          <label>命中后怎么处理</label>
          <select class="r-level">
            <option value="L0" ${r.level==='L0'?'selected':''}>静默记录（不回不打扰）</option>
            <option value="L1" ${r.level==='L1'?'selected':''}>必须我亲自回复（不调 AI）</option>
            <option value="L2" ${r.level==='L2'?'selected':''}>AI 写好草稿等我确认</option>
            <option value="L3" ${r.level==='L3'?'selected':''}>AI 直接自动回复</option>
          </select>
        </div>
        <div>
          <label>交给哪个 AI 助手处理</label>
          <select class="r-adapter">
            <option value="">(沿用默认 AI 助手)</option>
            ${adapters.map(a => `<option value="${esc(a)}" ${r.adapter===a?'selected':''}>${esc(a)}</option>`).join('')}
          </select>
        </div>
      </div>
      <label>专属说话风格 / 额外叮嘱（留空则沿用默认风格）</label><input class="r-prompt" value="${esc(r.system_prompt || '')}" placeholder="如：用简短礼貌的工作语气回复" />
    </div>
  `).join('');
}
function collectRulesFromDOM() {
  return Array.from(document.querySelectorAll('#rules-container [data-rule-idx]')).map((n, idx) => ({
    id: 'rule-' + (idx + 1),
    name: n.querySelector('.r-name').value.trim() || ('规则 ' + (idx + 1)),
    enabled: true,
    match_sender: n.querySelector('.r-sender').value.trim(),
    match_room_id: '',
    match_regex: n.querySelector('.r-regex').value.trim(),
    level: n.querySelector('.r-level').value,
    adapter: n.querySelector('.r-adapter').value,
    system_prompt: n.querySelector('.r-prompt').value.trim(),
  }));
}
function addRuleRow() { const r = collectRulesFromDOM(); r.push({ name:'新规则', level:'L2' }); renderRules(r); }
function addPresetRule(kind) {
  const r = collectRulesFromDOM();
  if (kind === 'vip') {
    r.unshift({ name: '重要联系人强制人工 (L1)', match_sender: 'boss#000000', match_regex: '', level: 'L1', adapter: '', system_prompt: '' });
  } else if (kind === 'code') {
    r.push({ name: '技术/代码问题路由给 Coding Agent', match_sender: '', match_regex: '代码|报错|bug|接口|部署|SQL', level: 'L2', adapter: 'claude', system_prompt: '你是资深架构师，请用简洁专业的技术要点拟定回复。' });
  } else if (kind === 'auto') {
    r.push({ name: '测试/熟人低风险自动回复 (L3)', match_sender: 'friend#000000', match_regex: '', level: 'L3', adapter: '', system_prompt: '用轻松自然的简短中文回复。' });
  }
  renderRules(r);
  toast('已添加预设模板，请按需修改 Peer ID 后点击右上角「保存策略配置」');
}
function deleteRule(i) { const r = collectRulesFromDOM(); r.splice(i, 1); renderRules(r); }
async function savePolicyConfig() {
  if (!currentConfig) await loadConfigIntoForms();
  currentConfig.policy.default_level = document.getElementById('pol-default').value;
  currentConfig.policy.debounce_seconds = Number(document.getElementById('pol-debounce').value || 0);
  currentConfig.policy.auto_reply_cooldown_seconds = Number(document.getElementById('pol-cooldown').value || 0);
  currentConfig.policy.context_messages = Number(document.getElementById('pol-context').value || 0);
  currentConfig.policy.reply_prefix = document.getElementById('pol-prefix').value;
  currentConfig.policy.urgent_keywords_escalate_to_L1 = document.getElementById('pol-keywords').value.split(/[,，]/).map(s=>s.trim()).filter(Boolean);
  currentConfig.policy.rules = collectRulesFromDOM();
  currentConfig.cli.active_adapter = document.getElementById('pol-adapter').value;
  currentConfig.cli.system_prompt = document.getElementById('pol-sysprompt').value;
  await api('/api/config', 'POST', currentConfig);
  toast('策略已保存并热生效');
}
async function runRouteSim() {
  const sender = document.getElementById('sim-sender').value.trim();
  const text = document.getElementById('sim-text').value.trim();
  const res = await api('/api/route-test', 'POST', { sender, room_id: sender, text });
  document.getElementById('sim-result').textContent = `[${res.level}] CLI=${res.adapter || '无'} | ${res.reason}`;
}

// ---- CLI Scanner ----
async function scanClis() {
  const list = document.getElementById('cli-list');
  list.innerHTML = '<div class="card">正在扫描本机 PATH 与本地模型端口...</div>';
  const res = await api('/api/scan');
  lastScanItems = res.items || [];
  list.innerHTML = lastScanItems.map((it, idx) => {
    const cls = it.status === 'ready' ? 'green' : (it.status === 'installed' ? 'yellow' : 'red');
    const txt = it.status === 'ready' ? '已就绪' : (it.status === 'installed' ? '已安装·待实测' : '未安装');
    const preview = it.input_mode.startsWith('http_') ? `${it.input_mode} -> ${it.endpoint} (${it.model})` : JSON.stringify(it.command);
    return `
      <div class="cli-item">
        <div class="between">
          <div class="row">
            <strong>${esc(it.display_name)}</strong>
            <span class="badge ${cls}">${txt}</span>
            ${it.active ? '<span class="badge blue">当前默认</span>' : ''}
          </div>
          <div class="row">
            ${it.installed ? `<button class="btn sm" onclick="testCli(${idx})">测试调用</button>` : ''}
            ${it.installed ? `<button class="btn sm primary" onclick="addScannedCli(${idx}, true)">加入并设为默认</button>` : ''}
          </div>
        </div>
        <div style="margin-top:8px;font-size:12px;color:var(--muted);">
          <div>命令/接口：<code>${esc(preview)}</code></div>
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
  const res = await api('/api/test-cli', 'POST', {
    command: it.command, input_mode: it.input_mode, endpoint: it.endpoint || '', model: it.model || '',
    prompt: '请只回复两个字：正常', timeout_seconds: 30,
  });
  box.style.borderColor = res.ok ? 'rgba(34,197,94,0.4)' : 'rgba(239,68,68,0.4)';
  box.textContent = res.ok ? `✅ 测试成功 (${res.elapsed_ms}ms)\n输出：${res.output}` : `❌ 测试失败 (${res.status})\n错误：${res.error}`;
}
async function addScannedCli(idx, setDefault) {
  const it = lastScanItems[idx];
  if (!currentConfig) await loadConfigIntoForms();
  const entry = { display_name: it.display_name, command: it.command || [], input_mode: it.input_mode, sandbox: true };
  if (it.endpoint) entry.endpoint = it.endpoint;
  if (it.model) entry.model = it.model;
  currentConfig.cli.adapters[it.name] = entry;
  if (setDefault) currentConfig.cli.active_adapter = it.name;
  await api('/api/config', 'POST', currentConfig);
  toast(`已加入 ${it.name}`);
  scanClis();
}
function toggleCustomMode() {
  const isHttp = document.getElementById('custom-mode').value.startsWith('http_');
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
    try { entry.command = JSON.parse(document.getElementById('custom-cmd').value); }
    catch { return toast('命令必须是合法 JSON 数组'); }
  }
  currentConfig.cli.adapters[name] = entry;
  await api('/api/config', 'POST', currentConfig);
  toast(`自定义适配器 ${name} 已保存`);
  scanClis();
}

const OB_STEPS = [
  {
    title: '第 1 步 / 4：认识你的 P2P 零存储私人通信站',
    jumpView: 'p2p',
    jumpLabel: '查看我的唯一 ID',
    render: () => `
      <p class="subtitle" style="margin-bottom:8px;">你的聊天记录、密钥与 AI 推理 100% 留在自己电脑本机，云端 0 字节存储、离线不收发。</p>
      <ul class="guide-list">
        <li>你的本机唯一 ID：<code>${esc(currentConfig?.p2p?.peer_id || '加载中...')}</code>（自动带 6 位编号防重名）</li>
        <li>同局域网自动<strong>点对点直连</strong>，跨公网 NAT 自动走<strong>端到端加密内存透传</strong></li>
        <li>发送文本或图片/文件（≤5MB）均需对方设备解密后返回 <code>peer_ack</code>，杜绝静默丢消息</li>
      </ul>
    `,
  },
  {
    title: '第 2 步 / 4：连接信令与设置好友白名单',
    jumpView: 'p2p',
    jumpLabel: '前往 P2P 节点设置',
    render: () => `
      <p class="subtitle" style="margin-bottom:8px;">只需填好 4 个字段，30 秒即可与好友安全互连：</p>
      <ul class="guide-list">
        <li><strong>信令地址</strong>：默认已预填（如 <code>wss://ai-biao.com/p2p/ws</code>）</li>
        <li><strong>圈子准入口令</strong>：填入管理员提供的准入口令</li>
        <li><strong>端到端加密口令 (E2EE)</strong>：与好友私下约定的共同暗号（服务器完全不知道）</li>
        <li><strong>好友白名单</strong>：填入好友的唯一 ID（如 <code>bob#91e4a0</code>），陌生人彻底不可见</li>
      </ul>
    `,
  },
  {
    title: '第 3 步 / 4：一键扫描并接入本机智能体 CLI',
    jumpView: 'clis',
    jumpLabel: '前往 CLI 扫描页',
    render: () => `
      <p class="subtitle" style="margin-bottom:8px;">支持像 Orca 一样自动发现本机已安装的智能体与本地模型：</p>
      <ul class="guide-list">
        <li>自动扫描 <code>claude</code>、<code>doubao</code>、<code>gemini</code>、<code>codex</code>、<code>ollama</code>、<code>LM Studio</code></li>
        <li>点击<strong>「测试调用」</strong>在隔离沙箱中验证输出与耗时（已禁危险工具防注入）</li>
        <li>点<strong>「加入并设为默认」</strong>即刻热生效，也可手动添加自定义 CLI / OpenAI 兼容接口</li>
      </ul>
    `,
  },
  {
    title: '第 4 步 / 4：配置四级自主权与 Agentic 多规则路由',
    jumpView: 'policy',
    jumpLabel: '前往策略与路由页',
    render: () => `
      <p class="subtitle" style="margin-bottom:8px;">按联系人与消息内容，将不同对话路由到最合适的等级与 AI Agent：</p>
      <ul class="guide-list">
        <li><strong>L0 静默归档</strong> / <strong>L1 强制人工</strong>（命中转钱、验证码等敏感词必走 L1）</li>
        <li><strong>L2 拟稿审批（推荐）</strong>：AI 拟好草稿等你一键批准；若防抖期内你亲自回复则 AI 自动退让</li>
        <li><strong>L3 全自动闭环</strong>：冷却期内自动降级 L2 防刷屏</li>
        <li>可在策略页用<strong>「在线路由试跑模拟器」</strong>随时测试规则是否命中</li>
      </ul>
    `,
  },
];
let obIndex = 0;

function openOnboarding(idx = 0) {
  obIndex = Math.max(0, Math.min(idx, OB_STEPS.length - 1));
  renderOnboarding();
  document.getElementById('onboarding-modal').classList.add('open');
}

function closeOnboarding(markDone = true) {
  document.getElementById('onboarding-modal').classList.remove('open');
  if (markDone) localStorage.setItem('agentlink_onboarding_done', '1');
}

function renderOnboarding() {
  const s = OB_STEPS[obIndex];
  document.getElementById('ob-title').textContent = s.title;
  document.getElementById('ob-body').innerHTML = s.render();
  document.getElementById('ob-dots').innerHTML = OB_STEPS.map((_, i) =>
    `<div class="step-dot ${i < obIndex ? 'done' : (i === obIndex ? 'active' : '')}"></div>`
  ).join('');
  document.getElementById('ob-prev').style.visibility = obIndex === 0 ? 'hidden' : 'visible';
  document.getElementById('ob-jump').textContent = s.jumpLabel;
  document.getElementById('ob-next').textContent = obIndex === OB_STEPS.length - 1 ? '完成并开始使用' : '下一步';
}

function stepOnboarding(delta) {
  const next = obIndex + delta;
  if (next >= OB_STEPS.length) {
    closeOnboarding(true);
    return;
  }
  if (next >= 0) {
    obIndex = next;
    renderOnboarding();
  }
}

function jumpFromOnboarding() {
  const targetView = OB_STEPS[obIndex].jumpView;
  closeOnboarding(true);
  const btnMap = { chat: 0, clis: 1, policy: 2, p2p: 3 };
  const navBtns = document.querySelectorAll('aside .nav-btn');
  switchView(targetView, navBtns[btnMap[targetView] ?? 0]);
}

loadConfigIntoForms().then(() => {
  refreshChatAndStatus();
  checkUpdate(true);
  if (!localStorage.getItem('agentlink_onboarding_done')) {
    openOnboarding(0);
  }
});
setInterval(() => {
  if (document.getElementById('view-chat').classList.contains('active')) refreshChatAndStatus();
}, 4000);
</script>
</body>
</html>
"""


class WebPanelServer:
    """Localhost-only HTTP server serving P2P chat, approval UI, and Orca-style CLI config panel."""

    def __init__(
        self,
        config_manager: ConfigManager,
        storage: Storage,
        agent: P2PAgent | None = None,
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

                if path in ("/", "/index.html"):
                    self._send_html(HTML_PAGE)
                    return

                if path == "/api/config":
                    self._send_json(panel.config_manager.get())
                    return

                if path == "/api/version":
                    self._send_json(
                        {
                            "version": __version__,
                            "releases_url": "https://github.com/zhiyzheng/matrix-agent-hub/releases",
                        }
                    )
                    return

                if path == "/api/check-update":
                    cfg = panel.config_manager.get()
                    p2p = cfg.get("p2p", {})
                    self._send_json(
                        check_for_update(
                            str(p2p.get("signaling_url", "")),
                            str(p2p.get("update_manifest_url", "")),
                        )
                    )
                    return

                if path.startswith("/api/attachments/"):
                    fname = Path(urllib.parse.unquote(path[len("/api/attachments/") :])).name
                    target = (panel.storage.attachments_dir / fname).resolve()
                    base_dir = panel.storage.attachments_dir.resolve()
                    if not str(target).startswith(str(base_dir)) or not target.is_file():
                        self._send_json({"error": "Attachment not found"}, status=404)
                        return
                    mime, _ = mimetypes.guess_type(str(target))
                    raw = target.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", mime or "application/octet-stream")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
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
                                "mode": "p2p-zero-storage",
                                "running": False,
                                "connected": False,
                                "peer_id": cfg.get("p2p", {}).get("peer_id", ""),
                                "online_peers_count": 0,
                                "online_peers": [],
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

                if path == "/api/messages":
                    qs = urllib.parse.parse_qs(parsed.query)
                    peer = qs.get("peer", [""])[0]
                    msgs = panel.storage.get_room_context(peer, limit=50) if peer else []
                    self._send_json({"messages": msgs})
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
                    old_cfg = panel.config_manager.get()
                    old_p2p = old_cfg.get("p2p", {})
                    # Ensure unique #user_code suffix on peer_id
                    if isinstance(body.get("p2p"), dict):
                        code = str(body["p2p"].get("user_code") or old_p2p.get("user_code") or generate_user_code()).strip().lower()
                        raw_pid = str(body["p2p"].get("peer_id") or old_p2p.get("peer_id") or "").strip()
                        body["p2p"]["user_code"] = code
                        body["p2p"]["peer_id"] = format_unique_peer_id(raw_pid, code)
                    saved = panel.config_manager.save(body)
                    if panel.agent and saved.get("p2p") != old_p2p:
                        panel.agent.reload_p2p_config()
                    self._send_json({"ok": True, "config": saved})
                    return

                if path == "/api/friends/add":
                    fid = str(body.get("peer_id", "")).strip()
                    if not fid:
                        self._send_json({"ok": False, "error": "请输入好友 ID"}, status=400)
                        return
                    cfg = panel.config_manager.get()
                    friends = list(cfg.get("p2p", {}).get("friends", []) or [])
                    if fid not in friends:
                        friends.append(fid)
                    cfg["p2p"]["friends"] = friends
                    panel.config_manager.save(cfg)
                    if panel.agent:
                        panel.agent.reload_p2p_config()
                    self._send_json({"ok": True, "friends": friends})
                    return

                if path == "/api/friends/remove":
                    fid = str(body.get("peer_id", "")).strip()
                    cfg = panel.config_manager.get()
                    friends = [f for f in (cfg.get("p2p", {}).get("friends", []) or []) if f != fid]
                    cfg["p2p"]["friends"] = friends
                    panel.config_manager.save(cfg)
                    if panel.agent:
                        panel.agent.reload_p2p_config()
                    self._send_json({"ok": True, "friends": friends})
                    return

                if path == "/api/send":
                    if not panel.agent:
                        self._send_json({"ok": False, "error": "P2P 引擎未启动"}, status=400)
                        return
                    res = panel.agent.send_user_message(str(body.get("peer_id", "")), str(body.get("text", "")))
                    self._send_json(res, status=200 if res.get("ok") else 400)
                    return

                if path == "/api/send-file":
                    if not panel.agent:
                        self._send_json({"ok": False, "error": "P2P 引擎未启动"}, status=400)
                        return
                    try:
                        raw_bytes = base64.b64decode(str(body.get("data_b64", "")))
                    except Exception:
                        self._send_json({"ok": False, "error": "文件编码无效"}, status=400)
                        return
                    res = panel.agent.send_user_attachment(
                        str(body.get("peer_id", "")),
                        str(body.get("filename", "file.bin")),
                        str(body.get("mime", "application/octet-stream")),
                        raw_bytes,
                        caption=str(body.get("caption", "")),
                    )
                    self._send_json(res, status=200 if res.get("ok") else 400)
                    return

                if path == "/api/download-update":
                    res = download_and_launch_update(
                        str(body.get("download_url", "")),
                        str(body.get("latest_version", "")),
                    )
                    self._send_json(res, status=200 if res.get("ok") else 400)
                    if res.get("should_exit"):
                        threading.Timer(0.8, lambda: os._exit(0)).start()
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
                    self._send_json(invoke_adapter(adapter_cfg, prompt, timeout_seconds=timeout))
                    return

                if path == "/api/route-test":
                    cfg = panel.config_manager.get()
                    dec = panel.policy.evaluate(
                        cfg,
                        sender=str(body.get("sender", "")),
                        room_id=str(body.get("room_id") or body.get("sender", "")),
                        text=str(body.get("text", "")),
                        dry_run=True,
                    )
                    self._send_json(dec.to_dict())
                    return

                if path.startswith("/api/drafts/") and path.endswith("/approve"):
                    draft_id = urllib.parse.unquote(path[len("/api/drafts/") : -len("/approve")])
                    edited = body.get("text")
                    if not panel.agent:
                        self._send_json({"ok": False, "message": "Agent 未运行"}, status=400)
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
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="p2p-web-panel", daemon=True)
        self._thread.start()
        return actual_port

    def stop(self) -> None:
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
