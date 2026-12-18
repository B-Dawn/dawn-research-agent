"use strict";

// ---------------- 极简 Markdown 渲染（覆盖脚本输出：标题/表格/引用/代码/列表/加粗） ----------------
function escapeHtml(s) {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}
const esc = (s) => escapeHtml(s === undefined || s === null ? "" : String(s));
function inline(s) {
  // 行内：先转义，再做 **粗体** 与 `代码`
  s = escapeHtml(s);
  s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/`([^`]+)`/g, "<code>$1</code>");
  return s;
}
function renderMarkdown(md) {
  if (!md) return "";
  const lines = md.split("\n");
  let html = "", i = 0;
  while (i < lines.length) {
    let line = lines[i];
    // 代码块
    if (line.trim().startsWith("```")) {
      let buf = [], j = i + 1;
      while (j < lines.length && !lines[j].trim().startsWith("```")) { buf.push(lines[j]); j++; }
      i = j + 1;
      html += "<pre><code>" + escapeHtml(buf.join("\n")) + "</code></pre>";
      continue;
    }
    // 标题
    let h = line.match(/^(#{1,3})\s+(.*)$/);
    if (h) { const lvl = h[1].length; html += "<h" + lvl + ">" + inline(h[2]) + "</h" + lvl + ">"; i++; continue; }
    // 引用
    if (line.startsWith(">")) {
      let buf = [], j = i;
      while (j < lines.length && lines[j].startsWith(">")) { buf.push(lines[j].replace(/^>\s?/, "")); j++; }
      i = j;
      html += "<blockquote>" + inline(buf.join("<br>")) + "</blockquote>";
      continue;
    }
    // 表格：当前行含 | 且下一行是分隔行
    if (line.includes("|") && i + 1 < lines.length && /^\s*\|?[\s:|-]+\|?\s*$/.test(lines[i + 1]) && lines[i + 1].includes("-")) {
      const parseRow = (r) => r.replace(/^\s*\|/, "").replace(/\|\s*$/, "").split("|").map(c => c.trim());
      const head = parseRow(line);
      let j = i + 2, body = [];
      while (j < lines.length && lines[j].includes("|")) { body.push(parseRow(lines[j])); j++; }
      i = j;
      let t = "<table><thead><tr>" + head.map(c => "<th>" + inline(c) + "</th>").join("") + "</tr></thead><tbody>";
      for (const row of body) t += "<tr>" + row.map(c => "<td>" + inline(c) + "</td>").join("") + "</tr>";
      t += "</tbody></table>";
      html += t;
      continue;
    }
    // 列表
    if (/^\s*[-*]\s+/.test(line)) {
      let buf = [], j = i;
      while (j < lines.length && /^\s*[-*]\s+/.test(lines[j])) { buf.push(lines[j].replace(/^\s*[-*]\s+/, "")); j++; }
      i = j;
      html += "<ul>" + buf.map(c => "<li>" + inline(c) + "</li>").join("") + "</ul>";
      continue;
    }
    // 空行
    if (!line.trim()) { i++; continue; }
    // 普通段
    html += "<p>" + inline(line) + "</p>";
    i++;
  }
  return html;
}

// ---------------- 工具 ----------------
const $ = (id) => document.getElementById(id);
function setStatus(id, msg, kind) {
  const el = $(id);
  el.className = "status" + (kind ? " " + kind : "");
  el.textContent = msg;
}
async function post(api, payload) {
  const headers = { "Content-Type": "application/json" };
  const tok = localStorage.getItem("ra_token");
  let url = "/api/" + api;
  if (tok) {
    headers["Authorization"] = "Bearer " + tok;
    // 云沙箱等反向代理可能剥离 Authorization 头，token 同时走 query 兜底
    url += (url.includes("?") ? "&" : "?") + "token=" + encodeURIComponent(tok);
  }
  const resp = await fetch(url, {
    method: "POST",
    headers,
    body: JSON.stringify(payload || {}),
  });
  const data = await resp.json();
  // 会话失效/未登录时，回到登录门禁
  if (data && data.need_login) onSessionLost();
  return data;
}

// ---------------- 登录 / 注册 / 账户 ----------------
let ME = null;
function getToken() { return localStorage.getItem("ra_token") || ""; }
function flash(msg) { try { addAgent("> " + msg); } catch (e) {} }
async function refreshMe() {
  try {
    const r = await post("auth", { action: "me" });
    ME = (r && r.ok && r.user) ? r.user : null;
  } catch (e) { ME = null; }
  if (!ME) localStorage.removeItem("ra_token");
  renderUserbar();
  return ME;
}
function renderUserbar() {
  const box = $("userbar-top");
  if (!box) return;
  if (ME) {
    const ROLE_ZH = { admin: "管理员", teacher: "导师", member: "学生" };
const roleTag = '<span class="tagrole ' + ME.role + '">' + (ROLE_ZH[ME.role] || ME.role) + "</span>";
    box.innerHTML = '<div class="who">你好，<b>' + escapeHtml(ME.display || ME.name) + "</b>" + roleTag + "</div>" +
      '<button class="run ghost" id="ub-logout">退出登录</button>';
    $("ub-logout").addEventListener("click", doLogout);
    const ac = $("acct-card");
    if (ME.role === "admin") { if (ac) ac.style.display = ""; loadAccounts(); }
    else { if (ac) ac.style.display = "none"; }
  } else {
    box.innerHTML = '<button class="run" id="ub-login">登录</button>' +
      '<button class="run ghost" id="ub-reg">注册</button>';
    $("ub-login").addEventListener("click", showGate);
    $("ub-reg").addEventListener("click", showGate);
  }
}
function showGate() { document.body.classList.add("logged-out"); }
function onSessionLost() {
  localStorage.removeItem("ra_token");
  ME = null;
  showGate();
}
let _appEntered = false;
function enterApp() {
  document.body.classList.remove("logged-out");
  if (_appEntered) return;
  _appEntered = true;
  chatWelcome();
  switchTab("chat");
  // 模型未配置时给一次提示
  post("model_status", {}).then(r => {
    if (r && r.ok === false && !r.need_login) {
      addAgent("> **提示**：模型尚未配置（默认腾讯混元，需填 API Key）。去「模型与API」选「腾讯混元」预设并粘贴 Key，"
        + "或安装本地 Ollama 后，我才能**诊断画像、AI 深度推荐方向、自由回答科研问题**（不再只做命令检索）。");
    }
  });
}
function boot() { refreshMe().then(() => { if (ME) enterApp(); else showGate(); }); }
let gateMode = "login";
function setGateMode(m) {
  gateMode = m;
  const isReg = m === "register";
  $("g-display-row").classList.toggle("hidden", !isReg);
  const rr = $("g-role-row"); if (rr) rr.classList.toggle("hidden", !isReg);
  $("g-login").textContent = isReg ? "注册" : "登录";
  $("g-reg").textContent = isReg ? "返回登录" : "注册新账户";
}
function gateSubmit(isLogin) {
  const name = $("g-name").value.trim();
  const pwd = $("g-pwd").value;
  if (!name || !pwd) { setStatus("g-status", "用户名和密码都要填", "err"); return; }
  setStatus("g-status", isLogin ? "登录中…" : "注册中…");
  const payload = { action: isLogin ? "login" : "register", name, password: pwd };
  if (!isLogin) {
    const d = $("g-display").value.trim(); if (d) payload.display = d;
    const rsel = $("g-role"); if (rsel) payload.role = rsel.value;
  }
  post("auth", payload)
    .then(r => {
      if (!r.ok) { setStatus("g-status", r.error || "操作失败", "err"); return; }
      if (r.pending) {  // 导师注册：待审核，不自动进入
        setGateMode("login");
        setStatus("g-status", "✅ " + (r.message || "注册成功，待管理员审核") + "。审核通过后用此账户登录。", "ok");
        return;
      }
      if (r.token) localStorage.setItem("ra_token", r.token);
      refreshMe().then(() => { if (ME) { setGateMode("login"); enterApp(); } else setStatus("g-status", "登录成功但未能获取账户信息", "err"); });
    })
    .catch(e => { setStatus("g-status", "连接失败，请确认服务已启动（python web_app.py）。" + e, "err"); });
}
setGateMode("login");
$("g-login").addEventListener("click", () => gateSubmit(gateMode === "login"));
$("g-reg").addEventListener("click", () => setGateMode(gateMode === "register" ? "login" : "register"));
["g-name", "g-pwd", "g-display"].forEach(id => $(id) && $(id).addEventListener("keydown", (e) => { if (e.key === "Enter") gateSubmit(gateMode === "login"); }));
async function doLogout() {
  const tok = getToken();
  if (tok) { try { await post("auth", { action: "logout", token: tok }); } catch (e) {} }
  localStorage.removeItem("ra_token");
  ME = null;
  renderUserbar();
  showGate();
  flash("已退出登录。");
}

// ---------------- 标签页 ----------------
const TITLES = {
  workbench: ["工作台", "总览：待办、流程进度、十步走与全流程状态。"],
  chat: ["智能对话", "自然语言操作入口：检索、矩阵、选刊、多步任务与审批查询。"],
  thesis: ["论文创作", "一条流水线跑到底：选题 → 文献调研 → 问询定题 →（可选审批）→ 本机真实实验 → 论文初稿 → 盲审修改 → 查重改写 → Word 终稿存入「我的论文」。左侧为「论文引导」十步走。"],
  paperfull: ["论文全流程", "（已合并到「论文」）从题目到终稿：问询→实验（本机真实训练）→论文→盲审→修改→终稿。"],
  guide: ["论文十步走", "（已合并到「论文」）按十个阶段推进论文，进度自动保存。"],
  bpm: ["流程中心", "审批流转：流程定义、发起、待办办理（通过/驳回/转办/委派/加签/抄送）与流程跟踪。"],
  team: ["协作中心", "成员档案与任务板分工；合作邀请在「合作对接」，共同写论文去「论文协作」。"],
  collab: ["合作对接", "向系统内其他注册用户发起合作邀请；接受后互为合作者，再到「论文协作」授权共同写作。"],
  paper: ["论文协作", "论文项目：章节草稿 / 审阅意见 / 协作者权限（可编辑·仅查看）；项目自动收录进协作者「我的论文」。"],
  reflib: ["文献库", "参考文献文件夹：只收「文献检索」的真实结果；库内检索、批量精读分析表、综合创新点与可行性。"],
  reviewhub: ["评审工作台", "AI 专家盲审（三位匿名专家、材料去标识化）与协作者审核：四维评分+结论，全程留痕。"],
  accounts: ["账户管理", "（仅管理员）账户角色、启用/停用、改密、删除与新建。"],
  lab: ["实验台账", "登记实验、填结果、发起复现与 CSV 校验——实验证据链的主入口。"],
  stat: ["统计分析", "描述统计 + Welch t 检验（纯本地）+ 出图前的数据把关。"],
  algo: ["算法与训练", "训练集检索下载 · 算法生成/校验 · 自动训练设计（可调用我的论文）。"],
  search: ["文献检索", "多源检索（arXiv / Semantic Scholar / OpenAlex / Crossref），跨源去重与 Markdown 清单。"],
  matrix: ["对比矩阵", "把检索结果转成可填写的文献对比矩阵，自动填充年份/标题/被引/链接。"],
  plot: ["出图", "读 CSV 生成论文级 SVG 图（折线/柱状/散点），零依赖，可直接贴进论文。"],
  journal: ["选刊", "按摘要与期刊 scope 契合度打分排序，输出初筛报告与人工决策表。"],
  format: ["论文格式检查", "结构完整性 / 参考文献编号 / 图表标号 / 标点 / 段落规则检查；支持本科毕业论文与期刊论文，可按你的模板自定义必需章节。"],
  digest: ["论文精读", "粘贴论文文本：技术点分析 / 创新点总结 / 可行性分析 / 空白研究分析 / 中英翻译；只依据文本不编造。"],
  recommend: ["方向推荐", "技能×方向交叉检索按复用度/热度/数据/时间打分（规则版），或用 AI 深度推荐（需配置模型）。"],
  profile: ["科研画像", "自主输入研究方向/创新点/约束，AI 才能据此诊断画像、驱动方向推荐（模型配置已移到「模型与API」）。"],
  write: ["写作综述", "AI 写作助手（大纲/初稿/润色/投稿信/审稿回复）+ 文献综述工作台 + 草稿库；不编造文献与数据。"],
  mypaper: ["我的论文", "个人论文台账（仅本人可见）+ 合作对接：向其他注册用户发起合作邀请，接受后互为合作者。"],
  memory: ["长期记忆", "记下你的知识/经验/约定，只属于当前账户；智能对话的 AI 问答会自动带上这些记忆。"],
  modelapi: ["模型与API", "配置 AI 模型（默认腾讯混元，免费额度）与 API 信息识别；AI 问答 / AI 诊断 / 方向推荐 均依赖此配置。"],
  settings: ["设置", "个人信息、技能中心与账户管理；登录/注册入口在左侧栏底部。"],
};
function switchTab(tab) {
  if (tab === "guide" || tab === "paperfull") tab = "thesis";  // 论文十步走 + 论文全流程 已合并为「论文」
  if (!tab || !TITLES[tab]) return;  // 分组标题按钮等无 data-tab 的直接忽略
  document.querySelectorAll(".nav button").forEach(b => b.classList.toggle("active", b.dataset.tab === tab));
  document.querySelectorAll("[data-pane]").forEach(p => p.classList.toggle("hidden", p.dataset.pane !== tab));
  $("tabTitle").textContent = TITLES[tab][0];
  $("tabSub").textContent = TITLES[tab][1];
  if (tab === "team") { loadMembers(); refreshTasks(); refreshPapers(); fillPartnerSelects(); }
  if (tab === "collab") { loadDir(); loadInvites(); }
  if (tab === "lab") { refreshExps(); refreshReps(); fillPartnerSelects(); loadLabPfExp(true); }
  if (tab === "algo") { loadTpPapers(); listMine(); }
  if (tab === "profile") { fillProfileExtra(); loadDirection(); }
  if (tab === "modelapi") { refreshModelStatus(); }
  if (tab === "write") { loadDocs(); loadRevs(); }
  if (tab === "format") { loadFtPapers(); loadFtTemplate(); }
  if (tab === "memory") { loadMems(); }
  if (tab === "mypaper") { loadMyPapers(); loadDpPapers(); }
  if (tab === "thesis") { bootTasks().then(() => { bootGuide(); plLoadState(); pfSaveSync(); }); pfBoot(); pfGateBind(); }
  if (tab === "workbench") { bootWorkbench(); }
  if (tab === "digest" || tab === "search") { bootTasks(); }
  if (tab === "bpm") { bpmBoot(); }
  if (tab === "chat") { refreshChatSelectors(); refreshChatModelBadge(); }
  if (tab === "reflib") { loadFolders(); }
  if (tab === "reviewhub") { loadReviews(); loadMine(); loadPartnersForReview(); }
  if (tab === "accounts") { loadAccounts(); }
  if (tab === "settings") { loadSelfInfo(); loadSkillCenter(); }
  syncAccountsVisibility();
  // 未选中的组自动折叠（手风琴）
  document.querySelectorAll(".nav-group").forEach(g => {
    const hasActive = !!g.querySelector(".nav button.active");
    g.classList.toggle("collapsed", !hasActive);
  });
  persistNav();
  // 顶栏已打开页面标签
  if (!_openedTabs.includes(tab)) { _openedTabs.push(tab); if (_openedTabs.length > 8) _openedTabs.shift(); }
  _curTab = tab;
  renderTopTabs();
}
document.querySelectorAll(".nav button[data-tab]").forEach(b => b.addEventListener("click", () => switchTab(b.dataset.tab)));
// 侧栏折叠分组：点击大标题 = 手风琴（展开该组并收起其他组；再点一次可全部收起），状态记住
document.querySelectorAll(".nav-head").forEach(h => h.addEventListener("click", () => {
  const g = h.closest(".nav-group");
  const willOpen = g.classList.contains("collapsed");
  document.querySelectorAll(".nav-group").forEach(x => x.classList.add("collapsed"));
  if (willOpen) g.classList.remove("collapsed");
  persistNav();
}));
function persistNav() {
  const st = {};
  document.querySelectorAll(".nav-group").forEach(g => {
    st[g.querySelector(".nav-head").textContent.trim()] = g.classList.contains("collapsed") ? "1" : "0";
  });
  localStorage.setItem("ra_nav", JSON.stringify(st));
}
try {
  const _navSt = JSON.parse(localStorage.getItem("ra_nav") || "{}");
  document.querySelectorAll(".nav-group").forEach(g => {
    if (_navSt[g.querySelector(".nav-head").textContent.trim()] === "1") g.classList.add("collapsed");
  });
} catch (e) {}

// ---------------- 智能对话 ----------------
const chatLog = $("chat-log");
const chatIn = $("chat-in");
const chatBtn = $("chat-btn");
let chatting = false;

function addBubble(who, html) {
  const b = document.createElement("div");
  b.className = "bubble " + who;
  b.innerHTML = html;
  chatLog.appendChild(b);
  chatLog.scrollTop = chatLog.scrollHeight;
  return b;
}
function addUser(text) {
  return addBubble("user", escapeHtml(text).replace(/\n/g, "<br>"));
}
function addAgent(md) {
  return addBubble("agent", '<div class="md">' + renderMarkdown(md) + "</div>");
}

// ---------------- 对话联动：module → 平台功能映射 ----------------
const MODULE_INFO = {
  memory:   { tab: "memory",   label: "长期记忆",     icon: "🧠", changed: true },
  workflow: { tab: "thesis",   label: "论文创作",      icon: "🧭", changed: true },
  bpm:      { tab: "bpm",      label: "流程中心",     icon: "🔀", changed: true },
  mypaper:  { tab: "mypaper",  label: "我的论文",     icon: "📄" },
  journal:  { tab: "journal",  label: "选刊",         icon: "📮" },
  plot:     { tab: "plot",     label: "出图",         icon: "📊" },
  ai:       { tab: "profile",  label: "AI 诊断/推荐", icon: "🤖" },
  recommend:{ tab: "recommend",label: "方向推荐",     icon: "🎯" },
  profile:  { tab: "profile",  label: "科研画像",     icon: "👤" },
  task:     { tab: "team",     label: "协作中心",     icon: "✅", changed: true },
  paper:    { tab: "collab",   label: "合作对接",     icon: "🤝" },
  experiment:{tab: "lab",      label: "实验台账",     icon: "🔬", changed: true },
  validate: { tab: "lab",      label: "实验台账",     icon: "🔬" },
  matrix:   { tab: "matrix",   label: "对比矩阵",     icon: "📋" },
  search:   { tab: "search",   label: "文献检索",     icon: "🔍" },
  ask:      { tab: null,       label: "AI 自由问答",  icon: "💬" },
  agent:    { tab: null,       label: "智能体",       icon: "🧠", changed: true },
  help:     { tab: null,       label: "帮助",         icon: "❓" },
};

/** 在对话气泡下方渲染操作栏（跳转标签页 / 数据变更提示 / AI 建议操作） */
function renderChatActions(module) {
  const info = MODULE_INFO[module];
  if (!info) return "";
  const parts = [];
  // 功能标签
  parts.push('<span class="chat-mod-tag">' + (info.icon || "📎") + ' ' + esc(info.label) + '</span>');
  // 跳转按钮
  if (info.tab) {
    parts.push('<button class="chat-act-btn" onclick="switchTab(\'' + info.tab + '\')">前往「' + esc(info.label) + '」</button>');
  }
  // 数据变更提示
  if (info.changed) {
    parts.push('<span class="chat-changed-hint">✏️ 数据已更新</span>');
  }
  // AI 自由问答：追加平台功能快捷入口
  if (module === "ask") {
    parts.push('<button class="chat-act-btn ghost" onclick="switchTab(\'search\')">检索文献</button>');
    parts.push('<button class="chat-act-btn ghost" onclick="switchTab(\'journal\')">选刊</button>');
    parts.push('<button class="chat-act-btn ghost" onclick="switchTab(\'recommend\')">方向推荐</button>');
    parts.push('<button class="chat-act-btn ghost" onclick="switchTab(\'memory\')">记住结论</button>');
    parts.push('<button class="chat-act-btn ghost" onclick="switchTab(\'thesis\')">一键全流程</button>');
  }
  // 流程/全流程类回复：给一键续跑入口
  if (module === "workflow" || module === "bpm") {
    parts.push('<button class="chat-act-btn ghost" onclick="switchTab(\'thesis\')">一键全流程</button>');
  }
  // 智能体回复：给工具清单入口，方便了解能力边界
  if (module === "agent" || module === "ask") {
    parts.push('<button class="chat-act-btn ghost" onclick="chatQuick(\'你会什么\')">我会什么</button>');
    parts.push('<button class="chat-act-btn ghost" onclick="switchTab(\'thesis\')">一键全流程</button>');
  }
  return '<div class="chat-actions">' + parts.join("") + '</div>';
}

function chatWelcome() {
  const md =
    "**指令速查**（对话可直接输入）：\n\n" +
    "**选题全流程**\n" +
    "- 一键全流程 / 继续全流程 / 全流程进度\n" +
    "- 苏格拉底问询 / 定题目 / 提交审核\n\n" +
    "**文献与投稿**\n" +
    "- 检索 <关键词>（如：检索 UAV 入侵检测 近三年）\n" +
    "- 把刚才的结果生成对比矩阵 / 收录到文献库\n" +
    "- 帮我选刊 / 我的论文\n\n" +
    "**实验与协作**\n" +
    "- 登记实验 <名称> / 查一下实验台账\n" +
    "- 看看任务进度 / 新建论文 <标题>\n\n" +
    "**多步任务**\n" +
    "- 检索 <关键词>，然后精读前三篇，再帮我选刊\n" +
    "- 检索 <关键词>，然后生成对比矩阵并收录到文献库\n\n" +
    "**审批**\n" +
    "- 我的待办 / 我发起的流程 / 我的抄送 / 发起审批\n\n" +
    "输入「你会什么」查看全部可用工具；复杂多步任务可用 /智能模式 强制执行。";
  addAgent(md);           // ← 修复：此前只拼接字符串、从未渲染，导致对话页初始为空白
}
async function sendChat() {
  if (chatting) return;
  const text = chatIn.value.trim();
  if (!text) return;
  addUser(text);
  chatIn.value = "";
  chatting = true;
  chatBtn.disabled = true;
  const thinking = addBubble("agent", '<span class="tag">思考中…</span>');
  try {
    const r = await post("chat", { text, model_preset: ($("chat-model") || {}).value || "" });
    thinking.remove();
    if (r.ok) {
      if (r.module === "plot" && r.svg) {
        addAgent(r.reply || "图已生成");
        addBubble("agent", r.svg);
      } else {
        addAgent((r.reply || "…") + renderChatActions(r.module));
      }
    } else {
      addAgent("出错了：" + r.error);
    }
  } catch (e) {
    thinking.remove();
    addAgent("请求失败，请确认服务仍在运行：" + e);
  } finally {
    chatting = false;
    chatBtn.disabled = false;
    chatIn.focus();
  }
}
chatBtn.addEventListener("click", sendChat);
chatIn.addEventListener("keydown", (ev) => {
  if (ev.key === "Enter" && !ev.shiftKey) { ev.preventDefault(); sendChat(); }
});

// 供对话快捷按钮调用：把文本填进输入框并直接发送
function chatQuick(text) {
  if (!text) return;
  switchTab("chat");
  chatIn.value = text;
  sendChat();
}

// ---------------- 各模块动作 ----------------
const ACT = {
  search: async () => {
    if ($("s-use-strategy") && $("s-use-strategy").checked) {
      setStatus("s-status", "调用「调研策略」技能定边界…");
      let q = $("s-query").value.trim();
      if (!q || q.length < 10) {
        const wr = await post("workflow", { action: "get" });
        if (wr.direction_final) q = wr.direction_final;
      }
      if (q && q.length >= 10) {
        const sr = await post("skills", { action: "run", skill: "lit_strategy", input: q });
        if (sr.ok) { $("s-strat-out").classList.remove("hidden"); $("s-strat-md").innerHTML = renderMarkdown(sr.reply); }
      }
    }
    setStatus("s-status", "检索中…");
    const r = await post("search", {
      query: $("s-query").value, sources: $("s-sources").value,
      limit: +$("s-limit").value, from: $("s-from").value || null, to: $("s-to").value || null,
    });
    if (!r.ok) { setStatus("s-status", "失败：" + r.error, "err"); return; }
    $("s-md").innerHTML = renderMarkdown(r.markdown);
    $("s-out").classList.remove("hidden");
    setStatus("s-status", "命中 " + r.count + " 条" + (r.note ? "（" + r.note + "）" : ""), r.count ? "ok" : "warn");
    window._lastRecords = r.records || [];
    _collectPage = 0;
    renderCollect();
  },
  matrix: async () => {
    setStatus("m-status", "生成中…");
    const r = await post("matrix", {
      sort: $("m-sort").value, max: +$("m-max").value || 0,
      json: $("m-json").value.trim(),
    });
    if (!r.ok) { setStatus("m-status", "失败：" + r.error, "err"); return; }
    $("m-md").innerHTML = renderMarkdown(r.markdown);
    $("m-out").classList.remove("hidden");
    setStatus("m-status", "已生成 " + r.rows + " 行对比矩阵", "ok");
  },
  plot: async () => {
    setStatus("p-status", "绘制中…");
    const r = await post("plot", {
      csv: $("p-csv").value, x: $("p-x").value, y: $("p-y").value, type: $("p-type").value,
      title: $("p-title").value, xlabel: $("p-xlabel").value, ylabel: $("p-ylabel").value,
    });
    if (!r.ok) { setStatus("p-status", "失败：" + r.error, "err"); return; }
    $("p-svg").innerHTML = r.svg;
    $("p-out").classList.remove("hidden");
    setStatus("p-status", "SVG 已生成，可右键另存为 .svg 贴入论文", "ok");
  },
  journal: async () => {
    setStatus("j-status", "匹配中…");
    const r = await post("journal", {
      text: $("j-text").value, target_if: +$("j-if").value, top: +$("j-top").value, min_if: +$("j-min").value,
      scope: $("j-scope") ? $("j-scope").value : "all",
    });
    if (!r.ok) { setStatus("j-status", "失败：" + r.error, "err"); return; }
    $("j-md").innerHTML = renderMarkdown(r.markdown);
    $("j-out").classList.remove("hidden");
    setStatus("j-status", (r.warning || "完成"), "warn");
  },
  recommend: async () => {
    setStatus("r-status", "推荐中（联网检索可能需数秒）…");
    const r = await post("recommend", {
      offline: $("r-offline").checked, max_queries: +$("r-mq").value,
      years: +$("r-years").value, limit: +$("r-limit").value,
    });
    if (!r.ok) { setStatus("r-status", "失败：" + r.error, "err"); return; }
    $("r-md").innerHTML = renderMarkdown(r.markdown);
    $("r-out").classList.remove("hidden");
    setStatus("r-status", "基于画像 " + r.profile + "，每周约 " + r.budget + " 小时", "ok");
  },
  profile: async () => {
    setStatus("pf-status", "解析中…");
    const r = await post("profile", {});
    if (!r.ok) { setStatus("pf-status", "失败：" + r.error, "err"); return; }
    $("pf-txt").textContent = r.text;
    $("pf-out").classList.remove("hidden");
    setStatus("pf-status", "画像来源：" + r.profile, "ok");
  },
};
document.querySelectorAll("button.run").forEach(b => {
  const act = b.dataset.act;
  if (act && ACT[act]) b.addEventListener("click", () => ACT[act]());
});

// ---------------- 写作助手 + 综述工作台 + 长期记忆 + 统计 ----------------
let _wrLast = "", _rvLast = "", _docsCache = [], _revsCache = [];

$("wr-gen").addEventListener("click", async () => {
  setStatus("wr-status", "生成中（最长 90 秒）…");
  const r = await post("write", { action: "gen", kind: $("wr-kind").value,
    topic: $("wr-topic").value, points: $("wr-points").value, extra: $("wr-extra").value });
  if (!r.ok) { setStatus("wr-status", r.error || "生成失败", "err"); return; }
  _wrLast = r.reply || "";
  $("wr-out").classList.remove("hidden");
  $("wr-md").innerHTML = renderMarkdown(_wrLast);
  setStatus("wr-status", r.offline ? ("已生成（离线骨架）" + (r.hint ? "：" + r.hint : "")) : "已生成（AI）",
            r.offline ? "warn" : "ok");
});
$("wr-save").addEventListener("click", async () => {
  if (!_wrLast) { setStatus("wr-status", "先点「生成」再保存", "err"); return; }
  const r = await post("write", { action: "save", kind: $("wr-kind").value,
    title: $("wr-topic").value, content: _wrLast });
  setStatus("wr-status", r.ok ? "已存入草稿库" : (r.error || "保存失败"), r.ok ? "ok" : "err");
  if (r.ok) { _docsCache = r.docs; renderDocs(); }
});
$("wr-refresh").addEventListener("click", loadDocs);
async function loadDocs() {
  const r = await post("write", { action: "list" });
  if (r.ok) { _docsCache = r.docs || []; renderDocs(); }
}
function renderDocs() {
  const box = $("wr-docs");
  if (!_docsCache.length) { box.innerHTML = '<p class="chat-hint">暂无草稿。生成后点「保存到草稿库」。</p>'; return; }
  box.innerHTML = '<table class="tbl"><tr><th>标题</th><th>类型</th><th>时间</th><th>操作</th></tr>' +
    _docsCache.map(d =>
      '<tr><td>' + esc(d.title) + '</td><td>' + esc(d.kind_zh || d.kind) + '</td><td>' + esc(d.ts) + '</td>' +
      '<td><button class="btn-mini" data-ac="view" data-id="' + d.id + '">查看</button>' +
      '<button class="btn-mini" data-ac="copy" data-id="' + d.id + '">复制</button>' +
      '<button class="btn-mini danger" data-ac="del" data-id="' + d.id + '">删除</button></td></tr>').join("") +
    '</table>';
}
$("wr-docs").addEventListener("click", async (ev) => {
  const b = ev.target.closest("button.btn-mini");
  if (!b) return;
  const id = b.dataset.id, d = _docsCache.find(x => x.id === id);
  if (!d) return;
  if (b.dataset.ac === "view") {
    _wrLast = d.content;
    $("wr-out").classList.remove("hidden");
    $("wr-md").innerHTML = renderMarkdown(d.content);
    setStatus("wr-status", "已载入草稿：" + d.title, "ok");
  } else if (b.dataset.ac === "copy") {
    try { await navigator.clipboard.writeText(d.content); flash("已复制到剪贴板"); }
    catch (e) { flash("复制失败，请用「查看」后手动复制"); }
  } else if (b.dataset.ac === "del") {
    if (!confirm("确认删除草稿「" + d.title + "」？")) return;
    const r = await post("write", { action: "remove", id });
    if (r.ok) { _docsCache = r.docs; renderDocs(); flash("已删除"); }
  }
});

$("rv-gen").addEventListener("click", async () => {
  setStatus("rv-status", "生成综述中（最长 90 秒）…");
  const r = await post("review", { action: "gen", topic: $("rv-topic").value,
    angle: $("rv-angle").value, json: $("rv-json").value });
  if (!r.ok) { setStatus("rv-status", r.error || "生成失败", "err"); return; }
  _rvLast = r.reply || "";
  $("rv-out").classList.remove("hidden");
  $("rv-md").innerHTML = renderMarkdown(_rvLast);
  setStatus("rv-status", (r.offline ? "已生成（离线骨架）" : "已生成（AI，基于 %d 篇）").replace("%d", r.paper_count || 0) +
            (r.hint ? "：" + r.hint : ""), r.offline ? "warn" : "ok");
});
$("rv-save").addEventListener("click", async () => {
  if (!_rvLast) { setStatus("rv-status", "先点「生成综述初稿」再存档", "err"); return; }
  const r = await post("review", { action: "save", title: $("rv-topic").value,
    angle: $("rv-angle").value, content: _rvLast });
  setStatus("rv-status", r.ok ? "综述已存档" : (r.error || "存档失败"), r.ok ? "ok" : "err");
  if (r.ok) { _revsCache = r.reviews; renderRevs(); }
});
async function loadRevs() {
  const r = await post("review", { action: "list" });
  if (r.ok) { _revsCache = r.reviews || []; renderRevs(); }
}
function renderRevs() {
  const box = $("rv-list");
  if (!_revsCache.length) { box.innerHTML = '<p class="chat-hint">暂无综述存档。</p>'; return; }
  box.innerHTML = '<table class="tbl"><tr><th>标题</th><th>角度</th><th>时间</th><th>操作</th></tr>' +
    _revsCache.map(d =>
      '<tr><td>' + esc(d.title) + '</td><td>' + esc(d.angle) + '</td><td>' + esc(d.ts) + '</td>' +
      '<td><button class="btn-mini" data-ac="view" data-id="' + d.id + '">查看</button>' +
      '<button class="btn-mini" data-ac="copy" data-id="' + d.id + '">复制</button>' +
      '<button class="btn-mini danger" data-ac="del" data-id="' + d.id + '">删除</button></td></tr>').join("") +
    '</table>';
}
$("rv-list").addEventListener("click", async (ev) => {
  const b = ev.target.closest("button.btn-mini");
  if (!b) return;
  const id = b.dataset.id, d = _revsCache.find(x => x.id === id);
  if (!d) return;
  if (b.dataset.ac === "view") {
    _rvLast = d.content;
    $("rv-out").classList.remove("hidden");
    $("rv-md").innerHTML = renderMarkdown(d.content);
    setStatus("rv-status", "已载入综述：" + d.title, "ok");
  } else if (b.dataset.ac === "copy") {
    try { await navigator.clipboard.writeText(d.content); flash("已复制到剪贴板"); }
    catch (e) { flash("复制失败，请用「查看」后手动复制"); }
  } else if (b.dataset.ac === "del") {
    if (!confirm("确认删除综述「" + d.title + "」？")) return;
    const r = await post("review", { action: "remove", id });
    if (r.ok) { _revsCache = r.reviews; renderRevs(); flash("已删除"); }
  }
});

// ---------------- 长期记忆 ----------------
$("mm-add").addEventListener("click", async () => {
  const text = $("mm-text").value.trim();
  if (!text) { setStatus("mm-status", "内容不能为空", "err"); return; }
  const r = await post("memory", { action: "add", kind: $("mm-kind").value, text });
  setStatus("mm-status", r.ok ? "已记住" : (r.error || "添加失败"), r.ok ? "ok" : "err");
  if (r.ok) { $("mm-text").value = ""; renderMems(r.entries); }
});
$("mm-refresh").addEventListener("click", loadMems);
async function loadMems() {
  const r = await post("memory", { action: "list" });
  if (r.ok) renderMems(r.entries);
}
function renderMems(entries) {
  const box = $("mm-list");
  if (!entries || !entries.length) { box.innerHTML = '<p class="chat-hint">暂无记忆。添加后，AI 问答会自动参考。</p>'; return; }
  box.innerHTML = '<table class="tbl"><tr><th>类型</th><th>内容</th><th>时间</th><th></th></tr>' +
    entries.map(e =>
      '<tr><td>' + esc(e.kind_zh) + '</td><td>' + esc(e.text) + '</td><td>' + esc(e.ts) + '</td>' +
      '<td><button class="btn-mini danger" data-id="' + e.id + '">删除</button></td></tr>').join("") +
    '</table>';
}
$("mm-list").addEventListener("click", async (ev) => {
  const b = ev.target.closest("button.btn-mini");
  if (!b) return;
  const r = await post("memory", { action: "remove", id: b.dataset.id });
  if (r.ok) { renderMems(r.entries); flash("已删除该条记忆"); }
});

// ---------------- 实验统计（lab 页） ----------------
$("st-run").addEventListener("click", async () => {
  setStatus("st-status", "计算中…");
  const r = await post("stats", { text: $("st-text").value, ai: $("st-ai").checked });
  if (!r.ok) { setStatus("st-status", r.error || "计算失败", "err"); return; }
  $("st-out").classList.remove("hidden");
  $("st-md").innerHTML = renderMarkdown(r.markdown);
  setStatus("st-status", r.ai_interpret ? "完成（含 AI 解读）" : "完成（纯本地计算）", "ok");
});

// ---------------- 我的论文 + 合作对接 ----------------
const MP_ST_ZH = { planning: "规划中", writing: "撰写中", submitted: "已投稿",
                   review: "评审中", revision: "修回中", accepted: "已录用", rejected: "已拒" };
let _mpCache = [], _dirCache = [], _cbData = {};

$("mp-add").addEventListener("click", async () => {
  const title = $("mp-title").value.trim();
  if (!title) { setStatus("mp-status-box", "论文标题不能为空", "err"); return; }
  const r = await post("mypaper", { action: "add", title, ptype: $("mp-type").value,
    target_journal: $("mp-journal").value, deadline: $("mp-deadline").value,
    status: $("mp-status").value, notes: $("mp-notes").value });
  setStatus("mp-status-box", r.ok ? "已添加" : (r.error || "添加失败"), r.ok ? "ok" : "err");
  if (r.ok) { _mpCache = r.papers; renderMyPapers();
    $("mp-title").value = ""; $("mp-journal").value = ""; $("mp-notes").value = ""; }
});
$("mp-refresh").addEventListener("click", loadMyPapers);
async function loadMyPapers() {
  const r = await post("mypaper", { action: "list" });
  if (r.ok) {
    _mpCache = r.papers || [];
    renderMyPapers();
    renderSrPaperOptions();
    const PP_ST = { draft: "草稿", writing: "撰写中", doing: "进行中", review: "评审中", done: "完成" };
    const sh = r.shared || [];
    $("mp-shared").innerHTML = !sh.length
      ? '<p class="chat-hint">暂无参与的合作论文。被创建者加为协作者后会自动出现在这里。</p>'
      : '<table class="tbl"><tr><th>标题</th><th>创建者</th><th>状态</th><th>我的权限</th><th></th></tr>' +
        sh.map(s => '<tr><td>' + esc(s.title) + '</td><td>@' + esc(s.creator) + '</td><td>' +
          esc(PP_ST[s.status] || s.status || "—") + '</td><td>' +
          (s.perm === "edit" ? "可编辑" : "仅查看") + '</td>' +
          '<td><button class="btn-mini" data-pid="' + esc(s.id) + '">去协作</button></td></tr>').join("") +
        '</table>';
  }
}
$("mp-shared").addEventListener("click", (ev) => {
  const b = ev.target.closest("button.btn-mini");
  if (!b) return;
  switchTab("team");
  setTimeout(() => { $("pp-sel").value = b.dataset.pid; loadPaper(); }, 300);
});
// 「我的论文」的保留状态列：删除倒计时 / 已下载长期保留 / 产物已清除；
// 还有可下载产物时挂一个「下载成果包」按钮（下载即转长期保留，后端 mark_downloaded）。
function mpRetCell(p) {
  const ri = p.retention_info || {};
  const tid = (p.task_id || "").trim();
  const dlUrl = "/download/artifacts/?task_id=" + encodeURIComponent(tid) +
    "&token=" + encodeURIComponent(getToken());
  if (ri.cleared_at) return '<span style="color:var(--muted)">产物已清除</span>';
  if (ri.keep) return '<span style="color:var(--ok,#0a8)">已下载 · 长期保留</span>';
  if (ri.days_left != null) {
    const dl = ri.days_left;
    const col = dl <= 7 ? "var(--err,#c33)" : "var(--muted)";
    return '<span style="color:' + col + '">' + esc(ri.label || "") + '</span>'
      + (ri.has_files && tid ? '<div style="margin-top:4px"><a class="btn-mini" href="' + dlUrl + '" download>下载成果包</a></div>' : "");
  }
  if (ri.has_files && tid) return '<a class="btn-mini" href="' + dlUrl + '" download>下载成果包</a>';
  return "—";
}
function renderMyPapers() {
  const box = $("mp-list");
  if (!_mpCache.length) { box.innerHTML = '<p class="chat-hint">还没有论文记录。填好上方表单点「添加论文」，或用「导入 Word 自动建档」。</p>'; return; }
  box.innerHTML = '<table class="tbl"><tr><th>标题</th><th>类型</th><th>目标期刊</th><th>状态</th>' +
    '<th>跑完时间</th><th>盲审得分</th><th>投稿分析</th><th>截止</th><th>保留</th><th>附件</th><th></th></tr>' +
    _mpCache.map(p => {
      const tid = p.task_id || "";
      const t = tid ? tkFind(tid) : null;
      const titleCell = '<span title="' + esc((p.notes || "") + (tid ? " ｜ 任务：" + tid : "")) + '">' + esc(p.title) + '</span>'
        + (t ? '<div style="font-size:11px;color:var(--muted);margin-top:2px">任务：' + esc((t.title || "").slice(0, 30)) + '（' + esc(t.status_label || "") + '）</div>' : "");
      return '<tr><td>' + titleCell + '</td><td>' + esc(p.ptype || "—") + '</td>' +
      '<td>' + esc(p.target_journal || "—") + '</td>' +
      '<td><select class="btn-mini" data-ac="st" data-id="' + p.id + '">' +
      Object.keys(MP_ST_ZH).map(k => '<option value="' + k + '"' + (k === p.status ? " selected" : "") + '>' + MP_ST_ZH[k] + '</option>').join("") +
      '</select></td>' +
      '<td>' + esc(p.finished || "—") + '</td>' +
      '<td>' + (p.score != null ? '<b>' + p.score + '</b>' : "—") + '</td>' +
      '<td>' + (p.journal_analysis ? '<button class="btn-mini" data-ac="ja" data-id="' + p.id + '">查看</button>' : "—") + '</td>' +
      '<td>' + esc(p.deadline || "—") + '</td>' +
      '<td>' + mpRetCell(p) + '</td>' +
      '<td>' + (p.file_name ? '<a class="btn-mini" href="/download/mp/' + p.id + '?token=' + esc(getToken()) + '" download>下载 Word</a>' : "—") + '</td>' +
      '<td><button class="btn-mini danger" data-ac="del" data-id="' + p.id + '">删除</button></td></tr>';
    }).join("") +
    '</table>';
}
$("mp-list").addEventListener("change", async (ev) => {
  const sel = ev.target.closest("select[data-ac='st']");
  if (!sel) return;
  const r = await post("mypaper", { action: "update", id: sel.dataset.id, status: sel.value });
  if (r.ok) { _mpCache = r.papers; setStatus("mp-status-box", "状态已更新", "ok"); }
  else setStatus("mp-status-box", r.error, "err");
});
$("mp-list").addEventListener("click", async (ev) => {
  const b = ev.target.closest("button.btn-mini");
  if (!b) return;
  if (b.dataset.ac === "ja") {
    // 查看该论文已保存的投稿选中率分析
    const p = _mpCache.find(x => x.id === b.dataset.id);
    if (!p) return;
    if ($("sr-paper")) $("sr-paper").value = p.id;
    if ($("sr-journal")) $("sr-journal").value = p.target_journal || "";
    showSavedJournalAnalysis(p);
    return;
  }
  if (b.dataset.ac !== "del") return;
  const p = _mpCache.find(x => x.id === b.dataset.id);
  if (!p || !confirm("确认删除论文「" + p.title + "」？")) return;
  const r = await post("mypaper", { action: "remove", id: b.dataset.id });
  if (r.ok) { _mpCache = r.papers; renderMyPapers(); renderSrPaperOptions(); flash("已删除"); }
});

// ---------------- AI 投稿选中率分析（我的论文 → 目标期刊录用概率） ----------------
function renderSrPaperOptions() {
  const el = $("sr-paper");
  if (!el) return;
  el.innerHTML = !_mpCache.length
    ? '<option value="">（先在上方台账添加论文）</option>'
    : _mpCache.map(p => '<option value="' + esc(p.id) + '" data-journal="' + esc(p.target_journal || "") + '">'
        + esc((p.title || "").slice(0, 56))
        + (p.score != null ? "（" + p.score + "分）" : "")
        + (p.target_journal ? " → " + esc(p.target_journal) : "") + '</option>').join("");
  srSyncJournal();
}
function srSyncJournal() {
  const el = $("sr-paper");
  if (!el || !$("sr-journal")) return;
  const o = el.options[el.selectedIndex];
  if (o && o.dataset.journal) $("sr-journal").value = o.dataset.journal;
}
function showSavedJournalAnalysis(p) {
  const card = $("sr-saved-card");
  if (!card) return;
  if (!p.journal_analysis) { card.classList.add("hidden"); return; }
  card.classList.remove("hidden");
  if ($("sr-saved-meta")) $("sr-saved-meta").textContent =
    "《" + (p.title || "").slice(0, 40) + "》 ｜ 目标："
    + (p.target_journal || "—") + " ｜ 生成于 " + (p.journal_analysis_ts || "—");
  if ($("sr-saved-md")) $("sr-saved-md").innerHTML = renderMarkdown(p.journal_analysis || "");
}
if ($("sr-paper")) $("sr-paper").addEventListener("change", () => {
  srSyncJournal();
  const p = _mpCache.find(x => x.id === ($("sr-paper").value || ""));
  if (p) showSavedJournalAnalysis(p);
});
if ($("sr-run")) $("sr-run").addEventListener("click", async () => {
  const pid = ($("sr-paper") || {}).value || "";
  const journal = (($("sr-journal") || {}).value || "").trim();
  if (!pid) { setStatus("sr-status", "请先在上方「我的论文」台账里添加论文", "err"); return; }
  if (!journal) { setStatus("sr-status", "请填写目标期刊/会议", "err"); return; }
  setStatus("sr-status", "AI 分析中（最长约 5 分钟，取决于模型）…");
  const r = await post("submit_rate", { paper_id: pid, journal });
  if (!r || !r.ok) { setStatus("sr-status", (r && r.error) || "分析失败", "err"); return; }
  $("sr-out").classList.remove("hidden");
  if ($("sr-md")) $("sr-md").innerHTML = renderMarkdown(r.reply || "");
  setStatus("sr-status", r.prob ? "完成：选中率 " + r.prob + "（已保存到该论文条目）" : "完成（已保存到该论文条目）", "ok");
  // 刷新台账，让「投稿分析」列与目标期刊同步
  await loadMyPapers();
  if ($("sr-paper")) $("sr-paper").value = pid;
  const p2 = _mpCache.find(x => x.id === pid);
  if (p2) showSavedJournalAnalysis(p2);
});

$("cb-refresh").addEventListener("click", () => { loadDir(); loadInvites(); });
async function loadDir() {
  const r = await post("auth", { action: "directory" });
  if (!r.ok) return;
  await loadMentorStatus();
  _dirCache = (r.users || []).filter(u => u.name !== (ME && ME.name));
  const ms = _mentorStatus;
  const box = $("cb-dir");
  const isAdmin = ME && ME.role === "admin";
  const ROLE_ZH = { admin: "管理员", teacher: "导师", member: "学生" };
  let mentorBlock = "";
  if (ms && ME && ME.role === "teacher") {
    const pr = ms.pending_requests || [];
    mentorBlock += '<p class="chat-hint">我的学生：' + ((ms.students || []).map(s => {
      const du = _dirCache.find(x => x.name === s);
      return esc((du && du.display) || s);
    }).join("、") || "（暂无）") + '</p>';
    if (pr.length) mentorBlock += '<table class="tbl"><tr><th>待处理指导申请</th><th>申请时间</th><th></th></tr>' +
      pr.map(x => '<tr><td>' + esc(x.display || x.student) + '</td><td>' + esc(x.created || "") + '</td>' +
        '<td><button class="btn-mini" data-mentor="approve" data-name="' + esc(x.student) + '">接受</button>' +
        ' <button class="btn-mini danger" data-mentor="reject" data-name="' + esc(x.student) + '">拒绝</button></td></tr>').join("") + '</table>';
  }
  if (ms && ME && ME.role === "member") {
    mentorBlock += ms.teacher
      ? '<p class="chat-hint">我的指导教师：<b>' + esc(ms.teacher_display || ms.teacher) + '</b>（教师共享的论文会出现在论文任务列表）</p>'
      : '<p class="chat-hint" style="color:var(--warn)">尚未绑定指导教师：绑定后才能创建论文任务。可在下方目录中向教师申请。</p>';
  }
  if (!_dirCache.length) { box.innerHTML = mentorBlock + '<p class="chat-hint">' + (isAdmin ? "系统里还没有其他用户。" : "系统里还没有其他注册用户。把对方拉进来（注册账户）即可发邀请。") + '</p>'; return; }
  box.innerHTML = mentorBlock + '<table class="tbl"><tr><th>用户名</th><th>显示名</th><th>角色</th><th>状态</th><th></th></tr>' +
    _dirCache.map(u => {
      const isSelf = ME && u.name === ME.name;
      const isTeacher = u.role === "teacher";
      const pending = isTeacher && u.active === false;
      let ops = '<button class="btn-mini" data-ac="invite" data-name="' + esc(u.name) + '">邀请合作</button>';
      if (ME && ME.role === "member" && isTeacher && !isSelf && ms) {
        const hasReq = (ms.my_requests || []).some(x => x.teacher === u.name);
        if (ms.teacher === u.name) ops += ' <span class="tag">我的指导教师</span>';
        else if (hasReq) ops += ' <span class="tag">申请待处理</span>';
        else ops += ' <button class="btn-mini" data-mentor="request" data-name="' + esc(u.name) + '">申请指导</button>';
      }
      if (ME && ME.role === "teacher" && u.role === "member" && ms && (ms.students || []).includes(u.name)) {
        ops += ' <span class="tag">我的学生</span> <button class="btn-mini danger" data-mentor="unbind" data-name="' + esc(u.name) + '">解除指导</button>';
      }
      if (isAdmin && !isSelf) {
        const nextRole = isTeacher ? "member" : "teacher";
        ops += ' <button class="btn-mini" data-cb="role" data-name="' + esc(u.name) + '" data-role="' + nextRole + '">' +
          (isTeacher ? "设为学生" : "设为导师") + '</button>';
        if (pending) ops += ' <button class="btn-mini" data-cb="approve" data-name="' + esc(u.name) + '">✅ 审核通过</button>';
      }
      const roleTxt = (ROLE_ZH[u.role] || u.role) + (pending ? ' <span class="tag">待审核</span>' : "");
      return '<tr><td>' + esc(u.name) + '</td><td>' + esc(u.display || u.name) + '</td><td>' + roleTxt + '</td>' +
        '<td>' + (pending ? "待审核" : (u.active === false ? "停用" : "启用")) + '</td><td>' + ops + '</td></tr>';
    }).join("") +
    '</table>' + (isAdmin ? '<p class="chat-hint">你是管理员：可直接为用户切换导师/学生角色、审核导师注册。</p>' : "");
}
$("cb-dir").addEventListener("click", async (ev) => {
  const mb = ev.target.closest("button[data-mentor]");
  if (mb) {
    const name = mb.dataset.name, act = mb.dataset.mentor;
    if (act === "request") {
      if (!confirm("向「" + name + "」申请指导？教师确认后你即可创建论文任务。")) return;
      const r = await post("mentor", { action: "request", teacher: name });
      setStatus("cb-status", r.ok ? (r.message || "申请已提交") : (r.error || "提交失败"), r.ok ? "ok" : "err");
    } else if (act === "approve") {
      const r = await post("mentor", { action: "approve", student: name });
      setStatus("cb-status", r.ok ? (r.message || "已接受") : (r.error || "操作失败"), r.ok ? "ok" : "err");
    } else if (act === "reject") {
      if (!confirm("拒绝「" + name + "」的指导申请？")) return;
      const r = await post("mentor", { action: "reject", student: name });
      setStatus("cb-status", r.ok ? (r.message || "已拒绝") : (r.error || "操作失败"), r.ok ? "ok" : "err");
    } else if (act === "unbind") {
      if (!confirm("解除与「" + name + "」的指导关系？对方将不能再创建新的论文任务。")) return;
      const r = await post("mentor", { action: "unbind", student: name });
      setStatus("cb-status", r.ok ? (r.message || "已解除") : (r.error || "操作失败"), r.ok ? "ok" : "err");
    }
    if (typeof loadInvites === "function") loadInvites();
    loadDir();
    return;
  }
  const rb = ev.target.closest("button[data-cb]");
  if (rb) {
    const name = rb.dataset.name;
    if (rb.dataset.cb === "role") {
      const to = rb.dataset.role;
      const r = await post("auth", { action: "update", name, role: to });
      setStatus("cb-status", r.ok ? ("已将 " + name + " 设为 " + (to === "teacher" ? "导师" : "学生")) : r.error, r.ok ? "ok" : "err");
      loadDir();
    } else if (rb.dataset.cb === "approve") {
      const r = await post("auth", { action: "update", name, active: true });
      setStatus("cb-status", r.ok ? (name + " 已审核通过") : r.error, r.ok ? "ok" : "err");
      loadDir();
    }
    return;
  }
  if (!b || b.dataset.ac !== "invite") return;
  const msg = prompt("给 " + b.dataset.name + " 的邀请留言（可留空，如想合作的论文/方向）：");
  if (msg === null) return;
  const r = await post("collab", { action: "invite", to: b.dataset.name, message: msg });
  setStatus("cb-status", r.ok ? "邀请已发出" : (r.error || "发送失败"), r.ok ? "ok" : "err");
  if (r.ok) loadInvites();
});
$("cb-invite-btn").addEventListener("click", async () => {
  const to = $("cb-user").value.trim();
  if (!to) { setStatus("cb-status", "请输入对方注册的用户名", "err"); return; }
  const msg = prompt("给 " + to + " 的邀请留言（可留空）：");
  if (msg === null) return;
  const r = await post("collab", { action: "invite", to, message: msg });
  setStatus("cb-status", r.ok ? "已向 " + to + " 发出邀请" : (r.error || "邀请失败"), r.ok ? "ok" : "err");
  if (r.ok) { $("cb-user").value = ""; loadInvites(); }
});
async function loadInvites() {
  const r = await post("collab", { action: "list" });
  if (r.ok) { _cbData = r; renderInvites(); }
}
function renderInvites() {
  const inbox = _cbData.inbox || [], sent = _cbData.sent || [], partners = _cbData.partners || [];
  const ST = { pending: "待处理", accepted: "已接受", declined: "已婉拒", cancelled: "已取消" };
  $("cb-inbox").innerHTML = !inbox.length ? '<p class="chat-hint">暂无收到的邀请。</p>' :
    '<table class="tbl"><tr><th>来自</th><th>关于</th><th>留言</th><th>时间</th><th></th></tr>' +
    inbox.map(v => '<tr><td>' + esc(v.from) + '</td><td>' + esc(v.paper || "—") + '</td><td>' + esc(v.message || "—") + '</td><td>' + esc(v.ts) + '</td>' +
      '<td>' + (v.status === "pending"
        ? '<button class="btn-mini" data-ac="accept" data-id="' + v.id + '">接受</button>' +
          '<button class="btn-mini danger" data-ac="decline" data-id="' + v.id + '">婉拒</button>'
        : '<span class="chat-hint">' + ST[v.status] + '</span>') + '</td></tr>').join("") + '</table>';
  $("cb-sent").innerHTML = !sent.length ? '<p class="chat-hint">暂未发出邀请。</p>' :
    '<table class="tbl"><tr><th>发给</th><th>关于</th><th>状态</th><th>时间</th><th></th></tr>' +
    sent.map(v => '<tr><td>' + esc(v.to) + '</td><td>' + esc(v.paper || "—") + '</td><td>' + ST[v.status] + '</td><td>' + esc(v.ts) + '</td>' +
      '<td>' + (v.status === "pending" ? '<button class="btn-mini danger" data-ac="cancel" data-id="' + v.id + '">取消</button>' : "") + '</td></tr>').join("") + '</table>';
  $("cb-partners").innerHTML = !partners.length ? '<p class="chat-hint">还没有合作者。邀请被接受后会显示在这里。</p>' :
    '<table class="tbl"><tr><th>合作者</th><th>显示名</th><th>成为合作者时间</th></tr>' +
    partners.map(p => '<tr><td>' + esc(p.name) + '</td><td>' + esc(p.display) + '</td><td>' + esc(p.since) + '</td></tr>').join("") +
    '</table><p class="chat-hint">去「协作中心」即可共用任务板、论文协作与实验复现。</p>';
}
$("cb-inbox").addEventListener("click", async (ev) => {
  const b = ev.target.closest("button.btn-mini");
  if (!b) return;
  const r = await post("collab", { action: b.dataset.ac, id: b.dataset.id });
  if (r.ok) { _cbData = r; renderInvites(); flash(b.dataset.ac === "accept" ? "已接受，你们互为合作者" : "已婉拒"); }
  else setStatus("cb-status", r.error, "err");
});
$("cb-sent").addEventListener("click", async (ev) => {
  const b = ev.target.closest("button.btn-mini");
  if (!b || b.dataset.ac !== "cancel") return;
  const r = await post("collab", { action: "cancel", id: b.dataset.id });
  if (r.ok) { _cbData = r; renderInvites(); flash("已取消邀请"); }
  else setStatus("cb-status", r.error, "err");
});

// ---------------- 论文项目删除（创建者/管理员） ----------------
$("pp-del").addEventListener("click", async () => {
  const pid = $("pp-sel").value;
  if (!pid) { setStatus("pp-status", "请先在「切换论文」中选择要删除的项目", "err"); return; }
  const sel = $("pp-sel");
  const name = sel.options[sel.selectedIndex] ? sel.options[sel.selectedIndex].text : pid;
  if (!confirm("确认删除论文项目「" + name + "」？\n\n该项目下的章节草稿与审阅意见将一并删除，此操作不可恢复！")) return;
  const r = await post("paper", { action: "remove", id: pid });
  setStatus("pp-status", r.ok ? "项目已删除" : (r.error || "删除失败"), r.ok ? "ok" : "err");
  if (r.ok) refreshPapers();
});

// ---------------- 论文引导（小白十步流程） ----------------
const GD_STEPS = [
  { id: "s1", t: "① 定方向", tab: "profile",
    why: "方向不定，后面全是空转。先想清楚：课题要解决谁的什么问题？时间/数据/设备约束是什么？",
    how: "去「科研画像」填写研究方向、创新点、约束，再点「AI 诊断画像」，重点看 AI 指出的聚焦点与论证缺口。",
    out: "一段话研究方向 + 3 条约束" },
  { id: "s2", t: "② 文献调研", tab: "search",
    why: "不查文献就动手 = 闭门造车。要知道这个方向谁做过、做到哪、用什么方法。",
    how: "用「文献检索」跑 2–3 组检索式；结果顺手生成「对比矩阵」，看方法×年份×被引的分布。",
    out: "15–30 篇文献清单 / 一张对比矩阵" },
  { id: "s3", t: "③ 找创新点 · 确认可行性", tab: "digest",
    why: "创新点不是拍脑袋，是从『别人没做』里抠出来的；但光有新意不够——还要你真的做得出来。创新与可行必须同轮确认。",
    how: "挑 3–5 篇高被引论文放进「论文精读」分别做【空白研究分析】和【可行性分析】（数据/算力/时间够不够）；再把两份结论合到一起筛选：既有空白、你又够得着的才是真创新点，写回「科研画像」的创新点与约束栏。",
    out: "1–3 条有文献依据的创新点 + 每条的可行性结论（资源/风险）" },
  { id: "s4", t: "④ 定选题与假设", tab: "profile",
    why: "把创新点收拢成一个可验证的选题：一句话能说清『用什么方法解决什么问题、比谁好在哪』。",
    how: "回「科研画像」看 AI 诊断是否聚焦；用「智能对话」向 AI 描述选题，让它扮演审稿人挑毛病。",
    out: "选题一句话 + 预期贡献" },
  { id: "s5", t: "⑤ 设计实验", tab: "lab",
    why: "实验要先设计后动手：数据集、对比方法、指标、消融，缺一项论文就少一块证据。",
    how: "在「实验复现」登记实验（假设/数据集/超参/指标），每个对比对象一条记录。",
    out: "实验台账（≥1 组主实验 + 消融）" },
  { id: "s6", t: "⑥ 跑实验与统计", tab: "lab",
    why: "结果要能经得起问：多跑几个随机种子，报均值和显著性，而不是挑最好的一组。",
    how: "结果登记进台账；把两组结果粘到「实验复现 → 统计分析」算均值差与 Welch t 检验；论文里的曲线/柱状图用「出图」读 CSV 直接生成 SVG。",
    out: "结果表 + 显著性结论 + 论文级图表" },
  { id: "s7", t: "⑦ 撰写初稿", tab: "write",
    why: "先搭骨架再填肉：大纲定逻辑，分节初稿定内容，不要从摘要开始写。人多力量大，但要有分工和权限。",
    how: "「写作综述」先生成大纲，再按节生成初稿；真实数据自己填，AI 留的【待补】逐个补齐。需要帮手？去「合作对接」邀请对方，再到「论文协作」把他加为该论文的协作者（可编辑），对方「我的论文」会自动收录，即可分工写章节。",
    out: "论文初稿（各章节，多人分工完成）" },
  { id: "s8", t: "⑧ 润色与自查", tab: "write",
    why: "初稿一定有口语化和逻辑断点；审稿人对表达的第一印象很影响打分。",
    how: "逐段放进「写作综述 → 学术润色」；关键段落用「论文精读」反向检查创新点是否站得住。",
    out: "润色后的定稿" },
  { id: "s9", t: "⑨ 选刊与投稿", tab: "journal",
    why: "投错刊 = 白白多等几个月。 scope 契合比影响因子更重要。",
    how: "摘要贴进「选刊」按契合度排序；选定后用「写作综述 → Cover Letter」生成投稿信；更新「我的论文」状态为已投稿。",
    out: "目标期刊 + 投稿信 + 投出" },
  { id: "s10", t: "⑩ 审稿与修回", tab: "write",
    why: "修回是第二次机会：逐条回应、态度谦和、改动可核查，录用率大增。",
    how: "审稿意见逐条贴进「写作综述 → 审稿回复」生成回复框架；完成后在「我的论文」更新状态。",
    out: "修回稿 + 逐条回复" },
];
let _gdSel = null, _gdDone = {}, _gdTask = "";
// 向导进度按「论文任务」隔离：取当前正在查看的任务（论文创作页「本次任务」下拉优先）
function gdTaskId() {
  const v = (($("pl-task") || {}).value || "");
  return v === "__new__" ? (tkCur() || "") : (v || tkCur() || "");
}
// 只刷新数据并重绘（流程推进时轮询用，不改动当前选中的步骤）
async function refreshGuide(taskId) {
  const tid = taskId === undefined ? gdTaskId() : (taskId || "");
  const r = await post("guide", { action: "load", task_id: tid });
  if (!r || !r.ok) return;
  _gdDone = r.steps || {};
  _gdTask = r.task_id || tid;
  renderGuide();
}
// 进入论文创作页 / 切换任务：刷新并把选中项落到「第一个未完成步骤」
async function bootGuide(taskId) {
  const tid = taskId === undefined ? gdTaskId() : (taskId || "");
  const r = await post("guide", { action: "load", task_id: tid });
  if (r && r.ok) { _gdDone = r.steps || {}; _gdTask = r.task_id || tid; }
  renderGuide();
  const first = GD_STEPS.find(s => !_gdDone[s.id]) || GD_STEPS[0];
  const keep = GD_STEPS.find(s => s.id === _gdSel);
  selectStep(taskId ? first : (keep || first));
}
function renderGuide() {
  const box = $("gd-flow");
  box.innerHTML = GD_STEPS.map((s, i) =>
    '<span class="g-node' + (_gdDone[s.id] ? " done" : "") + (_gdSel === s.id ? " active" : "") +
    '" data-id="' + s.id + '"><span class="tick">' + (_gdDone[s.id] ? "✓" : "") + '</span>' + s.t + '</span>' +
    (i < GD_STEPS.length - 1 ? '<span class="g-arrow">→</span>' : "")).join("");
  const n = Object.keys(_gdDone).length;
  const next = GD_STEPS.find(s => !_gdDone[s.id]);
  $("gd-progress").innerHTML = "已完成 " + n + " / " + GD_STEPS.length +
    (next ? '　·　下一步：<b style="color:var(--text)">' + esc(next.t) + "</b>"
          : '　·　<b style="color:var(--ok)">十步全部完成</b>');
  if ($("gd-bar")) $("gd-bar").style.width = Math.round(n / GD_STEPS.length * 100) + "%";
  box.querySelectorAll(".g-node").forEach(nd => nd.addEventListener("click", () => selectStep(GD_STEPS.find(s => s.id === nd.dataset.id))));

}
function selectStep(step) {
  if (!step) return;
  _gdSel = step.id;
  $("gd-detail-card").classList.remove("hidden");
  $("gd-detail-title").textContent = step.t + "：" + (step.out ? "交付物——" + step.out : "");
  $("gd-detail").innerHTML = renderMarkdown(
    "**为什么要有这一步**\n\n" + step.why + "\n\n**怎么做（跟着走就行）**\n\n" + step.how +
    "\n\n**这一步的交付物**\n\n- " + step.out + (_gdDone[step.id] ? "\n\n> ✅ 你已完成这一步（" + _gdDone[step.id] + "）。" : ""));
  $("gd-done").textContent = _gdDone[step.id] ? "取消完成标记" : "标记这一步完成";
  renderGuide();
}
$("gd-goto").addEventListener("click", () => {
  const step = GD_STEPS.find(s => s.id === _gdSel);
  if (step && step.tab) switchTab(step.tab);
});
$("gd-done").addEventListener("click", async () => {
  const step = GD_STEPS.find(s => s.id === _gdSel);
  if (!step) return;
  if (_gdDone[step.id]) delete _gdDone[step.id];
  else _gdDone[step.id] = new Date().toLocaleString("zh-CN", { hour12: false }).replace(/\//g, "-");
  const r = await post("guide", { action: "save", steps: _gdDone, task_id: gdTaskId() });
  if (!r.ok) { setStatus("gd-status", "进度保存失败：" + (r.error || ""), "err"); return; }
  const next = GD_STEPS.find(s => !_gdDone[s.id]);
  selectStep(next || step);
  setStatus("gd-status", _gdDone[step.id] ? "已标记完成，继续下一步！" : "已取消", "ok");
});
$("gd-reset").addEventListener("click", async () => {
  if (!confirm("确认清空**当前这篇论文**的引导进度？（其他论文的向导进度不受影响）")) return;
  _gdDone = {};
  await post("guide", { action: "save", steps: {}, task_id: gdTaskId() });
  selectStep(GD_STEPS[0]);
});

// ---------------- 论文任务档案（多论文隔离：每篇论文独立存档，互不覆盖） ----------------
let _TK_LIST = [], _TK_CUR = "";
function tkItems() { return _TK_LIST || []; }
function tkCur() { return _TK_CUR || ""; }
function tkFind(id) { return tkItems().filter(t => t.id === id)[0] || null; }
// 任务下拉选项（论文创作页 / 记录查看 / 工作台共用同一份数据）
function tkOptionsHTML(sel, withNew) {
  const rows = tkItems();
  let h = withNew ? '<option value="__new__"' + (sel === "__new__" ? " selected" : "") + '>＋ 新建论文任务（历史论文不受影响）</option>' : "";
  if (!rows.length) return h + '<option value="">（暂无任务）</option>';
  h += rows.map(t =>
    '<option value="' + esc(t.id) + '"' + (t.id === sel ? " selected" : "") + '>' +
    (t.current ? "★ " : "") + esc((t.title || "(未命名论文)").slice(0, 44)) +
    '｜' + esc(t.status_label || "") + (t.score ? "｜" + t.score + "分" : "") + '</option>').join("");
  return h;
}
async function loadTasks() {
  const r = await post("task", { action: "list" });
  if (!r || !r.ok) return _TK_LIST;
  _TK_LIST = r.items || [];
  _TK_CUR = r.current || "";
  return _TK_LIST;
}
function tkSyncSelects(sel) {
  const cur = sel || tkCur();
  ["pl-task", "dg-record-task", "wb-record-task", "s-record-task"].forEach(id => {
    const el = $(id);
    if (!el) return;
    // 只有论文创作页的「本次任务」提供「新建任务」选项；记录页只做历史切换
    el.innerHTML = tkOptionsHTML(id === "pl-task" ? (el.value || cur) : cur, id === "pl-task");
  });
  tkRenderInfo();
}
// 论文创作页的「本次任务」信息条
function tkRenderInfo() {
  const el = $("pl-task-info");
  if (!el) return;
  const picked = ($("pl-task") || {}).value || "__new__";
  if (picked === "__new__") {
    el.innerHTML = '<span class="tk"><span class="lab">即将创建</span><b>新的论文任务</b>——'
      + '与历史论文各自独立存档，实验/文献/初稿互不覆盖</span>';
    return;
  }
  const t = tkFind(picked) || {};
  el.innerHTML = '<span class="tk"><span class="lab">题目</span><b>' + esc((t.title || "（未命名）").slice(0, 60)) + '</b></span>'
    + '<span class="tk"><span class="lab">类型</span>' + (t.input_type === "direction" ? "研究方向" : "完整题目") + '</span>'
    + '<span class="tk"><span class="lab">创建</span>' + esc(t.created || "—") + '</span>'
    + '<span class="tk"><span class="lab">跑完</span>' + esc(t.finished || "—") + '</span>'
    + '<span class="tk"><span class="lab">状态</span>' + esc(t.status_label || "—") + '</span>'
    + '<span class="tk"><span class="lab">盲审得分</span>' + (t.score ? '<b>' + t.score + '</b>' : "—") + '</span>'
    + '<span class="tk"><span class="lab">目标期刊</span>' + esc(t.target_journal || "—") + '</span>'
    + (t.model_name ? '<span class="tk"><span class="lab">模型</span>' + esc(t.model_name) + '</span>' : "");
}
async function switchTask(id, after) {
  const r = await post("task", { action: "switch", id });
  if (!r || !r.ok) { flash((r && r.error) || "切换任务失败"); return false; }
  _TK_LIST = r.items || _TK_LIST;
  _TK_CUR = id;
  tkSyncSelects(id);
  if (typeof after === "function") await after();
  return true;
}
// 页面级统一初始化：任务列表 + 本轮模型下拉 + 各页的任务选择器
async function bootTasks() {
  await loadTasks();
  tkSyncSelects(tkCur());
  loadModelOptions();
}

// 本轮模型下拉（接模型档案接口；选中即切换全局激活模型，并记录到该论文任务）
async function loadModelOptions() {
  const el = $("pl-model");
  if (!el) return;
  const r = await post("model_list", {});
  if (!r || !r.ok) { el.innerHTML = '<option value="">（未取到模型列表）</option>'; return; }
  const ms = r.models || [];
  el.innerHTML = ms.filter(m => m.saved || m.is_current).map(m =>
    '<option value="' + esc(m.id) + '"' + (m.is_current ? " selected" : "") + '>' +
    esc(m.label || m.id) + (m.has_key ? "" : "（缺 Key）") + (m.is_current ? " · 当前" : "") + '</option>'
  ).join("") || ms.map(m => '<option value="' + esc(m.id) + '"' + (m.is_current ? " selected" : "") + '>' + esc(m.label || m.id) + '</option>').join("");
}

// ---------------- ⚡ 一键全流程（①定方向→②调研→③创新点/可行性→④苏格拉底定题→⑤人工审核） ----------------
const PL_STAGE_ICON = { ok: "✅", warn: "⚠️", blocked: "⛔", fail: "❌", skip: "⏭️", todo: "·" };
function plRenderStages(stages) {
  return '<table class="tbl"><tr><th>环节</th><th>状态</th><th>说明</th></tr>' +
    (stages || []).map(s => "<tr><td>" + esc(s.name) + "</td><td>" +
      (PL_STAGE_ICON[s.status] || "·") + " " + esc(s.status) + "</td><td>" +
      esc(s.note || s.error || "—") + "</td></tr>").join("") + "</table>";
}
async function plLoadState(taskId) {
  const r = await post("pipeline", { action: "state", task_id: taskId || "" });
  if (!r || !r.ok) return;
  const st = r.state || {};
  const stages = st.stages || [];
  _plStages = stages.length ? stages : _plStages;
  renderThesisStrip();
  // 「未开始」= 所有环节都还是 todo、且没有题目/方向/送审记录 → 明细区整体留空，
  // 与刚进页面时一模一样（不再先渲染一张全是"待开始"的表，看着像已经跑过）。
  const started = stages.some(s => s.status && s.status !== "todo") ||
    !!st.topic || !!st.direction || !!st.review_inst;
  $("pl-out").classList.toggle("hidden", !started);
  $("pl-md").innerHTML = started ? '<h4>选题链路明细</h4>' + plRenderStages(stages) : "";
}
// 输入类型切换：只给方向 → 必须走苏格拉底问询（无「是否问询」选项）；给完整题目 → 由用户选择是否问询
function plSyncInputType() {
  const v = ($("pl-input-type") || {}).value || "direction";
  const wrap = $("pl-ask-wrap"), lab = $("pl-topic-label");
  if (wrap) wrap.classList.toggle("hidden", v !== "topic");
  if (lab) lab.textContent = v === "direction"
    ? "研究方向（AI 据此定方向 → 调研 → 精读 → 苏格拉底问询 → 生成合格题目，问询环节不可跳过）"
    : "完整论文题目（可直接开跑；如需合格性检验，勾选下方「仍做苏格拉底问询」）";
  const t = $("pf-topic");
  if (t) t.placeholder = v === "direction"
    ? "如：AI + 低空经济安全 / UAV 自组网入侵检测与可信度评估"
    : "如：Explainable Decision-Credibility Monitoring for IDS in UAV Ad Hoc Networks";
}
if ($("pl-input-type")) {
  $("pl-input-type").addEventListener("change", plSyncInputType);
  plSyncInputType();
}
if ($("pl-task")) $("pl-task").addEventListener("change", () => {
  tkRenderInfo();
  // 写作向导按论文任务隔离 → 切任务时向导跟着切（不改变全局当前任务，只是查看）
  bootGuide(($("pl-task").value === "__new__") ? "" : $("pl-task").value);
});
async function plRun(opts, label) {
  setStatus("pl-status", (label || "全流程") + " 启动中…");
  pfSaveHide();                              // 新一轮开始 → 收起上一篇的「保存成果」卡
  const r = await post("pipeline", Object.assign({ action: "run" }, opts || {}));
  if (!r || !r.ok) { setStatus("pl-status", (r && r.error) || "执行失败", "err"); return; }
  $("pl-out").classList.remove("hidden");
  if (r.started) {
    // 贯通模式：后台线程执行，前端轮询
    setStatus("pl-status", r.note || "已在后台启动，页面每 20 秒自动刷新进度", "ok");
    $("pl-md").innerHTML = '<p class="chat-hint">⏳ 全流程后台执行中：选题 → 文献调研 → 苏格拉底问询定题 →（可选审批）→ 实验（本机真实训练）→ 论文 → 盲审修改 → 查重 → Word 终稿入库。页面每 20 秒自动刷新进度，可随时离开。</p>';
    await loadTasks(); tkSyncSelects(r.task_id || ""); plLoadState(r.task_id || ""); pfRefresh();
    refreshGuide(r.task_id || "");
    return;
  }
  $("pl-md").innerHTML = renderMarkdown(r.report_md || "") +
    '<h4>环节明细</h4>' + plRenderStages((r.state || {}).stages);
  const st = (r.state || {}).stages || [];
  const okN = st.filter(s => s.status === "ok").length;
  const blk = st.filter(s => s.status === "blocked").length;
  const t = r.topic || {};
  let msg = "完成 " + okN + "/" + st.length + " 环节";
  if (blk) msg += "；" + blk + " 个环节需配置模型后续跑";
  if (t.topic) msg += "；题目：" + (t.qualified ? "已合格 ✅ " : "待完善 ⚠️ ") + t.topic;
  if (r.review_inst) msg += "；已提交人工审核 " + r.review_inst;
  setStatus("pl-status", msg, blk ? "warn" : "ok");
  if (r.guide_steps) { _gdDone = r.guide_steps; renderGuide(); }
  await loadTasks(); tkSyncSelects(r.task_id || ""); tkRenderInfo();
  refreshGuide(r.task_id || "");
}
// 收集启动表单（输入类型 / 任务 / 模型 都在这里统一取）
// —— 实验数据集：注册表读取 / 勾选渲染 / 注册交互 ——
// 背景：此前实验环节只能跑 AI 现场编的仿真脚本，真实数据集进不来，
// 导致论文地基（真实数据 + 泄漏审计）不成立。这里补上「选用真实数据集」的入口。
async function dsRefresh() {
  const box = $("pl-ds-list");
  if (!box) return;
  try {
    const r = await post("paperflow", { action: "datasets", sub: "list" });
    const items = (r && r.items) || [];
    dsCache = items;
    if (!items.length) {
      box.innerHTML = '<span class="muted">还没有注册数据集。点右侧「注册本地数据集…」添加（如 UAVIDS-2025.csv）。</span>';
      return;
    }
    const picked = new Set(dsPicked);
    box.innerHTML = items.map((it) => {
      const ck = picked.has(it.id) ? " checked" : "";
      const meta = [it.rows != null ? it.rows.toLocaleString() + " 行" : "",
                    it.cols != null ? it.cols + " 列" : "",
                    (it.ext || "").replace(".", "").toUpperCase(),
                    it.size_human || ""].filter(Boolean).join(" · ");
      return '<label class="ds-item"><input type="checkbox" value="' + esc(it.id) + '"' + ck + '>' +
        '<span class="ds-item-b"><b>' + esc(it.name) + '</b>' +
        '<span class="ds-item-m">' + esc(meta) + '</span>' +
        '<span class="ds-item-p" title="' + esc(it.path) + '">' + esc(it.path) + '</span>' +
        (it.note ? '<span class="ds-item-n">' + esc(it.note) + '</span>' : '') +
        '</span><button type="button" class="ds-del" data-id="' + esc(it.id) + '" title="移除">×</button></label>';
    }).join("");
    box.querySelectorAll("input[type=checkbox]").forEach((x) => {
      x.addEventListener("change", () => {
        if (x.checked) dsPicked.add(x.value); else dsPicked.delete(x.value);
        dsHintUpdate();
      });
    });
    box.querySelectorAll(".ds-del").forEach((b) => {
      b.addEventListener("click", async (ev) => {
        ev.preventDefault(); ev.stopPropagation();
        const id = b.getAttribute("data-id");
        if (!confirm("从注册表移除数据集「" + id + "」？\n（只删登记信息，不删你的数据文件）")) return;
        await post("paperflow", { action: "datasets", sub: "unregister", id });
        dsPicked.delete(id);
        dsRefresh();
      });
    });
    dsHintUpdate();
  } catch (e) {
    box.innerHTML = '<span class="muted">数据集列表读取失败：' + esc(String(e)) + '</span>';
  }
}
let dsCache = [];
let dsPicked = new Set();
function dsHintUpdate() {
  const h = $("pl-ds-hint");
  if (!h) return;
  if (dsPicked.size) {
    h.textContent = "已选 " + dsPicked.size + " 个真实数据集：实验脚本将直接读取这些文件；若脚本执行失败，不会用仿真脚本顶替（避免产出与题目无关的论文）。";
    h.className = "ds-hint on";
  } else {
    h.textContent = "未选数据集：实验将按实验方案生成可复现仿真数据。";
    h.className = "ds-hint";
  }
}
function plFormOpts() {
  const picked = (($("pl-task") || {}).value || "__new__");
  const o = {
    full: true,
    topic: (($("pf-topic") || {}).value || "").trim(),
    input_type: ($("pl-input-type") || {}).value || "direction",
    ask_when_topic: !!($("pl-ask-topic") || {}).checked,
    model: ($("pl-model") || {}).value || "",
    resume_text: ($("pl-resume") || {}).value ? $("pl-resume").value.trim() : "",
    query: ($("pl-query") || {}).value ? $("pl-query").value.trim() : "",
    sources: ($("pl-sources") || {}).value ? $("pl-sources").value.trim() : "arxiv,openalex,crossref,s2",
    limit: +($("pl-limit") || {}).value || 20,
    collect_n: +($("pl-collect") || {}).value || 30,
    digest_n: +($("pl-digest") || {}).value || 3,
    auto_review: !!($("pl-need-review") || {}).checked,
    no_exp: !!($("pl-no-exp") || {}).checked,
    lang: ($("pl-lang") || {}).value || "zh",
    template: ($("pl-tpl") || {}).value || "",
    datasets: Array.from(document.querySelectorAll("#pl-ds-list input[type=checkbox]:checked"))
      .map((x) => x.value),
    force: true,
  };
  if (picked === "__new__") o.new_task = true; else o.task_id = picked;
  return o;
}
// —— 数据集注册交互 ——
if ($("pl-ds-add")) {
  $("pl-ds-add").addEventListener("click", () => {
    const b = $("pl-ds-reg");
    b.style.display = b.style.display === "none" ? "block" : "none";
  });
}
if ($("pl-ds-cancel")) {
  $("pl-ds-cancel").addEventListener("click", () => {
    $("pl-ds-reg").style.display = "none";
    $("pl-ds-regmsg").textContent = "";
  });
}
if ($("pl-ds-save")) {
  $("pl-ds-save").addEventListener("click", async () => {
    const path = (($("pl-ds-path") || {}).value || "").trim();
    const msg = $("pl-ds-regmsg");
    if (!path) { msg.textContent = "请填写数据文件的绝对路径"; return; }
    msg.textContent = "探测并注册中…";
    const r = await post("paperflow", {
      action: "datasets", sub: "register",
      path, name: (($("pl-ds-name") || {}).value || "").trim(),
      note: (($("pl-ds-note") || {}).value || "").trim(),
    });
    if (!r || !r.ok) { msg.textContent = "注册失败：" + ((r && r.error) || "未知错误"); return; }
    const it = r.item || {};
    msg.textContent = "已注册：" + it.name + "（" +
      (it.rows != null ? it.rows.toLocaleString() + " 行 × " : "") +
      (it.cols != null ? it.cols + " 列" : "") + "）";
    if (it.probe_error) msg.textContent += " ⚠ " + it.probe_error;
    dsPicked.add(it.id);
    $("pl-ds-path").value = ""; $("pl-ds-name").value = ""; $("pl-ds-note").value = "";
    dsRefresh();
  });
}
dsRefresh();
$("pl-run").addEventListener("click", () => {
  const o = plFormOpts();
  if (!o.topic) {
    setStatus("pl-status", o.input_type === "direction"
      ? "请先填写研究方向（≥10 字），系统会走完整的问询定题链路"
      : "请先填写完整论文题目", "err");
    return;
  }
  // 勾选了「自动提交人工审批」→ 真正执行前先弹确认：
  // 让用户明白会在流程中心生成一条待审批实例，而不是莫名多出一条流程。
  if (o.auto_review) {
    if (!confirm("确认在全流程中自动提交人工审批？\n\n" +
      "· 题目通过苏格拉底问询、判定合格后，系统会自动在「流程中心」创建一条审核流程（论文选题审核）\n" +
      "· 流程需要人工处理（导师审核 → 学院终审），不会自动通过\n" +
      "· 送审不影响论文继续推进；之后也可用「提交人工审批」按钮随时补送\n\n" +
      "点「确定」开始执行，点「取消」返回。")) return;
  }
  plRun(o, o.new_task ? "新建论文任务并跑全流程" : "在本论文任务上继续跑全流程");
});
// —— 提交人工审批：把已合格的题目送到流程中心（可事后补送，无需重跑全流程）——
$("pl-review").addEventListener("click", async () => {
  const picked = (($("pl-task") || {}).value || "");
  const tid = picked === "__new__" ? tkCur() : (picked || tkCur());
  if (!confirm("确认提交人工审批？\n\n" +
    "· 将把当前任务的**已合格题目**（含苏格拉底问询记录、创新点、可行性、文献依据）提交到「流程中心」\n" +
    "· 提交后在「流程中心 → 我的待办」生成待办，需人工审核（导师审核 → 学院终审）\n" +
    "· 题目必须是已通过问询的合格题目，否则不予送审\n\n" +
    "点「确定」提交，点「取消」放弃。")) return;
  setStatus("pl-status", "提交人工审批中…");
  const r = await post("pipeline", { action: "review", task_id: tid });
  if (!r || !r.ok) { setStatus("pl-status", (r && r.error) || "提交失败", "err"); return; }
  setStatus("pl-status", r.note || ("已提交人工审核 " + r.inst_id), "ok");
  // 在结果区给出醒目回执 + 直达流程中心的入口（独立容器，不会被状态刷新冲掉）
  if ($("pl-out")) $("pl-out").classList.remove("hidden");
  if ($("pl-review-out")) $("pl-review-out").innerHTML = plReviewCard(r);
  if (typeof bpmBadges === "function") {
    try {
      const t = await post("bpm", { action: "todo" });
      if (t && t.stats) bpmBadges(t.stats);
    } catch (e) { /* 忽略 */ }
  }
  await loadTasks(); tkSyncSelects(tid); plLoadState(tid);
});
// 送审成功回执卡（含「去流程中心处理」按钮）
function plReviewCard(r) {
  const iid = esc(r.inst_id || "");
  const topic = esc(r.title || "");
  return '<div class="pf-card" style="border-left:3px solid var(--accent);padding:10px 12px;margin:0 0 12px">' +
    '<b>已提交人工审批</b>　<span class="bpm-badge run">待审核</span>' +
    '<div class="chat-hint" style="margin:6px 0 0">' +
    "流程：论文选题审核　·　实例编号 <code>" + iid + "</code>" +
    (topic ? "<br>题目：" + topic : "") +
    "<br>请到「🔀 流程中心 → 我的待办」处理（导师审核 → 学院终审）。" +
    '</div><div style="margin-top:8px">' +
    '<button class="btn-mini" id="pl-goto-bpm">去流程中心处理</button></div></div>';
}
document.addEventListener("click", ev => {
  if (ev.target && ev.target.id === "pl-goto-bpm") {
    const tab = document.querySelector('[data-tab="bpm"]');
    if (tab) tab.click();
  }
});
$("pl-resume-btn").addEventListener("click", () => {
  const picked = (($("pl-task") || {}).value || "__new__");
  plRun({ full: true, task_id: picked === "__new__" ? tkCur() : picked, force: false },
        "断点续跑");
});
// ---------------------------------------------------------------
// 把一个论文任务的「运行态」整体归零 → 回到「未开始」
//   · 后端：该任务的 选题链路(pipeline) + 论文链路(paperflow) 状态置空，
//           该任务的「写作向导」十步完成标记清空；
//   · 前端：「论文创作」页（阶段条 / 环节表 / 题目摘要 / 实验面板 / 明细）与
//           「工作台」（工作总览数字 + 选题链路 + 论文链路）一并按空状态重绘。
// 只清**流程状态**：已收录的文献、已生成的 Word 终稿与「我的论文」条目都不动；
// 只影响该任务，其他论文任务的历史照旧可查。
//   opts.silent = true → 不写「已重置」提示（流程跑完自动归零时用）
// ---------------------------------------------------------------
async function resetTaskRun(tid, opts) {
  opts = opts || {};
  const t = (tid || "").trim() || tkCur();
  try {
    await post("pipeline", { action: "reset", task_id: t });
    await post("paperflow", { action: "reset", task_id: t });
    await post("guide", { action: "save", task_id: t, steps: {} });
  } catch (e) { /* 静默：单个重置失败不应阻断整页回到未开始 */ }
  // 先清本地缓存与运行期临时提示，避免切回页面时闪现旧进度
  _gdDone = {}; _gdSel = null; _plStages = []; _pfStages = {};
  clearRunHint();
  if ($("pl-review-out")) $("pl-review-out").innerHTML = "";
  // 正在看这个任务 → 立即按后端（已归零）的状态重绘；否则切回来时由 switchTab 重载
  if (_paneVisible("thesis")) {
    await bootGuide(t);
    await pfRefresh();
    plLoadState(t);
  }
  if (!opts.silent) setStatus("pl-status", "已重置该任务，可重新全流程", "ok");
  // 工作台：总览数字 + 两条链路卡同步归零
  if (_paneVisible("workbench")) bootWorkbench(true);
  else _wbLoaded = false;
}

$("pl-reset").addEventListener("click", async () => {
  const picked = (($("pl-task") || {}).value || tkCur());
  const tid = picked === "__new__" ? tkCur() : picked;
  if (!confirm("确认重置该论文任务的流程状态？（不删除已收录的文献、已生成的产物与流程实例；其他论文任务不受影响）")) return;
  await resetTaskRun(tid);
  await loadTasks(); tkSyncSelects(tid);
});

// ---------------- 论文精读 ----------------
document.querySelectorAll("button[data-dg]").forEach(b => b.addEventListener("click", async () => {
  const text = $("dg-text").value.trim();
  if (text.length < 100) { setStatus("dg-status", "请先粘贴论文全文/章节/摘要（至少 100 字）", "err"); return; }
  setStatus("dg-status", "AI 精读中（最长 90 秒）…");
  const r = await post("digest", { kind: b.dataset.dg, text });
  if (!r.ok) { setStatus("dg-status", r.error || "精读失败", "err"); return; }
  $("dg-out").classList.remove("hidden");
  $("dg-md").innerHTML = renderMarkdown(r.reply);
  setStatus("dg-status", "完成：" + r.kind_zh, "ok");
}));
$("dg-copy").addEventListener("click", async () => {
  try { await navigator.clipboard.writeText($("dg-md").innerText); flash("已复制到剪贴板"); }
  catch (e) { flash("复制失败，请手动选择文本复制"); }
});

// 查看全流程运行记录（方向 → 调研 → 精读 → 问询定题），在文献检索/论文精读页展示
// 支持按「论文任务」查看：默认当前任务，可下拉切到任意历史论文（各自独立的调研/精读记录）
async function showPipelineRecords(statusEl, outEl, mdEl, taskSel) {
  setStatus(statusEl, "加载运行记录…");
  const tid = (taskSel && $(taskSel) && $(taskSel).value) || "";
  const r = await post("pipeline", { action: "records", task_id: tid });
  if (!r || !r.ok) { setStatus(statusEl, (r && r.error) || "加载失败", "err"); return; }
  const box = $(outEl), md = $(mdEl);
  if (box) box.classList.remove("hidden");
  if (md) md.innerHTML = renderMarkdown(r.records_md || "");
  const t = r.task || {};
  setStatus(statusEl, r.records_md && r.records_md.indexOf("还没有选题链路") < 0
    ? "已显示运行记录：" + ((t.title || "当前任务")).slice(0, 28) : "暂无记录（可到论文创作页开始全流程）", "ok");
}
$("dg-record").addEventListener("click", () => showPipelineRecords("dg-record-status", "dg-record-out", "dg-record-md", "dg-record-task"));
if ($("dg-record-task")) $("dg-record-task").addEventListener("change", () =>
  showPipelineRecords("dg-record-status", "dg-record-out", "dg-record-md", "dg-record-task"));
if ($("s-record")) $("s-record").addEventListener("click", () =>
  showPipelineRecords("s-record-status", "s-record-out", "s-record-md", "s-record-task"));
if ($("s-record-task")) $("s-record-task").addEventListener("change", () =>
  showPipelineRecords("s-record-status", "s-record-out", "s-record-md", "s-record-task"));

// ---------------- 算法生成 / 校验 / 自动训练设计（实验页） ----------------
let _agLast = "", _tpLast = "";
$("ag-gen").addEventListener("click", async () => {
  setStatus("ag-status", "AI 生成中（最长 90 秒）…");
  const r = await post("algo", { action: "gen", kind: $("ag-kind").value, desc: $("ag-desc").value });
  if (!r.ok) { setStatus("ag-status", r.error || "生成失败", "err"); return; }
  _agLast = r.reply || "";
  $("ag-out").classList.remove("hidden");
  $("ag-md").innerHTML = renderMarkdown(_agLast);
  setStatus("ag-status", "已生成：" + r.kind_zh, "ok");
});
$("ag-save").addEventListener("click", async () => {
  if (!_agLast) { setStatus("ag-status", "先点「生成」再保存", "err"); return; }
  const r = await post("write", { action: "save", kind: "algo", title: "算法·" + ($("ag-desc").value.trim().slice(0, 24) || "未命名"), content: _agLast });
  setStatus("ag-status", r.ok ? "已存入草稿库" : (r.error || "保存失败"), r.ok ? "ok" : "err");
});
$("alc-run").addEventListener("click", async () => {
  setStatus("alc-status", "校验中…");
  const r = await post("algo", { action: "check", code: $("alc-code").value, ai: $("alc-ai").checked });
  if (!r.ok) { setStatus("alc-status", r.error || "校验失败", "err"); return; }
  $("alc-rout").classList.remove("hidden");
  $("alc-rmd").innerHTML = renderMarkdown(r.markdown);
  setStatus("alc-status", r.level === "fail" ? "发现语法错误" : "静态检查完成", r.level === "fail" ? "err" : "ok");
});
$("tp-run").addEventListener("click", async () => {
  setStatus("tp-status", "AI 设计训练方案中（最长 90 秒）…");
  const r = await post("algo", { action: "gen", kind: "train_plan", desc: $("tp-text").value });
  if (!r.ok) { setStatus("tp-status", r.error || "生成失败", "err"); return; }
  _tpLast = r.reply || "";
  $("tp-out").classList.remove("hidden");
  $("tp-md").innerHTML = renderMarkdown(_tpLast);
  setStatus("tp-status", "训练方案已生成", "ok");
});
$("tp-save").addEventListener("click", async () => {
  if (!_tpLast) { setStatus("tp-status", "先点「生成训练方案」再保存", "err"); return; }
  const r = await post("write", { action: "save", kind: "trainplan", title: "训练方案·" + ($("tp-text").value.trim().slice(0, 24) || "未命名"), content: _tpLast });
  setStatus("tp-status", r.ok ? "已存入草稿库" : (r.error || "保存失败"), r.ok ? "ok" : "err");
});

// ---------------- 开题报告 → 论文初稿流水线 ----------------
let _apLast = "";
$("ap-run").addEventListener("click", async () => {
  const btn = $("ap-run");
  const proposal = $("ap-text").value.trim();
  if (proposal.length < 200) { setStatus("ap-status", "请先粘贴开题报告全文（至少 200 字符）", "err"); return; }
  btn.disabled = true; $("ap-save").disabled = true;
  const lang = $("ap-lang").value, journal = $("ap-journal").value.trim();
  try {
    setStatus("ap-status", "第 1/4 步：设计论文大纲…");
    const o = await post("autopaper", { action: "outline", proposal, lang, journal });
    if (!o.ok) throw new Error(o.error || "大纲生成失败");
    const title = $("ap-title").value.trim() || o.title || "Paper Draft";
    let md = "# " + title + "\n\n## Abstract\n【生成中…】\n\n";
    const secs = o.sections || [];
    for (let i = 0; i < secs.length; i++) {
      setStatus("ap-status", "第 2/4 步：撰写第 " + (i + 1) + "/" + secs.length + " 节（" + secs[i].title + "）…");
      const s = await post("autopaper", { action: "section", proposal, lang, journal,
        outline: JSON.stringify(o.sections), sec_title: secs[i].title, sec_req: secs[i].req || "" });
      if (!s.ok) throw new Error("「" + secs[i].title + "」生成失败：" + (s.error || ""));
      md += "\n\n## " + secs[i].title + "\n\n" + s.text;
    }
    setStatus("ap-status", "第 3/4 步：生成摘要与关键词…");
    const ab = await post("autopaper", { action: "abstract", title, body: md, lang });
    md = md.replace("【生成中…】", ab.ok ? ab.text : "（摘要生成失败，请稍后用「润色」补写）");
    setStatus("ap-status", "第 4/4 步：完成（" + secs.length + " 节）");
    _apLast = md;
    $("ap-out").classList.remove("hidden");
    $("ap-md").innerHTML = renderMarkdown(md);
    $("ap-save").disabled = false;
  } catch (e) {
    setStatus("ap-status", "流水线中断：" + e.message, "err");
  } finally {
    btn.disabled = false;
  }
});
$("ap-save").addEventListener("click", async () => {
  if (!_apLast) return;
  const t = ($("ap-title").value.trim() || "论文初稿") + " · " + new Date().toLocaleDateString("zh-CN");
  const r = await post("write", { action: "save", kind: "paper", title: t, content: _apLast });
  setStatus("ap-status", r.ok ? "论文初稿已存入草稿库" : (r.error || "保存失败"), r.ok ? "ok" : "err");
});

// ---------------- 全流程联动：技能 / 方向链 / 文献库 / 评审台 / 数据集 / Word 导入 ----------------
function syncAccountsVisibility() {
  const isAdmin = !!(ME && ME.role === "admin");
  const grp = $("nav-admin");
  if (grp) grp.style.display = isAdmin ? "" : "none";
  document.querySelectorAll('[data-tab="accounts"]').forEach(b => {
    b.style.display = isAdmin ? "" : "none";
  });
}
async function refreshChatSelectors() {
  try {
    const m = await post("model_list", {});
    if (m.ok) {
      const sel = $("chat-model"), cur = sel.value;
      // 已保存配置：无 Key 的（openai 类）也隐藏，避免误选未配置项
      const saved = (m.models || []).filter(x => x.saved && !(x.need_key && !x.has_key));
      // 内置预设：未配 Key 的直接不显示（需求：未配 API 的预设不展示，避免误选）
      const preset = (m.models || []).filter(x => !x.saved && !(x.need_key && !x.has_key));
      const opt = x => '<option value="' + esc(x.id) + '">' + esc(x.label) +
        (x.is_current ? "　✓ 当前" : "") + '</option>';
      sel.innerHTML = '<option value="">当前配置（默认）</option>' +
        (saved.length ? '<optgroup label="已保存的配置">' + saved.map(opt).join("") + '</optgroup>' : "") +
        '<optgroup label="内置预设">' + preset.map(opt).join("") + '</optgroup>';
      if (cur) sel.value = cur;
    }
  } catch (e) {}
}


// ---- 方向链：定方向 → 文献调研 ----
async function loadDirection() {
  const r = await post("workflow", { action: "get" });
  if (r.ok && r.direction_final) $("wf-direction").value = r.direction_final;
}
$("wf-save").addEventListener("click", async () => {
  const r = await post("workflow", { action: "set_direction", direction: $("wf-direction").value });
  setStatus("wf-status", r.ok ? "方向已定稿——文献调研/雷达将以此为基准" : (r.error || "保存失败"), r.ok ? "ok" : "err");
});
$("wf-goto-search").addEventListener("click", async () => {
  let d = $("wf-direction").value.trim();
  if (!d) { const r = await post("workflow", { action: "get" }); d = r.direction_final || ""; }
  if (!d) { flash("请先填写并保存最终研究方向"); return; }
  $("s-query").value = d;
  switchTab("search");
  ACT.search();
});
$("wf-socratic").addEventListener("click", async () => {
  setStatus("wf-status", "苏格拉底追问中…");
  const input = "我的方向：" + $("wf-direction").value + "\n画像补充：" +
    PE_KEYS.map(k => ( $("pe-" + k) ? $("pe-" + k).value : "")).filter(Boolean).join("；");
  const r = await post("skills", { action: "run", skill: "socratic_idea", input });
  if (r.ok) { $("wf-out").classList.remove("hidden"); $("wf-md").innerHTML = renderMarkdown(r.reply); setStatus("wf-status", "追问已生成——回答这些问题后再回来改方向", "ok"); }
  else setStatus("wf-status", r.error || "失败", "err");
});

// ---- 检索 → 收录到文献库 ----
let _collectPage = 0;
const _PAGE_SIZE = 50;
async function renderCollect() {
  const recs = window._lastRecords || [];
  if (!recs.length) { $("s-collect").classList.add("hidden"); return; }
  $("s-collect").classList.remove("hidden");
  const r = await post("reffolder", { action: "list" });
  const fs = r.ok ? (r.folders || []) : [];
  $("rf-sel-quick").innerHTML = '<option value="">— 选择文件夹 —</option>' +
    fs.map(f => '<option value="' + f.id + '">' + esc(f.name) + "（" + (f.papers || []).length + " 篇）</option>").join("");
  const total = recs.length;
  const maxPage = Math.max(0, Math.ceil(total / _PAGE_SIZE) - 1);
  if (_collectPage > maxPage) _collectPage = maxPage;
  const start = _collectPage * _PAGE_SIZE;
  const page = recs.slice(start, start + _PAGE_SIZE);
  const chkAll = page.every((_, i) => {
    const el = document.querySelector(".rc-ck[data-i='" + (start + i) + "']");
    return el && el.checked;
  });
  let html = '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;font-size:12px;color:var(--muted)">';
  html += '<span>' + (total <= _PAGE_SIZE
    ? '共 <b>' + total + '</b> 篇结果'
    : '第 <b>' + (start + 1) + '–' + Math.min(start + _PAGE_SIZE, total) + '</b> / 共 <b>' + total + '</b> 篇');
  if (total > _PAGE_SIZE) {
    html += ' &nbsp; <button class="run ghost" style="font-size:11px;padding:2px 8px"' + (_collectPage <= 0 ? ' disabled' : '') + ' onclick="_collectPage--;renderCollect()">◀ 上一页</button>';
    html += ' <button class="run ghost" style="font-size:11px;padding:2px 8px"' + (_collectPage >= maxPage ? ' disabled' : '') + ' onclick="_collectPage++;renderCollect()">下一页 ▶</button>';
  }
  html += '</span>';
  html += '<label style="cursor:pointer"><input type="checkbox" id="rf-collect-all" ' + (chkAll ? 'checked' : '') + '> 全选本页</label></div>';
  html += page.map((p, i) =>
    '<label style="display:block;font-size:12.5px;margin:3px 0"><input type="checkbox" class="rc-ck" data-i="' + (start + i) + '" checked> ' +
    esc((p.title || "").slice(0, 90)) + ' <span class="chat-hint">[' + esc(p.year || "—") + "·" + esc(p.source || "") + ']</span></label>').join("");
  $("rf-collect-list").innerHTML = html;
  // 全选/取消全选
  const allCk = document.getElementById("rf-collect-all");
  if (allCk) allCk.addEventListener("change", () => {
    document.querySelectorAll(".rc-ck").forEach(c => c.checked = allCk.checked);
  });
}
$("rf-collect").addEventListener("click", async () => {
  const recs = window._lastRecords || [];
  const picked = [];
  document.querySelectorAll(".rc-ck:checked").forEach(ck => {
    const p = recs[+ck.dataset.i];
    if (p) picked.push({ title: p.title, year: p.year, venue: p.venue || p.source,
      abstract: p.abstract || p.summary || "", link: p.link || p.url || "", source: p.source || "" });
  });
  if (!picked.length) { setStatus("rf-collect-status", "请先勾选文献", "err"); return; }
  let rid = $("rf-sel-quick").value;
  const newName = $("rf-new-quick").value.trim();
  if (!rid && newName) { const c = await post("reffolder", { action: "create", name: newName }); if (c.ok) { rid = (c.folders[0] || {}).id; loadFolders(); } }
  if (!rid) { setStatus("rf-collect-status", "请选择或新建一个文件夹", "err"); return; }
  const r = await post("reffolder", { action: "add_papers", id: rid, papers: picked });
  setStatus("rf-collect-status", r.ok ? "已收录 " + r.added + " 篇 →「文献库」" : (r.error || "收录失败"), r.ok ? "ok" : "err");
});
$("s-use-direction").addEventListener("click", async () => {
  const r = await post("workflow", { action: "get" });
  if (!r.direction_final) { setStatus("s-status", "还没有定稿方向——先去「科研画像」确认", "warn"); return; }
  $("s-query").value = r.direction_final; ACT.search();
});
$("s-strategy").addEventListener("click", async () => {
  setStatus("s-status", "生成调研策略…");
  let q = $("s-query").value.trim();
  // 搜索框为空或过短时，自动使用科研画像的最终方向作为输入
  if (!q || q.length < 10) {
    const wr = await post("workflow", { action: "get" });
    if (wr.direction_final) { q = wr.direction_final; setStatus("s-status", "生成调研策略（使用画像方向）…"); }
    else { setStatus("s-status", "请先在检索框输入≥10字的检索式，或先去「科研画像」确认方向", "err"); return; }
  }
  const r = await post("skills", { action: "run", skill: "lit_strategy", input: q });
  if (r.ok) { $("s-strat-out").classList.remove("hidden"); $("s-strat-md").innerHTML = renderMarkdown(r.reply); setStatus("s-status", "策略已生成", "ok"); }
  else setStatus("s-status", r.error || "失败", "err");
});

// ---- 文献库 ----
let _rfCache = [], _rfCur = null, _rfAnaOpen = null;
async function loadFolders() {
  const r = await post("reffolder", { action: "list" });
  if (!r.ok) return;
  _rfCache = r.folders || [];
  $("rf-sel").innerHTML = !_rfCache.length ? '<option value="">（还没有文件夹）</option>' :
    _rfCache.map(f => '<option value="' + f.id + '">' + esc(f.name) + "（" + (f.papers || []).length + " 篇）</option>").join("");
  if (_rfCur && _rfCache.some(f => f.id === _rfCur)) $("rf-sel").value = _rfCur;
  renderFolder();
}
function curFolder() { return _rfCache.find(f => f.id === $("rf-sel").value) || null; }
function renderFolder() {
  _rfCur = $("rf-sel").value || null;
  const f = curFolder();
  const box = $("rf-papers");
  if (!f) { box.innerHTML = '<p class="chat-hint">还没有文件夹。先创建，然后去「文献检索」勾选收录。</p>';
    $("rf-ana-card").classList.add("hidden"); return; }
  const kw = ($("rf-filter").value || "").toLowerCase();
  const ps = (f.papers || []).map((p, i) => Object.assign({ _i: i }, p))
    .filter(p => !kw || (p.title + " " + p.year + " " + p.venue).toLowerCase().includes(kw));
  box.innerHTML = !ps.length ? '<p class="chat-hint">该文件夹暂无（匹配的）文献。</p>' :
    '<table class="tbl"><tr><th>#</th><th>标题（点击查看）</th><th>年份</th><th>来源</th><th>精读</th><th></th></tr>' +
    ps.map(p => '<tr><td>' + (p._i + 1) + '</td>' +
      '<td><a href="#" class="rf-view" data-i="' + p._i + '" style="color:var(--accent)">' + esc(p.title.slice(0, 70)) + '</a></td>' +
      '<td>' + esc(p.year || "—") + '</td><td>' + esc(p.venue || p.source || "—") + '</td>' +
      '<td>' + ((f.analyses || {})[p.title] ? "✓" : "—") + '</td>' +
      '<td><button class="btn-mini danger" data-del="' + p._i + '">移除</button></td></tr>').join("") +
    '</table>';
}
$("rf-sel").addEventListener("change", renderFolder);
$("rf-filter").addEventListener("input", renderFolder);
$("rf-papers").addEventListener("click", (ev) => {
  const del = ev.target.closest("button[data-del]");
  if (del) {
    const f = curFolder();
    if (f && confirm("从文件夹移除这篇文献？")) {
      post("reffolder", { action: "remove_paper", id: f.id, idx: +del.dataset.del }).then(() => loadFolders());
    }
    return;
  }
  const a = ev.target.closest("a.rf-view");
  if (a) {
    const f = curFolder(); const p = f.papers[+a.dataset.i];
    _rfAnaOpen = (_rfAnaOpen === p.title) ? null : p.title;
    renderAnaTable();
  }
});
$("rf-create").addEventListener("click", async () => {
  const r = await post("reffolder", { action: "create", name: $("rf-name").value });
  setStatus("rf-status", r.ok ? "已创建" : (r.error || "失败"), r.ok ? "ok" : "err");
  if (r.ok) { $("rf-name").value = ""; loadFolders(); }
});
$("rf-refresh").addEventListener("click", loadFolders);
$("rf-del").addEventListener("click", async () => {
  const f = curFolder();
  if (!f) return;
  if (!confirm("确认删除文件夹「" + f.name + "」及其全部收录？")) return;
  await post("reffolder", { action: "remove", id: f.id });
  _rfCur = null; loadFolders();
});
// ---- 自动补齐文献摘要（走后端，避免浏览器 CORS 限制） ----
const _absCache = {};  // title → abstract (内存缓存，本次会话有效)
async function fetchAbstract(title, link) {
  if (_absCache[title] !== undefined) return _absCache[title];
  try {
    const r = await post("reffolder", { action: "fetch_abstract", title, link: link || "" });
    const abs = (r && r.ok && r.abstract) ? r.abstract : "";
    _absCache[title] = abs;
    return abs;
  } catch (e) { return ""; }
}

function renderAnaTable() {
  const f = curFolder();
  if (!f) return;
  const an = f.analyses || {};
  const titles = Object.keys(an);
  $("rf-ana-card").classList.remove("hidden");
  $("rf-ana").innerHTML = !titles.length
    ? '<p class="chat-hint">还没有精读分析。点上方「批量生成精读分析」。</p>'
    : '<table class="tbl"><tr><th>文献</th><th>分析</th><th></th></tr>' +
      titles.map(t => '<tr><td>' + esc(t.slice(0, 60)) + '</td><td>' + esc((an[t] || "").replace(/[#*`]/g, "").slice(0, 60)) + '…</td>' +
        '<td><button class="btn-mini" data-t="' + esc(t) + '">' + (_rfAnaOpen === t ? "收起" : "查看全文") + '</button></td></tr>').join("") +
      '</table><div class="md" id="rf-ana-detail">' +
      (_rfAnaOpen && an[_rfAnaOpen] ? renderMarkdown(an[_rfAnaOpen]) : "") + '</div>';
  $("rf-ana").querySelectorAll("button[data-t]").forEach(b => b.addEventListener("click", () => {
    _rfAnaOpen = (_rfAnaOpen === b.dataset.t) ? null : b.dataset.t; renderAnaTable();
  }));
}
$("rf-digest").addEventListener("click", async () => {
  const f = curFolder();
  if (!f) { setStatus("rf-status", "先选择文件夹", "err"); return; }
  const dims = Array.from($("rf-kind").querySelectorAll("input:checked"))
    .map(o => ({ id: o.value, name: o.parentElement.textContent.trim() }));
  if (!dims.length) { setStatus("rf-status", "请至少选择一个精读维度", "err"); return; }
  const ps = f.papers || [];
  if (!ps.length) { setStatus("rf-status", "文件夹为空", "err"); return; }
  const DIM_ZH = { tech: "技术点分析", innovation: "创新点总结", gap: "空白研究分析" };
  const total = ps.length * dims.length;
  let done = 0, autoFilled = 0, stillMissing = 0;
  for (let i = 0; i < ps.length; i++) {
    const p = ps[i];
    let text = (p.title + ". " + (p.venue || "") + " " + (p.year || "") + ". " + (p.abstract || "")).trim();
    // 摘要不足时自动从外部数据源补齐
    if (text.length < 100 && p.title) {
      setStatus("rf-status", "第 " + (i + 1) + "/" + ps.length + " 篇 · 自动补齐摘要…");
      const fetched = await fetchAbstract(p.title, p.link);
      if (fetched) {
        text = (p.title + ". " + (p.venue || "") + " " + (p.year || "") + ". " + fetched).trim();
        // 回写摘要到文献记录（持久化）
        await post("reffolder", { action: "patch_paper", id: f.id, title: p.title, abstract: fetched });
        autoFilled++;
      }
    }
    if (text.length < 100) {
      stillMissing++;
      await post("reffolder", { action: "set_analysis", id: f.id, title: p.title,
        analysis: "（元数据不足：自动补齐摘要失败，且原文信息不足 100 字，无法可靠精读。请手动粘贴该文献的摘要后再试。）" });
      done += dims.length;
      continue;
    }
    let combined = "";
    for (const d of dims) {
      setStatus("rf-status", "精读第 " + (i + 1) + "/" + ps.length + " 篇 · " + DIM_ZH[d.id] + "（总进度 " + (++done) + "/" + total + "）…");
      const r = await post("digest", { kind: d.id, text });
      if (!r.ok) {
        const em = String(r.error || "");
        // 钥匙/模型类致命错误：立即中止整批，避免刷出几十行“生成失败”
        if (/401|403|API Key|未授权|无权限|模型不可用|404/.test(em)) {
          setStatus("rf-status", "已中止：模型调用失败——" + em + "（去「模型与API」检查 API Key / 模型名）", "err");
          loadFolders().then(renderAnaTable);
          return;
        }
      }
      combined += "\n\n## " + DIM_ZH[d.id] + "\n\n" + (r.ok ? r.reply : ("生成失败：" + (r.error || "")));
    }
    await post("reffolder", { action: "set_analysis", id: f.id, title: p.title, analysis: combined.trim() });
  }
  let msg = "批量精读完成：" + ps.length + " 篇 × " + dims.length + " 个维度";
  if (autoFilled) msg += "；自动补齐摘要 " + autoFilled + " 篇";
  if (stillMissing) msg += "；仍有 " + stillMissing + " 篇无摘要（可手动粘贴）";
  setStatus("rf-status", msg, "ok");
  loadFolders().then(renderAnaTable);
});
// ---- 手动补齐缺失摘要 ----
$("rf-fillabs").addEventListener("click", async () => {
  const f = curFolder();
  if (!f) { setStatus("rf-status", "先选择文件夹", "err"); return; }
  const ps = f.papers || [];
  if (!ps.length) { setStatus("rf-status", "文件夹为空", "err"); return; }
  const missing = ps.filter(p => ((p.abstract || "").trim().length < 80));
  if (!missing.length) { setStatus("rf-status", "所有文献都已有摘要（≥80 字）", "ok"); return; }
  let okN = 0, failN = 0;
  for (let i = 0; i < missing.length; i++) {
    const p = missing[i];
    setStatus("rf-status", "补齐摘要 " + (i + 1) + "/" + missing.length + "：" + (p.title || "").slice(0, 30) + "…");
    const r = await post("reffolder", { action: "fetch_abstract", title: p.title, link: p.link });
    if (r && r.ok && r.abstract) {
      const w = await post("reffolder", { action: "patch_paper", id: f.id, title: p.title, abstract: r.abstract });
      if (w && w.ok) { okN++; _absCache[p.title] = r.abstract; } else { failN++; }
    } else { failN++; }
  }
  await loadFolders(); renderFolder();
  setStatus("rf-status", "摘要补齐完成：成功 " + okN + " 篇" + (failN ? "，未找到 " + failN + " 篇（可手动粘贴）" : ""), okN ? "ok" : "warn");
});
let _rfSynLast = "";
$("rf-syn").addEventListener("click", async () => {
  const f = curFolder();
  if (!f) return;
  setStatus("rf-syn-status", "AI 综合分析中…");
  const r = await post("reffolder", { action: "synthesize", id: f.id });
  if (!r.ok) { setStatus("rf-syn-status", r.error || "失败", "err"); return; }
  _rfSynLast = r.reply;
  $("rf-syn-out").classList.remove("hidden");
  $("rf-syn-md").innerHTML = renderMarkdown(r.reply);
  setStatus("rf-syn-status", "综合完成——可送入盲审", "ok");
});
$("rf-review").addEventListener("click", async () => {
  if (!_rfSynLast) { setStatus("rf-syn-status", "请先「综合分析」再送审", "err"); return; }
  const r = await post("reviewflow", { action: "create", kind: "ai_blind",
    title: (curFolder() || {}).name || "文献综合结论", content: _rfSynLast });
  if (r.ok) { switchTab("reviewhub"); flash("已创建盲审任务，点「运行 AI 盲审」"); }
  else setStatus("rf-syn-status", r.error, "err");
});

// ---- 评审工作台 ----
let _rvCache = [], _rvMineId = null, _partnersCache = [];
async function fillPartnerSelects() {
  const r = await post("collab", { action: "list" });
  _partnersCache = (r.ok && r.partners) || [];
  const partnerOpts = _partnersCache.map(p => '<option value="' + esc(p.name) + '">' +
    esc(p.display || p.name) + '</option>').join("");
  const setSel = (id, withSelf, hint) => {
    const el = $(id);
    if (!el) return;
    const keep = el.value;
    if (!_partnersCache.length && !withSelf) { el.innerHTML = '<option value="">' + hint + '</option>'; return; }
    const selfOpt = (withSelf && ME)
      ? '<option value="' + esc(ME.name) + '">' + esc(ME.display || ME.name) + '（我）</option>' : "";
    el.innerHTML = selfOpt + partnerOpts ||
      '<option value="">' + hint + '</option>';
    if (keep) el.value = keep;
  };
  setSel("tk-assignee", true, "（还没有合作者——先去「合作对接」）");
  setSel("ex-owner", true, "（还没有合作者——先去「合作对接」）");
  setSel("pp-owner", true, "（还没有合作者——先去「合作对接」）");
  setSel("vh-reviewers", false, "（还没有合作者——先去「合作对接」）");
  setSel("pp-collab-user", false, "（暂无合作者——先去「合作对接」建立合作关系）");
}
async function loadPartnersForReview() { await fillPartnerSelects(); }
$("vh-kind").addEventListener("change", () => {
  $("vh-peer-row").style.display = $("vh-kind").value === "peer" ? "" : "none";
});
$("vh-create").addEventListener("click", async () => {
  const kind = $("vh-kind").value;
  const reviewers = kind === "peer"
    ? Array.from($("vh-reviewers").selectedOptions).map(o => o.value) : [];
  const r = await post("reviewflow", { action: "create", kind, title: $("vh-title").value,
    content: $("vh-content").value, reviewers });
  if (!r.ok) { setStatus("vh-status", r.error || "失败", "err"); return; }
  setStatus("vh-status", "已发起", "ok");
  if (kind === "ai_blind") {
    const rid = r.reviews[0].id;
    setStatus("vh-status", "三位匿名专家评审中（约 1-2 分钟）…");
    const r2 = await post("reviewflow", { action: "run_blind", id: rid });
    setStatus("vh-status", r2.ok ? "AI 盲审完成" : (r2.error || "盲审失败"), r2.ok ? "ok" : "err");
  }
  $("vh-content").value = ""; $("vh-title").value = "";
  loadReviews();
});
function renderReviewResults(r) {
  const one = (x) =>
    '<div class="md" style="border:1px solid var(--border);border-radius:8px;padding:10px;margin:8px 0">' +
    '<b>' + esc(x.reviewer) + '</b>' + (x.blind ? ' <span class="tag">盲审</span>' : '') +
    (x.verdict ? ' · <b>' + esc(x.verdict) + '</b>' : '') +
    (x.scores && Object.keys(x.scores).length ? '<br>' + Object.entries(x.scores).map(([k, v]) => esc(k) + " " + esc(v)).join(" / ") : "") +
    '<div style="margin-top:6px">' + renderMarkdown(x.comments || "") + '</div></div>';
  if (r.rounds && r.rounds.length) {
    return r.rounds.map(rd =>
      '<div style="margin:10px 0 4px"><b>第 ' + rd.round + ' 轮</b>' +
      (rd.note ? ' <span class="tag">修改说明：' + esc(rd.note.slice(0, 60)) + (rd.note.length > 60 ? "…" : "") + '</span>' : '') +
      ' <span class="chat-hint">' + esc(rd.ts) + '</span></div>' +
      (rd.results || []).map(one).join("")).join("");
  }
  return (r.results || []).map(one).join("") || '<p class="chat-hint">尚无评审结果</p>';
}
async function loadReviews() {
  const r = await post("reviewflow", { action: "list" });
  if (!r.ok) return;
  _rvCache = r.reviews || [];
  $("vh-list").innerHTML = !_rvCache.length ? '<p class="chat-hint">暂无评审。</p>' :
    _rvCache.map(v => '<div style="border:1px solid var(--border);border-radius:10px;padding:12px;margin:10px 0">' +
      '<b>' + esc(v.title) + '</b> <span class="tag">' + (v.kind === "ai_blind" ? "AI 盲审" : "协作者审核") + '</span> ' +
      '<span class="tag">' + esc(v.status) + '</span> <span class="chat-hint">' + esc(v.ts) + '</span>' +
      '<div style="margin:6px 0">' + esc(v.content.slice(0, 120)) + '…</div>' +
      (v.kind === "ai_blind" && v.status === "pending"
        ? '<button class="btn-mini" data-blind="' + v.id + '">运行 AI 盲审</button> '
        : "") +
      (v.kind === "ai_blind" && v.status === "done"
        ? '<button class="btn-mini" data-blind2="' + v.id + '">下一轮盲审（附修改说明）</button> ' +
          (v.rounds && v.rounds.length > 1 ? '<span class="tag">已迭代 ' + v.rounds.length + ' 轮</span>' : "")
        : "") +
      '<button class="btn-mini" data-show="' + v.id + '">查看评审意见</button>' +
      '<div id="vhres-' + v.id + '" class="hidden">' + renderReviewResults(v) + '</div></div>').join("");
  $("vh-list").querySelectorAll("button[data-blind]").forEach(b => b.addEventListener("click", async () => {
    b.disabled = true; b.textContent = "盲审中…";
    const r2 = await post("reviewflow", { action: "run_blind", id: b.dataset.blind });
    if (r2.ok) { flash("盲审完成"); loadReviews(); } else flash(r2.error || "失败");
  }));
  $("vh-list").querySelectorAll("button[data-blind2]").forEach(b => b.addEventListener("click", async () => {
    const note = prompt("填写本轮修改说明（匿名送审给三位专家；可留空直接重审）：");
    if (note === null) return;
    b.disabled = true; b.textContent = "盲审中…";
    const r2 = await post("reviewflow", { action: "run_blind", id: b.dataset.blind2, note: note || "" });
    if (r2.ok) { flash("第 " + (r2.round || "?") + " 轮盲审完成"); loadReviews(); } else flash(r2.error || "失败");
  }));
  $("vh-list").querySelectorAll("button[data-show]").forEach(b => b.addEventListener("click", () => {
    const d = $("vhres-" + b.dataset.show);
    d.classList.toggle("hidden");
  }));
}
async function loadMine() {
  const r = await post("reviewflow", { action: "mine" });
  const mine = r.ok ? (r.mine || []) : [];
  $("vh-mine").innerHTML = !mine.length ? '<p class="chat-hint">暂无待你审核的任务。</p>' :
    mine.map(m => '<div style="border:1px solid var(--border);border-radius:10px;padding:10px;margin:8px 0">' +
      '<b>' + esc(m.title) + '</b> <span class="chat-hint">来自 @' + esc(m.owner) + ' · ' + esc(m.ts) + '</span>' +
      '<div style="margin:6px 0">' + esc(m.content.slice(0, 160)) + '…</div>' +
      '<button class="btn-mini" data-rid="' + m.id + '">开始评审</button></div>').join("");
  $("vh-mine").querySelectorAll("button[data-rid]").forEach(b => b.addEventListener("click", () => {
    _rvMineId = b.dataset.rid;
    $("vh-submit-card").classList.remove("hidden");
    $("vh-submit-card").scrollIntoView({ behavior: "smooth" });
  }));
}
$("vh-mine-refresh").addEventListener("click", loadMine);
$("vh-refresh").addEventListener("click", loadReviews);
$("vh-submit").addEventListener("click", async () => {
  if (!_rvMineId) { setStatus("vh-submit-status", "先选择任务", "err"); return; }
  const r = await post("reviewflow", { action: "submit", id: _rvMineId,
    scores: { 创新性: $("sc-a").value, 严谨性: $("sc-b").value, 可行性: $("sc-c").value, 清晰度: $("sc-d").value },
    comments: $("vh-comments").value, verdict: $("vh-verdict").value });
  setStatus("vh-submit-status", r.ok ? "已提交，谢谢评审" : (r.error || "提交失败"), r.ok ? "ok" : "err");
  if (r.ok) { $("vh-submit-card").classList.add("hidden"); _rvMineId = null; loadMine(); }
});

// ---- 训练集检索与下载 ----
$("ds-extract").addEventListener("click", () => {
  const r = { names: [] };
  const text = $("ds-text").value;
  if (text.length < 50) { setStatus("ds-status", "先粘贴论文/开题文本", "err"); return; }
  const found = new Set();
  (text.match(/\b[A-Z][A-Za-z0-9]*-\d{4}\b/g) || []).forEach(x => found.add(x));
  ["UAVIDS", "CICIDS", "NSL-KDD", "CIC-IDS", "AWID", "TON_IoT"].forEach(k => { if (text.toUpperCase().includes(k)) found.add(k); });
  r.names = Array.from(found).slice(0, 8);
  $("ds-query").value = r.names[0] || $("ds-query").value;
  setStatus("ds-status", "提取到：" + (r.names.join(", ") || "（未发现明显数据集名，可手动填检索词）"), r.names.length ? "ok" : "warn");
});
$("ds-search").addEventListener("click", async () => {
  const q = $("ds-query").value.trim();
  if (!q) { setStatus("ds-status", "检索词不能为空", "err"); return; }
  setStatus("ds-status", "Zenodo 检索中…");
  const r = await post("dataset", { action: "search", query: q });
  if (!r.ok) { setStatus("ds-status", r.error || "检索失败", "err"); }
  const hits = r.hits || [];
  const fb = r.fallback_links || [];
  $("ds-hits").innerHTML = (!hits.length && !fb.length) ? '<p class="chat-hint">无结果。</p>' :
    (hits.map((h, i) => '<div style="border:1px solid var(--border);border-radius:8px;padding:8px;margin:6px 0">' +
      '<b>' + esc(h.title) + '</b> <span class="tag">' + esc(h.source) + '</span>' +
      (h.doi ? ' <span class="tag">DOI:' + esc(h.doi) + '</span>' : "") +
      (h.link ? ' <a href="' + esc(h.link) + '" target="_blank" class="chat-hint">打开页面</a>' : "") +
      (h.files || []).map(f => '<div class="chat-hint">' + esc(f.name) + '（' + Math.max(1, Math.round(f.size / 1024 / 1024)) + ' MB） ' +
        '<button class="btn-mini" data-url="' + esc(f.url) + '" data-fn="' + esc(f.name || "file") + '">下载</button></div>').join("") +
      '</div>').join("") +
     fb.map(x => '<div class="chat-hint">备选入口：<a href="' + esc(x.link) + '" target="_blank">' + esc(x.title) + '</a></div>').join(""));
  $("ds-hits").querySelectorAll("button[data-url]").forEach(b => b.addEventListener("click", async () => {
    setStatus("ds-status", "下载中（大文件请耐心等待）…");
    const d = await post("dataset", { action: "download", url: b.dataset.url,
      dest: $("ds-query").value.trim() || "misc", filename: b.dataset.fn });
    setStatus("ds-status", d.ok ? "已下载到：" + d.path : (d.error || "失败"), d.ok ? "ok" : "err");
    if (d.ok) listMine();
  }));
});
async function listMine() {
  const r = await post("dataset", { action: "downloaded" });
  const ds = r.ok ? (r.downloaded || []) : [];
  $("ds-mine").innerHTML = !ds.length ? '<p class="chat-hint">本地还没有已下载数据集。</p>' :
    '<table class="tbl"><tr><th>数据集</th><th>文件</th><th>大小</th></tr>' +
    ds.map(d => '<tr><td>' + esc(d.name) + '</td><td>' + d.files.map(f => esc(f[0])).join("<br>") +
      '</td><td>' + d.files.map(f => (f[1] / 1024 / 1024).toFixed(1) + " MB").join("<br>") + '</td></tr>').join("") + '</table>';
}
$("ds-mine-btn").addEventListener("click", listMine);
async function loadTpPapers() {
  const r = await post("mypaper", { action: "list" });
  if (!r.ok) return;
  $("tp-paper").innerHTML = '<option value="">— 选择论文条目 —</option>' +
    (r.papers || []).map(p => '<option value="' + p.id + '">' + esc(p.title) + (p.file_name ? " 📄" : "") + '</option>').join("");
}
$("tp-loadpaper").addEventListener("click", async () => {
  const id = $("tp-paper").value;
  if (!id) { setStatus("tp-status", "先选择论文条目", "err"); return; }
  setStatus("tp-status", "载入论文文本…");
  const r = await post("mypaper", { action: "get_text", id });
  if (!r.ok) { setStatus("tp-status", r.error || "载入失败", "err"); return; }
  $("tp-text").value = ("【来自我的论文：" + ($("tp-paper").selectedOptions[0].text) + "】\n\n" + (r.text || "")).trim();
  setStatus("tp-status", "已载入 " + (r.text || "").length + " 字，点「生成训练方案」", "ok");
});
$("tp-upload").addEventListener("click", () => {
  const f = $("tp-file").files[0];
  if (!f) { setStatus("tp-status", "先选择 .docx 文件", "err"); return; }
  const reader = new FileReader();
  reader.onload = async () => {
    setStatus("tp-status", "上传解析中…");
    const r = await post("mypaper", { action: "upload_word", data_b64: reader.result.split(",")[1],
      title: f.name.replace(/\.docx$/i, ""), ptype: "期刊论文" });
    if (!r.ok) { setStatus("tp-status", r.error || "导入失败", "err"); return; }
    setStatus("tp-status", "已导入并载入文本", "ok");
    await loadTpPapers();
    const nid = (r.papers || [])[0] && r.papers[0].id;
    if (nid) { $("tp-paper").value = nid; $("tp-loadpaper").click(); }
  };
  reader.readAsDataURL(f);
});
$("ds-to-tp").addEventListener("click", () => {
  const info = "【数据集信息】检索词：" + $("ds-query").value + "；已下载数据见「查看已下载数据集」。请据此设计训练方案。";
  $("tp-text").value = ($("tp-text").value + "\n\n" + info).trim();
  $("tp-text").scrollIntoView({ behavior: "smooth" });
  flash("已带入 AI 训练设计");
});

// ---- 我的论文 Word 导入 ----
$("mp-import").addEventListener("click", () => {
  const f = $("mp-file").files[0];
  if (!f) { setStatus("mp-status-box", "先选择 .docx 文件", "err"); return; }
  const reader = new FileReader();
  reader.onload = async () => {
    const b64 = reader.result.split(",")[1];
    setStatus("mp-status-box", "导入中…");
    const r = await post("mypaper", { action: "upload_word", data_b64: b64,
      title: f.name.replace(/\.docx$/i, ""), ptype: "期刊论文" });
    setStatus("mp-status-box", r.ok ? "已建档：" + (r.note || "") : (r.error || "导入失败"), r.ok ? "ok" : "err");
    if (r.ok) { _mpCache = r.papers; renderMyPapers(); }
  };
  reader.readAsDataURL(f);
});

// ---- 写作/出图页技能（勾选式多选运行） ----
$("wr-skill-run").addEventListener("click", async () => {
  const jobs = [];
  if ($("wr-sk-cs") && $("wr-sk-cs").checked)
    jobs.push({ skill: "cs_writing", name: "CS/AI 分学科写作检查",
      input: ($("wr-extra").value || $("wr-points").value || "").trim() });
  if ($("wr-sk-slides") && $("wr-sk-slides").checked)
    jobs.push({ skill: "html_slides", name: "生成 HTML 汇报幻灯",
      input: (_apLast || $("wr-extra").value || "").trim() });
  if (!jobs.length) { setStatus("wr-status", "请先勾选至少一个技能", "err"); return; }
  let md = "", skip = 0;
  for (let i = 0; i < jobs.length; i++) {
    if (!jobs[i].input) {
      md += "\n\n## " + jobs[i].name + "\n\n> 跳过：缺少输入内容（素材/要点，或先跑开题成文）";
      skip++; continue;
    }
    setStatus("wr-status", "运行技能 " + (i + 1) + "/" + jobs.length + "：" + jobs[i].name + "…");
    const r = await post("skills", { action: "run", skill: jobs[i].skill, input: jobs[i].input });
    if (r.ok) md += "\n\n## " + jobs[i].name + "\n\n" + r.reply;
    else { md += "\n\n## " + jobs[i].name + "\n\n> 失败：" + (r.error || ""); skip++; }
  }
  $("wr-out").classList.remove("hidden");
  $("wr-md").innerHTML = renderMarkdown(md.trim());
  setStatus("wr-status", skip ? ("完成（" + skip + " 个跳过/失败）") : "全部完成", skip ? "warn" : "ok");
});
$("pl-redline").addEventListener("click", async () => {
  const d = prompt("描述你论文图的做法（例如：用 matplotlib 画的 F1 曲线 / AI 生成了 workflow 图再手动描）：");
  if (!d) return;
  setStatus("pl-redline-status", "红线检查中…");
  const r = await post("skills", { action: "run", skill: "figure_redline", input: d });
  if (r.ok) { $("pl-redline-out").classList.remove("hidden"); $("pl-redline-md").innerHTML = renderMarkdown(r.reply); setStatus("pl-redline-status", "完成", "ok"); }
  else setStatus("pl-redline-status", r.error, "err");
});

// ---------------- 顶栏标签 / 手风琴状态 ----------------
let _openedTabs = [], _curTab = null;
function renderTopTabs() {
  const box = $("top-tabs");
  if (!box) return;
  box.innerHTML = _openedTabs.map(t =>
    '<span class="top-tab' + (t === _curTab ? " active" : "") + '" data-t="' + t + '">' +
    esc((TITLES[t] || ["?"])[0]) +
    '<span class="tab-x" data-x="' + t + '" title="关闭">✕</span></span>').join("");
  box.querySelectorAll(".top-tab").forEach(el => {
    el.addEventListener("click", (ev) => {
      if (ev.target.classList.contains("tab-x")) return;
      switchTab(el.dataset.t);
    });
    const x = el.querySelector(".tab-x");
    if (x) x.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const t = x.dataset.x;
      _openedTabs = _openedTabs.filter(x2 => x2 !== t);
      if (_curTab === t) { const nxt = _openedTabs[_openedTabs.length - 1] || "chat"; switchTab(nxt); }
      renderTopTabs();
    });
  });
}

// ---------------- 个人信息（设置页） ----------------
function loadSelfInfo() {
  if (!ME) return;
  $("pi-name").value = ME.name || "";
  $("pi-display").value = ME.display || "";
  $("pi-email").value = ME.email || "";
}
$("pi-save").addEventListener("click", async () => {
  const r = await post("auth", { action: "self_update",
    display: $("pi-display").value, email: $("pi-email").value });
  setStatus("pi-status", r.ok ? "已保存" : (r.error || "保存失败"), r.ok ? "ok" : "err");
  if (r.ok) { ME = Object.assign(ME || {}, r.user); renderUserbar(); }
});
$("api-parse").addEventListener("click", () => {
  const t = $("api-paste").value || "";
  if (t.trim().length < 8) { setStatus("api-parse-status", "请先粘贴 API 信息", "err"); return; }
  let url = "", key = "", model = "";
  const urls = (t.match(/https?:\/\/[^\s"'\u4e00-\u9fff，。；、（）()]+/g) || []);
  url = (urls.filter(u => /\/v\d/i.test(u))[0] || urls[0] || "").replace(/[，。；】」]+$/, "");
  const km = t.match(/(?:api[\s_-]?key|密钥|令牌|key)\s*[:=：]\s*["']?([A-Za-z0-9_\-]{16,})/i)
          || t.match(/\b(sk-[A-Za-z0-9_\-]{8,})\b/);
  if (km) key = km[1];
  const mm = t.match(/(?:["']?model["']?|模型)\s*[:=：]\s*["']?([A-Za-z0-9._\-\/]+)/i);
  if (mm) model = mm[1];
  if (!model) {
    const known = t.match(/\b(hunyuan-turbos-latest|hunyuan-[\w\.\-]+|deepseek-[\w\.\-]+|qwen[\w\.\-]*|gpt-[\w\.\-]+|glm-[\w\.\-]+|claude-[\w\.\-]+|llama[\w\.\-]*)\b/i);
    if (known) model = known[1];
  }
  if (!url && !key && !model) { setStatus("api-parse-status", "没有识别到 API 信息（端点/Key/模型名）。请检查粘贴内容格式。", "err"); return; }
  if (url) $("ms-url").value = url;
  if (key) $("ms-key").value = key;
  if (model) $("ms-model").value = model;
  const got = [url && "端点 ✓", key && "Key ✓", model && "模型 ✓"].filter(Boolean).join("、");
  setStatus("api-parse-status", "已识别并填入：" + got + "。请核对「模型设置」无误后点「保存配置」。", "ok");
});
$("pi-pwd").addEventListener("click", async () => {
  const np = $("pi-new").value;
  if (!np || np.length < 6) { setStatus("pi-pwd-status", "新密码至少 6 位", "err"); return; }
  const r = await post("auth", { action: "self_update",
    old_password: $("pi-old").value, new_password: np });
  setStatus("pi-pwd-status", r.ok ? "密码已修改" : (r.error || "修改失败"), r.ok ? "ok" : "err");
  if (r.ok) { $("pi-old").value = ""; $("pi-new").value = ""; }
});

// ---------------- 技能中心（多选运行 + 上传自定义技能） ----------------
async function loadSkillCenter() {
  const r = await post("skills", {});
  if (!r.ok) return;
  const list = r.skills || [];
  $("sk-multi").innerHTML = list.map(x =>
    '<option value="' + esc(x.id) + '">' + esc(x.name) + (x.custom ? "（自定义·" + esc(x.by) + "）" : "") + '</option>').join("");
}
$("sk-refresh").addEventListener("click", loadSkillCenter);
$("sk-export").addEventListener("click", async () => {
  const picks = Array.from($("sk-multi").selectedOptions).map(o => o.value);
  if (!picks.length) { setStatus("sk-exp-status", "请先在「技能管理」列表中选中要导出的技能（Ctrl/Shift 多选）", "err"); return; }
  setStatus("sk-exp-status", "打包中…");
  const r = await post("skills", { action: "export", ids: picks });
  if (!r.ok) { setStatus("sk-exp-status", r.error || "导出失败", "err"); return; }
  const bin = atob(r.zip_b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  const blob = new Blob([bytes], { type: "application/zip" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = r.filename || "dawn_skills.zip";
  a.click();
  URL.revokeObjectURL(a.href);
  setStatus("sk-exp-status", "已导出 " + r.count + " 个技能 → " + (r.filename || ""), "ok");
});
$("sk-del").addEventListener("click", async () => {
  const picks = Array.from($("sk-multi").selectedOptions).map(o => ({ id: o.value, text: o.text }));
  if (!picks.length) { setStatus("sk-status", "请先选中要删除的自定义技能", "err"); return; }
  let n = 0;
  for (const pk of picks) {
    const r = await post("skills", { action: "remove", id: pk.id });
    if (r.ok) n++;
  }
  setStatus("sk-status", "已删除 " + n + " 个自定义技能", "ok");
  loadSkillCenter();
});
$("sk-file").addEventListener("change", () => {
  const f = $("sk-file").files[0];
  if (!f) return;
  const reader = new FileReader();
  reader.onload = async () => {
    setStatus("sk-up-status", "上传解析中…");
    const r = await post("skills", { action: "upload", data_b64: reader.result.split(",")[1],
      filename: f.name, name: $("sk-name").value.trim() });
    setStatus("sk-up-status", r.ok ? "技能已上传：" + (r.id || "") : (r.error || "上传失败"), r.ok ? "ok" : "err");
    if (r.ok) { $("sk-name").value = ""; $("sk-file").value = ""; loadSkillCenter(); }
  };
  reader.readAsDataURL(f);
});

// ---------------- 论文格式检查 ----------------
async function loadFtPapers() {
  const r = await post("mypaper", { action: "list" });
  if (!r.ok) return;
  const opts = '<option value="">— 选择已导入 Word 的条目 —</option>' +
    (r.papers || []).map(p => '<option value="' + p.id + '">' + esc(p.title) + (p.file_name ? " 📄" : "") + '</option>').join("");
  const el = $("ft-paper"); if (el) el.innerHTML = opts;
}
async function loadFtTemplate() {
  const t = $("ft-type") ? $("ft-type").value : "thesis";
  const r = await post("format", { action: "template_get", ptype: t });
  if (r.ok) {
    $("ft-template").value = (r.items || []).join("\n");
    setStatus("ft-t-status", r.default ? "当前为内置标准结构（可自定义覆盖）" : "已加载你的自定义模板", r.default ? "" : "ok");
  }
}
$("ft-type").addEventListener("change", loadFtTemplate);
$("ft-t-load").addEventListener("click", loadFtTemplate);
$("ft-t-save").addEventListener("click", async () => {
  const r = await post("format", { action: "template_save",
    ptype: $("ft-type").value, text: $("ft-template").value });
  setStatus("ft-t-status", r.ok ? "模板已保存（" + r.count + " 项）" : (r.error || "保存失败"), r.ok ? "ok" : "err");
});
$("ft-loadpaper").addEventListener("click", async () => {
  const id = $("ft-paper").value;
  if (!id) { setStatus("ft-status", "先选择论文条目", "err"); return; }
  setStatus("ft-status", "载入论文文本…");
  const r = await post("mypaper", { action: "get_text", id });
  if (!r.ok) { setStatus("ft-status", r.error || "载入失败（该条目需先在「我的论文」导入 Word）", "err"); return; }
  $("ft-text").value = r.text || "";
  setStatus("ft-status", "已载入 " + (r.text || "").length + " 字", "ok");
});
$("ft-paper-file").addEventListener("change", () => {
  const f = $("ft-paper-file").files[0];
  if (!f) return;
  const reader = new FileReader();
  reader.onload = async () => {
    setStatus("ft-status", "解析论文中…");
    const r = await post("format", { action: "upload_doc", kind: "paper",
      data_b64: reader.result.split(",")[1], filename: f.name });
    if (!r.ok) { setStatus("ft-status", r.error || "解析失败", "err"); return; }
    $("ft-text").value = r.text || "";
    setStatus("ft-status", "已载入论文（" + r.chars + " 字），可点「运行格式检查」", "ok");
  };
  reader.readAsDataURL(f);
});
$("ft-req-file").addEventListener("change", () => {
  const f = $("ft-req-file").files[0];
  if (!f) return;
  const reader = new FileReader();
  reader.onload = async () => {
    setStatus("ft-status", "解析论文要求中…");
    const r = await post("format", { action: "upload_doc", kind: "req",
      data_b64: reader.result.split(",")[1], filename: f.name,
      ptype: $("ft-type").value });
    if (!r.ok) { setStatus("ft-status", r.error || "解析失败", "err"); return; }
    $("ft-template").value = (r.items || []).join("\n");
    setStatus("ft-status", "✅ " + (r.note || "要求已保存为模板") + "，现在可运行格式检查", "ok");
    loadFtTemplate();
  };
  reader.readAsDataURL(f);
});
$("ft-run").addEventListener("click", async () => {
  const text = $("ft-text").value.trim();
  if (text.length < 100) { setStatus("ft-status", "请粘贴论文全文或较长章节（≥100 字）", "err"); return; }
  setStatus("ft-status", "格式检查中…");
  const r = await post("format", { action: "check", text,
    ptype: $("ft-type").value, ai: $("ft-ai").checked });
  if (!r.ok) { setStatus("ft-status", r.error || "检查失败", "err"); return; }
  $("ft-out").classList.remove("hidden");
  $("ft-md").innerHTML = renderMarkdown(r.markdown || "");
  setStatus("ft-status", "完成：发现问题 " + r.problems + " 个，通过 " + r.pass + " 项" + (r.ai_md ? "（含 AI 补充）" : ""), r.problems ? "warn" : "ok");
});

// ---------------- 论文降重 ----------------
async function loadDpPapers() {
  const r = await post("mypaper", { action: "list" });
  if (!r.ok) return;
  const el = $("dp-paper"); if (!el) return;
  el.innerHTML = '<option value="">— 选择已导入 Word 的条目 —</option>' +
    (r.papers || []).map(p => '<option value="' + p.id + '">' + esc(p.title) + (p.file_name ? " 📄" : "") + '</option>').join("");
}
$("dp-load").addEventListener("click", async () => {
  const id = $("dp-paper").value;
  if (!id) { setStatus("dp-status", "先选择论文条目（需已在「我的论文」导入 Word）", "err"); return; }
  setStatus("dp-status", "载入全文…");
  const r = await post("mypaper", { action: "get_text", id });
  if (!r.ok) { setStatus("dp-status", r.error || "载入失败", "err"); return; }
  $("dp-text").value = r.text || "";
  setStatus("dp-status", "已载入 " + (r.text || "").length + " 字", "ok");
});
let _dpLast = "";
$("dp-run").addEventListener("click", async () => {
  const text = $("dp-text").value.trim();
  if (text.length < 50) { setStatus("dp-status", "待降重文本太短（≥50 字）；超长文本建议分段落处理", "err"); return; }
  if (text.length > 6000) { setStatus("dp-status", "单次建议 ≤6000 字（当前 " + text.length + "），请分段降重", "err"); return; }
  setStatus("dp-status", "降重中（AI 改写，约 1-2 分钟）…");
  const r = await post("skills", { action: "run", skill: $("dp-mode").value, input: text });
  if (!r.ok) { setStatus("dp-status", r.error || "降重失败", "err"); return; }
  _dpLast = r.reply || "";
  $("dp-out").classList.remove("hidden");
  $("dp-md").innerHTML = renderMarkdown(_dpLast);
  setStatus("dp-status", "降重完成（" + _dpLast.length + " 字）——请人工复核术语与引用后再用", "ok");
});
$("dp-save").addEventListener("click", async () => {
  if (!_dpLast) { setStatus("dp-status", "还没有降重结果", "err"); return; }
  const title = "降重改写 · " + (($("dp-paper").selectedOptions[0] || {}).text || $("dp-mode").selectedOptions[0].text) + " · " + new Date().toLocaleString();
  const r = await post("write", { action: "save", kind: "dup", title, content: _dpLast });
  setStatus("dp-status", r.ok ? "已存入草稿库（写作综述 → 草稿库可查看）" : (r.error || "保存失败"), r.ok ? "ok" : "err");
});

boot();

// ---------------- 换肤（黑白[默认] / 白蓝 / 粉樱 / 暗夜 / 青绿 / 水墨黑白） ----------------
// 注意：`mono` 是第一项＝默认主题，它的配色就是 style 里的 `:root`（首屏无需 JS 也是黑白）。
// `blue` 由 `html[data-skin="blue"]` 提供。
const SKINS = ["mono", "blue", "pink", "dark", "green", "ink"];
const SKIN_NAMES = { mono: "黑白", blue: "白蓝", pink: "粉樱", dark: "暗夜", green: "青绿", ink: "水墨黑白" };
const SKIN_DEFAULT = "mono";
function applySkin(name) {
  if (!SKINS.includes(name)) name = SKIN_DEFAULT;
  document.documentElement.setAttribute("data-skin", name);
  localStorage.setItem("ra_skin", name);
  document.querySelectorAll(".skin-btn").forEach(b => b.classList.toggle("active", b.dataset.skin === name));
}
function buildSkinSwitchers() {
  ["skins-gate", "skins-top"].forEach(id => {
    const box = $(id);
    if (!box) return;
    box.innerHTML = '<span class="lbl">主题</span>' +
      SKINS.map(s => {
        const nm = SKIN_NAMES[s] || s;
        return '<button class="skin-btn" data-skin="' + s + '" title="' + nm + (s === SKIN_DEFAULT ? "（默认）" : "") +
          '" aria-label="切换到' + nm + '主题"></button>';
      }).join("");
    box.querySelectorAll(".skin-btn").forEach(b => b.addEventListener("click", () => applySkin(b.dataset.skin)));
  });
  // 本次把默认主题从「白蓝」改为「黑白」。但浏览器 localStorage 里多半存着旧的选择（用户之前点过的），
  // 会让"改了默认"看起来没生效。用一个版本标记做**一次性归位**：清掉旧值→落到新默认，
  // 之后用户再自己选的主题照常记住（版本不变就不再干预）。
  const SKIN_V = "2";
  if (localStorage.getItem("ra_skin_v") !== SKIN_V) {
    localStorage.setItem("ra_skin_v", SKIN_V);
    localStorage.removeItem("ra_skin");
  }
  applySkin(localStorage.getItem("ra_skin") || SKIN_DEFAULT);
}
buildSkinSwitchers();


// ---------------- 协作中心（成员 / 任务板 / 论文） ----------------
const mini = (label, danger, extra) =>
  '<button class="btn-mini' + (danger ? " danger" : "") + '" data-k="' + label + '"' + (extra || "") + ">" + esc(label) + "</button>";
function bindMini(root, fnMap) {
  root.addEventListener("click", (ev) => {
    const b = ev.target.closest("button.btn-mini");
    if (!b) return;
    const fn = fnMap[b.dataset.k];
    if (fn) fn(b.dataset);
  });
}

// --- 成员 ---
async function loadMembers() {
  const r = await post("member", { action: "list" });
  if (!r.ok) return;
  const ms = r.members || [];
  $("tm-list").innerHTML = ms.length
    ? '<table class="tbl"><tr><th>姓名</th><th>角色</th><th>专长</th><th>备注</th><th></th></tr>' +
      ms.map(m =>
        "<tr><td><b>" + esc(m.name) + "</b></td><td>" + esc(m.role || "成员") + "</td><td>" +
        esc(m.skills || "") + "</td><td>" + esc(m.notes || "") + "</td><td>" +
        mini("移除", true, ' data-id="' + m.id + '"') + "</td></tr>").join("") + "</table>"
    : '<p style="color:var(--muted)">暂无成员。把小组同学加进来，任务才能指派到人。</p>';
  bindMini($("tm-list"), {
    移除: async (d) => { await post("member", { action: "remove", id: d.id }); loadMembers(); refreshTasks(); },
  });
}
$("tm-add").addEventListener("click", async () => {
  const name = $("tm-name").value.trim();
  if (!name) { alert("成员姓名不能为空"); return; }
  await post("member", { action: "add", name, role: $("tm-role").value, skills: $("tm-skills").value.trim(), notes: $("tm-note").value.trim() });
  $("tm-name").value = ""; $("tm-skills").value = ""; $("tm-note").value = "";
  loadMembers();
});

// --- 任务板 ---
const ST_ZH = { todo: "待办", doing: "进行中", review: "评审", done: "完成" };
async function refreshTasks() {
  const r = await post("task", { action: "list" });
  if (!r.ok) { return; }
  const tasks = r.tasks || [];
  const order = ["todo", "doing", "review", "done"];
  const groups = order.map(st => [st, tasks.filter(t => t.status === st)]);
  let html = "";
  for (const [st, list] of groups) {
    if (!list.length) continue;
    html += "<p><b>" + ST_ZH[st] + "</b>（" + list.length + "）</p>";
    html += '<table class="tbl"><tr><th>任务</th><th>指派</th><th>优先级</th><th>模块</th><th>操作</th></tr>';
    html += list.map(t => {
      const idAttr = ' data-id="' + t.id + '"';
      let ops = "";
      if (t.status === "todo") ops += mini("开始", false, idAttr);
      if (t.status === "doing") { ops += mini("评审", false, idAttr); ops += mini("完成", false, idAttr); }
      if (t.status === "review") ops += mini("完成", false, idAttr);
      if (t.status !== "done") ops += mini("删除", true, idAttr);
      else ops += mini("重开", false, idAttr);
      return "<tr><td>" + esc(t.title) + "</td><td>" + esc(t.assignee || "—") + "</td><td>" +
        esc(t.priority || "中") + "</td><td>" + esc(t.module || "—") + "</td><td>" + ops + "</td></tr>";
    }).join("");
    html += "</table>";
  }
  $("tk-board").innerHTML = html || '<p style="color:var(--muted)">任务板为空——把论文写作拆成任务指派下去。</p>';
  bindMini($("tk-board"), {
    开始: (d) => tkStatus(d.id, "doing"),
    评审: (d) => tkStatus(d.id, "review"),
    完成: (d) => tkStatus(d.id, "done"),
    重开: (d) => tkStatus(d.id, "todo"),
    删除: (d) => tkRemove(d.id),
  });
}
async function tkStatus(id, status) {
  if (!id) return;
  await post("task", { action: "update", id, status });
  refreshTasks();
}
async function tkRemove(id) {
  if (!id) return;
  await post("task", { action: "remove", id });
  refreshTasks();
}
$("tk-add").addEventListener("click", async () => {
  const title = $("tk-title").value.trim();
  if (!title) { setStatus("tk-status", "任务标题不能为空", "err"); return; }
  const r = await post("task", { action: "add", title, assignee: $("tk-assignee").value.trim(), priority: $("tk-priority").value, module: $("tk-module").value });
  $("tk-title").value = "";
  if (r.ok) { setStatus("tk-status", "已添加任务", "ok"); refreshTasks(); }
  else setStatus("tk-status", r.error, "err");
});

// --- 论文协作 ---
let _papers = [];
async function refreshPapers() {
  const r = await post("paper", { action: "list" });
  if (!r.ok) return;
  _papers = r.papers || [];
  const sel = $("pp-sel");
  const prev = sel.value;
  sel.innerHTML = '<option value="">— 选择论文 —</option>' +
    _papers.map(p => '<option value="' + p.id + '">' + esc(p.title) + "</option>").join("");
  if (prev && _papers.some(p => p.id === prev)) sel.value = prev;
  loadPaper();
}
async function loadPaper() {
  const pid = $("pp-sel").value;
  if (!pid) {
    $("pp-detail").innerHTML = "";
    $("pp-sec-card").style.display = "none";
    $("pp-collab-card").classList.add("hidden");
    return;
  }
  const r = await post("paper", { action: "get", id: pid });
  if (!r.ok) {
    $("pp-detail").innerHTML = '<p class="chat-hint">' + esc(r.error || "无法加载") + "</p>";
    $("pp-sec-card").style.display = "none";
    $("pp-collab-card").classList.add("hidden");
    return;
  }
  $("pp-detail").innerHTML = r.markdown ? renderMarkdown(r.markdown) : "";
  $("pp-sec-card").style.display = "";
  // 只读协作者隐藏编辑区
  const canEdit = ["creator", "edit", "admin"].includes(r.my_perm);
  $("pp-sec-card").querySelectorAll("input,textarea,button").forEach(el => el.disabled = !canEdit);
  // 协作者管理（仅创建者/管理员）
  const p = r.paper || {};
  const isOwner = ["creator", "admin"].includes(r.my_perm);
  $("pp-collab-card").classList.toggle("hidden", !isOwner);
  if (isOwner) {
    const cl = p.collaborators || [];
    $("pp-collab-list").innerHTML = !cl.length
      ? '<p class="chat-hint">暂无协作者。从用户目录选择并授予「可编辑」或「仅查看」。</p>'
      : '<table class="tbl"><tr><th>用户</th><th>权限</th><th>添加时间</th><th></th></tr>' +
        cl.map(c => '<tr><td>' + esc(c.name) + '</td><td>' + (c.perm === "edit" ? "可编辑" : "仅查看") +
          '</td><td>' + esc(c.added || "") + '</td>' +
          '<td><button class="btn-mini danger" data-cname="' + esc(c.name) + '">移除</button></td></tr>').join("") +
        '</table>';
    $("pp-collab-user").innerHTML = !_partnersCache.length
      ? '<option value="">（暂无合作者——先去「合作对接」建立合作关系）</option>'
      : _partnersCache.map(pp => '<option value="' + esc(pp.name) + '">' + esc(pp.name) +
          (pp.display && pp.display !== pp.name ? "（" + esc(pp.display) + "）" : "") + '</option>').join("");
  }
}
$("pp-collab-add").addEventListener("click", async () => {
  const pid = $("pp-sel").value;
  const cname = $("pp-collab-user").value;
  if (!pid || !cname) { setStatus("pp-collab-status", "先选择论文与用户", "err"); return; }
  const r = await post("paper", { action: "collab_add", id: pid, cname, cperm: $("pp-collab-perm").value });
  setStatus("pp-collab-status", r.ok ? "已添加，对方的「我的论文」将自动收录该项目" : (r.error || "失败"), r.ok ? "ok" : "err");
  if (r.ok) loadPaper();
});
$("pp-collab-list").addEventListener("click", async (ev) => {
  const b = ev.target.closest("button.btn-mini");
  if (!b) return;
  if (!confirm("确认移除协作者 " + b.dataset.cname + "？其「我的论文」将不再显示该项目。")) return;
  const r = await post("paper", { action: "collab_remove", id: $("pp-sel").value, cname: b.dataset.cname });
  setStatus("pp-collab-status", r.ok ? "已移除" : (r.error || "失败"), r.ok ? "ok" : "err");
  if (r.ok) loadPaper();
});
$("pp-create").addEventListener("click", async () => {
  const title = $("pp-title").value.trim();
  if (!title) { setStatus("pp-status", "论文标题不能为空", "err"); return; }
  const r = await post("paper", { action: "create", title, owner: $("pp-owner").value.trim(), target_journal: $("pp-journal").value.trim() });
  if (r.ok) { setStatus("pp-status", "已创建论文项目", "ok"); refreshPapers(); }
  else setStatus("pp-status", r.error, "err");
});
$("pp-sel").addEventListener("change", loadPaper);
$("pp-sec-save").addEventListener("click", async () => {
  const pid = $("pp-sel").value;
  if (!pid) { alert("先选择论文"); return; }
  await post("paper", { action: "section", id: pid, key: $("pp-sec-key").value.trim(), title: $("pp-sec-title").value.trim(), assignee: $("pp-sec-assignee").value.trim(), status: $("pp-sec-status").value, content: $("pp-sec-content").value });
  $("pp-sec-content").value = "";
  loadPaper();
});
$("pp-cmt-add").addEventListener("click", async () => {
  const pid = $("pp-sel").value;
  const text = $("pp-cmt-text").value.trim();
  if (!pid || !text) { alert("先选论文并填写意见"); return; }
  await post("paper", { action: "comment", id: pid, section: $("pp-cmt-section").value.trim() || "*", by: $("pp-cmt-by").value.trim() || "匿名", text });
  $("pp-cmt-text").value = "";
  loadPaper();
});

// ---------------- 实验复现（台账 / 复现 / CSV 校验） ----------------
let _exps = [];
function fillExpSel(selId) {
  const sel = $(selId);
  if (!sel) return;
  const prev = sel.value;
  sel.innerHTML = '<option value="">— 选择实验 —</option>' +
    _exps.map(e => '<option value="' + e.id + '">' + e.id + " · " + esc(e.name) + "</option>").join("");
  if (prev && _exps.some(e => e.id === prev)) sel.value = prev;
}
async function refreshExps() {
  const r = await post("experiment", { action: "list" });
  if (!r.ok) return;
  _exps = r.experiments || [];
  fillExpSel("ex-sel");
  $("lab-tables").innerHTML = renderMarkdown(r.markdown || "**实验台账**：暂无。");
}

// —— 论文实验总览：**先选论文再看实验** ——
// 以前这里一进页面就 `paperflow/status`（不给 task_id → 取"当前任务"）把整段实验铺开：
//   ① 没跑过实验时是一句空话，跑过之后又突然冒出一大段，排版很跳；
//   ② "当前任务"是**全局指针**，用户在论文创作页切了任务，这里会跟着变，且看不出是哪篇。
// 现在改为：选择器只列「有实验数据」的论文任务，选谁看谁；未选择时只给一句引导。
let _labExpItems = [];
async function loadLabPfExp(force) {
  const box = $("lab-pf-exp"), sel = $("lab-exp-task"), btn = $("lab-import-exp");
  if (!box || !sel) return;
  // 1) 拉论文清单（首次进入；或每次进页签 force=true 重拉，跑完新实验后列表不会漏）
  if (force || !_labExpItems.length) {
    const r = await post("paperflow", { action: "exp_list" });
    _labExpItems = (r && r.items) || [];
    const keep = sel.value || "";
    sel.innerHTML = '<option value="">— 请选择论文 —</option>' + _labExpItems.map(it =>
      '<option value="' + esc(it.task_id) + '">' + esc(it.title) +
      (it.is_current ? "（当前论文）" : "") +
      (it.metrics ? "（" + it.metrics + " 项指标" : "") +
      (it.figures ? " · " + it.figures + " 图" : "") +
      (it.has_results ? "" : " · 无结果") +
      (it.metrics || it.figures ? "）" : "") + '</option>').join("");
    sel.value = _labExpItems.some(x => x.task_id === keep) ? keep : "";
  }
  if (btn) { btn.classList.add("hidden"); btn.onclick = null; }
  setStatus("lab-exp-status", "");
  // 2) 没有可选论文 / 还没选 → 只给引导，不渲染任何实验内容
  if (!_labExpItems.length) {
    box.innerHTML = '<p class="chat-hint">还没有跑过实验的论文。到「论文创作」启动一次含实验的全流程后，这里就能选那篇论文，回看它的实验设计与真实结果。</p>';
    return;
  }
  const tid = sel.value;
  if (!tid) {
    box.innerHTML = '<p class="chat-hint">请在上方选择一篇论文：这里会展示它当时怎么做这个实验——数据怎么造、模型怎么搭、对照了哪些基线、结果如何，并可把结果一键登记到下方实验台账。</p>';
    return;
  }
  // 3) 按选中的任务取实验（task_id 明确，不受"当前任务"指针影响）
  setStatus("lab-exp-status", "加载中…");
  const r = await post("paperflow", { action: "exp", task_id: tid });
  const exp = (r && r.experiment) || null;
  if (!exp || !exp.plan) {
    setStatus("lab-exp-status", "");
    box.innerHTML = '<p class="chat-hint">该论文没有可展示的实验数据（可能未跑过实验环节，或实验方案已被清空）。</p>';
    return;
  }
  setStatus("lab-exp-status", "");
  // 该论文产物的保留倒计时（未下载 → 30 天后自动清除；可直接下载成果包）
  let retNote = "";
  try {
    const rr = await post("task", { action: "retention", id: tid });
    const ri = (rr && rr.retention) || {};
    if (ri.cleared_at) {
      retNote = '<p class="chat-hint" style="margin:0 0 10px">该论文的产物已清除（超过 30 天未下载或用户手动清除）。</p>';
    } else if (ri.keep) {
      retNote = '<p class="chat-hint" style="margin:0 0 10px">该论文成果已下载，转长期保留，不再倒计时。</p>';
    } else if (ri.has_files) {
      const dl = "/download/artifacts/?task_id=" + encodeURIComponent(tid) + "&token=" + encodeURIComponent(getToken());
      retNote = '<p class="chat-hint" style="margin:0 0 10px">保留状态：' + esc(ri.label || "已完成")
        + '（未下载则到期自动清除）　<a class="btn-mini" href="' + dl + '" download>下载成果包（zip）</a></p>';
    }
  } catch (e) { /* 静默：取不到保留状态不影响实验展示 */ }
  box.innerHTML = retNote + renderPfExpHTML(exp);
  if (btn) {
    const picked = _labExpItems.filter(x => x.task_id === tid)[0] || {};
    btn.classList.remove("hidden");
    btn.onclick = () => importPfExpToLedger(exp, picked.title || "");
  }
}
// 选中论文 → 加载其实验
if ($("lab-exp-task")) $("lab-exp-task").addEventListener("change", () => loadLabPfExp());

async function importPfExpToLedger(exp, label) {
  // 把论文实验一键登记到实验台账（联动：自动实验 ↔ 人工台账）
  const name = ("论文全流程实验 · " + (label || (exp.plan && exp.plan.task) || "")).trim().replace(/·\s*$/, "").trim();
  const seed = ((exp.plan && exp.plan.seeds) || []).join(",");
  const result = {};
  (exp.table || []).forEach(r => { result[r.group + "." + r.metric] = Number(r.mean).toFixed(4); });
  const r = await post("experiment", {
    action: "add", name: name || "论文自动实验",
    dataset: "仿真数据（论文全流程生成）", owner: "", status: "done",
    seed: seed, hypothesis: (exp.plan && exp.plan.rationale) || ""
  });
  if (r.ok) {
    // 若登记成功，回填结果（result 为对象，后端会 merge）
    const exps = await post("experiment", { action: "list" });
    const last = ((exps.experiments || []).slice(-1))[0];
    if (last) await post("experiment", { action: "update", id: last.id, result: result });
    refreshExps();
    // 反馈写在本卡的按钮下方（原来只写在下方的"登记实验"卡里，点了按钮像没反应）
    setStatus("lab-exp-status", "已导入下方实验台账（含 " + Object.keys(result).length + " 项指标结果）", "ok");
    setStatus("ex-status-bar", "已导入实验台账（含指标结果）", "ok");
  } else {
    setStatus("lab-exp-status", (r.error || "导入失败"), "err");
    setStatus("ex-status-bar", (r.error || "导入失败"), "err");
  }
}
$("ex-add").addEventListener("click", async () => {
  const name = $("ex-name").value.trim();
  if (!name) { setStatus("ex-status-bar", "实验名称不能为空", "err"); return; }
  const r = await post("experiment", { action: "add", name, dataset: $("ex-dataset").value.trim(), owner: $("ex-owner").value.trim(), status: $("ex-status").value, seed: $("ex-seed").value.trim(), hypothesis: $("ex-hyp").value.trim() });
  if (r.ok) { setStatus("ex-status-bar", "已登记：可在下方填结果 / 发起复现", "ok"); $("ex-name").value = ""; refreshExps(); refreshReps(); }
  else setStatus("ex-status-bar", r.error, "err");
});
$("ex-save-result").addEventListener("click", async () => {
  const pid = $("ex-sel").value;
  const raw = $("ex-result").value.trim();
  if (!pid) { alert("先选实验"); return; }
  let result = {};
  if (raw) { try { result = JSON.parse(raw); } catch (e) { alert("指标结果需是 JSON，如 {\"F1\": 0.921}"); return; } }
  await post("experiment", { action: "update", id: pid, status: "done", result });
  $("ex-result").value = "";
  refreshExps();
});
async function refreshReps() {
  const r = await post("reproduce", { action: "list" });
  if (!r.ok) return;
  const reps = r.reproductions || [];
  let block = $("rep-block");
  if (!reps.length) { if (block) block.remove(); return; }
  if (!block) {
    block = document.createElement("div");
    block.id = "rep-block";
    $("lab-tables").insertAdjacentElement("afterend", block);
  }
  block.innerHTML = "<p><b>复现记录</b></p>" + renderMarkdown(r.markdown);
}
$("rp-add").addEventListener("click", async () => {
  const pid = $("ex-sel").value;
  if (!pid) { alert("先选要复现的实验"); return; }
  await post("reproduce", { action: "add", exp_id: pid, by: $("rp-by").value.trim() || "匿名", env: $("rp-env").value.trim(), result: $("rp-result").value, diff_note: $("rp-note").value.trim() });
  $("rp-by").value = ""; $("rp-note").value = "";
  refreshReps();
});
$("v-run").addEventListener("click", async () => {
  setStatus("v-status", "校验中…");
  const r = await post("validate", { csv: $("v-csv").value });
  if (!r.ok) { setStatus("v-status", r.error, "err"); return; }
  $("v-md").innerHTML = renderMarkdown(r.markdown);
  $("v-out").classList.remove("hidden");
  setStatus("v-status", r.pass ? "校验通过" : "发现 " + r.errors.length + " 个问题", r.pass ? "ok" : "err");
});

// ---------------- 模型设置 + 画像输入 + AI 判断 ----------------
const PRESET_MAP = {
  hunyuan: { backend: "openai", base_url: "https://api.hunyuan.cloud.tencent.com/v1", model: "hunyuan-turbos-latest" },
  deepseek: { backend: "openai", base_url: "https://api.deepseek.com/v1", model: "deepseek-chat" },
  ollama: { backend: "ollama", base_url: "http://127.0.0.1:11434", model: "qwen2.5:7b" },
  siliconflow: { backend: "openai", base_url: "https://api.siliconflow.cn/v1", model: "Qwen/Qwen2.5-7B-Instruct" },
  zhipu: { backend: "openai", base_url: "https://open.bigmodel.cn/api/paas/v4", model: "glm-4-flash" },
  modelscope: { backend: "openai", base_url: "https://api-inference.modelscope.cn/v1", model: "Qwen/Qwen2.5-7B-Instruct" },
  custom: { backend: "openai", base_url: "", model: "" },
};
const PE_KEYS = ["direction_cn", "direction_en", "skills", "works", "innovations", "target_journals", "constraints", "goals"];
function peVal() {
  const o = {};
  PE_KEYS.forEach(k => o[k] = ($("pe-" + k) ? $("pe-" + k).value : "").trim());
  return o;
}
async function fillProfileExtra() {
  const r = await post("profile_extra", {});
  if (!r.ok) return;
  const ex = r.profile_extra || {};
  PE_KEYS.forEach(k => { const el = $("pe-" + k); if (el && ex[k] != null) el.value = ex[k]; });
}
async function refreshModelStatus() {
  const r = await post("model_status", {});
  if (!r) return;
  // 预填表单（不含 api_key）
  if (r.preset) $("ms-preset").value = r.preset;
  if (r.backend_cfg) $("ms-backend").value = r.backend_cfg;
  if (r.base_url) $("ms-url").value = r.base_url;
  if (r.model) $("ms-model").value = r.model;
  const admin = !!(ME && ME.role === "admin");
  $("ms-save").disabled = !admin;
  $("ms-test").disabled = !admin;
  const mspn = $("ms-prof-name"), msps = $("ms-prof-save");
  if (mspn) mspn.disabled = !admin;
  if (msps) msps.disabled = !admin;
  if (admin) renderProfiles();
  // 统一写入 ms-status（合并了原来的 ms-state + ms-status 双区）
  const st = $("ms-status");
  if (r.ok) {
    st.className = "status ok";
    st.textContent = "已连接：" + (r.backend === "ollama" ? "本地 Ollama" : "OpenAI 兼容 API") + " · " + (r.model || "auto") + (r.has_key ? "" : "（未填 Key）");
  } else {
    st.className = "status err";
    if (!admin && ME) st.textContent = "模型为全局设置，仅管理员可修改。";
    else st.textContent = r.reason || "未配置模型" + (r.has_key ? "" : "（缺 API Key）");
  }
  renderSavedModel(r, "ms-current", true);
}

// 统一的"当前已保存模型"指示（设置页详尽版 / 对话页精简版）
function renderSavedModel(r, id, detail) {
  const el = $(id);
  if (!el || !r) return;
  const model = r.model || "（未设置模型名）";
  const label = r.preset_label || r.preset || "自定义";
  const keyTxt = r.has_key ? ("Key 已保存 " + (r.key_tail || "")) : "未填 API Key";
  let verified = "";
  if (r.last_ok) {
    const sameModel = !r.last_ok_model || r.last_ok_model === model;
    verified = sameModel
      ? '<span style="color:var(--ok,#0a8)">✓ 已验证可用（' + r.last_ok + '）</span>'
      : '<span style="color:var(--ok,#0a8)">✓ 曾验证成功（' + r.last_ok + '，当时模型 ' + esc(r.last_ok_model) + '）</span>';
  } else {
    verified = '<span style="color:var(--warn,#c80)">○ 尚未验证（点「测试连接」实际调一次）</span>';
  }
  let html = '<b>当前已保存模型：</b>' + esc(model) +
    ' <span style="color:var(--muted)">· ' + esc(label) + ' · ' + esc(keyTxt) + '</span>' +
    (r.profile_name ? ' <span style="color:var(--muted)">· 档案「' + esc(r.profile_name) + '」' +
      (r.n_profiles > 1 ? '（共 ' + r.n_profiles + ' 个，可在下方列表切换）' : '') + '</span>' : "") +
    '<br>' + verified;
  if (r.last_error) {
    html += '<br><span style="color:var(--err,#c33)">最近失败：' + esc(r.last_error) + '</span>';
  }
  if (detail) {
    html += '<br><span style="color:var(--muted)">端点：' + esc(r.base_url || "（空）") +
      ' · 后端：' + esc(r.backend_cfg || "auto") + '</span>';
  }
  el.innerHTML = html;
}

// 对话页：显示当前会走哪个模型
async function refreshChatModelBadge() {
  const el = $("chat-curmodel");
  if (!el) return;
  const r = await post("model_status", {});
  if (!r) return;
  const sel = $("chat-model") || {};
  const cur = sel.value || "";
  if (cur) {
    const label = (sel.selectedOptions && sel.selectedOptions[0]) ? sel.selectedOptions[0].textContent : cur;
    el.innerHTML = '<span style="color:var(--muted)">本次对话使用：</span><b>' + esc(label) + '</b>' +
      '<span style="color:var(--muted)">（临时切换，不影响已保存配置）</span>';
  } else {
    renderSavedModel(r, "chat-curmodel", false);
  }
}
function cfgFromForm() {
  return { preset: $("ms-preset").value, backend: $("ms-backend").value, base_url: $("ms-url").value.trim(), api_key: $("ms-key").value.trim(), model: $("ms-model").value.trim() };
}
$("ms-save").addEventListener("click", async () => {
  const r = await post("model_set", cfgFromForm());
  setStatus("ms-status", r.ok ? "配置已保存" : ("保存失败：" + (r.error || "未知")), r.ok ? "ok" : "err");
  refreshModelStatus();
});
// ---------------- 多配置档案 ----------------
async function renderProfiles() {
  const box = $("ms-profiles");
  if (!box) return;
  const r = await post("model_profiles", { action: "list" });
  if (!r || !r.ok) { box.innerHTML = '<span style="color:var(--muted);font-size:12px">档案列表加载失败</span>'; return; }
  const pros = r.profiles || [];
  if (!pros.length) {
    box.innerHTML = '<span style="color:var(--muted);font-size:12px">还没有档案。填好表单后起个名字，点「💾 存为新配置」即可保存第一个。</span>';
    return;
  }
  box.innerHTML = pros.map(p =>
    '<div class="row" style="align-items:center;gap:8px;margin:0;padding:8px 12px;background:var(--panel2);border-radius:8px">' +
      (p.active ? '<span style="color:var(--ok,#0a8);font-weight:700">● 使用中</span>' : '<span style="color:var(--muted)">○</span>') +
      '<b>' + esc(p.name || "（未命名）") + '</b>' +
      '<span style="color:var(--muted);font-size:12px">' + esc(p.model || "") +
        (p.base_url ? ' · ' + esc(p.base_url.replace(/^https?:\/\//, "").slice(0, 34)) : "") +
        (p.key_tail ? ' · Key ' + esc(p.key_tail) : " · 未填Key") + '</span>' +
      '<span style="flex:1"></span>' +
      (p.active ? "" : '<button class="btn-mini" data-mp-act="' + esc(p.id) + '">启用</button>') +
      '<button class="btn-mini" data-mp-edit="' + esc(p.id) + '" data-mp-name="' + esc(p.name || "") + '">载入编辑</button>' +
      '<button class="btn-mini danger" data-mp-del="' + esc(p.id) + '">删除</button>' +
    '</div>').join("");
  box.querySelectorAll("[data-mp-act]").forEach(b => b.addEventListener("click", async () => {
    const r2 = await post("model_profiles", { action: "activate", id: b.dataset.mpAct });
    setStatus("ms-status", r2 && r2.ok ? "已切换启用的配置" : ("切换失败：" + (r2 && r2.error || "")), r2 && r2.ok ? "ok" : "err");
    refreshModelStatus();
  }));
  box.querySelectorAll("[data-mp-del]").forEach(b => b.addEventListener("click", async () => {
    if (!confirm("确认删除该配置档案？（不影响其他档案）")) return;
    const r2 = await post("model_profiles", { action: "del", id: b.dataset.mpDel });
    setStatus("ms-status", r2 && r2.ok ? "已删除" : ("删除失败：" + (r2 && r2.error || "")), r2 && r2.ok ? "ok" : "err");
    refreshModelStatus();
  }));
  box.querySelectorAll("[data-mp-edit]").forEach(b => b.addEventListener("click", async () => {
    const r2 = await post("model_profiles", { action: "list" });
    const p = ((r2 && r2.profiles) || []).find(x => x.id === b.dataset.mpEdit);
    if (!p) return;
    $("ms-preset").value = p.preset || "custom";
    if (p.backend) $("ms-backend").value = p.backend;
    $("ms-url").value = p.base_url || "";
    $("ms-model").value = p.model || "";
    $("ms-key").value = "";   // 安全起见不回显 Key；留空保存=沿用已存 Key
    $("ms-prof-name").value = p.name || "";
    setStatus("ms-status", "已载入「" + (p.name || "") + "」到表单；改完点「💾 存为新配置」覆盖同名档案", "ok");
  }));
}
$("ms-prof-save").addEventListener("click", async () => {
  const f = cfgFromForm();
  f.name = ($("ms-prof-name") || {}).value || "";
  const r = await post("model_profiles", { action: "save", profile: f });
  if (!r || !r.ok) { setStatus("ms-status", "保存失败：" + (r && r.error || "未知"), "err"); return; }
  setStatus("ms-status", "已保存配置「" + f.name + "」并启用", "ok");
  refreshModelStatus();
});
$("ms-test").addEventListener("click", async () => {
  setStatus("ms-status", "测试连接中（最长 90 秒）…");
  const r = await post("model_set", Object.assign(cfgFromForm(), { test: true }));
  if (r.ok && r.test && r.test.ok) setStatus("ms-status", "连接成功，模型回复：" + (r.test.reply || ""), "ok");
  else setStatus("ms-status", "测试失败：" + ((r.test && r.test.error) || r.error || "未知"), "err");
  refreshModelStatus();
});
$("ms-preset").addEventListener("change", () => {
  const p = PRESET_MAP[$("ms-preset").value] || {};
  if (p.backend) $("ms-backend").value = p.backend;
  if (p.base_url !== undefined) $("ms-url").value = p.base_url;
  if (p.model !== undefined) $("ms-model").value = p.model;
});
$("pe-save").addEventListener("click", async () => {
  const r = await post("profile_extra", Object.assign({ action: "save" }, peVal()));
  setStatus("pe-status", r.ok ? "已保存——AI 诊断与 AI 方向推荐都会以这些输入为依据" : "保存失败", r.ok ? "ok" : "err");
});
$("pe-ai").addEventListener("click", async () => {
  setStatus("pe-status", "AI 诊断中（模型思考可能需要 30–90 秒）…");
  const r = await post("ai_profile", {});
  if (!r.ok) { setStatus("pe-status", "无法诊断：" + (r.reason || r.error || "模型未配置"), "err"); return; }
  setStatus("pe-status", "AI 诊断完成，已把结果发到智能对话。", "ok");
  addAgent(r.reply);
  switchTab("chat");
});
$("ra-ai").addEventListener("click", async () => {
  setStatus("r-status", "AI 深度推荐中（模型思考 30–90 秒）…");
  const r = await post("ai_recommend", { offline: $("r-offline").checked, max_queries: 8, years: 3, limit: 10 });
  if (!r.ok) { setStatus("r-status", "AI 深度推荐失败：" + (r.reason || r.error || "模型未配置"), "err"); return; }
  $("ra-ai-md").innerHTML = renderMarkdown(r.reply);
  $("ra-ai-out").classList.remove("hidden");
  setStatus("r-status", "AI 深度推荐完成（含规则候选依据）", "ok");
});
// ---------------- 账户管理（管理员） ----------------
async function loadAccounts() {
  const box = $("acct-box");
  if (!box) return;
  const r = await post("auth", { action: "list" });
  if (!r.ok) { box.innerHTML = '<p style="color:var(--muted)">' + escapeHtml(r.error || "无权限") + "</p>"; return; }
  const users = r.users || [];
  if (!users.length) { box.innerHTML = '<p style="color:var(--muted)">暂无账户。</p>'; return; }
  let html = '<table class="tbl"><tr><th>用户名</th><th>显示名</th><th>角色</th><th>状态</th><th>创建</th><th>操作</th></tr>';
  for (const u of users) {
    const isAdmin = u.role === "admin";
    const active = u.active !== false;
    const isTeacher = u.role === "teacher";
    const pending = isTeacher && !active;
    const ROLE_ZH2 = { admin: "管理员", teacher: "导师", member: "学生" };
    let ops = "";
    if (!isAdmin) {  // 管理员只是管理员：不改角色、不停用
      const nextRole = isTeacher ? "member" : "teacher";
      ops += '<button class="btn-mini" data-ac="role" data-name="' + esc(u.name) + '" data-role="' + nextRole + '">' +
        (isTeacher ? "设为学生" : "设为导师") + "</button>";
    }
    if (!isAdmin) {
      const targetActive = pending ? true : !active;
      ops += '<button class="btn-mini" data-ac="toggle" data-name="' + esc(u.name) + '" data-active="' + targetActive + '">' +
        (pending ? "✅ 审核通过" : (active ? "停用" : "启用")) + "</button>";
    }
    ops += '<button class="btn-mini" data-ac="pwd" data-name="' + esc(u.name) + '">改密</button>';
    if (!isAdmin) ops += '<button class="btn-mini danger" data-ac="del" data-name="' + esc(u.name) + '">删除</button>';
    html += "<tr><td><b>" + esc(u.name) + "</b></td><td>" + esc(u.display) + "</td><td>" + (ROLE_ZH2[u.role] || u.role) +
      "</td><td>" + (pending ? '<span class="tag">待审核</span>' : (active ? "启用" : "停用")) + "</td><td>" + esc(u.created) + "</td><td>" + ops + "</td></tr>";
  }
  html += "</table>";
  box.innerHTML = html;
}
function bindAccountOps() {
  const box = $("acct-box");
  if (!box) return;
  box.onclick = async (ev) => {
    const b = ev.target.closest("button[data-ac]");
    if (!b) return;
    const name = b.dataset.name, ac = b.dataset.ac;
    const ROLE_ZH3 = { admin: "管理员", teacher: "导师", member: "学生" };
    if (ac === "role") {
      const to = b.dataset.role || "member";
      const r = await post("auth", { action: "update", name, role: to });
      setStatus("ac-status", r.ok ? ("已将 " + name + " 设为 " + (ROLE_ZH3[to] || to)) : r.error, r.ok ? "ok" : "err");
      loadAccounts();
    } else if (ac === "toggle") {
      const active = b.dataset.active === "true";
      const r = await post("auth", { action: "update", name, active });
      setStatus("ac-status", r.ok ? (name + (active ? " 已启用（审核通过）" : " 已停用")) : r.error, r.ok ? "ok" : "err");
      loadAccounts();
    } else if (ac === "pwd") {
      const np = prompt("为 " + name + " 设置新密码（≥6 位）：");
      if (np == null) return;
      if (np.length < 6) { setStatus("ac-status", "密码至少 6 位", "err"); return; }
      const r = await post("auth", { action: "update", name, password: np });
      setStatus("ac-status", r.ok ? (name + " 密码已重置") : r.error, r.ok ? "ok" : "err");
      loadAccounts();
    } else if (ac === "del") {
      if (!confirm("确认删除账户 " + name + "？该操作不可撤销。")) return;
      const r = await post("auth", { action: "delete", name });
      setStatus("ac-status", r.ok ? (name + " 已删除") : r.error, r.ok ? "ok" : "err");
      loadAccounts();
    }
  };
}
$("ac-add").addEventListener("click", async () => {
  const name = $("ac-name").value.trim();
  const pwd = $("ac-pwd").value;
  if (!name || !pwd) { setStatus("ac-status", "用户名和密码都要填", "err"); return; }
  const r = await post("auth", { action: "register", name, password: pwd, display: $("ac-display").value.trim() });
  if (!r.ok) { setStatus("ac-status", r.error, "err"); return; }
  setStatus("ac-status", "已创建账户 " + name, "ok");
  $("ac-name").value = ""; $("ac-pwd").value = ""; $("ac-display").value = "";
  loadAccounts();
});
bindAccountOps();


// ================================================================
// 流程中心（BPM 审批流转）—— 能力对齐 JeecgBoot / Flowable
//   定义 → 发起 → 待办办理(通过/驳回/转办/委派/加签/抄送/催办) → 流程跟踪
//   引擎为后端确定性逻辑（bpm.py），不依赖 AI；AI 仅用于可选的「一句话生成流程」
// ================================================================
let _bpmTab = "todo", _bpmDefs = [], _bpmUsers = [], _bpmDraft = null, _bpmBack = "todo";
const BPM_STATUS_CLS = { running: "run", approved: "ok", rejected: "rej", canceled: "cancel", terminated: "cancel" };
const BPM_ACTION_ZH = { submit: "提交", approve: "通过", reject: "驳回", transfer: "转办",
  delegate: "委派", delegate_done: "委派处理完成", addsign_before: "前加签", addsign_after: "后加签",
  cc: "抄送", urge: "催办", claim: "签收", revoke: "撤销", resubmit: "重新提交",
  canceled: "已作废", auto: "自动" };
const BPM_OPS_NEED_USER = ["transfer", "delegate", "addsign_before", "addsign_after", "cc"];
const BPM_ROLES = [["admin", "管理员"], ["teacher", "导师"], ["member", "学生"]];

function bpmEsc(v) { return esc(v === undefined || v === null ? "" : String(v)); }
function bpmUserOptions(sel) {
  return '<option value="">— 选择人员 —</option>' + _bpmUsers.map(u =>
    '<option value="' + bpmEsc(u.name) + '"' + (u.name === sel ? " selected" : "") + ">" +
    bpmEsc(u.display || u.name) + "（" + bpmEsc(u.role) + "）</option>").join("");
}
function bpmDefOf(id) { return _bpmDefs.find(d => d.id === id) || null; }
function bpmFormHtml(form, def) {
  const keys = Object.keys(form || {});
  if (!keys.length) return '<p class="chat-hint">（无表单数据）</p>';
  const labels = {};
  ((def && def.form) || []).forEach(f => { labels[f.key] = f.label || f.key; });
  return '<div class="bpm-form">' + keys.map(k =>
    '<span class="k">' + bpmEsc(labels[k] || k) + "</span><span>" +
    bpmEsc(String(form[k] === "" || form[k] === undefined ? "—" : form[k])) + "</span>").join("") + "</div>";
}
function bpmFlow(progress) {
  if (!progress || !progress.length) return "";
  return '<div class="fc">' + progress.map((p, i) => {
    let cls = "g-node";
    cls += p.state === "current" ? " cur" : (p.state === "done" ? " done" : " wait");
    const tick = p.state === "done" ? '<span class="tick">✓</span>' : "";
    return '<span class="' + cls + '">' + tick + bpmEsc(p.name) + "</span>" +
      (i < progress.length - 1 ? '<span class="g-arrow">→</span>' : "");
  }).join("") + "</div>";
}
function bpmHistoryHtml(h) {
  if (!h || !h.length) return '<p class="chat-hint">暂无记录</p>';
  return '<div class="tl">' + h.map(x => {
    const a = x.action || "";
    const cls = a === "reject" ? "rej" : (["approve", "submit", "resubmit"].indexOf(a) >= 0 ? "ok" : "");
    return '<div class="tl-item ' + cls + '"><b>' + bpmEsc(x.name || BPM_ACTION_ZH[a] || a) + "</b> · " +
      bpmEsc(BPM_ACTION_ZH[a] || a) + " · " + bpmEsc(x.actor) + " · " + bpmEsc(x.ts) +
      (x.comment ? '<br><span class="bpm-meta">' + bpmEsc(x.comment) + "</span>" : "") + "</div>";
  }).join("") + "</div>";
}

async function bpmBoot() {
  const r = await post("bpm", { action: "overview" });
  if (!r || !r.ok) { setStatus("bpm-status", (r && r.error) || "加载失败", "err"); return; }
  _bpmDefs = r.defs || [];
  const u = await post("bpm", { action: "users" });
  _bpmUsers = (u && u.users) || [];
  if (r.stats) bpmBadges(r.stats);
  _bpmDraft = null;
  bpmRender();
}
function bpmBadges(s) {
  const set = (id, v) => { const el = $(id); if (el) el.textContent = v || 0; };
  set("bpm-n-todo", s.todo); set("bpm-n-mine", s.mine_running); set("bpm-n-cc", s.cc);
}
function bpmSetTab(t) { _bpmTab = t; _bpmDraft = null; bpmRender(); }

async function bpmRender() {
  document.querySelectorAll(".bpm-tab").forEach(b => b.classList.toggle("active", b.dataset.bt === _bpmTab));
  const box = $("bpm-body");
  box.innerHTML = '<div class="bpm-card bpm-meta">加载中…</div>';
  if (_bpmTab === "todo") return bpmRenderTodo();
  if (_bpmTab === "mine") return bpmRenderList("mine");
  if (_bpmTab === "cc") return bpmRenderCc();
  if (_bpmTab === "start") return bpmRenderStart();
  if (_bpmTab === "design") return bpmRenderDesign();
  if (_bpmTab === "monitor") return bpmRenderList("monitor");
}

// ---------- 我的待办 ----------
async function bpmRenderTodo() {
  const box = $("bpm-body");
  const r = await post("bpm", { action: "todo" });
  if (!r || !r.ok) { box.innerHTML = ""; setStatus("bpm-status", (r && r.error) || "加载失败", "err"); return; }
  if (r.stats) bpmBadges(r.stats);
  const items = r.todo || [];
  if (!items.length) {
    box.innerHTML = '<div class="bpm-card"><p class="chat-hint" style="margin:0">当前没有待办任务。</p>' +
      '<p class="bpm-meta" style="margin:6px 0 0">获取待办的两种方式：' +
      '① 在「论文创作」页点「<b>提交人工审批</b>」，把已合格的论文题目送审（也可在「开始全流程」前勾选自动送审）；' +
      '② 用下方「发起流程」提交一个审批，或等他人转办/委派给你。</p>' +
      '<div class="bpm-acts" style="margin-top:8px"><button class="btn-mini" id="bpm-goto-thesis">去论文创作送审</button></div></div>';
    const g = $("bpm-goto-thesis");
    if (g) g.addEventListener("click", () => {
      const tab = document.querySelector('[data-tab="thesis"]');
      if (tab) tab.click();
    });
    return;
  }
  box.innerHTML = items.map(t => {
    const canClaim = !t.claimed_by && (t.candidates || []).length > 1;
    const b = (op, label, cls) => '<button class="' + (cls || "btn-mini") + '" data-bpm-op="' + op +
      '" data-inst="' + t.inst_id + '" data-task="' + t.id + '">' + label + "</button>";
    return '<div class="bpm-card">' +
      "<h4>" + bpmEsc(t.inst_title || "（无标题）") +
        '<span class="bpm-badge run">' + bpmEsc(t.name) + "</span></h4>" +
      '<div class="bpm-meta">流程：' + bpmEsc(t.def_name) + " · 发起人：" + bpmEsc(t.initiator) +
        " · " + bpmEsc(t.inst_ts) + (t.claimed_by ? " · 已认领：" + bpmEsc(t.claimed_by) : "") +
        (t.blocked ? ' · <span style="color:var(--warn)">前加签未完成</span>' : "") + "</div>" +
      bpmFormHtml(t.form, bpmDefOf(t.def_id)) +
      '<textarea class="bpm-comment" style="min-height:54px" placeholder="审批意见（可选；驳回时建议填写）"></textarea>' +
      '<div class="bpm-acts"><select class="bpm-target">' + bpmUserOptions("") + "</select>" +
        (canClaim ? b("claim", "签收", "run") : "") +
        b("approve", "通过", "run") + b("reject", "驳回", "run ghost") +
        b("transfer", "转办") + b("delegate", "委派") +
        b("addsign_before", "前加签") + b("addsign_after", "后加签") +
        b("cc", "抄送") + b("urge", "催办") +
        '<button class="btn-mini" data-bpm-detail="' + t.inst_id + '">流程详情</button>' +
      "</div></div>";
  }).join("");
}

// ---------- 我发起的 / 流程监控 ----------
async function bpmRenderList(kind) {
  const box = $("bpm-body");
  const r = kind === "monitor"
    ? await post("bpm", { action: "inst_list", all: true })
    : await post("bpm", { action: "mine" });
  if (!r || !r.ok) { box.innerHTML = ""; setStatus("bpm-status", (r && r.error) || "加载失败", "err"); return; }
  const items = r.instances || [];
  if (!items.length) {
    box.innerHTML = '<div class="bpm-card"><p class="chat-hint" style="margin:0">' +
      (kind === "monitor" ? "暂无流程实例。" : "你还没有发起过流程。去「发起流程」试试。") + "</p></div>";
    return;
  }
  box.innerHTML = items.map(i => {
    const mine = i.initiator === (ME && ME.name);
    return '<div class="bpm-card">' +
      "<h4>" + bpmEsc(i.title) + '<span class="bpm-badge ' + (BPM_STATUS_CLS[i.status] || "cancel") + '">' +
        bpmEsc(i.status_zh) + "</span></h4>" +
      '<div class="bpm-meta">编号 ' + bpmEsc(i.id) + " · " + bpmEsc(i.def_name) + " · 发起人：" + bpmEsc(i.initiator) +
        " · " + bpmEsc(i.ts) + (i.end_ts ? " · 结束：" + bpmEsc(i.end_ts) : "") + "</div>" +
      bpmFlow(i.progress) +
      (i.cur_names && i.cur_names.length && i.status === "running"
        ? '<div class="bpm-meta">当前节点：' + bpmEsc(i.cur_names.join("、")) +
          (i.handlers && i.handlers.length ? " · 处理人：" + bpmEsc(i.handlers.join("、")) : "") + "</div>" : "") +
      '<div class="bpm-acts">' +
        '<button class="btn-mini" data-bpm-detail="' + i.id + '">流程详情</button>' +
        (mine && i.status === "rejected" ? '<button class="run" data-bpm-resubmit="' + i.id + '">修改后重新提交</button>' : "") +
        (i.status === "running" ? '<button class="btn-mini danger" data-bpm-revoke="' + i.id + '">撤销流程</button>' : "") +
      "</div></div>";
  }).join("");
}

// ---------- 我的抄送 ----------
async function bpmRenderCc() {
  const box = $("bpm-body");
  const r = await post("bpm", { action: "cc" });
  if (!r || !r.ok) { box.innerHTML = ""; setStatus("bpm-status", (r && r.error) || "加载失败", "err"); return; }
  const items = r.cc || [];
  if (!items.length) {
    box.innerHTML = '<div class="bpm-card"><p class="chat-hint" style="margin:0">还没有抄送给你的流程。</p></div>';
    return;
  }
  box.innerHTML = items.map(c => '<div class="bpm-card"><h4>' + bpmEsc(c.title) +
    '<span class="bpm-badge ' + (BPM_STATUS_CLS[c.status] || "cancel") + '">' + bpmEsc(c.status || "") + "</span></h4>" +
    '<div class="bpm-meta">' + bpmEsc(c.def_name) + " · 抄送人：" + bpmEsc(c.by) + " · " + bpmEsc(c.ts) + "</div>" +
    '<div class="bpm-acts"><button class="btn-mini" data-bpm-detail="' + c.inst_id + '">流程详情</button></div></div>').join("");
}

// ---------- 发起流程 ----------
function bpmStartFormHtml(def) {
  const fs = (def && def.form) || [];
  if (!fs.length) return '<p class="bpm-meta">该流程未定义表单字段，可直接提交。</p>';
  return fs.map(f => {
    const lab = bpmEsc(f.label || f.key) + (f.required ? " *" : "");
    const attr = 'data-fk="' + bpmEsc(f.key) + '"';
    if (f.type === "textarea")
      return "<label>" + lab + "</label><textarea " + attr + ' style="min-height:70px"></textarea>';
    return "<label>" + lab + "</label><input " + attr + ' type="' + (f.type === "number" ? "number" : "text") + '">';
  }).join("");
}
async function bpmRenderStart() {
  const box = $("bpm-body");
  if (!_bpmDefs.length) {
    box.innerHTML = '<div class="bpm-card"><p class="chat-hint" style="margin:0">还没有流程定义。' +
      '去「流程设计」使用内置模板或新建一个。</p></div>';
    return;
  }
  const sel = (_bpmDraft && _bpmDraft.def_id) || _bpmDefs[0].id;
  const def = bpmDefOf(sel) || _bpmDefs[0];
  box.innerHTML = '<div class="bpm-card"><h4>发起流程</h4>' +
    '<div class="row"><div style="flex:2"><label>选择流程</label><select id="bpm-start-def">' +
      _bpmDefs.map(d => '<option value="' + d.id + '"' + (d.id === def.id ? " selected" : "") + ">" +
        bpmEsc(d.name) + "（" + bpmEsc(d.category) + "）</option>").join("") + "</select></div>" +
      '<div><label>业务单号（可选）</label><input id="bpm-start-bk" placeholder="如 PAPER-2026-001"></div></div>' +
    (def.desc ? '<p class="bpm-meta">' + bpmEsc(def.desc) + "</p>" : "") +
    bpmFlow((def.nodes || []).filter(n => n.type !== "end").map(n => {
      return { name: n.name, state: n.type === "start" ? "current" : "pending" };
    })) +
    '<div id="bpm-start-form">' + bpmStartFormHtml(def) + "</div>" +
    '<div class="bpm-acts"><button class="run" id="bpm-start-go">提交发起</button>' +
      '<span class="bpm-meta">提交后生成流程实例，并推送给首个审批节点</span></div></div>';
  $("bpm-start-def").addEventListener("change", () => {
    _bpmDraft = { def_id: $("bpm-start-def").value };
    bpmRenderStart();
  });
  $("bpm-start-go").addEventListener("click", async () => {
    const defId = $("bpm-start-def").value;
    const form = {};
    document.querySelectorAll("#bpm-start-form [data-fk]").forEach(el => {
      form[el.dataset.fk] = (el.value || "").trim();
    });
    setStatus("bpm-status", "提交中…");
    const r = await post("bpm", {
      action: "start", def_id: defId, title: form.title || "", form: form,
      business_key: ($("bpm-start-bk") || {}).value || ""
    });
    if (!r || !r.ok) { setStatus("bpm-status", (r && r.error) || "发起失败", "err"); return; }
    setStatus("bpm-status", "已发起流程 " + r.instance.id + "，已推送至首个审批节点", "ok");
    const t = await post("bpm", { action: "todo" });
    if (t && t.stats) bpmBadges(t.stats);
    _bpmTab = "mine";
    bpmRender();
  });
}

// ---------- 流程设计 ----------
async function bpmRenderDesign() {
  const box = $("bpm-body");
  if (_bpmDraft) return bpmRenderEditor();
  const r = await post("bpm", { action: "defs" });
  const defs = (r && r.defs) || _bpmDefs;
  _bpmDefs = defs;
  box.innerHTML = '<div class="bpm-card"><h4>流程定义' +
    '<span class="bpm-meta" style="font-weight:400">　共 ' + defs.length + " 个</span></h4>" +
    '<div class="bpm-acts" style="margin-bottom:8px">' +
      '<button class="run" id="bpm-new">＋ 新建流程</button>' +
      '<input id="bpm-ai-text" placeholder="或用一句话描述审批场景，AI 生成草稿" style="flex:2;min-width:220px">' +
      '<button class="btn-mini" id="bpm-ai-gen">AI 生成</button></div>' +
    '<table class="tbl"><tr><th>名称</th><th>分类</th><th>节点</th><th>实例</th><th>来源</th><th>操作</th></tr>' +
    defs.map(d => "<tr><td>" + bpmEsc(d.name) + "</td><td>" + bpmEsc(d.category) + "</td><td>" +
      (d.nodes || []).length + "</td><td>" + (d.inst_count || 0) + "</td><td>" +
      (d.builtin ? "内置模板" : "自建") + "</td><td>" +
      '<button class="btn-mini" data-bpm-edit="' + d.id + '">编辑</button>' +
      '<button class="btn-mini" data-bpm-copy="' + d.id + '">复制</button>' +
      '<button class="btn-mini danger" data-bpm-del="' + d.id + '">删除</button>' +
      "</td></tr>").join("") + "</table></div>";
  $("bpm-new").addEventListener("click", () => {
    _bpmDraft = { name: "", category: "通用", desc: "",
      form: [{ key: "title", label: "标题", type: "text", required: true },
             { key: "detail", label: "说明", type: "textarea", required: false }],
      nodes: [{ id: "n1", type: "start", name: "提交" },
              { id: "n2", type: "approve", name: "审批", assignee_type: "role", assignee: "admin",
                sign_mode: "or", allow_reject: true, reject_to: "initiator" },
              { id: "n3", type: "end", name: "结束" }],
      edges: [{ from: "n1", to: "n2" }, { from: "n2", to: "n3" }], cc_on_end: [] };
    bpmRenderEditor();
  });
  $("bpm-ai-gen").addEventListener("click", async () => {
    const text = ($("bpm-ai-text") || {}).value || "";
    setStatus("bpm-status", "AI 生成流程草稿中…");
    const a = await post("bpm", { action: "ai_gen", text: text });
    if (!a || !a.ok) { setStatus("bpm-status", (a && a.error) || "AI 生成失败", "err"); return; }
    _bpmDraft = a.draft;
    setStatus("bpm-status", "已生成草稿，请核对后保存", "ok");
    bpmRenderEditor();
  });
  box.querySelectorAll("[data-bpm-edit]").forEach(b => b.addEventListener("click", async () => {
    const r2 = await post("bpm", { action: "def_get", id: b.dataset.bpmEdit });
    if (!r2 || !r2.ok) { setStatus("bpm-status", (r2 && r2.error) || "读取失败", "err"); return; }
    _bpmDraft = JSON.parse(JSON.stringify(r2.def));
    bpmRenderEditor();
  }));
  box.querySelectorAll("[data-bpm-copy]").forEach(b => b.addEventListener("click", async () => {
    const r2 = await post("bpm", { action: "def_get", id: b.dataset.bpmCopy });
    if (!r2 || !r2.ok) return;
    const d = JSON.parse(JSON.stringify(r2.def));
    delete d.id; d.builtin = false; d.name = d.name + "·副本";
    _bpmDraft = d;
    bpmRenderEditor();
  }));
  box.querySelectorAll("[data-bpm-del]").forEach(b => b.addEventListener("click", async () => {
    if (!confirm("确认删除该流程定义？（不影响已产生的流程实例）")) return;
    const r2 = await post("bpm", { action: "def_remove", id: b.dataset.bpmDel });
    if (!r2 || !r2.ok) { setStatus("bpm-status", (r2 && r2.error) || "删除失败", "err"); return; }
    setStatus("bpm-status", "已删除", "ok");
    _bpmDraft = null;
    bpmRender();
  }));
}

function bpmAssigneeCtrl(node, cls) {
  const t = node.assignee_type || "role";
  if (t === "initiator") return '<select class="' + cls + '" disabled><option>发起人本人</option></select>';
  if (t === "user") return '<select class="' + cls + '">' + bpmUserOptions(node.assignee || "") + "</select>";
  return '<select class="' + cls + '">' + BPM_ROLES.map(r =>
    '<option value="' + r[0] + '"' + (node.assignee === r[0] ? " selected" : "") + ">" + r[1] + "</option>").join("") + "</select>";
}
function bpmRenderEditor() {
  const box = $("bpm-body");
  const d = _bpmDraft;
  const nodes = d.nodes || [];
  const appr = nodes.filter(n => n.type === "approve");
  box.innerHTML = '<div class="bpm-card"><h4>' + (d.id ? "编辑流程" : "新建流程") + "</h4>" +
    '<div class="row"><div style="flex:2"><label>流程名称</label><input id="bd-name" value="' + bpmEsc(d.name) + '" placeholder="如：论文送审审批"></div>' +
    '<div><label>分类</label><input id="bd-cat" value="' + bpmEsc(d.category || "通用") + '" placeholder="论文/开题/实验/通用"></div></div>' +
    "<label>说明</label><input id=\"bd-desc\" value=\"" + bpmEsc(d.desc || "") + '" placeholder="一句话说明该流程用途">' +

    '<h4 style="margin-top:14px">① 表单字段 <span class="bpm-meta" style="font-weight:400">（发起流程时填写；key 用英文）</span></h4>' +
    '<div id="bd-form"></div>' +
    '<div class="bpm-acts"><button class="btn-mini" id="bd-form-add">＋ 添加字段</button></div>' +

    '<h4 style="margin-top:14px">② 审批节点 <span class="bpm-meta" style="font-weight:400">（按顺序流转；「条件」满足则进入下一节点，否则直接结束）</span></h4>' +
    '<div id="bd-nodes"></div>' +
    '<div class="bpm-acts"><button class="btn-mini" id="bd-node-add">＋ 添加审批节点</button></div>' +

    '<h4 style="margin-top:14px">③ 结束后抄送 <span class="bpm-meta" style="font-weight:400">（可选）</span></h4>' +
    '<select id="bd-cc" multiple size="3" style="min-height:64px">' + bpmUserOptions("") + "</select>" +

    '<div class="bpm-acts" style="margin-top:14px">' +
      '<button class="run" id="bd-save">保存流程</button>' +
      '<button class="btn-mini" id="bd-cancel">取消</button>' +
      '<span class="bpm-meta">保存后即可在「发起流程」中选择</span></div></div>';

  function redrawForm() {
    const box2 = $("bd-form");
    const fs = d.form || [];
    box2.innerHTML = fs.map((f, i) =>
      '<div class="bpm-node-row" data-fi="' + i + '"><span class="idx">' + (i + 1) + "</span>" +
      '<input class="bf-label" value="' + bpmEsc(f.label || "") + '" placeholder="字段名">' +
      '<input class="bf-key" value="' + bpmEsc(f.key || "") + '" placeholder="key（英文）">' +
      '<select class="bf-type">' + [["text", "单行文本"], ["textarea", "多行文本"], ["number", "数字"]]
        .map(t => '<option value="' + t[0] + '"' + (f.type === t[0] ? " selected" : "") + ">" + t[1] + "</option>").join("") + "</select>" +
      '<select class="bf-req"><option value="0"' + (f.required ? "" : " selected") + ">选填</option>" +
        '<option value="1"' + (f.required ? " selected" : "") + ">必填</option></select>" +
      '<button class="btn-mini danger" data-bf-del="' + i + '">✕</button></div>').join("") ||
      '<p class="bpm-meta">还没有字段</p>';
    box2.querySelectorAll("[data-bf-del]").forEach(b => b.addEventListener("click", () => {
      d.form.splice(+b.dataset.bfDel, 1); redrawForm();
    }));
  }
  function collectForm() {
    const out = [];
    $("bd-form").querySelectorAll(".bpm-node-row").forEach(r => {
      const key = r.querySelector(".bf-key").value.trim();
      const label = r.querySelector(".bf-label").value.trim() || key;
      if (!key) return;
      out.push({ key: key, label: label, type: r.querySelector(".bf-type").value,
                 required: r.querySelector(".bf-req").value === "1" });
    });
    d.form = out;
  }
  function redrawNodes() {
    const box3 = $("bd-nodes");
    const list = (d.nodes || []).filter(n => n.type === "approve");
    box3.innerHTML = list.map((n, i) => {
      const realIdx = (d.nodes || []).indexOf(n);
      return '<div class="bpm-node-row" style="grid-template-columns:26px 1.2fr .8fr 1fr .7fr .8fr .8fr 28px 28px" data-ni="' + realIdx + '">' +
        '<span class="idx">' + (i + 1) + "</span>" +
        '<input class="bn-name" value="' + bpmEsc(n.name || "") + '" placeholder="节点名称">' +
        '<select class="bn-atype">' + [["role", "按角色"], ["user", "指定人"], ["initiator", "发起人"]]
          .map(t => '<option value="' + t[0] + '"' + ((n.assignee_type || "role") === t[0] ? " selected" : "") + ">" + t[1] + "</option>").join("") + "</select>" +
        bpmAssigneeCtrl(n, "bn-assignee") +
        '<select class="bn-sign"><option value="or"' + ((n.sign_mode || "or") === "or" ? " selected" : "") + ">或签</option>" +
          '<option value="and"' + (n.sign_mode === "and" ? " selected" : "") + ">会签</option></select>" +
        '<select class="bn-reject"><option value="initiator"' + ((n.reject_to || "initiator") === "initiator" ? " selected" : "") + ">驳回→发起人</option>" +
          '<option value="prev"' + (n.reject_to === "prev" ? " selected" : "") + ">驳回→上一节点</option>" +
          '<option value="none"' + (n.reject_to === "none" ? " selected" : "") + ">不允许驳回</option></select>" +
        '<input class="bn-cond" value="' + bpmEsc(n._cond || "") + '" placeholder="条件(可选)">' +
        '<button class="btn-mini" data-bn-up="' + realIdx + '">↑</button>' +
        '<button class="btn-mini danger" data-bn-del="' + realIdx + '">✕</button></div>';
    }).join("") || '<p class="bpm-meta">还没有审批节点</p>';
    // 交换顺序
    box3.querySelectorAll("[data-bn-up]").forEach(b => b.addEventListener("click", () => {
      collectNodes();
      const idx = +b.dataset.bnUp;
      const real = (d.nodes || [])[idx];
      const pos = (d.nodes || []).findIndex(n => n.type === "approve");
      if (real && pos >= 0 && idx > pos) {
        d.nodes.splice(idx, 1); d.nodes.splice(idx - 1, 0, real);
      }
      redrawNodes();
    }));
    box3.querySelectorAll("[data-bn-del]").forEach(b => b.addEventListener("click", () => {
      collectNodes();
      d.nodes.splice(+b.dataset.bnDel, 1);
      redrawNodes();
    }));
    // 审批人类型联动
    box3.querySelectorAll(".bn-atype").forEach(s => s.addEventListener("change", () => {
      collectNodes();
      const row = s.closest(".bpm-node-row");
      const idx = +row.dataset.ni;
      const nd = d.nodes[idx];
      nd.assignee_type = s.value;
      nd.assignee = s.value === "role" ? "admin" : (s.value === "initiator" ? "" : (nd.assignee || ""));
      redrawNodes();
    }));
  }
  function collectNodes() {
    const box3 = $("bd-nodes");
    box3.querySelectorAll(".bpm-node-row").forEach(r => {
      const idx = +r.dataset.ni;
      const nd = (d.nodes || [])[idx];
      if (!nd) return;
      nd.name = r.querySelector(".bn-name").value.trim() || nd.name;
      nd.assignee_type = r.querySelector(".bn-atype").value;
      nd.assignee = (r.querySelector(".bn-assignee") || {}).value || "";
      nd.sign_mode = r.querySelector(".bn-sign").value;
      const rj = r.querySelector(".bn-reject").value;
      nd.reject_to = rj === "prev" ? "__prev__" : (rj === "none" ? "__none__" : "initiator");
      nd.allow_reject = rj !== "none";
      nd._cond = r.querySelector(".bn-cond").value.trim();
    });
  }
  function buildEdges() {
    collectNodes();
    const appr = (d.nodes || []).filter(n => n.type === "approve");
    const start = (d.nodes || []).find(n => n.type === "start");
    const end = (d.nodes || []).find(n => n.type === "end");
    if (!start || !end) return;
    // 把「Radio 枚举」翻译成真实 reject_to / 条件连线
    appr.forEach((n, i) => {
      if (n.reject_to === "__prev__") n.reject_to = i > 0 ? appr[i - 1].id : "initiator";
      else if (n.reject_to === "__none__") n.reject_to = "initiator";
    });
    const edges = [];
    edges.push({ from: start.id, to: appr[0] ? appr[0].id : end.id });
    appr.forEach((n, i) => {
      const nxt = appr[i + 1] ? appr[i + 1].id : end.id;
      const cond = n._cond || "";
      edges.push(cond ? { from: n.id, to: nxt, cond: cond } : { from: n.id, to: nxt });
      if (cond) edges.push({ from: n.id, to: end.id, cond: "" });   // 不满足条件则直接结束
      delete n._cond;
    });
    d.edges = edges;
  }

  redrawForm();
  redrawNodes();
  $("bd-form-add").addEventListener("click", () => {
    collectForm();
    (d.form = d.form || []).push({ key: "", label: "", type: "text", required: false });
    redrawForm();
  });
  $("bd-node-add").addEventListener("click", () => {
    collectNodes();
    const appr = (d.nodes || []).filter(n => n.type === "approve");
    const start = (d.nodes || []).find(n => n.type === "start");
    const end = (d.nodes || []).find(n => n.type === "end");
    if (!start || !end) { setStatus("bpm-status", "流程缺少开始或结束节点", "err"); return; }
    let k = 2;
    const used = (d.nodes || []).map(n => n.id);
    while (used.indexOf("n" + k) >= 0) k++;
    const nid = "n" + k;
    const endPos = (d.nodes || []).indexOf(end);
    (d.nodes || []).splice(endPos, 0, {
      id: nid, type: "approve", name: "新审批节点", assignee_type: "role",
      assignee: "admin", sign_mode: "or", allow_reject: true, reject_to: "initiator"
    });
    redrawNodes();
  });
  $("bd-cancel").addEventListener("click", () => { _bpmDraft = null; bpmRender(); });
  $("bd-save").addEventListener("click", async () => {
    collectForm();
    collectNodes();
    buildEdges();
    d.name = $("bd-name").value.trim();
    d.category = $("bd-cat").value.trim() || "通用";
    d.desc = $("bd-desc").value.trim();
    d.cc_on_end = Array.from($("bd-cc").selectedOptions).map(o => o.value).filter(Boolean);
    if (!d.name) { setStatus("bpm-status", "流程名称不能为空", "err"); return; }
    if (!(d.nodes || []).some(n => n.type === "approve")) {
      setStatus("bpm-status", "至少需要一个审批节点", "err"); return;
    }
    setStatus("bpm-status", "保存中…");
    const r = await post("bpm", { action: "def_save", def: d });
    if (!r || !r.ok) { setStatus("bpm-status", (r && r.error) || "保存失败", "err"); return; }
    setStatus("bpm-status", "流程已保存", "ok");
    _bpmDraft = null;
    _bpmDefs = r.defs || _bpmDefs;
    bpmRender();
  });
}

// ---------- 流程详情 ----------
async function bpmRenderInstance(iid) {
  const box = $("bpm-body");
  const r = await post("bpm", { action: "inst", id: iid });
  if (!r || !r.ok) { box.innerHTML = ""; setStatus("bpm-status", (r && r.error) || "读取失败", "err"); return; }
  const i = r.instance, prog = r.progress || [];
  box.innerHTML = '<div class="bpm-card">' +
    '<div class="bpm-acts" style="margin:0 0 8px"><button class="btn-mini" id="bpm-back">← 返回</button>' +
      (i.can_manage && i.status === "rejected" ? '<button class="run" id="bpm-resubmit">修改后重新提交</button>' : "") +
      (i.can_manage && i.status === "running" ? '<button class="btn-mini danger" id="bpm-revoke">撤销流程</button>' : "") +
    "</div>" +
    "<h4>" + bpmEsc(i.title) + '<span class="bpm-badge ' + (BPM_STATUS_CLS[i.status] || "cancel") + '">' +
      bpmEsc(i.status_zh) + "</span></h4>" +
    '<div class="bpm-meta">编号 ' + bpmEsc(i.id) + " · 流程：" + bpmEsc(i.def_name) + " · 发起人：" + bpmEsc(i.initiator) +
      " · 发起于 " + bpmEsc(i.ts) + (i.end_ts ? " · 结束于 " + bpmEsc(i.end_ts) : "") +
      (i.business_key ? " · 单号：" + bpmEsc(i.business_key) : "") + "</div>" +
    bpmFlow(prog) +
    (i.handlers && i.handlers.length && i.status === "running"
      ? '<div class="bpm-meta">当前处理人：' + bpmEsc(i.handlers.join("、")) + "</div>" : "") +
    '<h4 style="margin-top:14px">表单数据</h4>' + bpmFormHtml(i.form, bpmDefOf(i.def_id)) +
    '<h4 style="margin-top:14px">审批历史</h4>' + bpmHistoryHtml(i.history) +
    ((i.cc || []).length ? '<h4 style="margin-top:14px">抄送记录</h4><div class="tl">' +
      i.cc.map(c => '<div class="tl-item">抄送 <b>' + bpmEsc((c.users || []).join("、")) + "</b> · " +
        bpmEsc(c.by) + " · " + bpmEsc(c.ts) + "</div>").join("") + "</div>" : "") +
    "</div>";
  $("bpm-back").addEventListener("click", () => { _bpmTab = _bpmBack; bpmRender(); });
  const rv = $("bpm-revoke");
  if (rv) rv.addEventListener("click", async () => {
    if (!confirm("确认撤销该流程？撤销后不可恢复。")) return;
    const rr = await post("bpm", { action: "revoke", inst_id: iid });
    if (!rr || !rr.ok) { setStatus("bpm-status", (rr && rr.error) || "撤销失败", "err"); return; }
    setStatus("bpm-status", "流程已撤销", "ok");
    bpmRenderInstance(iid);
  });
  const rs = $("bpm-resubmit");
  if (rs) rs.addEventListener("click", async () => {
    const rr = await post("bpm", { action: "resubmit", inst_id: iid });
    if (!rr || !rr.ok) { setStatus("bpm-status", (rr && rr.error) || "重新提交失败", "err"); return; }
    setStatus("bpm-status", "已重新提交，回到首个审批节点", "ok");
    bpmRenderInstance(iid);
  });
}

// ---------- 事件绑定（一次性） ----------
function bpmBind() {
  const tabs = $("bpm-tabs");
  if (tabs) tabs.addEventListener("click", ev => {
    const b = ev.target.closest(".bpm-tab");
    if (b) bpmSetTab(b.dataset.bt);
  });
  const body = $("bpm-body");
  if (!body) return;
  body.addEventListener("click", async ev => {
    const dbtn = ev.target.closest("[data-bpm-detail]");
    if (dbtn) {
      _bpmBack = _bpmTab;
      return bpmRenderInstance(dbtn.dataset.bpmDetail);
    }
    const rv = ev.target.closest("[data-bpm-revoke]");
    if (rv) {
      if (!confirm("确认撤销该流程？")) return;
      const r = await post("bpm", { action: "revoke", inst_id: rv.dataset.bpmRevoke });
      if (!r || !r.ok) { setStatus("bpm-status", (r && r.error) || "撤销失败", "err"); return; }
      setStatus("bpm-status", "流程已撤销", "ok");
      return bpmRender();
    }
    const rs = ev.target.closest("[data-bpm-resubmit]");
    if (rs) {
      const r = await post("bpm", { action: "resubmit", inst_id: rs.dataset.bpmResubmit });
      if (!r || !r.ok) { setStatus("bpm-status", (r && r.error) || "提交失败", "err"); return; }
      setStatus("bpm-status", "已重新提交，回到首个审批节点", "ok");
      return bpmRender();
    }
    const btn = ev.target.closest("button[data-bpm-op]");
    if (!btn) return;
    const card = btn.closest(".bpm-card");
    const op = btn.dataset.bpmOp;
    const comment = ((card && card.querySelector(".bpm-comment")) || {}).value || "";
    const target = ((card && card.querySelector(".bpm-target")) || {}).value || "";
    if (BPM_OPS_NEED_USER.indexOf(op) >= 0 && !target) {
      setStatus("bpm-status", "请先在下拉框选择人员，再点「" + (BPM_ACTION_ZH[op] || op) + "」", "err");
      return;
    }
    if (op === "reject" && !comment.trim() && !confirm("未填写驳回意见，确定继续？")) return;
    const payload = { action: "act", inst_id: btn.dataset.inst, task_id: btn.dataset.task, op: op, comment: comment };
    if (op === "transfer" || op === "delegate") payload.to = target;
    if (["addsign_before", "addsign_after", "cc"].indexOf(op) >= 0) payload.users = [target];
    btn.disabled = true;
    const r = await post("bpm", payload);
    btn.disabled = false;
    if (!r || !r.ok) { setStatus("bpm-status", (r && r.error) || "操作失败", "err"); return; }
    setStatus("bpm-status", (BPM_ACTION_ZH[op] || op) + "成功", "ok");
    if (op === "cc" || op === "urge") {
      const t = await post("bpm", { action: "todo" });
      if (t && t.stats) bpmBadges(t.stats);
      return;
    }
    const t = await post("bpm", { action: "todo" });
    if (t && t.stats) bpmBadges(t.stats);
    bpmRender();
  });
}
bpmBind();


// ================================================================
// 论文全流程（问询→实验→论文→盲审→修改→终稿）
// ================================================================
let _pfTimer = null;
function pfIcon(st) {
  return { ok: "✅", warn: "⚠️", blocked: "⛔", fail: "❌", skip: "⏭️", todo: "·" }[st] || "·";
}
// ---------------- 论文创作：阶段条（选题链路 + 论文链路） ----------------
let _plStages = [], _pfStages = {};
const PL_PHASES = [
  { name: "选题",     src: "pl", ids: ["direction", "search", "collect", "matrix"] },
  { name: "文献精读", src: "pl", ids: ["digest"] },
  { name: "问询定题", src: "pl", ids: ["socratic", "topic"] },
  { name: "实验",     src: "pf", ids: ["exp_plan", "exp_script", "exp_run", "exp_analyze"] },
  { name: "论文初稿", src: "pf", ids: ["paper_gen"] },
  { name: "盲审修改", src: "pf", ids: ["review", "revise"] },
  { name: "查重终稿", src: "pf", ids: ["dedup", "final", "deposit"] },
];
function _stOf(src, id) {
  if (src === "pl") {
    const s = (_plStages || []).find(x => x.id === id);
    return (s && s.status) || "todo";
  }
  const v = (_pfStages || {})[id];
  return (v && v.status) || "todo";
}
function renderThesisStrip() {
  const box = $("pl-strip");
  if (!box) return;
  box.innerHTML = PL_PHASES.map(ph => {
    const sts = ph.ids.map(id => _stOf(ph.src, id));
    let cls = "";
    if (sts.some(x => x === "fail" || x === "blocked")) cls = "bad";
    else if (sts.every(x => x === "ok" || x === "skip" || x === "warn") &&
             sts.some(x => x === "ok" || x === "skip")) cls = "done";
    else if (sts.some(x => x === "ok" || x === "warn")) cls = "run";
    const tip = ph.ids.map(id => id + "=" + _stOf(ph.src, id)).join(" · ");
    return '<span class="strip-item ' + cls + '" title="' + esc(tip) + '"><i class="dot"></i>' + esc(ph.name) + "</span>";
  }).join('<span class="strip-sep">·</span>');
}
async function pfBoot() {
  startLive();
  await pfRefresh();
  plLoadState();
  if (!_pfTimer) _pfTimer = setInterval(() => { pfRefresh(); plLoadState(); }, 20000);   // 全流程耗时长，自动轮询
}
async function pfRefresh() {
  const r = await post("paperflow", { action: "status" });
  if (!r || !r.ok) { setStatus("pf-report", (r && r.error) || "加载失败", "err"); return; }
  _pfStages = r.stages || {};
  renderThesisStrip();
  const box = $("pf-stages");
  if (box) {
    const rows = Object.values(r.stages || {});
    box.innerHTML = rows.length
      ? '<table class="tbl"><tr><th>环节</th><th>状态</th><th>说明</th></tr>' +
        rows.map(x => "<tr><td>" + esc(x.name) + "</td><td>" + pfIcon(x.status) + " " + esc(x.status) +
          "</td><td>" + esc((x.note || x.error || "").slice(0, 90)) + "</td></tr>").join("") +
        "</table>"
      : '<p class="chat-hint">尚未开始。填好题目点「▶ 启动全流程」。</p>';
  }
  const rep = $("pf-report");
  if (rep) {
    // 一律以最新状态重写（不再"round 为空就保持原样"）——
    // 否则启动时写入的"执行中"提示会一直留在那里，流程结束后看着像没跑完。
    rep.innerHTML = r.round
      ? "<b>校正/当前题目：</b>" + esc(r.topic || "") +
        "　<b>盲审轮次：</b>" + (r.round || 0) +
        "　<b>均分轨迹：</b>" + esc((r.scores || []).join(" → ") || "—") +
        (r.done ? "　<b style='color:var(--ok,#0a8)'>✅ 已达标</b>" : "") +
        (r.outputs && Object.keys(r.outputs).length
          ? "<br><b>产物：</b>" + esc(Object.keys(r.outputs).join("、")) : "")
      : (r.topic ? "<b>当前题目：</b>" + esc(r.topic) : "");
  }
  // 实验卡只在"本轮确实有环节记录"时展示：整轮跑完归零后 stages 为空 → 这张卡也回到未开始，
  // 让「论文创作」页真的干净。想回看某篇论文当时怎么做的实验，去「实验与数据 → 实验台账」
  // 的「论文实验总览」按论文选（那边的数据是保留下来的）。
  renderPfExperiment(Object.keys(r.stages || {}).length ? r.experiment : null);
}

// —— 实验设计面板：把「怎么设计、怎么做的」可视化 ——
// 渲染成 HTML 字符串，**论文创作页与实验台账页共用**（原来实验台账另抄了一份，容易漂移）。
//   opts.extra：插在 chips 行右侧的附加 HTML（例：实验台账页的「导入台账」按钮）
function renderPfExpHTML(exp, opts) {
  opts = opts || {};
  const st = exp.stages || {};
  const chip = (sid, label) => {
    const s = st[sid] || {};
    const ic = { ok: "✅", fail: "❌", blocked: "⛔", warn: "⚠️", todo: "○", run: "…" }[s.status] || "○";
    return '<span class="chip">' + ic + ' ' + label + '</span>';
  };
  // 1) 实验设计说明
  const planMd = exp.plan_md ? renderMarkdown(exp.plan_md) : '<p class="chat-hint">（无方案说明）</p>';
  // 2) 结果表
  let tbl = "";
  if ((exp.table || []).length) {
    const groups = {};
    exp.table.forEach(r => (groups[r.group] = groups[r.group] || []).push(r));
    const rows = Object.entries(groups).map(([g, items]) =>
      '<tr><td rowspan="' + items.length + '" style="vertical-align:top"><b>' + esc(g) + '</b></td>' +
      items.map((it, i) => (i ? "" : "") + '<td>' + esc(it.metric) + '</td>' +
        '<td>' + (it.mean != null ? Number(it.mean).toFixed(4) : "—") + '</td>' +
        '<td>' + (it.std != null ? "±" + Number(it.std).toFixed(4) : "—") + '</td></tr>').join("")).join("");
    tbl = '<table class="tbl" style="margin-top:10px"><tr><th>分组</th><th>指标</th><th>均值</th><th>±std</th></tr>' +
      rows + '</table>';
  }
  // 3) 分析
  const analysis = exp.analysis ? renderMarkdown(exp.analysis) : '<p class="chat-hint">（结果分析尚未生成）</p>';
  // 4) 脚本折叠 + 下载（训练代码可下载到本地复现/训练）
  const token = getToken();
  const script = exp.script_text
    ? '<details style="margin-top:10px"><summary>查看实验脚本（' + esc(exp.script_path || "exp_uav_ids.py") +
      '，来源：' + (exp.script_source === "ai" ? "AI 生成" : "内置兜底") + '）</summary>' +
      '<pre style="max-height:360px;overflow:auto;background:var(--code-bg);color:var(--code-fg);padding:10px;border-radius:8px;font-size:11.5px;line-height:1.5">' +
      esc(exp.script_text) + '</pre></details>'
    : "";
  // 下载按钮（脚本 + 结果 JSON），供本地复现
  const dl = '<div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:12px">' +
    '<a class="run ghost" style="margin-top:0;text-decoration:none;padding:7px 14px;display:inline-block" href="/download/exp_script/?token=' + encodeURIComponent(token) + '" download="exp_uav_ids.py">下载训练脚本</a>' +
    '<a class="run ghost" style="margin-top:0;text-decoration:none;padding:7px 14px;display:inline-block" href="/download/exp_results/?token=' + encodeURIComponent(token) + '" download="results.json">下载实验结果 JSON</a>' +
    '<span style="font-size:11.5px;color:var(--muted);align-self:center">下载后可用本机 Python（numpy/scikit-learn）复现训练</span></div>';

  return '<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:10px">' +
      chip("exp_plan", "方案") + chip("exp_script", "脚本") + chip("exp_run", "执行") +
      chip("exp_analyze", "分析") + chip("assets", "图表") +
      (opts.extra || "") +
    '</div>' +
    '<h5 style="margin:8px 0 4px;color:var(--accent2);font-size:13px">实验设计说明</h5>' +
    '<div class="md" style="font-size:13px">' + planMd + '</div>' +
    (tbl ? '<h5 style="margin:12px 0 4px;color:var(--accent2);font-size:13px">真实结果（results.json）</h5>' + tbl : "") +
    '<h5 style="margin:12px 0 4px;color:var(--accent2);font-size:13px">结果分析</h5>' +
    '<div class="md" style="font-size:13px">' + analysis + '</div>' +
    script +
    (exp.script_text ? dl : "");
}
function renderPfExperiment(exp) {
  const box = $("pf-exp");
  if (!box) return;
  if (!exp || !exp.plan) {
    box.innerHTML = '<p class="chat-hint">尚未生成实验方案。跑完「实验方案 → 脚本 → 执行」后，这里会展示实验设计全貌。</p>';
    return;
  }
  box.innerHTML = renderPfExpHTML(exp);
}
const pfRun = async () => {
  const topic = ($("pf-topic") || {}).value || "";
  if (!topic.trim()) { setStatus("pf-report", "请先填写论文题目", "err"); return; }
  setStatus("pf-report", "已提交，后台执行中（约 20–40 分钟），页面每 20 秒自动刷新…");
  const r = await post("paperflow", { action: "run", topic: topic });
  setStatus("pf-report", r && r.ok ? "已启动" : ((r && r.error) || "启动失败"), r && r.ok ? "ok" : "err");
};


// ================================================================
// 实时运行监控（工作台置顶面板 + 论文创作页内嵌实时条）
// ================================================================
const LIVE_ZH = { ok: "完成", warn: "注意", fail: "失败", blocked: "受阻", skip: "跳过", run: "进行中", todo: "待开始" };
let _liveTimer = null;
function _paneVisible(tab) {
  const el = document.querySelector('[data-pane="' + tab + '"]');
  return el && !el.classList.contains("hidden");
}
function _fmtSec(s) {
  s = Math.max(0, Math.round(s || 0));
  return (s >= 3600 ? Math.floor(s / 3600) + "h" : "") + Math.floor((s % 3600) / 60) + "m" + (s % 60) + "s";
}
async function startLive() {
  liveTick();
  if (!_liveTimer) _liveTimer = setInterval(liveTick, 2500);
}
async function liveTick() {
  if (!_paneVisible("workbench") && !_paneVisible("thesis")) return;
  const d = await post("runstate", { action: "state" });
  if (d && d.ok) renderLive(d);
}
// ---------------- 实时运行监控：折叠 / 展开 ----------------
// 规则：没有论文在跑（且非中断）→ 自动折叠，让工作台把空间让给任务历史；
//       有任务在跑或已中断 → 自动展开；用户手动开合过则不再自动干预。
let _livePinned = false;
let _liveGuideSig = "";   // 运行状态签名：变化时刷新写作向导
let _liveWasRunning = false;   // 上一帧是否在运行 —— 用于捕捉"刚跑完"这一跳变

function liveSetCollapsed(on) {
  const box = $("wb-live");
  if (!box) return;
  on = !!on;
  if (box.classList.contains("is-collapsed") === on) return;   // 无变化，避免频繁改 DOM
  setCardCollapsed(box, on);
}

function liveToggle() {
  const box = $("wb-live");
  if (!box) return;
  _livePinned = true;                                        // 用户已接管
  liveSetCollapsed(!box.classList.contains("is-collapsed"));
}

function liveAuto(running, inter) {
  if (running || inter) {
    if (running) _livePinned = false;                        // 新一轮运行开始 → 交回自动
    liveSetCollapsed(false);
    return;
  }
  if (!_livePinned) liveSetCollapsed(true);
}

(function bindLiveHead() {
  const h = $("live-head");                                    // 点标题栏也能开合（键盘操作交给按钮）
  if (h) h.addEventListener("click", () => liveToggle());
  const lf = $("live-fold");                                   // 药丸按钮：阻止冒泡，避免与头部点击叠加
  if (lf) lf.addEventListener("click", ev => { ev.stopPropagation(); liveToggle(); });
})();

// 运行结束：把**只在运行期成立**的临时提示清空（"启动中…"、"已在后台启动，页面每 20 秒自动刷新进度"、
// "已提交，后台执行中（约 20–40 分钟）"）。这些提示在启动时写入，以前没有任何地方负责清除，
// 流程跑完后还一直挂在页面上 —— 看起来像"还没结束"。
function clearRunHint() {
  setStatus("pl-status", "");
  const rep = $("pf-report");
  if (rep && /执行中|已提交|启动中/.test(rep.textContent || "")) rep.textContent = "";
}

// 运行状态一变（推进 / 结束）就同步「论文创作」侧的面板：
//   · 推进中（justFinished=false）：写作向导十步走（refreshGuide）+ 全流程环节表与题目/盲审摘要
//     （pfRefresh）+ 选题链路明细（plLoadState）—— 让用户看到实时进度。
//   · 刚跑完（justFinished=true）：**论文全流程**跑完 → 该任务的选题链路 / 论文链路 / 写作向导
//     整体归零成「未开始」（resetTaskRun），工作台总览数字与两条链路卡同步归零；
//     选题链路跑完则只清运行期提示、**保留结果**（文献/精读/问询是用户接着要读的）。
// 不在对应页签时只做"失效标记"，等切回来由 switchTab / bootWorkbench 补刷，避免白跑请求。
async function syncAfterRun(justFinished, tid, kind, okFin) {
  try {
    if (justFinished) {
      // 一整轮跑完 → 「论文创作」两个面板 + 工作台整体归零成「未开始」，准备下一篇。
      // 两个前提，缺一不可：
      //   · kind === "论文全流程"：只有它跑完才适合归零（产物 Word 终稿已存进「我的论文」）。
      //     单纯跑「选题链路」时**保留结果** —— 那些文献/精读/问询记录正是用户接下来要读的。
      //   · okFin：只有**跑成功**才归零。中途失败/被杀时若也清空，用户就看到不到
      //     "哪个环节 fail 了、为什么"，反而没法排查。
      if (kind === "论文全流程" && okFin) {
        // 流程状态归零成「未开始」便于跑下一篇，但**产物刻意保留**：
        // 论文终稿 + 实验数据 + 脚本 + 图 + 报告仍在磁盘上，等用户下载。
        await resetTaskRun(tid, { silent: true });
        pfSaveShow(tid);                      // 跑完弹「保存成果」提示 + 下载按钮
      } else {
        clearRunHint();
      }
      return;
    }
    if (_paneVisible("thesis")) {
      await refreshGuide();
      pfRefresh();
      plLoadState();
    }
  } catch (e) { /* 静默：刷新失败不应影响实时监控 */ }
}

// ---------------- 保存成果（跑完提示下载；不下载则 30 天后自动清除） ----------------
// 口径（用户定）：论文跑完 → 询问是否下载「实验数据 + 实验脚本 + 论文 + 结果图」；
//   未下载 → 只保留 30 天，到期自动清除（每条论文显示删除倒计时）；
//   下载过 → 转长期保留，不再倒计时。倒计时与到期清除的后端在 tasks.py / artifacts.py。
function pfSaveHide() {
  const c = $("pf-save");
  if (c) c.classList.add("hidden");
}
// 切换「本次任务」时按该论文的保留状态决定是否展示（已下载/已清除/未跑完 → 收起）
async function pfSaveSync(tid) {
  const t = (tid || "").trim() || tkCur();
  if (!t) { pfSaveHide(); return; }
  const c = $("pf-save"), b = $("pf-save-body");
  if (!c || !b) return;
  let ret = {}, files = [];
  try {
    const r = await post("task", { action: "retention", id: t });
    if (r && r.ok) { ret = r.retention || {}; files = r.files || []; }
  } catch (e) { /* 静默：取不到就按"没有可下载产物"处理 */ }
  if (!files.length || ret.cleared_at) {   // 无产物 / 已被清除 → 不占版面
    pfSaveHide();
    return;
  }
  c.classList.remove("hidden");
  const title = ((tkFind(t) || {}).title || "（未命名论文）");
  const isKeep = !!ret.keep;
  const list = files.map(n => '<code>' + esc(n) + '</code>').join("、");
  const dlUrl = "/download/artifacts/?task_id=" + encodeURIComponent(t) +
    "&token=" + encodeURIComponent(getToken());
  b.innerHTML =
    '<p class="sec-sub" style="margin:4px 0 10px">论文已跑完。本篇（' + esc(title.slice(0, 48)) + '）可下载成果共 <b>'
    + files.length + '</b> 个文件：' + list + '</p>'
    + '<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">'
    + '<a class="run" style="margin-top:0;text-decoration:none;padding:8px 16px;display:inline-block" href="'
    + dlUrl + '" download>下载成果包（zip）</a>'
    + '<button class="run ghost" id="pf-save-later" style="margin-top:0">暂不下载</button>'
    + '<span style="font-size:12px;color:' + (isKeep ? "var(--ok,#0a8)" : "var(--warn,#c60)")
    + ';align-self:center">'
    + (isKeep ? "已下载，转长期保留，不再倒计时。"
              : "若不下载，仅保留 30 天，到期后自动清除；下载后转长期保留。")
    + '</span></div>'
    + '<p class="sec-sub" style="margin:10px 0 0">包内含论文终稿（Word / Markdown）、实验中真实跑出的数据、可本地复现的实验脚本、结果图与版式/质量报告，并附 README 说明各文件用途。下载后可脱离本系统长期保存与复现。</p>';
  const later = $("pf-save-later");
  if (later) later.addEventListener("click", () => pfSaveHide());
}
// 兼容旧调用名（保留语义化入口）
function pfSaveShow(tid) { return pfSaveSync(tid); }

function renderLive(d) {
  const running = !!d.running, inter = !!d.interrupted;
  liveAuto(running, inter);
  // 流程推进（或刚结束）时同步刷新「论文创作」侧的面板：
  // 写作向导十步走（论文链路会回写）+ 全流程环节表 + 选题链路明细。
  // 以前只有论文创作页自己的 20s 定时器在刷，刚跑完那一刻看到的还是旧状态 / 像没跑完。
  // 跑完那一刻（justFinished）另走"整体归零成未开始"的分支，见 syncAfterRun。
  const _gsig = (d.kind || "") + "|" + (running ? 1 : 0) + "|" +
    (((d.progress || {}).done) || 0) + "|" + (d.finished_at || "");
  const justFinished = _liveWasRunning && !running;          // 本帧刚由"运行中"变为"已结束"
  const _okFin = !!(d.result && d.result.ok);                // 本轮是否**成功**收尾（失败时保留现场供排查）
  if (_gsig !== _liveGuideSig || justFinished) {
    _liveGuideSig = _gsig;
    syncAfterRun(justFinished, d.task_id, d.kind, _okFin);
  }
  _liveWasRunning = running;
  const pct = ((d.progress || {}).percent) || 0;
  const cur = d.current || "";
  const head = (d.kind || "全流程") + (d.title ? "：" + d.title : "");
  // —— 工作台面板 ——
  if ($("live-title")) {
    $("live-title").textContent = running ? head : (d.finished_at ? "最近一次运行：" + head : "当前没有正在执行的任务");
  }
  if ($("live-meta")) {
    // 「盲审轮次」是**某一篇论文**的属性，不是运行状态的一部分：只有在真有运行
    // （进行中 / 已中断）时才在监控面板显示。空闲时 d.pf_round 取到的是「当前任务」
    // 的残留数字，会让空转的面板看起来像还在跑——所以空闲一律不显示，
    // 历史论文的轮次改由「工作总览 → 论文盲审轮次」卡片承载。
    const showRound = (running || inter) && d.pf_round;
    $("live-meta").innerHTML = (running ? '<span class="live-dot on"></span>运行中'
      : inter ? '<span class="live-dot err"></span>已中断（进程可能被终止）'
      : '<span class="live-dot off"></span>空闲') +
      (showRound ? '<br>盲审轮次：' + d.pf_round + (d.pf_scores && d.pf_scores.length ? '（均分 ' + d.pf_scores.join(" → ") + '）' : '') : '') +
      (d.updated_at ? '<br>更新于 ' + esc(d.updated_at) : '');
  }
  if ($("live-now")) {
    $("live-now").innerHTML = running
      ? '正在执行：<span class="cur">' + esc(cur || "准备中") + '</span>　·　已用时 ' + _fmtSec(d.elapsed_sec) +
        '　·　已完成 ' + ((d.progress || {}).done || 0) + ' / ' + ((d.progress || {}).total || 0) + ' 环节'
      : (d.finished_at ? '结束于 ' + esc(d.finished_at) + '　·　' + esc((d.result || {}).note || "") : "点击「论文创作 → 开始全流程」后，这里会实时显示每一步。");
  }
  if ($("live-bar")) $("live-bar").style.width = pct + "%";
  if ($("live-steps")) {
    const rows = (d.steps || []).slice().reverse();
    $("live-steps").innerHTML = rows.length ? rows.map(x => {
      const cls = x.status === "run" ? "run" : (x.status === "fail" || x.status === "blocked") ? "fail" : (x.status === "ok" ? "ok" : "");
      return '<div class="live-step ' + cls + '"><span class="st">' + (LIVE_ZH[x.status] || x.status || "") + '</span>' +
        '<span class="nm">' + esc(x.name || "") + (x.note ? '<span class="note">' + esc(x.note) + '</span>' : '') + '</span>' +
        '<span class="sec">' + (x.sec ? x.sec + "s" : "") + '</span></div>';
    }).join("") : '<div class="live-step"><span class="st">—</span><span class="nm">暂无运行记录</span></div>';
  }
  if ($("live-log")) {
    const evs = (d.events || []);
    $("live-log").innerHTML = evs.length ? evs.map(e =>
      '<div><span class="t">' + esc((e.ts || "").slice(11)) + '</span>' + esc(e.text || "") + '</div>').join("")
      : '<div>（等待任务启动）</div>';
    $("live-log").scrollTop = $("live-log").scrollHeight;
  }
  if ($("live-out")) {
    const o = d.outputs || {}, f = d.format || {}, a = d.assets || {};
    const bits = [];
    if (Object.keys(o).length) bits.push("产物：<b>" + esc(Object.keys(o).join("、")) + "</b>");
    if (a.figures) bits.push("图表：<b>" + a.figures + "</b> 张 / 参考文献 <b>" + (a.refs || 0) + "</b> 条");
    if (f.stats) bits.push("版式：图 <b>" + (f.stats.pictures || 0) + "</b> / 表 <b>" + (f.stats.tables || 0) +
      "</b> / 参考文献 <b>" + (f.stats.refs || 0) + "</b> 条" + (f.ok ? "（自检通过）" : "（自检有问题）"));
    if (d.mypaper_id) bits.push("已存入「我的论文」（条目 " + esc(d.mypaper_id) + "）");
    $("live-out").innerHTML = bits.join("　·　");
  }
  // —— 论文创作页内嵌条 ——
  if ($("pf-live-cur")) {
    $("pf-live-cur").innerHTML = running
      ? '<b>运行中</b>　正在执行：<span style="color:var(--accent);font-weight:600">' + esc(cur || "准备中") + '</span>'
      : (inter ? '<b style="color:var(--err)">已中断</b>　可点「断点续跑」继续'
               : (d.finished_at ? '最近一次运行已结束（' + esc(d.finished_at) + '）' : "当前没有正在执行的任务"));
  }
  if ($("pf-live-meta")) {
    $("pf-live-meta").textContent = (running || inter ? "已用时 " + _fmtSec(d.elapsed_sec) + "　·　" : "") +
      "完成 " + ((d.progress || {}).done || 0) + " / " + ((d.progress || {}).total || 0);
  }
  if ($("pf-live-bar")) $("pf-live-bar").style.width = pct + "%";
  if ($("pf-live-log")) {
    const evs = (d.events || []).slice(-8);
    $("pf-live-log").innerHTML = evs.length ? evs.map(e =>
      '<div>' + esc((e.ts || "").slice(11)) + "　" + esc(e.text || "") + '</div>').join("")
      : "（点击「开始全流程」后，这里会实时显示每一步在做什么）";
    $("pf-live-log").scrollTop = $("pf-live-log").scrollHeight;
  }
}


// ================================================================
// 质量门禁体检（六项确定性检查）
// 说明：原「内置思考方向／内置技能」独立页（data-tab=builtin）已在 v1.12.0 并入
// 论文全流程（技能前置注入 + 确定性门禁），因此体检的唯一界面入口就落在论文创作页。
// 六项检查与后端 builtin.gate_report 的键一一对应，不看模型脸色。
// ================================================================
const PF_GATES = [
  ["hygiene", "正文卫生 artifact-hygiene"],
  ["numbers", "数字溯源 evidence-first"],
  ["plan", "占位符 no-placeholder-plan"],
  ["refs", "引用可溯源 refs-traceable"],
  ["figures", "图表可溯源 figure-integrity"],
  ["degenerate", "结果有效性 evidence-first"],
];
let _pfGateBound = false;
function pfGateBind() {
  if (_pfGateBound || !$("pf-gate")) return;
  _pfGateBound = true;
  $("pf-gate").addEventListener("click", pfGate);
}
function _pfGateLine(t, o) {
  const p = ["### " + t + " " + (o.ok ? "✅ 通过" : "⚠️ 待处理"), "", o.note || ""];
  if (o.headers && o.headers.length) p.push("", "版式标记混入：" + o.headers.map(x => "`" + x.replace(/\n/g, " ") + "`").join(" / "));
  if (o.author_placeholders && o.author_placeholders.length) p.push("", "作者/单位占位符：`" + o.author_placeholders.join("`、`") + "`");
  if (o.en_abstract_cjk) p.push("", "英文摘要段混入中文 " + o.en_abstract_cjk + " 字（中英混排）");
  if (o.hits && o.hits.length) p.push("", "命中：`" + o.hits.join("`、`") + "`");
  if (o.unsourced && o.unsourced.length) p.push("", "无来源数字 " + o.unsourced.length + " 个（池 " + (o.pool_size || 0) + " 个，共查 " + (o.total_numbers || 0) + " 处），例：`" + o.unsourced.slice(0, 12).join("`、`") + "`");
  if (o.orphan && o.orphan.length) p.push("", "只列不引的条目：" + o.orphan.length + " 条（" + o.orphan.slice(0, 12).join("、") + "）");
  if (o.no_link) p.push("", "无链接/DOI 的条目：" + o.no_link + " 条");
  if (o.missing && o.missing.length) p.push("", "缺失图文件：`" + o.missing.join("`、`") + "`");
  if (o.dup_titles && o.dup_titles.length) p.push("", "重复标题：" + o.dup_titles.join("、"));
  if (o.metrics && Object.keys(o.metrics).length) p.push("", "实测指标：" + Object.keys(o.metrics).map(k => k + "=" + o.metrics[k]).join("、"));
  return p.join("\n");
}
async function pfGate() {
  setStatus("pf-gate-status", "门禁体检中（正文卫生 / 数字溯源 / 占位符 / 引用 / 图表 / 结果有效性）…");
  const r = await post("builtin", { action: "gate" });
  if (!r || !r.ok) { setStatus("pf-gate-status", (r && r.error) || "体检失败", "err"); return; }
  const g = r.gate || {};
  const rd = r.readiness || {};
  const bad = PF_GATES.filter(kv => !(g[kv[0]] || {}).ok);
  const okAll = !bad.length;
  const co = r.consistency || {};
  const head = [
    "## 质量门禁体检" + (r.task_id ? "（任务 " + r.task_id + "）" : ""),
    "",
    (co.applicable && !co.ok ? "**⛔ 产物一致性异常**：" + co.note
      + "　（请确认本任务目录下是否混入了历史产物，详见 `data/paperflow/" + r.task_id + "/`）\n" : ""),
    "**结论**：" + (okAll ? "六项全部通过" : "有 " + bad.length + " 项待处理 —— "
      + bad.map(kv => kv[1].split(" ")[0]).join("、")),
    "",
    "**体检对象**：`" + (r.source_file || "—") + "`"
      + (co.applicable ? "　产物一致性：" + (co.ok ? "✅ 通过" : "⚠️ 异常") : ""),
    "",
    "**前置门槛**：" + (rd.ok ? "已满足" : "未满足")
      + "（文献池 " + (rd.refs || 0) + " 篇 / 问询 " + (rd.rounds || 0) + " 轮；要求 ≥"
      + (rd.min_refs || 10) + " 篇、≥" + (rd.min_rounds || 7) + " 轮）"
      + (rd.ok ? "" : " —— " + (rd.note || "")),
  ].join("\n");
  if ($("pf-gate-out")) {
    $("pf-gate-out").innerHTML = renderMarkdown(head + "\n\n"
      + PF_GATES.map(kv => _pfGateLine(kv[1], g[kv[0]] || {})).join("\n\n"));
  }
  setStatus("pf-gate-status", okAll ? "六项全部通过" : "有 " + bad.length + " 项待处理（详见下方）", okAll ? "ok" : "warn");
}


// ================================================================
// 工作台（总览）
// ================================================================
let _wbLoaded = false;
let _mentorStatus = null;
async function loadMentorStatus() {
  try { const r = await post("mentor", { action: "status" }); _mentorStatus = (r && r.ok) ? r : null; }
  catch (e) { _mentorStatus = null; }
  return _mentorStatus;
}
// 工作台「论文任务历史」：列出每篇论文（题目/类型/创建/跑完/状态/得分/目标期刊），可点击切换
function renderWbTasks(d) {
  const box = $("wb-task-list");
  if (!box) return;
  const rows = (d && d.tasks) || tkItems();
  if (!rows.length) {
    box.innerHTML = '<p class="chat-hint">还没有论文任务。到「论文创作」填研究方向或题目，点「开始全流程」即会创建第一篇。</p>';
    return;
  }
  const STC = { done: "var(--ok)", active: "var(--accent)", aborted: "var(--warn)" };
  const isStudent = ME && ME.role === "member";
  const mentorHint = (isStudent && _mentorStatus && !_mentorStatus.teacher)
    ? '<p class="chat-hint" style="color:var(--warn)">学生账户需先绑定指导教师才能创建论文：请在下方「用户目录」向教师申请指导，教师确认后即可开题。</p>'
    : "";
  box.innerHTML = mentorHint
    + '<table class="tbl"><tr><th>题目 / 方向</th><th>输入类型</th><th>模型</th><th>创建</th>'
    + '<th>跑完时间</th><th>状态</th><th>盲审得分</th><th>目标期刊</th><th>投稿分析</th><th></th></tr>'
    + rows.map(t =>
      '<tr><td>' + (t.current ? '<span class="chip" style="margin-right:6px">当前</span>' : "")
      + (t.shared ? '<span class="chip" style="margin-right:6px" title="教师共享">共享·' + esc(t.owner_display || "") + '</span>' : "")
      + esc((t.title || "（未命名论文）").slice(0, 66))
      + (t.direction && t.input_type === "direction" ? '<div style="font-size:11px;color:var(--muted);margin-top:2px">方向：' + esc(t.direction.slice(0, 40)) + '</div>' : "")
      + '</td>'
      + '<td>' + (t.input_type === "direction" ? "研究方向" : "完整题目") + '</td>'
      + '<td>' + esc(t.model_name || "—") + '</td>'
      + '<td>' + esc(t.created || "—") + '</td>'
      + '<td>' + esc(t.finished || "—") + '</td>'
      + '<td style="color:' + (STC[t.status] || "var(--muted)") + '">' + esc(t.status_label || "—") + '</td>'
      + '<td>' + (t.score != null ? '<b>' + t.score + '</b>' : "—") + '</td>'
      + '<td>' + esc(t.target_journal || "—") + '</td>'
      + '<td>' + (t.journal_analysis ? '<span class="tag">已生成</span>' : (t.journal_analysis_ts ? "—" : "—")) + '</td>'
      + '<td>' + (t.current ? "" : '<button class="btn-mini" data-ac="tk-switch" data-id="' + esc(t.id) + '">切换到该论文</button>')
      + (ME && ME.role === "teacher" ? ' <button class="btn-mini" data-ac="tk-share" data-id="' + esc(t.id) + '">' + (t.shared_to_students && t.shared_to_students.length ? "取消共享" : "共享给学生") + '</button>' : "")
      + ' <button class="btn-mini" data-ac="tk-reset" data-id="' + esc(t.id) + '">重置进度</button>'
      + ' <button class="btn-mini danger" data-ac="tk-del" data-id="' + esc(t.id) + '">删除</button></td></tr>').join("")
    + '</table>'
    + '<p class="chat-hint">切换任务后，本页的流程环节、文献检索/精读记录、「我的论文」都会显示该论文的数据。'
    + '删除任务只移除该论文的流程状态，不影响「我的论文」里已入库的 Word。'
    + '重置进度：把该论文的流程状态清回「未开始」，保留已收录的文献与缓存，可重新跑全流程。</p>';
}
if ($("wb-task-list")) $("wb-task-list").addEventListener("click", async (ev) => {
  const b = ev.target.closest("button.btn-mini");
  if (!b) return;
  const id = b.dataset.id;
  if (b.dataset.ac === "tk-switch") {
    await switchTask(id, async () => {
      _wbLoaded = false;
      await bootWorkbench(true);
      flash("已切换到该论文任务");
    });
    return;
  }
  if (b.dataset.ac === "tk-share") {
    const t = tkFind(id) || {};
    const r = await post("task", { action: "share", id });
    if (!r || !r.ok) { flash((r && r.error) || "共享操作失败"); return; }
    _TK_LIST = null; _wbLoaded = false;
    await bootWorkbench(true);
    flash(r.message || (r.shared ? "已共享给绑定学生" : "已取消共享"));
    return;
  }
  if (b.dataset.ac === "tk-reset") {
    const t = tkFind(id) || {};
    if (!confirm("确认重置论文任务「" + (t.title || id).slice(0, 40) + "」的进度？\n\n"
      + "流程状态清回「未开始」，可重新跑全流程；已收录的文献、缓存与「我的论文」里的 Word 不受影响。")) return;
    await resetTaskRun(id, { silent: true });
    _TK_LIST = null; _wbLoaded = false;
    await bootWorkbench(true);
    flash("已重置该论文任务的进度");
    return;
  }
  if (b.dataset.ac === "tk-del") {
    const t = tkFind(id) || {};
    if (!confirm("确认删除论文任务「" + (t.title || id).slice(0, 40) + "」？\n\n"
      + "将移除该论文的选题/实验/论文流程状态与缓存；「我的论文」里已生成的 Word 终稿不会被删除。")) return;
    const r = await post("task", { action: "del", id });
    if (!r || !r.ok) { flash((r && r.error) || "删除失败"); return; }
    _TK_LIST = r.items || []; _TK_CUR = (r.items || []).filter(x => x.current).map(x => x.id)[0] || "";
    _wbLoaded = false;
    await bootWorkbench(true);
    flash("已删除该论文任务");
  }
});
if ($("wb-record")) $("wb-record").addEventListener("click", () =>
  showPipelineRecords("wb-record-status", "wb-record-out", "wb-record-md", "wb-record-task"));
if ($("wb-record-task")) $("wb-record-task").addEventListener("change", () =>
  showPipelineRecords("wb-record-status", "wb-record-out", "wb-record-md", "wb-record-task"));

async function bootWorkbench(force) {
  startLive();
  if (_wbLoaded && !force) return;
  await loadMentorStatus();
  const box = $("wb-cards-body"), stT = $("wb-stages-topic"), stP = $("wb-stages-paper");
  const r = await post("workbench", { action: "overview" });
  if (!r || !r.ok) {
    if (box) box.innerHTML = '<p class="chat-hint">加载失败：' + esc((r && r.error) || "") + "</p>";
    return;
  }
  _wbLoaded = true;
  const d = r.data || {};
  _TK_LIST = d.tasks || _TK_LIST;
  _TK_CUR = d.current_task || _TK_CUR;
  renderWbTasks(d);
  tkSyncSelects(_TK_CUR);
  if (box) {
    const card = (label, value, sub) =>
      '<div class="card" style="flex:1;min-width:150px;margin:0;padding:14px 16px">' +
      '<div style="font-size:26px;font-weight:700">' + value + "</div>" +
      '<div style="color:var(--muted);font-size:12px;margin-top:4px">' + esc(label) + "</div>" +
      (sub ? '<div style="color:var(--muted);font-size:11px;margin-top:2px">' + esc(sub) + "</div>" : "") +
      "</div>";
    const g = d.guide || {};
    box.innerHTML =
      card("我的待办", d.bpm_todo || 0, "流程中心处理") +
      card("进行中流程", d.bpm_running || 0, "我发起的") +
      card("论文引导", (g.done || 0) + " / 10", "已完成的阶段") +
      card("全流程环节", d.pipeline_done + " / " + d.pipeline_total, "选题全流程") +
      card("论文盲审轮次", d.pf_round || 0, d.pf_done ? "已达标" : (d.pf_round ? "迭代中" : "未开始"));
  }
  // —— 两条链路拆成两张置顶的折叠卡（默认折叠，折叠态仍显示完成度徽标）——
  // 「全是待开始」＝这一轮压根还没动过 → 不铺一整张空表，直接给提示（与「论文创作」页的
  // "未开始"口径一致：没有进度就不摆进度）。只要有一个环节动过，就照常铺全表
  // （这样"下一个环节是什么"仍然看得见）。
  const allTodo = rs => !(rs || []).length || rs.every(x => !x.status || x.status === "todo");
  const rowsT = allTodo(d.pipeline_stages) ? []
    : (d.pipeline_stages || []).map(x => ({ name: x.name, status: x.status, note: (x.note || x.error || "").slice(0, 90) }));
  const rowsP = allTodo(d.pf_stages) ? []
    : (d.pf_stages || []).map(x => ({ name: x.name, status: x.status, note: (x.note || x.error || "").slice(0, 90) }));
  if (stT) stT.innerHTML = rowsT.length ? wbStageRows(rowsT)
    : '<p class="chat-hint">暂无选题链路记录。到「论文创作」页执行「一键选题」，这里会实时显示选题 → 调研 → 问询定题每一步。</p>';
  if (stP) stP.innerHTML = rowsP.length ? wbStageRows(rowsP)
    : '<p class="chat-hint">暂无论文链路记录。到「论文创作」页执行「开始全流程（论文）」，这里会显示实验 → 初稿 → 盲审 → 终稿全过程。</p>';
  wbChainSub("wb-chain-topic-sub", "选题 → 调研 → 问询定题", rowsT);
  wbChainSub("wb-chain-paper-sub", "实验 → 论文初稿 → 盲审 → 查重 → 终稿", rowsP);
  bindFolds();
}

// 链路卡折叠态徽标：折叠后仍能看到完成度 / 当前环节
function wbChainSub(id, base, rows) {
  const el = $(id);
  if (!el) return;
  if (!rows.length) { el.textContent = base; return; }
  const done = rows.filter(x => x.status === "ok" || x.status === "skip").length;
  const running = rows.find(x => x.status === "run");
  const bad = rows.find(x => x.status === "fail" || x.status === "blocked");
  let tag, cls;
  if (running) { tag = "进行中：" + running.name; cls = "run"; }
  else if (bad) { tag = (bad.status === "blocked" ? "受阻：" : "失败：") + bad.name; cls = "err"; }
  else if (done >= rows.length) { tag = "全部完成"; cls = "ok"; }
  else if (!done) { tag = "未开始"; cls = ""; }     // 一个环节都还没动 → 中性灰点，别写成"待继续"（看着像跑过一半）
  else { tag = "待继续"; cls = "warn"; }
  el.innerHTML = esc(base) + '<span class="cd-badge ' + cls + '"><span class="d"></span>' +
    done + "/" + rows.length + " 完成 · " + esc(tag) + "</span>";
}

// 单条链路的阶段行（卡片头已表达分组，这里只渲染行）
function wbStageRows(items) {
  const meta = { ok: ["完成", "var(--ok)"], warn: ["注意", "var(--warn)"], blocked: ["受阻", "var(--err)"], fail: ["失败", "var(--err)"], skip: ["跳过", "var(--muted)"], todo: ["待开始", "var(--muted)"] };
  let html = '<div style="display:flex;flex-direction:column;gap:6px">';
  items.forEach(r => {
    const m = meta[r.status] || ["进行中", "var(--accent)"];
    const runCls = r.status === "run" ? "live-step run" : "live-step " + (r.status === "ok" ? "ok" : (r.status === "fail" || r.status === "blocked" ? "fail" : ""));
    html += '<div class="' + runCls + '" style="background:var(--panel2);border:1px solid var(--border);border-radius:8px;padding:9px 12px;align-items:center">' +
      '<span class="st" style="width:auto;min-width:52px;color:' + m[1] + '">' + esc(m[0]) + '</span>' +
      '<span class="nm">' + esc(r.name) + '</span>' +
      (r.note ? '<span class="note" style="flex:1;text-align:right;min-width:120px">' + esc(r.note) + '</span>' : "") +
      '</div>';
  });
  return html + "</div>";
}

// —— 通用折叠：药丸按钮切换所属卡片的 is-collapsed ——
function setCardCollapsed(card, on) {
  if (!card) return;
  on = !!on;
  card.classList.toggle("is-collapsed", on);
  const btn = card.querySelector(".fold-btn");
  if (btn) {
    btn.setAttribute("aria-expanded", on ? "false" : "true");
    const t = btn.querySelector(".fold-txt");
    if (t) t.textContent = on ? "展开" : "收起";
  }
}
function bindFolds(root) {
  (root || document).querySelectorAll(".fold-btn[data-fold]").forEach(btn => {
    if (btn._fb) return;
    btn._fb = true;
    btn.addEventListener("click", ev => {
      ev.stopPropagation();
      const card = btn.closest(".card");
      if (!card) return;
      setCardCollapsed(card, !card.classList.contains("is-collapsed"));
    });
  });
}
