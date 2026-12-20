/* ============================================================
   公路边坡风险评估智能体 · 前端逻辑
   ============================================================ */
let sessionId = localStorage.getItem('slope.session') || null;
let activeUpload = false;
let activeChat = false;
let settingsData = null;
let searchTimer = null;
let docCount = null;
let currentFile = null; // 浮窗当前资料
let activeLib = localStorage.getItem('slope.library') || 'doc';

const $ = (id) => document.getElementById(id);
const now = () => new Date().toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' });

async function api(path, options = {}) {
  const opts = Object.assign({}, options);
  if (opts.body && typeof opts.body === 'string' && !opts.headers) {
    opts.headers = { 'Content-Type': 'application/json' };
  }
  const resp = await fetch(path, opts);
  let data = {};
  try { data = await resp.json(); } catch (_) { data = {}; }
  if (!resp.ok) throw new Error(data.detail || `请求失败（${resp.status}）`);
  return data;
}

async function ensureSession() {
  if (!sessionId) {
    const data = await api('/api/session', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
    });
    sessionId = data.session_id;
    localStorage.setItem('slope.session', sessionId);
  }
}

/* ---------------- 多会话 ---------------- */
function setSession(id) {
  sessionId = id;
  if (id) localStorage.setItem('slope.session', id);
  else localStorage.removeItem('slope.session');
}

async function loadSessions() {
  const box = $('conv-list');
  if (!box) return;
  try {
    const data = await api('/api/sessions');
    const items = data.sessions || [];
    $('conv-count').textContent = String(items.length);
    box.innerHTML = '';
    if (!items.length) {
      box.innerHTML = '<p class="empty">还没有对话</p>';
      return;
    }
    items.forEach((item) => {
      const row = document.createElement('div');
      row.className = `conv-item${item.session_id === sessionId ? ' active' : ''}`;
      row.innerHTML = `<div class="conv-main"><span class="conv-title"></span><span class="conv-meta"></span></div>
        <button class="conv-del" title="删除会话">✕</button>`;
      row.querySelector('.conv-title').textContent = item.title || '新对话';
      row.querySelector('.conv-meta').textContent = `${item.messages} 条 · ${timeAgo(item.last_active_at)}`;
      row.addEventListener('click', () => switchSession(item.session_id));
      row.querySelector('.conv-del').addEventListener('click', (e) => {
        e.stopPropagation();
        removeSession(item.session_id);
      });
      box.appendChild(row);
    });
  } catch (_) {
    /* 会话列表失败不影响对话 */
  }
}

function timeAgo(iso) {
  if (!iso) return '';
  const diff = (Date.now() - new Date(iso).getTime()) / 1000;
  if (diff < 60) return '刚刚';
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`;
  return `${Math.floor(diff / 86400)} 天前`;
}

async function switchSession(id) {
  if (activeChat) return;
  setSession(id);
  $('chat-flow').innerHTML = '';
  loadSessions();
  try {
    const data = await api(`/api/sessions/${id}/messages`);
    const messages = data.messages || [];
    if (!messages.length) {
      $('chat-flow').appendChild(welcomeClone());
      return;
    }
    messages.forEach((msg) => {
      if (msg.role === 'user') {
        addUserMsg(msg.content);
      } else {
        renderHistoryAnswer(msg.content);
      }
    });
    scrollBottom();
    if (messages.length && messages[messages.length - 1].role === 'user' && !activeChat) {
      try {
        const latest = await api(`/api/sessions/${sessionId}/runs/latest`);
        if (latest && latest.run && latest.run.status === 'running') {
          await resumeRun(latest.run.run_id);
        }
      } catch (_) {
        /* 查询失败不影响浏览 */
      }
    }
  } catch (_) {
    /* 忽略单次加载失败 */
  }
}

function welcomeClone() {
  const tpl = document.createElement('div');
  tpl.className = 'welcome';
  tpl.id = 'hero';
  tpl.innerHTML = `
    <h2>今天想了解哪一段边坡？</h2>
    <p>可以问规范条文、风险迹象、稳定状态，或者找相似工点的处置办法。</p>
    <div class="examples">
      <button data-question="大变形高风险边坡有哪些判定迹象？">大变形高风险边坡有哪些判定迹象？</button>
      <button data-question="排水设施检查包括哪些内容？">排水设施检查包括哪些内容？</button>
      <button data-question="某边坡暴雨工况稳定状态如何判断，需要哪些参数？">暴雨工况暴雨工况稳定状态怎么判断？</button>
    </div>
    <p class="welcome-meta"></p>`;
  tpl.querySelectorAll('[data-question]').forEach((b) =>
    b.addEventListener('click', () => {
      $('question').value = b.dataset.question;
      $('question').focus();
    }),
  );
  return tpl;
}

function renderHistoryAnswer(content) {
  let data = null;
  try {
    data = JSON.parse(content);
  } catch (_) {
    data = null;
  }
  if (!data || !data.answer) {
    const wrap = document.createElement('div');
    wrap.className = 'msg assistant';
    wrap.innerHTML = '<div class="role">助手</div><div class="body"><div class="answer ok"><div class="answer-md"></div></div></div>';
    wrap.querySelector('.answer-md').textContent = content;
    $('chat-flow').appendChild(wrap);
    return;
  }
  renderAnswer(data, data.answer.steps || []);
}

async function newChat() {
  if (activeChat) return;
  const data = await api('/api/session', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: '{}',
  });
  setSession(data.session_id);
  $('chat-flow').innerHTML = '';
  $('chat-flow').appendChild(welcomeClone());
  loadSessions();
  $('question').focus();
}

async function removeSession(id) {
  if (!confirm('删除这个会话及其消息？')) return;
  try {
    await api(`/api/sessions/${id}`, { method: 'DELETE' });
    if (id === sessionId) {
      setSession(null);
      $('chat-flow').innerHTML = '';
      $('chat-flow').appendChild(welcomeClone());
    }
    loadSessions();
  } catch (e) {
    $('chat-status').textContent = e.message;
  }
}

/* ---------------- 导入 ---------------- */
let pendingFiles = [];
let attachedFile = null;

function addFiles(fileList) {
  Array.from(fileList).forEach((file) => {
    const dup = pendingFiles.some((f) => f.name === file.name && f.size === file.size);
    if (!dup) pendingFiles.push(file);
  });
  renderPendingFiles();
}

function renderPendingFiles() {
  const box = $('selected-file');
  box.innerHTML = '';
  pendingFiles.forEach((file, index) => {
    const li = document.createElement('li');
    li.className = 'file-item';
    const label = document.createElement('span');
    label.textContent = `${file.name} · ${(file.size / 1024 / 1024).toFixed(1)} MB`;
    li.appendChild(label);
    const remove = document.createElement('button');
    remove.className = 'btn link';
    remove.textContent = '移除';
    remove.onclick = () => { pendingFiles.splice(index, 1); renderPendingFiles(); };
    li.appendChild(remove);
    box.appendChild(li);
  });
}

function syncLibraryUI() {
  const isRule = activeLib === 'rule';
  const label = $('manager-lib-label');
  if (label) label.textContent = isRule ? '规则库' : '边坡档案库';
  $('rule-text-wrap').classList.toggle('hidden', !isRule);
  $('pdf-file').setAttribute('accept', isRule ? '.pdf,.txt,.csv,.json' : '.pdf');
}

async function refreshRulesCount() {
  const span = $('rules-count');
  if (!span) return;
  try {
    const data = await api('/api/v5/files');
    const rows = (data.files || []).filter((x) => x.library === activeLib);
    const rules = rows.reduce((a, x) => a + ((x.counts || {}).rule_text || 0), 0);
    const slopes = rows.reduce((a, x) => a + ((x.counts || {}).slope_text || 0), 0);
    span.textContent = `解析 ${rows.length} 份 · 规则 ${rules} · 边坡 ${slopes}`;
    span.title = 'v5 解析结果统计';
  } catch (e) {
    span.textContent = '';
  }
}

function importRuleText(text) {
  return api('/api/rules/import', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text }),
  });
}

function addResultRow(text, ok = true) {
  const li = document.createElement('li');
  li.className = 'file-item';
  li.textContent = text;
  if (!ok) li.style.color = '#b91c1c';
  $('upload-result-list').appendChild(li);
}

function waitTask(id, onTick) {
  return new Promise((resolve) => {
    const tick = async () => {
      try {
        const d = await api(`/api/upload-tasks/${id}`);
        if (onTick) onTick(d);
        if (d.status === 'queued' || d.status === 'running') {
          setTimeout(tick, 1000);
          return;
        }
        resolve(d);
      } catch (e) {
        resolve({ status: 'failed', error: e.message });
      }
    };
    tick();
  });
}

function renderAttachChip() {
  const chip = $('attach-chip');
  if (!chip) return;
  if (!attachedFile) {
    chip.classList.add('hidden');
    chip.innerHTML = '';
    return;
  }
  chip.classList.remove('hidden');
  chip.innerHTML = '';
  const label = document.createElement('span');
  label.textContent = `${attachedFile.name} · ${(attachedFile.size / 1024 / 1024).toFixed(1)} MB，发送时上传`;
  chip.appendChild(label);
  const remove = document.createElement('button');
  remove.className = 'btn link';
  remove.textContent = '移除';
  remove.onclick = () => {
    attachedFile = null;
    $('chat-file').value = '';
    renderAttachChip();
  };
  chip.appendChild(remove);
}

function addNote(text, warn = false) {
  const wrap = document.createElement('div');
  wrap.className = 'msg system';
  wrap.innerHTML = `<div class="body"><div class="note${warn ? ' warn' : ''}"></div></div>`;
  wrap.querySelector('.note').textContent = text;
  $('chat-flow').appendChild(wrap);
  scrollBottom();
}

async function uploadFromChat(file) {
  const status = $('chat-status');
  status.textContent = `正在上传《${file.name}》…`;
  try {
    const form = new FormData();
    form.append('file', file);
    const info = await api('/api/chat/upload', { method: 'POST', body: form });
    const final = await waitTask(info.task_id, (d) => {
      status.textContent = `《${file.name}》${d.message || '处理中'}`;
    });
    if (final.status === 'succeeded') {
      const chunks = (final.result || {}).chunks || 0;
      addNote(`已把《${file.name}》归入${info.library === 'rule' ? '规则库' : '边坡档案库'}（${info.reason}），共 ${chunks} 段。`);
      loadKnowledge();
      refreshStatus();
      refreshRulesCount();
    } else {
      addNote(`《${file.name}》处理失败：${final.error || '未知错误'}`, true);
    }
  } catch (e) {
    addNote(`上传失败：${e.message}`, true);
  } finally {
    status.textContent = '';
  }
}

function showView(name) {
  const viewId = name === 'rule' || name === 'case' ? 'view-knowledge' : `view-${name}`;
  document.querySelectorAll('.view').forEach((v) => v.classList.toggle('active', v.id === viewId));
  document.querySelectorAll('.tab').forEach((b) => b.classList.toggle('active', b.dataset.view === name));
  if (location.hash !== `#${name}`) history.replaceState(null, '', `#${name}`);

  if (name === 'rule' || name === 'case') {
    activeLib = name === 'rule' ? 'rule' : 'doc';
    localStorage.setItem('slope.library', activeLib);
    activeViewId = localStorage.getItem(viewStorageKey()) || defaultViewId();
    viewParams = {};
    const title = $('kb-title');
    if (title) title.textContent = name === 'rule' ? '规则库' : '边坡档案库';
    const rulesCount = $('rules-count');
    if (rulesCount) rulesCount.style.display = name === 'rule' ? '' : 'none';
    if (name === 'rule') refreshRulesCount();
    if (window.__skipKnowledgeOnce) window.__skipKnowledgeOnce = false;
    else loadKnowledge();
  }
  if (name === 'settings') loadSettings();
}

function initView() {
  const raw = (location.hash || '#chat').slice(1);
  const selMatch = raw.match(/sel=(rule|slope):(\d+)/);
  const [name, rawSub] = raw.split(':');
  const sub = (rawSub || '').split('&')[0];
  const base = ['chat', 'rule', 'case', 'settings'].includes(name) ? name : 'chat';
  const hasDeepView = !!(sub && (base === 'rule' || base === 'case'));
  window.__skipKnowledgeOnce = hasDeepView;
  showView(base);
  if (hasDeepView) {
    activeViewId = sub;
    viewParams = {};
    raw.split('&').slice(1).forEach((pair) => {
      const eq = pair.indexOf('=');
      if (eq <= 0) return;
      const k = pair.slice(0, eq);
      const v = pair.slice(eq + 1);
      if (k === 'sel') return;
      viewParams[decodeURIComponent(k)] = decodeURIComponent(v);
    });
    localStorage.setItem(viewStorageKey(), activeViewId);
    const ready = loadKnowledge();
    if (selMatch) {
      ready.then(() => loadPreview(selMatch[1], Number(selMatch[2])));
    }
  }
}

/* ---------------- 状态 ---------------- */
async function refreshStatus() {
  try {
    const health = await api('/api/health');
    const models = health.models || {};
    const online = Object.values(models).filter(Boolean).length;
    const total = Object.keys(models).length || 3;
    $('model-hint').textContent = `模型 ${online}/${total}`;
    if (docCount != null) {
      $('doc-hint').textContent = `资料 ${docCount} 段`;
      const stats = $('hero-stats');
      if (stats) stats.textContent = `${docCount} 个资料内容块 · ${online}/${total} 个本地服务 · 数据不出内网`;
    }
  } catch (_) {
    $('model-hint').textContent = '模型未连接';
  }
}

/* ---------------- 消息 ---------------- */
function scrollBottom() {
  const flow = $('chat-flow');
  flow.scrollTop = flow.scrollHeight;
}

function addUserMsg(text) {
  const wrap = document.createElement('div');
  wrap.className = 'msg user';
  wrap.innerHTML = '<div class="role">你</div>';
  const bubble = document.createElement('div');
  bubble.className = 'bubble';
  bubble.textContent = text;
  wrap.appendChild(bubble);
  $('chat-flow').appendChild(wrap);
  scrollBottom();
}

const TOOL_LABEL = {
  rag_retrieve: '检索资料',
  rule_match: '匹配规则',
  knowledge_search: '关键词检索',
  knowledge_tree: '读取资料目录',
  chat_memory: '读取会话记录',
};

function addPending() {
  const wrap = document.createElement('div');
  wrap.className = 'msg assistant';
  wrap.innerHTML = `<div class="role">助手 · 分析中</div>
    <div class="body">
      <p class="pending-status">正在分析问题…</p>
      <div class="react-live">
        <p class="trace-title">分析过程</p>
        <ol class="trace-steps"></ol>
        <p class="pending-text thought"></p>
      </div>
    </div>`;
  $('chat-flow').appendChild(wrap);
  scrollBottom();
  return wrap;
}

function classify(text) {
  if (/不可用|失败|错误|未连接/.test(text)) return { cls: 'warn', label: '服务提醒' };
  if (/没匹配到|先不给等级|没找到/.test(text)) return { cls: 'warn', label: '未判定' };
  if (/不稳定|欠稳定|高风险|大变形/.test(text)) return { cls: 'risk', label: '风险提示' };
  return { cls: 'ok', label: '分析结果' };
}

function escapeHtml(text) {
  return String(text || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

function inlineMd(text) {
  return escapeHtml(text)
    .replace(/!\[([^\]]*)\]\(([^)]+)\)/g, '<img src="$2" alt="$1" loading="lazy">')
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/`([^`]+)`/g, '<code>$1</code>');
}

// 轻量 markdown：标题、列表、表格、加粗、行内代码
function mdToHtml(text) {
  const lines = String(text || '').split(/\r?\n/);
  const out = [];
  let table = [];
  let list = null;

  const flushTable = () => {
    if (!table.length) return;
    const rawRows = table.map((row) => row.split('|').slice(1, -1).map((cell) => cell.trim()));
    const isSepRow = (row) => row.length > 0 && row.every((c) => !c || /^:?-{2,}:?$/.test(c));
    const rows = rawRows.filter((row) => !isSepRow(row) && row.some((c) => c));
    if (!rows.length) { table = []; return; }
    const width = Math.max(...rows.map((r) => r.length));
    const norm = rows.map((r) => Array.from({ length: width }, (_, i) => r[i] || ''));
    const keep = norm[0].map((_, i) => norm.some((r) => r[i]));
    const clean = norm.map((r) => r.filter((_, i) => keep[i]));
    let head = clean.shift() || [];
    const mergeIdx = head.map((h, i) => (i > 0 && !String(h || '').trim() ? i : -1)).filter((i) => i >= 0);
    if (mergeIdx.length) {
      clean.forEach((row) => mergeIdx.forEach((i) => { row[i - 1] = `${row[i - 1] || ''} ${row[i] || ''}`.trim(); }));
      const drop = new Set(mergeIdx);
      head = head.filter((_, i) => !drop.has(i));
      clean.forEach((row) => { for (let i = row.length - 1; i >= 0; i -= 1) if (drop.has(i)) row.splice(i, 1); });
    }
    const width2 = head.length;
    const dataRows = clean.map((r) => Array.from({ length: width2 }, (_, i) => r[i] || ''));
    // 竖向合并：下面行的空单元格并入上一行的非空单元格（rowspan）
    const active = new Array(width2).fill(null);
    const cells = dataRows.map((row) => row.map((text) => ({ text, rowspan: 1, skip: false })));
    cells.forEach((row, ri) => {
      row.forEach((cell, ci) => {
        if (!String(cell.text).trim() && active[ci]) {
          active[ci].rowspan += 1;
          cell.skip = true;
        } else {
          active[ci] = cell;
        }
      });
    });
    let html = '<div class="table-wrap"><table><thead><tr>' + head.map((c) => `<th>${inlineMd(c)}</th>`).join('') + '</tr></thead><tbody>';
    cells.forEach((row) => {
      html += '<tr>' + row.filter((cell) => !cell.skip).map((cell) => `<td${cell.rowspan > 1 ? ` rowspan="${cell.rowspan}"` : ''}>${inlineMd(cell.text)}</td>`).join('') + '</tr>';
    });
    out.push(html + '</tbody></table></div>');
    table = [];
  };

  const flushList = () => {
    if (!list) return;
    out.push(`<${list.tag}>` + list.items.map((item) => `<li>${inlineMd(item)}</li>`).join('') + `</${list.tag}>`);
    list = null;
  };

  lines.forEach((raw) => {
    const line = raw.trim();
    if (line.startsWith('|') && line.endsWith('|') && line.length > 2) {
      flushList();
      table.push(line);
      return;
    }
    flushTable();
    if (!line) {
      flushList();
      return;
    }
    const head = line.match(/^(#{1,4})\s+(.*)$/);
    if (head) {
      flushList();
      const level = Math.min(4, head[1].length + 2);
      out.push(`<h${level}>${inlineMd(head[2])}</h${level}>`);
      return;
    }
    const ordered = line.match(/^\d+[.)]\s+(.*)$/);
    if (ordered) {
      if (!list || list.tag !== 'ol') {
        flushList();
        list = { tag: 'ol', items: [] };
      }
      list.items.push(ordered[1]);
      return;
    }
    const bullet = line.match(/^[-*]\s+(.*)$/);
    if (bullet) {
      if (!list || list.tag !== 'ul') {
        flushList();
        list = { tag: 'ul', items: [] };
      }
      list.items.push(bullet[1]);
      return;
    }
    flushList();
    out.push(`<p>${inlineMd(line)}</p>`);
  });

  flushTable();
  flushList();
  return out.join('');
}

function renderAnswer(data, steps = [], thinking = '') {
  const a = data.answer || {};
  const text = a.conclusion || '没有拿到答案';
  const { cls, label } = classify(text);
  const count = (a.evidence || []).length;

  const wrap = document.createElement('div');
  wrap.className = 'msg assistant';

  const role = document.createElement('div');
  role.className = 'role';
  role.textContent = `助手 · ${now()}`;

  const body = document.createElement('div');
  body.className = 'body';

  const card = document.createElement('div');
  card.className = `answer ${cls}`;

  const tag = document.createElement('p');
  tag.className = 'role';
  tag.textContent = label;

  const content = document.createElement('div');
  content.className = 'answer-md';
  content.innerHTML = mdToHtml(text);

  card.append(tag, content);
  if (a.notes) {
    const notes = document.createElement('div');
    notes.className = 'answer-md notes';
    notes.innerHTML = mdToHtml(a.notes);
    card.appendChild(notes);
  }
  if (count) {
    const more = document.createElement('button');
    more.className = 'more';
    more.textContent = `查看 ${count} 条依据`;
    more.addEventListener('click', () => {
      $('evidence-card').scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
    card.appendChild(more);
  }

  card.addEventListener('click', () => {
    document.querySelectorAll('.answer.selected').forEach((el) => el.classList.remove('selected'));
    card.classList.add('selected');
    renderEvidence(a.evidence || []);
  });

  body.appendChild(card);
  if (steps.length || thinking) {
    const trace = document.createElement('details');
    trace.className = 'react';
    const summary = document.createElement('summary');
    summary.textContent = `分析过程（${steps.length} 步）`;
    trace.appendChild(summary);
    if (steps.length) {
      const ol = document.createElement('ol');
      ol.className = 'trace-steps';
      steps.forEach((line) => {
        const li = document.createElement('li');
        li.textContent = line;
        ol.appendChild(li);
      });
      trace.appendChild(ol);
    }
    if (thinking) {
      const thought = document.createElement('p');
      thought.className = 'thought';
      thought.textContent = thinking.slice(0, 1500);
      trace.appendChild(thought);
    }
    body.appendChild(trace);
  }
  wrap.append(role, body);
  $('chat-flow').appendChild(wrap);
  scrollBottom();
  renderEvidence(a.evidence || []);
}

function renderEvidence(items) {
  $('evidence-count').textContent = String(items.length);
  const box = $('evidence');

  if (!items.length) {
    box.innerHTML = '<p class="empty">这次回答没有找到可引用的依据。</p>';
    return;
  }

  const groups = new Map();
  items.forEach((item) => {
    const key = item.spec || '未命名资料';
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(item);
  });

  box.innerHTML = '';
  groups.forEach((rows, spec) => {
    const group = document.createElement('div');
    group.className = 'group';

    const head = document.createElement('div');
    head.className = 'group-head';
    const name = document.createElement('b');
    name.textContent = spec;
    name.title = spec;
    const badge = document.createElement('span');
    badge.textContent = `${rows.length} 条`;
    head.append(name, badge);
    group.appendChild(head);

    rows.forEach((item) => {
      const row = document.createElement('button');
      row.className = 'evidence-row';

      const page = document.createElement('span');
      page.className = 'page';
      page.textContent = item.page != null
        ? `P${item.page}${item.page_end && item.page_end !== item.page ? '–' + item.page_end : ''}`
        : '—';

      const text = document.createElement('span');
      text.className = 'text';
      text.textContent = item.text || item.clause || '该条依据未附摘录';

      row.append(page, text);
      row.title = '点击在浮窗中查看';
      row.addEventListener('click', () => item.chunk_id && openChunk(item.chunk_id));
      group.appendChild(row);
    });

    box.appendChild(group);
  });
}

/* ---------------- 对话（SSE 流式） ---------------- */
function parseChunk(block) {
  let event = 'message';
  let data = '';
  for (const line of block.split('\n')) {
    if (line.startsWith('event: ')) event = line.slice(7).trim();
    else if (line.startsWith('data: ')) data += line.slice(6);
  }
  if (!data) return null;
  try {
    return { event, data: JSON.parse(data) };
  } catch (_) {
    return null;
  }
}

async function readStream(resp, onEvent) {
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buf = '';
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let idx = buf.indexOf('\n\n');
    while (idx >= 0) {
      const block = buf.slice(0, idx);
      buf = buf.slice(idx + 2);
      const evt = parseChunk(block);
      if (evt) onEvent(evt);
      idx = buf.indexOf('\n\n');
    }
  }
}

function handleStreamEvent(evt, pending) {
  const status = pending.querySelector('.pending-status');
  const text = pending.querySelector('.pending-text');

  if (evt.event === 'tool') {
    const d = evt.data || {};
    const steps = pending.querySelector('.trace-steps');
    const label = TOOL_LABEL[d.name] || d.name;
    if (d.status === 'running') {
      status.textContent = `正在${label}…`;
      if (steps) {
        const li = document.createElement('li');
        li.className = 'running';
        li.dataset.name = d.name;
        li.textContent = `调用 ${label}`;
        steps.appendChild(li);
      }
    } else {
      status.textContent = d.summary || '已完成一步';
      const li = steps && steps.querySelector(`li.running[data-name="${d.name}"]`);
      if (li) {
        li.className = 'done';
        li.textContent = `${label}：${d.summary || '完成'}`;
      }
    }
  } else if (evt.event === 'token') {
    status.textContent = '正在整理答复…';
    text.textContent += (evt.data && evt.data.text) || '';
    scrollBottom();
  } else if (evt.event === 'answer') {
    const trace = pending.querySelector('.trace-steps');
    const thought = pending.querySelector('.pending-text');
    const steps = trace ? Array.from(trace.children).map((li) => li.textContent) : [];
    const thinking = thought ? thought.textContent.trim() : '';
    pending.remove();
    renderAnswer(evt.data || {}, steps, thinking);
    $('chat-status').textContent = '已完成';
    loadSessions();
  } else if (evt.event === 'error') {
    pending.remove();
    $('chat-status').textContent = '请稍后重试';
    const detail = (evt.data && evt.data.detail) || '连接中断，请重试。';
    const wrap = document.createElement('div');
    wrap.className = 'msg assistant';
    wrap.innerHTML = '<div class="role">助手</div><div class="body"><div class="answer warn"><p class="role">服务提醒</p><h3>这次没有完成分析</h3><p></p></div></div>';
    wrap.querySelector('p:last-of-type').textContent = detail;
    $('chat-flow').appendChild(wrap);
    scrollBottom();
  }
}

async function send() {
  if (activeChat) return;
  const q = $('question').value.trim();
  if (!q && !attachedFile) return;

  if (attachedFile) {
    const file = attachedFile;
    attachedFile = null;
    $('chat-file').value = '';
    renderAttachChip();
    await uploadFromChat(file);
  }
  if (!q) return;

  activeChat = true;
  $('send-btn').disabled = true;
  $('chat-status').textContent = '正在分析…';

  try {
    await ensureSession();
    const hero = $('hero');
    if (hero) hero.classList.add('hidden');
    addUserMsg(q);
    $('question').value = '';
    $('question').style.height = 'auto';

    const pending = addPending();
    const res = await api('/api/runs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: sessionId, question: q }),
    });
    localStorage.setItem('activeRun', JSON.stringify({ run_id: res.run_id, session_id: sessionId }));
    await followRun(res.run_id, pending, 0);
    $('chat-status').textContent = '已完成';
    loadSessions();
  } catch (e) {
    $('chat-status').textContent = '出错了';
    const wrap = document.createElement('div');
    wrap.className = 'msg assistant';
    wrap.innerHTML = '<div class="role">助手</div><div class="body"><div class="answer warn"><p class="role">出错了</p><h3>这次没能完成</h3><p></p></div></div>';
    wrap.querySelector('p:last-of-type').textContent = e.message;
    $('chat-flow').appendChild(wrap);
  } finally {
    activeChat = false;
    $('send-btn').disabled = false;
  }
}

// 订阅后台运行：先补发历史事件，再实时续播；切页回来用同一 run_id 继续
function followRun(runId, pending, after) {
  return new Promise((resolve) => {
    const es = new EventSource(`/api/runs/${runId}/events?after=${after || 0}`);
    let settled = false;
    let state = {};
    try { state = JSON.parse(localStorage.getItem('activeRun')) || {}; } catch (_) { state = {}; }
    state.run_id = runId;
    state.session_id = sessionId;
    state.text = state.text || '';
    state.steps = state.steps || [];
    state.seq = after || 0;
    const persist = () => localStorage.setItem('activeRun', JSON.stringify(state));
    persist();
    const done = () => {
      if (settled) return;
      settled = true;
      es.close();
      resolve();
    };
    ['start', 'token', 'tool', 'answer', 'error'].forEach((name) => {
      es.addEventListener(name, (evt) => {
        let data = {};
        try { data = JSON.parse(evt.data || '{}'); } catch (_) { data = {}; }
        if (evt.lastEventId) state.seq = Number(evt.lastEventId);
        if (name === 'token') state.text += data.text || '';
        if (name === 'tool' && data.status === 'done') {
          state.steps.push(`${TOOL_LABEL[data.name] || data.name}：${data.summary || '完成'}`);
        }
        persist();
        handleStreamEvent({ event: name, data }, pending);
        if (name === 'answer' || name === 'error') {
          localStorage.removeItem('activeRun');
          done();
        }
      });
    });
    es.addEventListener('end', done);
    es.onerror = () => done();
  });
}

// 页面打开或切回来时，若还有未读完的运行，自动接着显示
async function resumeActiveRun() {
  const raw = localStorage.getItem('activeRun');
  if (!raw) return;
  let saved;
  try { saved = JSON.parse(raw); } catch (_) { return; }
  if (!saved.run_id) return;
  try {
    const info = await api(`/api/runs/${saved.run_id}`);
    if (info.status === 'done' || info.status === 'failed') {
      localStorage.removeItem('activeRun');
      return;
    }
    sessionId = saved.session_id || sessionId;
    activeChat = true;
    $('send-btn').disabled = true;
    const hero = $('hero');
    if (hero) hero.classList.add('hidden');
    const pending = addPending();
    const textBox = pending.querySelector('.pending-text');
    if (textBox) textBox.textContent = saved.text || '';
    const stepsBox = pending.querySelector('.trace-steps');
    (saved.steps || []).forEach((line) => {
      const li = document.createElement('li');
      li.className = 'done';
      li.textContent = line;
      if (stepsBox) stepsBox.appendChild(li);
    });
    $('chat-status').textContent = '继续生成…';
    await followRun(saved.run_id, pending, saved.seq || 0);
    localStorage.removeItem('activeRun');
    $('chat-status').textContent = '已完成';
    loadSessions();
  } catch (_) {
    localStorage.removeItem('activeRun');
  } finally {
    activeChat = false;
    $('send-btn').disabled = false;
  }
}

/* 部署后前端缓存自愈：版本变化自动刷新一次 */
(async function ensureFreshAssets() {
  try {
    const h = await api('/api/health');
    const key = 'slope.assetVersion';
    const seen = localStorage.getItem(key);
    localStorage.setItem(key, h.version);
    if (seen && seen !== h.version) location.reload();
  } catch (_) {}
})();

/* ---------------- 知识库多视图（后端驱动，前端只渲染） ---------------- */
const viewTabsCache = { rule: null, doc: null };
let activeViewId = '';
let viewParams = {};
let viewSeq = 0;
let previewSeq = 0;
let navTrail = [];
let suppressTrailPush = false;

const FILTER_LABELS = {
  q: '搜索',
  hazard: '灾害类型',
  family: '等级族',
  norm: '归一等级',
  source: '出处',
  route: '路线',
  file_id: '文件',
  miss: '缺失项',
  clause: '条款',
};
const CRUMB_ORDER = ['q', 'hazard', 'family', 'norm', 'route', 'source', 'file_id', 'miss', 'clause'];

function viewStorageKey(lib = activeLib) {
  return lib === 'rule' ? 'slope.view.rule' : 'slope.view.doc';
}

function defaultViewId(lib = activeLib) {
  return 'catalog';
}

function currentViewId() {
  if (!activeViewId) activeViewId = localStorage.getItem(viewStorageKey()) || defaultViewId();
  return activeViewId;
}

async function ensureViewTabs() {
  if (viewTabsCache.rule && viewTabsCache.doc) return;
  try {
    const [r, d] = await Promise.all([api('/api/views?library=rule'), api('/api/views?library=doc')]);
    viewTabsCache.rule = r.views || [];
    viewTabsCache.doc = d.views || [];
  } catch (_) {
    viewTabsCache.rule = viewTabsCache.rule || [];
    viewTabsCache.doc = viewTabsCache.doc || [];
  }
}

function currentViewMeta() {
  const list = viewTabsCache[activeLib] || [];
  return list.find((v) => v.id === currentViewId()) || null;
}

function renderViewTabs() {
  const box = $('kb-views');
  if (!box) return;
  box.innerHTML = '';
  const tabs = [
    { id: 'catalog', title: '资料目录', icon: '📁' },
    { id: 'drafts', title: '资源管理', icon: '🗂' },
  ].concat(viewTabsCache[activeLib] || []).concat([{ id: 'manager', title: '文件管理', icon: '⬆' }]);
  tabs.forEach((tab) => {
    const btn = document.createElement('button');
    btn.className = `kb-tab${tab.id === currentViewId() ? ' active' : ''}`;
    btn.dataset.view = tab.id;
    const ico = document.createElement('span');
    ico.className = 'ico';
    ico.textContent = tab.icon || '•';
    const label = document.createElement('span');
    label.textContent = tab.title;
    btn.append(ico, label);
    if (tab.pending) btn.title = tab.pending;
    btn.addEventListener('click', () => {
      activeViewId = tab.id;
      viewParams = {};
      crumbSelection = '';
      localStorage.setItem(viewStorageKey(), activeViewId);
      $('tree-query').value = '';
      history.replaceState(null, '', `#${activeLib === 'rule' ? 'rule' : 'case'}:${tab.id}`);
      renderViewTabs();
      loadKnowledge();
    });
    box.appendChild(btn);
  });
}

async function loadKnowledge() {
  await ensureViewTabs();
  const ids = (viewTabsCache[activeLib] || []).map((v) => v.id);
  const view = currentViewId();
  if (!['catalog', 'drafts', 'manager'].includes(view) && !ids.includes(view)) {
    activeViewId = defaultViewId();
    localStorage.setItem(viewStorageKey(), activeViewId);
  }
  renderViewTabs();
  const ws = $('kb-ws');
  const mgr = $('kb-manager');
  const cat = $('kb-catalog');
  const main = document.querySelector('.kb-main');
  if (ws) ws.classList.add('hidden');
  if (mgr) mgr.classList.add('hidden');
  if (cat) cat.classList.add('hidden');
  if (main) main.classList.remove('hidden');
  if (typeof stopManagerPoll === 'function') stopManagerPoll();
  setPreviewOpen(false);
  if (currentViewId() === 'manager') {
    $('kb-filters').innerHTML = '';
    $('kb-filters').classList.add('hidden');
    $('kb-note').innerHTML = '';
    $('kb-note').classList.add('hidden');
    if (main) main.classList.add('hidden');
    if (mgr) mgr.classList.remove('hidden');
    crumbSelection = '';
    renderCrumbs(null);
    loadTaskQueue();
    loadFileManager();
    startManagerPoll();
    return;
  }
  if (currentViewId() === 'catalog') {
    $('kb-filters').innerHTML = '';
    $('kb-filters').classList.add('hidden');
    $('kb-note').innerHTML = '';
    $('kb-note').classList.add('hidden');
    if (main) main.classList.add('hidden');
    if (cat) cat.classList.remove('hidden');
    crumbSelection = '';
    renderCrumbs(null);
    await loadCatalogFiles();
    refreshLibraryCounts();
    return;
  }
  if (currentViewId() === 'drafts') {
    $('kb-filters').innerHTML = '';
    $('kb-filters').classList.add('hidden');
    $('kb-note').innerHTML = '';
    $('kb-note').classList.add('hidden');
    if (main) main.classList.add('hidden');
    if (ws) ws.classList.remove('hidden');
    crumbSelection = '';
    renderCrumbs(null);
    await loadWorkspace();
    refreshLibraryCounts();
    return;
  }
  await loadView(currentViewId());
  refreshLibraryCounts();
}

async function refreshLibraryCounts() {
  const el = $('rules-count');
  if (!el) return;
  try {
    const data = await api('/api/v5/files');
    const rows = (data.files || []).filter((x) => x.library === activeLib);
    const rules = rows.reduce((a, x) => a + ((x.counts || {}).rule_text || 0), 0);
    const slopes = rows.reduce((a, x) => a + ((x.counts || {}).slope_text || 0), 0);
    el.textContent = `解析 ${rows.length} 份 · 规则 ${rules} · 边坡 ${slopes}`;
    el.style.display = '';
    el.title = 'v5 解析结果统计';
  } catch (_) {
    el.textContent = '';
  }
}

async function loadView(viewId, extra = {}) {
  const box = $('knowledge-tree');
  if (!box) return;
  const seq = ++viewSeq;
  const params = Object.assign({}, viewParams, extra);
  params.q = extra.q != null ? extra.q : ($('tree-query').value || '').trim();
  box.innerHTML = '<p class="empty">正在读取…</p>';
  setPreviewOpen(false);
  clearPreview('正在载入…');
  const query = new URLSearchParams();
  Object.keys(params).forEach((k) => {
    const v = params[k];
    if (v != null && String(v).trim() !== '') query.set(k, v);
  });
  try {
    const payload = await api(`/api/views/${viewId}?${query.toString()}`);
    if (seq !== viewSeq) return;
    box.innerHTML = '';
    renderViewFilters(payload);
    renderViewNote(payload);
    currentPayload = payload;
    crumbSelection = '';
    renderCrumbs(payload);
    syncHash(viewId, params);
    $('tree-count').textContent = payload.total != null ? `${payload.total} 条` : '';
    $('tree-count').title = '点击查看全部';
    if (payload.pending) renderPendingView(payload);
    else if (payload.render === 'matrix') renderMatrixView(payload);
    else if (payload.render === 'cards') renderCardsView(payload);
    else if (payload.render === 'tree' && payload.mode === 'tree') renderTreeView(payload);
    else renderTableView(payload);
    if (!document.querySelector('.vrow.sel')) {
      clearPreview('点击左侧任意条目，在这里查看内容块原文并打开 PDF 对应页。');
    }
  } catch (e) {
    if (seq === viewSeq) box.innerHTML = `<p class="empty">读取失败：${e.message}</p>`;
  }
}

function syncHash(viewId, params) {
  const qs = new URLSearchParams();
  Object.keys(params).forEach((k) => {
    const v = params[k];
    if (v != null && String(v).trim() !== '') qs.set(k, v);
  });
  const q = qs.toString();
  const hash = `#${activeLib === 'rule' ? 'rule' : 'case'}:${viewId}${q ? '&' + q : ''}`;
  if (location.hash !== hash) history.replaceState(null, '', hash);
}

function libLabelOf(lib) {
  return lib === 'rule' ? '规则库' : '边坡档案库';
}

let currentPayload = null;
let crumbSelection = '';

function viewTitleOf(view, payload) {
  if (view === 'catalog') return '资料目录';
  if (view === 'drafts') return '资源管理';
  if (view === 'manager') return '文件管理';
  if (payload && payload.title) return payload.title;
  const meta = currentViewMeta();
  return (meta && meta.title) || view;
}

function setCrumbSelection(label) {
  crumbSelection = label || '';
  renderCrumbs(currentPayload);
}

function applyState(state) {
  activeLib = state.lib;
  localStorage.setItem('slope.library', activeLib);
  setLibraryChrome();
  activeViewId = state.view || 'catalog';
  localStorage.setItem(viewStorageKey(), activeViewId);
  viewParams = Object.assign({}, state.params || {});
  crumbSelection = '';
  renderViewTabs();
  loadKnowledge();
}

function setLibraryChrome() {
  const name = activeLib === 'rule' ? 'rule' : 'case';
  document.querySelectorAll('.tab').forEach((b) => b.classList.toggle('active', b.dataset.view === name));
  const title = $('kb-title');
  if (title) title.textContent = activeLib === 'rule' ? '规则库' : '边坡档案库';
}

function renderCrumbs(payload) {
  const box = $('kb-crumbs');
  if (!box) return;
  box.innerHTML = '';
  const view = currentViewId();
  const segs = [
    { label: libLabelOf(activeLib), action: () => applyState({ lib: activeLib, view: 'catalog', params: {} }) },
  ];
  segs.push({
    label: viewTitleOf(view, payload),
    action: () => {
      viewParams = {};
      crumbSelection = '';
      activeViewId = view;
      localStorage.setItem(viewStorageKey(), view);
      loadKnowledge();
    },
  });
  if (view !== 'catalog' && view !== 'drafts' && payload) {
    const bits = [];
    ['hazard', 'route', 'family', 'norm', 'source', 'file_id'].forEach((k) => {
      if (viewParams[k]) bits.push(`${FILTER_LABELS[k] || k}：${optionLabel(payload, k, viewParams[k])}`);
    });
    if (viewParams.group && payload.mode !== 'rows') bits.push(`分组：${groupLabel(payload, viewParams.group)}`);
    if (viewParams.group && payload.mode === 'rows') bits.push(`分组：${groupLabel(payload, viewParams.group)}`);
    if (bits.length) {
      segs.push({
        label: bits.slice(0, 2).join(' · '),
        action: () => {
          delete viewParams.group;
          crumbSelection = '';
          loadView(view);
        },
      });
    }
  }
  if (crumbSelection) segs.push({ label: crumbSelection, current: true });
  const shown = segs.length > 4 ? segs.slice(0, 3).concat([segs[segs.length - 1]]) : segs;
  shown.forEach((seg, idx) => {
    if (idx) {
      const sep = document.createElement('span');
      sep.className = 'kb-crumb-sep';
      sep.textContent = '›';
      box.appendChild(sep);
    }
    const btn = document.createElement('button');
    const isLast = idx === shown.length - 1;
    btn.className = `kb-crumb${isLast ? ' current' : ''}`;
    btn.textContent = seg.label;
    if (!isLast && seg.action) btn.addEventListener('click', seg.action);
    else btn.disabled = true;
    box.appendChild(btn);
  });
  const tools = document.createElement('div');
  tools.className = 'kb-crumb-tools';
  const toggle = document.createElement('button');
  toggle.className = 'btn link';
  const mainEl = document.querySelector('.kb-main');
  const isOff = mainEl ? mainEl.classList.contains('preview-off') : true;
  toggle.textContent = isOff ? '展开预览' : '收起预览';
  toggle.addEventListener('click', () => {
    const main = document.querySelector('.kb-main');
    setPreviewOpen(main.classList.contains('preview-off'));
  });
  tools.appendChild(toggle);
  box.appendChild(tools);
}

function optionLabel(payload, key, value) {
  const filter = (payload.filters || []).find((f) => f.key === key);
  const opt = filter && (filter.options || []).find((o) => String(o.value) === String(value));
  return opt ? opt.label : String(value);
}

function groupLabel(payload, group) {
  if (payload.view === 'rule_level') return optionLabel(payload, 'norm', group);
  if (payload.view === 'rule_clause') {
    const [src, clause] = String(group).split('||');
    return clause ? `${src} · ${clause}` : src;
  }
  if (payload.view === 'doc_rel') return /^\d+$/.test(group) ? `边坡 #${group}` : `路线 ${group}`;
  return String(group);
}

/* ---------- 右侧预览 ---------- */
function clearPreview(text) {
  const box = $('kb-preview');
  if (!box) return;
  box.innerHTML = '';
  const p = document.createElement('p');
  p.className = 'kb-preview-empty';
  p.textContent = text || '点击左侧任意条目，在这里查看内容块原文。';
  box.appendChild(p);
}

function previewFieldList(fields) {
  const dl = document.createElement('dl');
  dl.className = 'kb-preview-fields';
  (fields || []).forEach(([label, value]) => {
    if (value == null || value === '') return;
    const dt = document.createElement('dt');
    dt.textContent = label;
    const dd = document.createElement('dd');
    dd.textContent = String(value);
    dl.append(dt, dd);
  });
  return dl;
}

function previewHead(title, subtitle) {
  const head = document.createElement('div');
  head.className = 'kb-preview-head';
  const h = document.createElement('h3');
  h.textContent = title || '预览';
  const p = document.createElement('p');
  p.textContent = subtitle || '';
  head.append(h, p);
  return head;
}

function fragmentCard(frag) {
  const card = document.createElement('div');
  card.className = 'kb-preview-frag';
  const head = document.createElement('header');
  const file = document.createElement('span');
  file.textContent = frag.file_name || '';
  const page = document.createElement('span');
  page.textContent = frag.page ? `第 ${frag.page} 页` : '';
  head.append(file, page);
  const text = document.createElement('p');
  text.textContent = frag.text || '';
  card.append(head, text);
  if (frag.chunk_id) {
    const open = document.createElement('button');
    open.className = 'btn link';
    open.textContent = '打开 PDF 对应页';
    open.addEventListener('click', () => openChunk(frag.chunk_id));
    card.appendChild(open);
  }
  return card;
}

function renderPreviewPayload(data) {
  const box = $('kb-preview');
  if (!box) return;
  box.innerHTML = '';
  box.appendChild(previewHead(data.title, data.subtitle));
  const fullBtn = document.createElement('button');
  fullBtn.className = 'btn link';
  fullBtn.textContent = '查看完整资料（提纲 + 全部内容块）';
  const firstFrag = (data.fragments || [])[0];
  if (firstFrag && firstFrag.file_id) {
    fullBtn.addEventListener('click', () => openFile(firstFrag.file_id));
    box.appendChild(fullBtn);
  }
  const fields = previewFieldList(data.fields);
  if (fields.childElementCount) box.appendChild(fields);
  const frags = data.fragments || [];
  const label = document.createElement('p');
  label.className = 'kb-preview-title';
  label.textContent = frags.length ? `原文内容块（${frags.length}）` : '原文内容块';
  box.appendChild(label);
  if (!frags.length) {
    const note = document.createElement('p');
    note.className = 'kb-preview-empty';
    note.textContent = '没有定位到原文内容块，可从资料目录打开整份文件。';
    box.appendChild(note);
    return;
  }
  frags.forEach((f) => box.appendChild(fragmentCard(f)));
}

function renderChunkPreview(row) {
  const box = $('kb-preview');
  if (!box) return;
  box.innerHTML = '';
  box.appendChild(previewHead(row.file_name || '内容块', row.page ? `第 ${row.page} 页` : ''));
  const p = document.createElement('p');
  p.className = 'kb-preview-frag';
  p.textContent = row.text || '';
  p.style.whiteSpace = 'pre-wrap';
  p.style.maxHeight = 'none';
  box.appendChild(p);
  const actions = document.createElement('div');
  actions.className = 'kb-preview-actions';
  const btn = document.createElement('button');
  btn.className = 'btn link';
  btn.textContent = '打开 PDF 对应页';
  btn.addEventListener('click', () => row.chunk_id && openChunk(row.chunk_id));
  actions.appendChild(btn);
  if (row.file_id) {
    const full = document.createElement('button');
    full.className = 'btn link';
    full.textContent = '查看完整资料';
    full.addEventListener('click', () => openFile(row.file_id));
    actions.appendChild(full);
  }
  box.appendChild(actions);
}

function renderFilePreview(row) {
  const box = $('kb-preview');
  if (!box) return;
  box.innerHTML = '';
  box.appendChild(previewHead(row.name, `资料角色：${row.role || '—'}`));
  box.appendChild(previewFieldList([
    ['文件编号', row.id],
    ['内容块数', row.chunks],
    ['边坡数', row.slopes],
    ['病害标签', row.issue_tags],
    ['措施标签', row.measure_tags],
  ]));
  const btn = document.createElement('button');
  btn.className = 'btn';
  btn.textContent = '打开整份资料';
  btn.addEventListener('click', () => openFile(row.id));
  box.appendChild(btn);
}

async function waitRowEl(id, timeout = 2000) {
  const started = Date.now();
  while (Date.now() - started < timeout) {
    const el = document.querySelector(`.vrow[data-id="${id}"]`);
    if (el) return el;
    await new Promise((resolve) => setTimeout(resolve, 60));
  }
  return null;
}

async function loadPreview(kind, id) {
  const seq = ++previewSeq;
  setPreviewOpen(true);
  const box = $('kb-preview');
  if (box) box.innerHTML = '<p class="kb-preview-empty">正在读取内容块…</p>';
  const rowEl = await waitRowEl(id);
  if (rowEl) {
    markSelected(rowEl);
    rowEl.scrollIntoView({ block: 'center' });
  }
  try {
    const data = await api(`/api/views/preview?kind=${kind}&id=${id}`);
    if (seq !== previewSeq) return;
    renderPreviewPayload(data);
  } catch (e) {
    if (seq === previewSeq && box) {
      box.innerHTML = `<p class="kb-preview-empty">预览失败：${e.message}</p>`;
    }
  }
}

function setPreviewOpen(open) {
  const main = document.querySelector('.kb-main');
  if (!main) return;
  main.classList.toggle('preview-off', !open);
  const btn = document.querySelector('.kb-crumb-tools .btn');
  if (btn) btn.textContent = open ? '收起预览' : '展开预览';
}

function markSelected(tr) {
  document.querySelectorAll('.vrow.sel').forEach((el) => el.classList.remove('sel'));
  if (tr) tr.classList.add('sel');
}

function selectRow(tr, row, payload) {
  markSelected(tr);
  setPreviewOpen(true);
  if (row.chunk_id) {
    setCrumbSelection(`内容块${row.page ? ' · p' + row.page : ''}`);
    renderChunkPreview(row);
    return;
  }
  if (payload.view === 'doc_file') {
    setCrumbSelection(`文件 · ${row.name}`);
    renderFilePreview(row);
    return;
  }
  if (payload.view === 'doc_route') {
    viewParams.group = row.route;
    loadView('doc_route');
    return;
  }
  if (payload.view === 'doc_slope' || payload.view === 'doc_rel') {
    if (row.id) {
      setCrumbSelection(row.code || row.name || '边坡');
      loadPreview('slope', row.id);
    }
    return;
  }
  if (row.id) {
    setCrumbSelection(row.code || '规则');
    loadPreview('rule', row.id);
  }
}

function goView(viewId, params) {
  activeViewId = viewId;
  viewParams = Object.assign({}, params || {});
  localStorage.setItem(viewStorageKey(), activeViewId);
  renderViewTabs();
  loadView(viewId);
}

function renderViewFilters(payload) {
  const box = $('kb-filters');
  box.innerHTML = '';
  if (payload.mode && payload.mode !== 'table' && payload.mode !== 'rows') {
    box.classList.add('hidden');
    return;
  }
  const filters = (payload.filters || []).filter(
    (f) => f.key !== 'q' && f.type === 'select' && (f.options || []).length,
  );
  if (!filters.length) {
    box.classList.add('hidden');
    return;
  }
  box.classList.remove('hidden');
  filters.forEach((f) => {
    const wrap = document.createElement('label');
    wrap.className = 'kb-filter';
    const name = document.createElement('span');
    name.textContent = f.label;
    const sel = document.createElement('select');
    const blank = document.createElement('option');
    blank.value = '';
    blank.textContent = '全部';
    sel.appendChild(blank);
    f.options.forEach((o) => {
      const op = document.createElement('option');
      op.value = o.value;
      op.textContent = o.label;
      sel.appendChild(op);
    });
    if (viewParams[f.key]) sel.value = viewParams[f.key];
    sel.addEventListener('change', () => {
      if (sel.value) viewParams[f.key] = sel.value;
      else delete viewParams[f.key];
      delete viewParams.group;
      loadView(payload.view);
    });
    wrap.append(name, sel);
    box.appendChild(wrap);
  });
}

function renderViewNote(payload) {
  const box = $('kb-note');
  box.innerHTML = '';
  const p = document.createElement('p');
  p.textContent = payload.description || '';
  box.appendChild(p);
  box.classList.toggle('hidden', !payload.description);
}

function renderPendingView(payload) {
  const box = $('knowledge-tree');
  box.innerHTML = `<div class="kb-empty">
    <h3>${escapeHtml(payload.title || '视图')}</h3>
    <p>${escapeHtml(payload.pending || '该视图尚未启用。')}</p>
  </div>`;
}

function chipEl(text, color) {
  const chip = document.createElement('span');
  chip.className = 'chip';
  chip.textContent = text || '—';
  if (color) {
    chip.style.background = `${color}1a`;
    chip.style.color = color;
    chip.style.borderColor = `${color}55`;
  }
  return chip;
}

function renderTableView(payload) {
  const box = $('knowledge-tree');
  const rows = payload.rows || [];
  if (!rows.length) {
    box.innerHTML = '<div class="kb-empty"><h3>没有记录</h3><p>换个筛选条件或关键词试试。</p></div>';
    return;
  }
  const cols = (payload.columns || []).length
    ? payload.columns
    : Object.keys(rows[0]).map((k) => ({ key: k, label: k, type: 'text' }));
  const wrap = document.createElement('div');
  wrap.className = 'vtable-wrap';
  const table = document.createElement('table');
  table.className = 'vtable';
  const thead = document.createElement('thead');
  const hr = document.createElement('tr');
  cols.forEach((c) => {
    const th = document.createElement('th');
    th.textContent = c.label;
    if (c.width) th.style.width = `${c.width}px`;
    if (c.type !== 'longtext') th.style.whiteSpace = 'nowrap';
    hr.appendChild(th);
  });
  thead.appendChild(hr);
  table.appendChild(thead);
  const tbody = document.createElement('tbody');
  rows.forEach((row) => {
    const tr = document.createElement('tr');
    tr.className = 'vrow';
    tr.dataset.id = row.id != null ? String(row.id) : '';
    cols.forEach((c) => {
      const td = document.createElement('td');
      const val = row[c.key];
      if (c.type !== 'longtext') td.style.whiteSpace = 'nowrap';
      if (c.type === 'chip') td.appendChild(chipEl(val, c.color ? row[c.color] : ''));
      else if (c.type === 'link') {
        const btn = document.createElement('button');
        btn.className = 'btn link';
        btn.textContent = c.group ? '查看风险边坡' : '打开文件';
        btn.addEventListener('click', (e) => {
          e.stopPropagation();
          if (c.file && row[c.file]) openFile(row[c.file]);
          else if (c.group && row[c.group]) {
            viewParams.group = row[c.group];
            loadView(payload.view);
          }
        });
        td.appendChild(btn);
      } else if (c.type === 'flag') {
        td.textContent = val ? '●' : '—';
        if (val) td.className = 'flag-on';
      } else if (c.type === 'longtext') {
        const d = document.createElement('div');
        d.className = 'vtext';
        d.textContent = val || '';
        td.appendChild(d);
      } else {
        td.textContent = val == null || val === '' ? '—' : String(val);
      }
      if (payload.view === 'doc_file' && ['chunks', 'slopes', 'issue_tags', 'measure_tags'].includes(c.key)) {
        td.className = 'count-cell';
        td.title = '点击查看';
        td.addEventListener('click', (e) => {
          e.stopPropagation();
          if (c.key === 'chunks') openFile(row.id);
          else if (c.key === 'slopes') goView('doc_slope', { file_id: String(row.id) });
          else if (c.key === 'issue_tags') goView('doc_issue', { file_id: String(row.id) });
          else goView('doc_measure', { file_id: String(row.id) });
        });
      }
      tr.appendChild(td);
    });
    tr.addEventListener('click', () => selectRow(tr, row, payload));
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);
  wrap.appendChild(table);
  box.appendChild(wrap);
}

function renderCardsView(payload) {
  const box = $('knowledge-tree');
  const sheets = payload.sheets || [];
  if (!sheets.length) {
    box.innerHTML = '<div class="kb-empty"><h3>还没有等级标注</h3><p>上传规则并抽取后，等级会在这里按族呈现。</p></div>';
    return;
  }
  const grid = document.createElement('div');
  grid.className = 'vsheets';
  sheets.forEach((s) => {
    const card = document.createElement('section');
    card.className = 'vsheet';
    const head = document.createElement('header');
    const dot = document.createElement('i');
    dot.className = 'dot';
    dot.style.background = s.color || '#888';
    const title = document.createElement('b');
    title.textContent = s.family;
    const cnt = document.createElement('span');
    cnt.className = 'count clickable-count';
    cnt.textContent = `${s.total} 条`;
    cnt.title = `查看「${s.family}」全部规则`;
    if (payload.view === 'rule_level') {
      cnt.addEventListener('click', () => goView('rule_item', { family: s.family }));
    }
    head.append(dot, title, cnt);
    card.appendChild(head);
    const body = document.createElement('div');
    body.className = 'vsheet-groups';
    (s.groups || []).forEach((g) => {
      const btn = document.createElement('button');
      btn.className = 'vgroup';
      const label = document.createElement('b');
      label.textContent = g.label;
      const num = document.createElement('span');
      num.textContent = `${g.count} 条`;
      btn.append(label, num);
      btn.addEventListener('click', () => {
        viewParams.group = g.norm;
        loadView(payload.view);
      });
      body.appendChild(btn);
    });
    card.appendChild(body);
    grid.appendChild(card);
  });
  box.appendChild(grid);
  if (payload.ungraded) {
    const note = document.createElement('p');
    note.className = 'v-hint';
    const btn = document.createElement('button');
    btn.className = 'btn link';
    btn.textContent = `未分级 ${payload.ungraded} 条 → 查看`;
    btn.addEventListener('click', () => goView('rule_item', { norm: '未分级' }));
    note.appendChild(btn);
    box.appendChild(note);
  }
}

function renderMatrixView(payload) {
  const box = $('knowledge-tree');
  const bar = document.createElement('div');
  bar.className = 'vmatrix-bar';
  const sel = document.createElement('select');
  (payload.families || []).forEach((f) => {
    const op = document.createElement('option');
    op.value = f.value;
    op.textContent = f.label;
    if (f.value === payload.family) op.selected = true;
    sel.appendChild(op);
  });
  sel.addEventListener('change', () => {
    viewParams.family = sel.value;
    loadView(payload.view);
  });
  const tip = document.createElement('span');
  tip.className = 'v-hint';
  tip.textContent = '点击单元格 / 合计可跳到对应规则';
  bar.append(sel, tip);
  box.appendChild(bar);

  const cols = payload.cols || [];
  const rows = payload.rows || [];
  if (!cols.length || !rows.length) {
    const empty = document.createElement('div');
    empty.className = 'kb-empty';
    empty.innerHTML = '<h3>这个等级族还没有数据</h3><p>换一个等级族看看。</p>';
    box.appendChild(empty);
    return;
  }
  let max = 1;
  rows.forEach((r) => cols.forEach((c) => { max = Math.max(max, (r.cells || {})[c.norm] || 0); }));

  const wrap = document.createElement('div');
  wrap.className = 'vtable-wrap';
  const table = document.createElement('table');
  table.className = 'vtable vmatrix';
  const thead = document.createElement('thead');
  const hr = document.createElement('tr');
  const th0 = document.createElement('th');
  th0.textContent = '灾害类型';
  th0.style.width = '190px';
  hr.appendChild(th0);
  cols.forEach((c) => {
    const th = document.createElement('th');
    th.textContent = c.label;
    th.style.textAlign = 'center';
    hr.appendChild(th);
  });
  const tht = document.createElement('th');
  tht.textContent = '合计';
  tht.style.textAlign = 'center';
  hr.appendChild(tht);
  thead.appendChild(hr);
  table.appendChild(thead);

  const tbody = document.createElement('tbody');
  rows.forEach((r) => {
    const tr = document.createElement('tr');
    tr.className = 'vrow';
    const td0 = document.createElement('td');
    const dot = document.createElement('i');
    dot.className = 'dot';
    dot.style.background = r.color || '#888';
    const name = document.createElement('span');
    name.textContent = r.name;
    td0.append(dot, name);
    tr.appendChild(td0);
    cols.forEach((c) => {
      const td = document.createElement('td');
      const n = (r.cells || {})[c.norm] || 0;
      td.className = 'vcell';
      td.textContent = n || '';
      if (n) {
        const alpha = 0.08 + (n / max) * 0.42;
        td.style.background = `${payload.color || '#455A64'}${Math.round(alpha * 255).toString(16).padStart(2, '0')}`;
        td.title = `${r.name} · ${c.label}：${n} 条`;
        td.addEventListener('click', () => {
          goView('rule_item', { family: payload.family, hazard: r.name, norm: c.norm });
        });
      }
      tr.appendChild(td);
    });
    const tdT = document.createElement('td');
    tdT.className = 'vcell total count-cell';
    tdT.textContent = r.total || '';
    if (r.total) tdT.addEventListener('click', () => goView('rule_item', { hazard: r.name }));
    tr.appendChild(tdT);
    tbody.appendChild(tr);
  });
  const foot = document.createElement('tr');
  foot.className = 'vfoot';
  const f0 = document.createElement('td');
  f0.textContent = '合计';
  foot.appendChild(f0);
  cols.forEach((c) => {
    const td = document.createElement('td');
    td.className = 'vcell total';
    td.textContent = (payload.col_total || {})[c.norm] || '';
    td.addEventListener('click', () => {
      if ((payload.col_total || {})[c.norm]) {
        goView('rule_item', { family: payload.family, norm: c.norm });
      }
    });
    foot.appendChild(td);
  });
  const ft = document.createElement('td');
  ft.className = 'vcell total';
  ft.textContent = rows.reduce((s, r) => s + (r.total || 0), 0);
  foot.appendChild(ft);
  tbody.appendChild(foot);
  table.appendChild(tbody);
  wrap.appendChild(table);
  box.appendChild(wrap);
}

function renderTreeView(payload) {
  const box = $('knowledge-tree');
  const groups = payload.groups || [];
  if (!groups.length) {
    box.innerHTML = '<div class="kb-empty"><h3>还没有分组</h3><p>等待标注完成。</p></div>';
    return;
  }
  const isClause = payload.view === 'rule_clause';
  const list = document.createElement('div');
  list.className = 'vtree';
  groups.forEach((g) => {
    const node = document.createElement('div');
    node.className = 'vtree-node';
    const row = document.createElement('button');
    row.className = 'vtree-row';
    const dot = document.createElement('i');
    dot.className = 'dot';
    dot.style.background = g.color || (isClause ? '#546E7A' : '#888');
    const name = document.createElement('b');
    name.textContent = g.name;
    const cnt = document.createElement('span');
    cnt.className = 'count clickable-count';
    cnt.textContent = `${g.cnt} 条`;
    row.append(dot, name, cnt);
    const open = () => {
      viewParams.group = isClause ? g.name : g.code;
      loadView(payload.view);
    };
    row.addEventListener('click', open);
    cnt.addEventListener('click', (e) => { e.stopPropagation(); open(); });
    node.appendChild(row);
    if ((g.children || []).length) {
      const kids = document.createElement('div');
      kids.className = 'vtree-children';
      g.children.forEach((child) => {
        const cbtn = document.createElement('button');
        cbtn.className = 'vtree-child';
        const cname = document.createElement('span');
        cname.textContent = isClause ? `条款 ${child.clause}` : child.name;
        const cnum = document.createElement('span');
        cnum.className = 'count clickable-count';
        cnum.textContent = `${child.cnt} 条`;
        cbtn.append(cname, cnum);
        cbtn.addEventListener('click', () => {
          viewParams.group = isClause ? `${g.name}||${child.clause}` : child.code;
          loadView(payload.view);
        });
        kids.appendChild(cbtn);
      });
      node.appendChild(kids);
    }
    list.appendChild(node);
  });
  box.appendChild(list);
}


/* ---------------- 资料工作台 ---------------- */
let wsFiles = [];
let wsSelected = null;
let wsMeta = null;
let wsV5 = null;
let wsV5Map = {};
let wsFull = null;
let wsDrafts = [];
let wsParadigms = [];
let wsSelectedDrafts = new Set();
let wsTab = 'info';

const DRAFT_STATUS = {
  draft: '待审核',
  approved: '已通过',
  rejected: '已拒绝',
  superseded: '已作废',
};

async function ensureParadigms() {
  if (wsParadigms.length) return;
  try {
    const data = await api('/api/paradigms');
    wsParadigms = data.paradigms || [];
  } catch (_) {
    wsParadigms = [];
  }
}

function paradigmOf(id) {
  return wsParadigms.find((p) => p.id === id) || { id, name: id, fields: [] };
}

function wsLibLabel(lib) {
  return lib === 'rule' ? '规则库' : '边坡档案库';
}

async function loadWorkspace() {
  const box = $('ws-files');
  if (!box) return;
  box.innerHTML = '<p class="empty">正在读取…</p>';
  try {
    const [data, v5data] = await Promise.all([
      api(`/api/workspace/files?library=${activeLib}`),
      api('/api/v5/files').catch(() => ({ files: [] })),
    ]);
    wsV5Map = {};
    (v5data.files || []).forEach((x) => { wsV5Map[x.id] = x.counts || {}; });
    wsFiles = (data.files || []).filter((f) => f.drafts > 0 || f.approved > 0 || f.status !== 'published');
    $('ws-count').textContent = `${wsFiles.length} 份`;
    $('tree-count').textContent = `${wsFiles.length} 份`;
    renderWsFiles();
    if (wsSelected && wsFiles.some((f) => f.id === wsSelected)) openWsFile(wsSelected);
    else if (wsFiles.length) openWsFile(wsFiles[0].id);
    else {
      $('ws-detail').innerHTML = '<div class="ws-empty">没有资料。</div>';
    }
  } catch (e) {
    box.innerHTML = `<p class="empty">读取失败：${e.message}</p>`;
  }
}

function renderWsFiles() {
  const box = $('ws-files');
  box.innerHTML = '';
  if (!wsFiles.length) {
    box.innerHTML = '<p class="empty">还没有资料，点右上角「导入资料」。</p>';
    return;
  }
  wsFiles.forEach((f) => {
    const btn = document.createElement('button');
    btn.className = `ws-file${f.id === wsSelected ? ' active' : ''}`;
    btn.dataset.id = f.id;
    const top = document.createElement('span');
    top.className = 'ws-file-top';
    const name = document.createElement('b');
    name.textContent = f.file_name;
    top.append(name);
    const meta = document.createElement('span');
    meta.className = 'ws-file-meta';
    const v5c = wsV5Map[f.id];
    const parts = [f.role];
    if (v5c) {
      parts.push(`有效率 ${Math.round((v5c.effective_text_ratio || 0) * 100)}%`, `规则 ${v5c.rule_text || 0}`, `边坡 ${v5c.slope_text || 0}`, `未解析 ${v5c.unparsed_chunk_count || 0}`);
    } else {
      parts.push(`内容块 ${f.chunks}`);
      if (f.library === 'rule') parts.push(`规则草稿 ${f.drafts}`, `已入库 ${f.rules}`);
      else parts.push(`草稿 ${f.drafts}`, `边坡已入库 ${f.slopes}`);
    }
    meta.textContent = parts.join(' · ');
    btn.append(top, meta);
    btn.addEventListener('click', () => openWsFile(f.id));
    box.appendChild(btn);
  });
}

async function openWsFile(id) {
  if (wsSelected !== id) {
    wsSelectedDrafts = new Set();
    wsTab = 'fileinfo';
  }
  wsSelected = id;
  document.querySelectorAll('.ws-file').forEach((el) => {
    el.classList.toggle('active', Number(el.dataset.id) === id);
  });
  const box = $('ws-detail');
  box.innerHTML = '<p class="empty">正在读取…</p>';
  try {
    const [meta, full, draftData, v5] = await Promise.all([
      api(`/api/workspace/files/${id}`),
      api(`/api/knowledge/files/${id}`),
      api(`/api/workspace/files/${id}/drafts`),
      api(`/api/v5/files/${id}`).catch(() => null),
    ]);
    await ensureParadigms();
    wsMeta = meta;
    wsFull = full;
    wsDrafts = draftData.drafts || [];
    wsV5 = v5;
    renderWsDetail();
  } catch (e) {
    box.innerHTML = `<p class="empty">读取失败：${e.message}</p>`;
  }
}

function wsField(label, value) {
  if (value == null || value === '') return null;
  const wrap = document.createElement('div');
  wrap.className = 'ws-field';
  const k = document.createElement('span');
  k.textContent = label;
  const v = document.createElement('b');
  v.textContent = value;
  wrap.append(k, v);
  return wrap;
}

function draftCount(target, status) {
  return wsDrafts.filter((d) => d.target === target && !d.published_id && ['draft', 'approved'].includes(d.status)).length;
}

function openV5Form(title, fields, onSave) {
  document.querySelectorAll('.v5-form-mask').forEach((x) => x.remove());
  const mask = document.createElement('div'); mask.className = 'v5-form-mask';
  const box = document.createElement('div'); box.className = 'v5-form-box';
  const h = document.createElement('h3'); h.textContent = title;
  const form = document.createElement('div');
  const inputs = {};
  fields.forEach((f) => {
    const row = document.createElement('label'); row.className = 'v5-form-row';
    const k = document.createElement('span'); k.textContent = f.label;
    let el;
    if (f.type === 'json') { el = document.createElement('textarea'); el.rows = 5; el.value = JSON.stringify(f.value ?? {}, null, 2); }
    else if (f.type === 'textarea') { el = document.createElement('textarea'); el.rows = 5; el.value = f.value || ''; }
    else { el = document.createElement('input'); el.value = f.value == null ? '' : f.value; }
    row.append(k, el); inputs[f.key] = { el, type: f.type }; form.appendChild(row);
  });
  const bar = document.createElement('div'); bar.className = 'v5-form-bar';
  const save = document.createElement('button'); save.className = 'btn'; save.textContent = '保存';
  const cancel = document.createElement('button'); cancel.className = 'btn link'; cancel.textContent = '取消';
  save.addEventListener('click', async () => {
    const out = {};
    try {
      fields.forEach((f) => {
        const { el, type } = inputs[f.key];
        if (type === 'json') out[f.key] = JSON.parse(el.value || '{}');
        else out[f.key] = el.value;
      });
      await onSave(out); mask.remove();
    } catch (e) { alert(`保存失败：${e.message}`); }
  });
  cancel.addEventListener('click', () => mask.remove());
  bar.append(save, cancel); box.append(h, form, bar); mask.appendChild(box); document.body.appendChild(mask);
}

async function saveV5Object(fileId, v5) {
  await api(`/api/v5/files/${fileId}`, { method: 'POST', body: JSON.stringify(v5) });
  const fresh = await api(`/api/v5/files/${fileId}`);
  wsV5 = fresh;
  renderWsDetail();
}

function fillV5Defaults(v5, f) {
  const name = (v5.file && v5.file.name) || f.file_name || '';
  const std = /JTG|JT[GS]?\b|JTG\/T/.test(name) ? '行标' : /GB|GB\/T/.test(name) ? '国标' : /T\/|CECS|CJJT|团体/.test(name) ? '团标' : '';
  const inferHazard = (text) => /泥石流/.test(text || '') ? '泥石流' : /崩塌|危岩/.test(text || '') ? '崩塌' : /水毁|洪水/.test(text || '') ? '水毁' : /滑坡/.test(text || '') ? '滑坡' : '';
  const walk = (n) => {
    (n.items || []).forEach((it) => {
      const pid = String(it.paradigm_id || '');
      const fields = it.fields = it.fields || {};
      const body = it.markdown || it.title || '';
      if (pid.startsWith('rule.')) {
        fields.rule_text = fields.rule_text || body;
        fields.clause_no = fields.clause_no || ((String(it.title || '').match(/^\d+(?:\.\d+)+/) || [''])[0]);
        fields.hazard_type = fields.hazard_type || inferHazard(body);
        fields.source_spec = fields.source_spec || name;
        fields.standard_level = fields.standard_level || std;
        fields.conclusion = fields.conclusion || body;
        fields.rule_code = fields.rule_code || ('R-' + (it.page || 0) + '-' + String(it.title || '').slice(0, 12));
        fields.rule_type = fields.rule_type || (pid === 'rule.grade' ? 'grade' : pid === 'rule.treat' ? 'treat' : 'judge');
        fields.condition_json = fields.condition_json || '{}';
      } else if (pid.startsWith('slope.')) {
        fields.code = fields.code || String(it.title || '').slice(0, 80);
        fields.hazard_type = fields.hazard_type || inferHazard(body);
        fields.basic_info = fields.basic_info || body;
        fields.stability = fields.stability || '待评估';
        fields.risk_level_norm = fields.risk_level_norm || '待评估';
      } else if (pid === 'info.misc') {
        fields.content = fields.content || body;
        fields.summary = fields.summary || body.slice(0, 200);
      } else if (pid === 'rule.misc') {
        fields.content = fields.content || body;
      } else if (pid === 'content.table') {
        fields.title = fields.title || it.title || '';
      } else if (pid === 'content.image') {
        fields.file = fields.file || (it.images && it.images[0] && it.images[0].file) || '';
      }
    });
    (n.children || []).forEach(walk);
  };
  walk(v5.outline);
}

async function promoteUnparsed(f, v5, x) {
  const pid = f.library === 'rule' ? 'rule.misc' : 'info.misc';
  const item = { paradigm_id: pid, title: (x.text || '').replace(/\s+/g, ' ').slice(0, 80), page: x.page, markdown: x.text || '', fields: pid === 'rule.misc' ? { content: x.text || '' } : { content: x.text || '' }, images: [] };
  v5.outline.items = v5.outline.items || [];
  v5.outline.items.push(item);
  v5.unparsed = (v5.unparsed || []).filter((u) => u !== x);
  try { await saveV5Object(f.id, v5); } catch (e) { alert(`转换失败：${e.message}`); }
}

const V5_FIELD_SCHEMAS = {
  rule: [
    { key: 'rule_text', label: '规则内容', type: 'textarea', required: true },
    { key: 'clause_no', label: '条款号' },
    { key: 'hazard_type', label: '灾害类型', options: ['', '滑坡', '崩塌', '泥石流', '水毁', '其他'] },
    { key: 'applicable_object', label: '适用对象' },
    { key: 'conclusion', label: '结论', type: 'textarea' },
    { key: 'standard_level', label: '标准级别', options: ['', '国标', '行标', '团标', '地标', '其他'] },
    { key: 'standard_no', label: '标准编号' },
    { key: 'source_spec', label: '来源规范' },
    { key: 'rule_code', label: '规则编号' },
    { key: 'rule_type', label: '规则类型', options: [['judge', '判定'], ['grade', '分级'], ['treat', '处治']] },
    { key: 'condition_json', label: '条件', type: 'json' },
  ],
  slope: [
    { key: 'code', label: '边坡编号', required: true },
    { key: 'route', label: '路线' },
    { key: 'station', label: '桩号' },
    { key: 'hazard_type', label: '灾害类型', options: ['', '滑坡', '崩塌', '泥石流', '水毁', '其他'] },
    { key: 'basic_info', label: '基本情况', type: 'textarea' },
    { key: 'damage_features', label: '破坏特征', type: 'textarea' },
    { key: 'cause_mechanism', label: '成因机制', type: 'textarea' },
    { key: 'stability', label: '稳定性', options: ['', '稳定', '基本稳定', '欠稳定', '不稳定'] },
    { key: 'risk_level_norm', label: '风险等级', options: ['', '高', '中', '低', '待评估'] },
    { key: 'risk_type', label: '风险类型' },
  ],
  info: [
    { key: 'title', label: '标题' },
    { key: 'info_type', label: '资讯类型', options: ['', '政策', '通知', '新闻', '其他'] },
    { key: 'source_org', label: '来源单位' },
    { key: 'info_date', label: '日期' },
    { key: 'summary', label: '摘要', type: 'textarea' },
    { key: 'content', label: '正文', type: 'textarea', required: true },
  ],
  table: [
    { key: 'title', label: '表名' },
  ],
  image: [
    { key: 'file', label: '图片文件', required: true },
    { key: 'bbox', label: 'bbox', type: 'json' },
  ],
  misc_rule: [
    { key: 'title', label: '标题' },
    { key: 'text_type', label: '类型', options: ['', '其他', '制度', '说明'] },
    { key: 'applicable_object', label: '适用对象' },
    { key: 'source_spec', label: '来源规范' },
    { key: 'conclusion', label: '结论', type: 'textarea' },
    { key: 'content', label: '正文', type: 'textarea', required: true },
  ],
  hazard: [
    { key: 'hazard_type', label: '灾害类型', options: ['', '滑坡', '崩塌', '泥石流', '水毁'] },
    { key: 'description', label: '描述', type: 'textarea' },
    { key: 'risk_level', label: '风险等级', options: ['', '高', '中', '低', '待评估'] },
    { key: 'page', label: '页码' },
  ],
  measure: [
    { key: 'measure_type', label: '措施类型', options: ['', '监测', '排水', '支挡', '防护', '其他'] },
    { key: 'description', label: '说明', type: 'textarea' },
    { key: 'page', label: '页码' },
  ],
  relation: [
    { key: 'source', label: '源实体' },
    { key: 'target', label: '目标实体' },
    { key: 'relation', label: '关系' },
    { key: 'page', label: '页码' },
  ],
  generic: [
    { key: 'description', label: '说明', type: 'textarea' },
  ],
};

function v5SchemaFor(pid) {
  const p = String(pid || '');
  if (p === 'rule.misc') return V5_FIELD_SCHEMAS.misc_rule;
  if (p.startsWith('rule.')) return V5_FIELD_SCHEMAS.rule;
  if (p.startsWith('slope.')) return V5_FIELD_SCHEMAS.slope;
  if (p === 'info.misc' || p === 'info.file') return V5_FIELD_SCHEMAS.info;
  if (p === 'content.table') return V5_FIELD_SCHEMAS.table;
  if (p === 'content.image') return V5_FIELD_SCHEMAS.image;
  if (p === 'issue.hazard') return V5_FIELD_SCHEMAS.hazard;
  if (p === 'measure.treat') return V5_FIELD_SCHEMAS.measure;
  if (p === 'relation.entity') return V5_FIELD_SCHEMAS.relation;
  return V5_FIELD_SCHEMAS.generic;
}

function v5Modal(title, build, onSave) {
  document.querySelectorAll('.v5-form-mask').forEach((x) => x.remove());
  const mask = document.createElement('div'); mask.className = 'v5-form-mask';
  const box = document.createElement('div'); box.className = 'v5-form-box';
  const h = document.createElement('h3'); h.textContent = title;
  const content = document.createElement('div');
  let getter = () => ({});
  build(content, (fn) => { getter = fn; });
  const bar = document.createElement('div'); bar.className = 'v5-form-bar';
  const save = document.createElement('button'); save.className = 'btn'; save.textContent = '保存';
  const cancel = document.createElement('button'); cancel.className = 'btn link'; cancel.textContent = '取消';
  save.addEventListener('click', async () => {
    try { const out = getter(); await onSave(out); mask.remove(); }
    catch (e) { alert(`保存失败：${e.message}`); }
  });
  cancel.addEventListener('click', () => mask.remove());
  bar.append(save, cancel); box.append(h, content, bar); mask.appendChild(box); document.body.appendChild(mask);
}

function v5FieldControl(parent, def, value, map) {
  const row = document.createElement('label'); row.className = 'v5-form-row';
  const k = document.createElement('span'); k.textContent = `${def.required ? '*' : ''}${def.label}`;
  let el;
  if (def.options) {
    el = document.createElement('select');
    const opts = [{ value: '', label: '请选择' }].concat(def.options.map((o) => Array.isArray(o) ? { value: o[0], label: o[1] } : { value: o, label: o || '请选择' }));
    const seen = new Set();
    opts.forEach((o) => { if (!seen.has(String(o.value))) { seen.add(String(o.value)); const op = document.createElement('option'); op.value = o.value; op.textContent = o.label; el.appendChild(op); } });
    if (value != null && !seen.has(String(value))) { const op = document.createElement('option'); op.value = value; op.textContent = value; el.appendChild(op); }
    el.value = value == null ? '' : value;
  } else {
    el = (def.type === 'textarea' || def.type === 'json') ? document.createElement('textarea') : document.createElement('input');
    if (def.type === 'textarea') { el.rows = 4; el.value = value || ''; }
    else if (def.type === 'json') { el.rows = 4; el.value = JSON.stringify(value == null ? {} : value, null, 2); }
    else el.value = value == null ? '' : value;
  }
  row.append(k, el); parent.appendChild(row); map[def.key] = { el, def };
  return el;
}

function v5ArrayEditor(parent, label, arr, itemDefs, rerender) {
  const wrap = document.createElement('div'); wrap.className = 'v5-array';
  const head = document.createElement('div'); head.className = 'v5-array-head';
  const b = document.createElement('b'); b.textContent = label;
  const add = document.createElement('button'); add.className = 'btn link'; add.textContent = '新增';
  add.addEventListener('click', () => { arr.push({}); rerender(); });
  head.append(b, add); wrap.appendChild(head);
  (arr || []).forEach((item, idx) => {
    const row = document.createElement('div'); row.className = 'v5-array-row';
    const name = document.createElement('span'); name.textContent = `条目${idx + 1}`;
    const edit = document.createElement('button'); edit.className = 'btn link'; edit.textContent = '编辑';
    const del = document.createElement('button'); del.className = 'btn link'; del.textContent = '删除';
    const up = document.createElement('button'); up.className = 'btn link'; up.textContent = '上移';
    const down = document.createElement('button'); down.className = 'btn link'; down.textContent = '下移';
    edit.addEventListener('click', () => {
      v5Modal(`编辑${label} 条目${idx + 1}`, (content, setGetter) => {
        const map = {};
        itemDefs.forEach((d) => v5FieldControl(content, d, item[d.key], map));
        setGetter(() => { const out = {}; itemDefs.forEach((d) => { const c = map[d.key]; if (d.type === 'json') out[d.key] = JSON.parse(c.el.value || '{}'); else out[d.key] = c.el.value; }); return out; });
      }, async (out) => { arr[idx] = Object.assign({}, item, out); rerender(); });
    });
    del.addEventListener('click', () => { arr.splice(idx, 1); rerender(); });
    up.addEventListener('click', () => { if (idx > 0) { [arr[idx - 1], arr[idx]] = [arr[idx], arr[idx - 1]]; rerender(); } });
    down.addEventListener('click', () => { if (idx < arr.length - 1) { [arr[idx + 1], arr[idx]] = [arr[idx], arr[idx + 1]]; rerender(); } });
    row.append(name, edit, del, up, down); wrap.appendChild(row);
  });
  parent.appendChild(wrap);
}

function openV5ItemEditor(fileId, v5, it) {
  v5Modal('编辑条目', (content, setGetter) => {
    const top = {};
    v5FieldControl(content, { key: 'paradigm_id', label: '范式', required: true }, it.paradigm_id, top);
    v5FieldControl(content, { key: 'title', label: '标题', required: true }, it.title, top);
    v5FieldControl(content, { key: 'page', label: '页码' }, it.page, top);
    v5FieldControl(content, { key: 'markdown', label: 'Markdown', type: 'textarea', required: true }, it.markdown, top);
    if (it.paradigm_id === 'rule.misc') {
      const convert = document.createElement('button');
      convert.className = 'btn link'; convert.textContent = '转为 rule.judge';
      convert.addEventListener('click', async () => {
        it.paradigm_id = 'rule.judge';
        it.fields = Object.assign({}, it.fields || {}, { rule_text: (it.fields && it.fields.content) || it.markdown || '', rule_type: 'judge' });
        await saveV5Object(fileId, v5);
        document.querySelectorAll('.v5-form-mask').forEach((m) => m.remove());
      });
      content.appendChild(convert);
    }
    const schema = v5SchemaFor(it.paradigm_id);
    const fields = Object.assign({}, it.fields || {});
    const fieldMap = {};
    const fieldBox = document.createElement('div'); content.appendChild(fieldBox);
    const schemaKeys = new Set(schema.map((d) => d.key));
    schema.forEach((d) => v5FieldControl(fieldBox, d, fields[d.key], fieldMap));
    Object.keys(fields).filter((k) => !schemaKeys.has(k)).forEach((k) => v5FieldControl(fieldBox, { key: k, label: k }, fields[k], fieldMap));
    const imagesBox = document.createElement('div'); content.appendChild(imagesBox);
    const imageDefs = [{ key: 'file', label: '图片文件', required: true }, { key: 'page', label: '页码' }, { key: 'bbox', label: 'bbox', type: 'json' }];
    let renderImages = () => {};
    renderImages = () => { imagesBox.innerHTML = ''; v5ArrayEditor(imagesBox, 'images', it.images || [], imageDefs, renderImages); };
    renderImages();
    const tablesBox = document.createElement('div'); content.appendChild(tablesBox);
    let renderTables = () => {};
    renderTables = () => { tablesBox.innerHTML = ''; v5ArrayEditor(tablesBox, 'tables', it.tables || [], [{ key: 'title', label: '表名' }, { key: 'markdown', label: 'Markdown 表格', type: 'textarea' }, { key: 'page', label: '页码' }], renderTables); };
    renderTables();
    setGetter(() => {
      const out = {}; Object.keys(top).forEach((k) => { out[k] = top[k].el.value; });
      const f = Object.assign({}, fields);
      Object.keys(fieldMap).forEach((k) => { const c = fieldMap[k]; f[k] = c.def.type === 'json' ? JSON.parse(c.el.value || '{}') : c.el.value; });
      return { paradigm_id: out.paradigm_id, title: out.title, page: out.page === '' ? null : Number(out.page), markdown: out.markdown, fields: f, images: it.images || [], tables: it.tables || [] };
    });
  }, async (out) => {
    it.paradigm_id = out.paradigm_id; it.title = out.title; it.page = out.page;
    it.markdown = out.markdown; it.fields = out.fields; it.images = out.images; it.tables = out.tables || [];
    await saveV5Object(fileId, v5);
  });
}

function openV5NodeEditor(fileId, v5, node) {
  v5Modal('编辑大纲节点', (content, setGetter) => {
    const map = {};
    v5FieldControl(content, { key: 'title', label: '标题', required: true }, node.title, map);
    v5FieldControl(content, { key: 'summary', label: '摘要', type: 'textarea' }, node.summary, map);
    v5FieldControl(content, { key: 'page_start', label: '起始页' }, node.page_start, map);
    v5FieldControl(content, { key: 'page_end', label: '结束页' }, node.page_end, map);
    const arrays = document.createElement('div'); content.appendChild(arrays);
    let render = () => { arrays.innerHTML = ''; v5ArrayEditor(arrays, 'content', node.content || [], [{ key: 'page', label: '页码' }, { key: 'text', label: '正文', type: 'textarea' }], render); v5ArrayEditor(arrays, 'images', node.images || [], [{ key: 'file', label: '图片文件' }, { key: 'page', label: '页码' }, { key: 'bbox', label: 'bbox', type: 'json' }], render); };
    render();
    setGetter(() => ({ title: map.title.el.value, summary: map.summary.el.value, page_start: map.page_start.el.value === '' ? null : Number(map.page_start.el.value), page_end: map.page_end.el.value === '' ? null : Number(map.page_end.el.value), content: node.content || [], images: node.images || [] }));
  }, async (out) => {
    node.title = out.title; node.summary = out.summary; node.page_start = out.page_start; node.page_end = out.page_end;
    node.content = out.content; node.images = out.images;
    await saveV5Object(fileId, v5);
  });
}

function renderWsV5Detail(box, f, v5) {
  const c = v5.counts || {};
  const head = document.createElement('div');
  head.className = 'ws-head';
  const title = document.createElement('h2');
  title.textContent = f.file_name;
  const actions = document.createElement('div');
  actions.className = 'ws-actions';
  const open = document.createElement('button');
  open.className = 'btn';
  open.textContent = '打开完整资料';
  open.addEventListener('click', () => openFile(f.id));
  const refresh = document.createElement('button');
  refresh.className = 'btn link';
  refresh.textContent = '刷新';
  refresh.addEventListener('click', () => loadWorkspace());
  const fill = document.createElement('button');
  fill.className = 'btn';
  fill.textContent = '一键填充空字段';
  fill.addEventListener('click', async () => {
    fillV5Defaults(v5, f);
    try { await saveV5Object(f.id, v5); } catch (e) { alert(`保存失败：${e.message}`); }
  });
  actions.append(open, fill);
  const pub = document.createElement('button');
  pub.className = 'btn';
  pub.textContent = f.status === 'published' ? '重新入库' : '入库';
  pub.addEventListener('click', async () => {
    try {
      await api(`/api/v5/files/${f.id}/publish`, { method: 'POST', body: '{}' });
      f.status = 'published';
      try { wsV5 = await api(`/api/v5/files/${f.id}`); } catch (_) { }
      renderWsDetail();
    } catch (e) { alert(`入库失败：${e.message}`); }
  });
  actions.append(pub);
  actions.append(refresh);
  head.append(title, actions);
  box.appendChild(head);

  const tags = document.createElement('div');
  tags.className = 'ws-tags';
  [f.library === 'rule' ? '规则库' : '边坡档案库', f.doc_type, f.standard_level, `有效率 ${Math.round((c.effective_text_ratio || 0) * 100)}%`].filter(Boolean).forEach((x) => {
    const sp = document.createElement('span'); sp.className = 'chip'; sp.textContent = x; tags.appendChild(sp);
  });
  box.appendChild(tags);

  const grid = document.createElement('div');
  grid.className = 'v5-stat-grid';
  const stats = [
    ['大纲节点', c.outline_node || 0], ['规则文本', c.rule_text || 0], ['边坡文本', c.slope_text || 0],
    ['表格', c.content_table || 0], ['图片', c.content_image || 0], ['其他规则文本', c.other_rule_text || 0],
    ['其他资讯', c.other_info_text || 0], ['文件描述', c.file_description_text || 0],
    ['模型条目', c.model_items || 0], ['未解析内容块', c.unparsed_chunk_count || 0],
  ];
  stats.forEach(([k, v]) => {
    const d = document.createElement('div'); d.className = 'v5-stat';
    const b = document.createElement('b'); b.textContent = v;
    const s = document.createElement('span'); s.textContent = k;
    d.append(b, s); grid.appendChild(d);
  });
  box.appendChild(grid);

  const tabs = document.createElement('div');
  tabs.className = 'ws-tabs';
  const itemRefs = [];
  const walk = (n) => { (n.items || []).forEach((it) => itemRefs.push({ it, node: n })); (n.children || []).forEach(walk); };
  walk(v5.outline);
  const items = itemRefs.map((x) => x.it);
  const tabsDef = [['fileinfo', '文件资料'], ['tree', '目录提纲'], ['rule', `规则草稿 ${c.rule_text || 0}`]];
  if (f.library === 'rule') tabsDef.push(['other_rule', `其他规则文本 ${c.other_rule_text || 0}`]);
  else tabsDef.push(['slope', `边坡草稿 ${c.slope_text || 0}`], ['info', `其他资讯 ${c.other_info_text || 0}`]);
  tabsDef.push(['published', '已入库'], ['unparsed', `未解析内容 ${c.unparsed_chunk_count || 0}`]);
  let tab = 'tree';
  const pane = document.createElement('div');
  pane.className = 'v5-ws-pane';
  const renderTab = () => {
    tabs.querySelectorAll('.ws-tab').forEach((b) => b.classList.toggle('active', b.dataset.tab === tab));
    pane.innerHTML = '';
    if (tab === 'tree') { renderV5Tree(pane, v5, true); return; }
    if (tab === 'json') {
      const ta = document.createElement('textarea');
      ta.className = 'v5-json-editor';
      ta.value = JSON.stringify(v5, null, 2);
      const bar = document.createElement('div');
      bar.className = 'v5-json-bar';
      const save = document.createElement('button');
      save.className = 'btn';
      save.textContent = '保存 JSON';
      const tip = document.createElement('span');
      tip.className = 'ws-hint';
      tip.textContent = '直接重塑整棵树；保存后立即生效。';
      save.addEventListener('click', async () => {
        try {
          const obj = JSON.parse(ta.value);
          await api(`/api/v5/files/${f.id}`, { method: 'POST', body: JSON.stringify(obj) });
          wsV5 = obj;
          tip.textContent = '已保存';
          renderWsDetail();
        } catch (e) { alert(`保存失败：${e.message}`); }
      });
      bar.append(save, tip);
      pane.append(bar, ta);
      return;
    }
    if (tab === 'fileinfo') {
      const info = [
        ['doc_type', '资料类型', f.doc_type || ''],
        ['standard_level', '标准级别', f.standard_level || ''],
        ['standard_no', '标准编号', f.standard_no || ''],
        ['doc_role', '资料角色', f.doc_role || ''],
        ['project_id', '项目', f.project_id || ''],
        ['status', '状态', f.status || ''],
        ['summary', '摘要', (v5.file && v5.file.summary) || f.summary || ''],
      ];
      const form = document.createElement('div'); form.className = 'v5-file-form';
      info.forEach(([key, label, val]) => {
        const row = document.createElement('label'); row.className = 'v5-form-row';
        const k = document.createElement('span'); k.textContent = label;
        let input;
        if (key === 'summary') { input = document.createElement('textarea'); input.rows = 3; input.value = val; }
        else if (key === 'standard_level') {
          input = document.createElement('select');
          ['', '国标', '行标', '团标', '地标', '其他'].forEach((o) => { const op = document.createElement('option'); op.value = o; op.textContent = o || '请选择'; input.appendChild(op); });
          if (val && !['国标', '行标', '团标', '地标', '其他'].includes(val)) { const op = document.createElement('option'); op.value = val; op.textContent = val; input.appendChild(op); }
          input.value = val || '';
        } else if (key === 'status') {
          input = document.createElement('select');
          ['', 'draft', 'published', 'active'].forEach((o) => { const op = document.createElement('option'); op.value = o; op.textContent = o || '请选择'; input.appendChild(op); });
          input.value = val || '';
        } else input = document.createElement('input');
        if (key !== 'summary') input.value = input.value || val || '';
        row.append(k, input); form.appendChild(row);
        input.addEventListener('change', async () => {
          if (key === 'summary') v5.file.summary = input.value; else { v5.file[key] = input.value; f[key] = input.value; }
          try { await api(`/api/v5/files/${f.id}`, { method: 'POST', body: JSON.stringify(v5) }); } catch (e) { alert(`保存失败：${e.message}`); }
        });
      });
      pane.appendChild(form);
      return;
    }
    if (tab === 'unparsed') {
      const list = v5.unparsed || [];
      if (!list.length) { pane.innerHTML = '<p class="ws-hint">没有未解析内容。</p>'; return; }
      const allBtn = document.createElement('button');
      allBtn.className = 'btn'; allBtn.textContent = f.library === 'rule' ? '全部转为其他规则文本' : '全部转为其他资讯';
      allBtn.addEventListener('click', async () => {
        const pid = f.library === 'rule' ? 'rule.misc' : 'info.misc';
        (v5.unparsed || []).slice().forEach((x) => {
          v5.outline.items = v5.outline.items || [];
          v5.outline.items.push({ paradigm_id: pid, title: (x.text || '').replace(/\s+/g, ' ').slice(0, 80), page: x.page, markdown: x.text || '', fields: { content: x.text || '' }, images: [] });
        });
        v5.unparsed = [];
        try { await saveV5Object(f.id, v5); } catch (e) { alert(`转换失败：${e.message}`); }
      });
      pane.appendChild(allBtn);
      list.forEach((x) => {
        const d = document.createElement('details'); d.className = 'v5-item';
        const sm = document.createElement('summary');
        const b = document.createElement('span'); b.className = 'chip'; b.textContent = `p${x.page}`;
        const t = document.createElement('b'); t.textContent = (x.text || '').replace(/\s+/g, ' ').slice(0, 80);
        sm.append(b, t); d.appendChild(sm);
        const body = document.createElement('div'); body.className = 'md-body v5-item-body';
        body.innerHTML = mdToHtml(x.text || ''); d.appendChild(body);
        const promote = document.createElement('button'); promote.className = 'btn link'; promote.textContent = f.library === 'rule' ? '转为其他规则文本' : '转为其他资讯';
        promote.addEventListener('click', () => promoteUnparsed(f, v5, x));
        body.appendChild(promote); pane.appendChild(d);
      });
      return;
    }
    const filter = {
      rule: (it) => String(it.paradigm_id || '').startsWith('rule.') && it.paradigm_id !== 'rule.misc',
      slope: (it) => String(it.paradigm_id || '').startsWith('slope.'),
      other_rule: (it) => it.paradigm_id === 'rule.misc',
      table: (it) => it.paradigm_id === 'content.table',
      image: (it) => it.paradigm_id === 'content.image',
      info: (it) => it.paradigm_id === 'info.misc' || it.paradigm_id === 'info.file',
      published: (it) => it.status === 'published',
    }[tab];
    const list = itemRefs.filter((x) => filter(x.it));
    const box = document.createElement('div'); box.className = 'v5-array';
    const head = document.createElement('div'); head.className = 'v5-array-head';
    const hb = document.createElement('b'); hb.textContent = `条目（${list.length}）`;
    const add = document.createElement('button'); add.className = 'btn link'; add.textContent = '新增';
    add.addEventListener('click', () => {
      const defPid = { rule: 'rule.judge', other_rule: 'rule.misc', slope: 'slope.landslide', info: 'info.misc', published: 'rule.judge', table: 'content.table', image: 'content.image' }[tab] || 'info.misc';
      const item = { paradigm_id: defPid, title: '新条目', page: null, markdown: '', fields: {}, images: [] };
      v5.outline.items = v5.outline.items || [];
      v5.outline.items.push(item);
      openV5ItemEditor(f.id, v5, item);
    });
    head.append(hb, add); box.appendChild(head);
    list.forEach(({ it, node }, idx) => {
      const row = document.createElement('div'); row.className = 'v5-array-row';
      const name = document.createElement('span'); name.textContent = `条目${idx + 1}`;
      const badge = document.createElement('span'); badge.className = 'chip'; badge.textContent = it.paradigm_id || '';
      const title = document.createElement('b'); title.textContent = String(it.title || '').slice(0, 70);
      const edit = document.createElement('button'); edit.className = 'btn link'; edit.textContent = '编辑';
      const del = document.createElement('button'); del.className = 'btn link'; del.textContent = '删除';
      const up = document.createElement('button'); up.className = 'btn link'; up.textContent = '上移';
      const down = document.createElement('button'); down.className = 'btn link'; down.textContent = '下移';
      edit.addEventListener('click', () => openV5ItemEditor(f.id, v5, it));
      del.addEventListener('click', async () => {
        const arr = node.items || []; const i = arr.indexOf(it); if (i >= 0) arr.splice(i, 1);
        try { await saveV5Object(f.id, v5); } catch (e) { alert(e.message); }
      });
      up.addEventListener('click', async () => { const arr = node.items || []; const i = arr.indexOf(it); if (i > 0) { [arr[i - 1], arr[i]] = [arr[i], arr[i - 1]]; try { await saveV5Object(f.id, v5); } catch (e) { alert(e.message); } } });
      down.addEventListener('click', async () => { const arr = node.items || []; const i = arr.indexOf(it); if (i >= 0 && i < arr.length - 1) { [arr[i + 1], arr[i]] = [arr[i], arr[i + 1]]; try { await saveV5Object(f.id, v5); } catch (e) { alert(e.message); } } });
      row.append(name, badge, title, edit, del, up, down); box.appendChild(row);
    });
    pane.appendChild(box);
  };
  window.__v5NodeEditor = (node) => openV5NodeEditor(f.id, v5, node);
  window.__v5ItemEditor = (it) => openV5ItemEditor(f.id, v5, it);
  tabsDef.forEach(([key, label]) => {
    const b = document.createElement('button'); b.className = 'ws-tab'; b.dataset.tab = key; b.textContent = label;
    b.addEventListener('click', () => { tab = key; renderTab(); });
    tabs.appendChild(b);
  });
  box.append(tabs, pane);
  renderTab();
}

function renderWsDetail() {
  const box = $('ws-detail');
  const f = wsMeta;
  box.innerHTML = '';
  if (wsV5 && wsV5.outline) {
    renderWsV5Detail(box, f, wsV5);
    return;
  }
  const head = document.createElement('div');
  head.className = 'ws-head';
  const title = document.createElement('h2');
  title.textContent = f.file_name;
  const actions = document.createElement('div');
  actions.className = 'ws-actions';
  const open = document.createElement('button');
  open.className = 'btn';
  open.textContent = '打开完整资料';
  open.addEventListener('click', () => openFile(f.id));
  const refresh = document.createElement('button');
  refresh.className = 'btn link';
  refresh.textContent = '刷新';
  refresh.addEventListener('click', () => loadWorkspace());
  actions.append(open);
  if (f.library === 'rule') {
    const auto = document.createElement('button');
    auto.className = 'btn';
    auto.textContent = '重新抽取';
    auto.addEventListener('click', () => extractRuleDrafts(f.id, auto));
    actions.appendChild(auto);
  }
  actions.append(refresh);
  head.append(title, actions);
  box.appendChild(head);

  const tags = document.createElement('div');
  tags.className = 'ws-tags';
  [wsLibLabel(f.library), f.role, f.standard_level, `草稿 ${f.drafts}`, `已入库 ${f.library === 'rule' ? f.rules : f.slopes}`].filter(Boolean).forEach((t) => {
    const s2 = document.createElement('span');
    s2.className = 'chip';
    s2.textContent = t;
    tags.appendChild(s2);
  });
  box.appendChild(tags);

  const fields = document.createElement('div');
  fields.className = 'ws-fields';
  [
    ['标准编号', f.standard_no],
    ['页数', f.pages],
    ['内容块', f.chunks],
    ['字数', f.chars ? `${(f.chars / 10000).toFixed(1)} 万` : ''],
    ['图片', f.image_pages != null ? `${f.image_pages} 页 / ${f.image_count || 0} 张` : ''],
    ['公式', f.formula_chunks != null ? `${f.formula_chunks} 段` : ''],
    ['边坡', f.slopes],
    ['规则', f.rules],
    ['草稿', f.drafts],
    ['已入库', f.library === 'rule' ? f.rules : f.slopes],
  ].forEach(([k, v]) => {
    const el = wsField(k, v);
    if (el) fields.appendChild(el);
  });
  box.appendChild(fields);

  if (f.summary) {
    const p = document.createElement('p');
    p.className = 'ws-summary';
    p.textContent = f.summary;
    box.appendChild(p);
  }

  const tabs = document.createElement('div');
  tabs.className = 'ws-tabs';
  const ruleDraft = draftCount('rule', 'draft');
  const slopeDraft = draftCount('slope', 'draft');
  const infoDraft = draftCount('info', 'draft');
  const defs = [['fileinfo', '文件资料']];
  if (activeLib === 'rule') {
    defs.push(['rule', `规则草稿${ruleDraft ? ' ' + ruleDraft : ''}`]);
    const otherRuleDraft = draftCount('other_rule', 'draft');
    defs.push(['other_rule', `其他规则文本${otherRuleDraft ? ' ' + otherRuleDraft : ''}`]);
  } else {
    defs.push(['slope', `边坡草稿${slopeDraft ? ' ' + slopeDraft : ''}`]);
    defs.push(['info', `其他资讯${infoDraft ? ' ' + infoDraft : ''}`]);
  }
  defs.push(['published', '已入库']);
  defs.push(['outline', '目录提纲']);
  defs.forEach(([key, label]) => {
    const b = document.createElement('button');
    b.className = `ws-tab${wsTab === key ? ' active' : ''}`;
    b.textContent = label;
    b.addEventListener('click', () => {
      wsTab = key;
      wsSelectedDrafts = new Set();
      renderWsDetail();
    });
    tabs.appendChild(b);
  });
  box.appendChild(tabs);

  const pane = document.createElement('div');
  pane.className = 'ws-pane';
  pane.id = 'ws-pane';
  box.appendChild(pane);
  renderWsPane(pane);
}

function draftStatusChip(status) {
  const span = document.createElement('em');
  span.className = `ws-badge${status === 'draft' ? ' warn' : ''}`;
  span.textContent = DRAFT_STATUS[status] || status;
  return span;
}

function parseConditionParams(value) {
  let obj = value;
  if (typeof value === 'string') {
    try {
      obj = JSON.parse(value || '{}');
    } catch (_) {
      obj = {};
    }
  }
  if (obj && typeof obj === 'object' && obj.params && typeof obj.params === 'object') return obj.params;
  return obj && typeof obj === 'object' ? obj : {};
}

function conditionRow(key = '', value = '') {
  const row = document.createElement('div');
  row.className = 'cond-row';
  const k = document.createElement('input');
  k.className = 'cond-key';
  k.placeholder = '参数名，如 slope_grade';
  k.value = key;
  const op = document.createElement('select');
  op.className = 'cond-op';
  [['=', '等于'], ['>=', '≥'], ['<=', '≤'], ['range', '区间']].forEach(([v, label]) => {
    const o = document.createElement('option');
    o.value = v;
    o.textContent = label;
    op.appendChild(o);
  });
  const v1 = document.createElement('input');
  v1.className = 'cond-val';
  v1.placeholder = '值';
  const v2 = document.createElement('input');
  v2.className = 'cond-val cond-val2';
  v2.placeholder = '上限';
  v2.style.display = 'none';
  if (value && typeof value === 'object') {
    if (value.min != null && value.max != null) {
      op.value = 'range';
      v1.value = value.min;
      v2.value = value.max;
      v2.style.display = '';
    } else if (value.min != null) {
      op.value = '>=';
      v1.value = value.min;
    } else if (value.max != null) {
      op.value = '<=';
      v1.value = value.max;
    } else {
      v1.value = '';
    }
  } else {
    v1.value = value == null ? '' : value;
  }
  op.addEventListener('change', () => {
    v2.style.display = op.value === 'range' ? '' : 'none';
  });
  const del = document.createElement('button');
  del.className = 'btn link cond-del';
  del.textContent = '删除';
  del.addEventListener('click', () => row.remove());
  row.append(k, op, v1, v2, del);
  return row;
}

function renderConditionEditor(container, value) {
  const params = parseConditionParams(value);
  const box = document.createElement('div');
  box.className = 'cond-editor';
  const head = document.createElement('div');
  head.className = 'cond-head';
  const title = document.createElement('b');
  title.textContent = '条件结构（全部满足）';
  head.appendChild(title);
  box.appendChild(head);
  Object.keys(params).forEach((key) => box.appendChild(conditionRow(key, params[key])));
  const add = document.createElement('button');
  add.className = 'btn link';
  add.textContent = '+ 添加条件';
  add.addEventListener('click', () => box.insertBefore(conditionRow(), add));
  box.appendChild(add);
  container.appendChild(box);
}

function collectConditions(card) {
  const editor = card.querySelector('.cond-editor');
  if (!editor) return null;
  const params = {};
  editor.querySelectorAll('.cond-row').forEach((row) => {
    const key = row.querySelector('.cond-key').value.trim();
    if (!key) return;
    const op = row.querySelector('.cond-op').value;
    const raw1 = row.querySelector('.cond-val').value.trim();
    const raw2 = row.querySelectorAll('.cond-val')[1].value.trim();
    const num = (x) => {
      if (x === '' || x == null) return null;
      const n = Number(x);
      return Number.isNaN(n) ? x : n;
    };
    if (op === '=') params[key] = num(raw1);
    else if (op === '>=') params[key] = { min: num(raw1) };
    else if (op === '<=') params[key] = { max: num(raw1) };
    else params[key] = { min: num(raw1), max: num(raw2) };
  });
  return JSON.stringify({ params });
}

function draftFieldInput(field, value) {
  const wrap = document.createElement('label');
  wrap.className = 'draft-field';
  const name = document.createElement('span');
  name.textContent = field.label;
  if (field.required) {
    const req = document.createElement('i');
    req.className = 'req';
    req.textContent = '*';
    name.appendChild(req);
  }
  let input;
  if (field.type === 'longtext' || field.type === 'json') {
    input = document.createElement('textarea');
    input.rows = field.type === 'json' ? 3 : 4;
    if (field.type === 'longtext') wrap.classList.add('draft-field-wide');
    if (field.type === 'json' && typeof value === 'object') value = JSON.stringify(value, null, 2);
  } else if (field.type === 'enum' && (field.options || []).length) {
    input = document.createElement('select');
    const blank = document.createElement('option');
    blank.value = '';
    blank.textContent = '—';
    input.appendChild(blank);
    field.options.forEach((opt) => {
      const o = document.createElement('option');
      o.value = opt;
      o.textContent = opt;
      input.appendChild(o);
    });
  } else {
    input = document.createElement('input');
    input.type = field.type === 'int' ? 'number' : 'text';
  }
  if (field.key === 'condition_json') {
    wrap.classList.add('draft-field-wide');
    renderConditionEditor(wrap, value);
    return wrap;
  }
  input.dataset.key = field.key;
  input.value = value == null ? '' : value;
  if (field.type === 'int') input.value = value == null ? '' : String(value);
  wrap.append(name, input);
  return wrap;
}

function collectDraftPayload(card) {
  const payload = {};
  card.querySelectorAll('[data-key]').forEach((el) => {
    const key = el.dataset.key;
    if (el.type === 'number') payload[key] = el.value === '' ? null : Number(el.value);
    else payload[key] = el.value;
  });
  const cond = collectConditions(card);
  if (cond !== null) payload.condition_json = cond;
  return payload;
}

function validateDraftCard(card, draft) {
  const p = paradigmOf(draft.paradigm_id);
  const missing = [];
  (p.fields || []).forEach((field) => {
    if (!field.required) return;
    if (field.key === 'condition_json') return;
    const el = card.querySelector(`[data-key="${field.key}"]`);
    if (!el || !String(el.value || '').trim()) missing.push(field.label);
  });
  return missing;
}

function renderDraftCard(d, selectable = false) {
  const card = document.createElement('div');
  card.className = `draft-card st-${d.status}`;
  card.dataset.id = d.id;
  const head = document.createElement('div');
  head.className = 'draft-head';
  const title = document.createElement('b');
  title.textContent = d.title || d.payload.code || d.payload.rule_text || `草稿 #${d.id}`;
  title.style.overflow = 'hidden';
  title.style.textOverflow = 'ellipsis';
  title.style.whiteSpace = 'nowrap';
  const p = paradigmOf(d.paradigm_id);
  const chip = document.createElement('span');
  chip.className = 'chip';
  chip.textContent = p.name || d.paradigm_id;
  head.append(title, chip, draftStatusChip(d.status));
  if (selectable && !d.published_id) {
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.className = 'draft-pick';
    cb.dataset.draftId = d.id;
    cb.checked = false;
    cb.addEventListener('change', () => {
      updateDraftBar(cb.closest('.ws-pane'));
    });
    head.appendChild(cb);
  }
  card.appendChild(head);

  const fields = document.createElement('div');
  fields.className = 'draft-fields';
  (p.fields || []).forEach((field) => {
    fields.appendChild(draftFieldInput(field, d.payload[field.key]));
  });
  card.appendChild(fields);

  if ((d.chunk_refs || []).length) {
    const refs = document.createElement('div');
    refs.className = 'draft-refs';
    d.chunk_refs.forEach((ref) => {
      const b = document.createElement('button');
      b.className = 'chip chunk-chip';
      b.textContent = ref.code || `内容块 #${ref.chunk_id}`;
      b.title = ref.quote || '';
      b.addEventListener('click', () => ref.chunk_id && openChunk(ref.chunk_id));
      refs.appendChild(b);
    });
    card.appendChild(refs);
  }

  const actions = document.createElement('div');
  actions.className = 'draft-actions';
  const save = document.createElement('button');
  save.className = 'btn link';
  save.textContent = '保存修改';
  save.addEventListener('click', () => saveDraft(card, d.id));
  actions.appendChild(save);
  if (!d.published_id) {
    const ok = document.createElement('button');
    ok.className = 'btn primary';
    ok.textContent = '入库';
    ok.addEventListener('click', () => commitDrafts([d.id]));
    const no = document.createElement('button');
    no.className = 'btn link';
    no.textContent = '拒绝';
    no.addEventListener('click', () => reviewDraft(d.id, 'reject'));
    actions.append(ok, no);
  }
  if (d.published_id) {
    const done = document.createElement('span');
    done.className = 'ws-badge';
    done.textContent = '已入库';
    actions.appendChild(done);
  }
  card.appendChild(actions);
  return card;
}

function updateDraftBar(pane) {
  if (!pane) return;
  const bar = pane.querySelector('#draft-publish-bar');
  if (!bar) return;
  const checked = pane.querySelectorAll('.draft-card input[type="checkbox"]:checked').length;
  const total = pane.querySelectorAll('.draft-card input[type="checkbox"]').length;
  const info = bar.querySelector('b');
  if (info) info.textContent = `已选 ${checked} 条`;
  const btn = [...bar.querySelectorAll('button')].find((b) => b.textContent === '入库所选');
  if (btn) btn.disabled = checked === 0;
  const all = [...bar.querySelectorAll('button')].find((b) => ['全选', '取消全选'].includes(b.textContent));
  if (all) all.textContent = total > 0 && checked === total ? '取消全选' : '全选';
}

function updatePublishBar() {
  const bar = $('draft-publish-bar');
  if (!bar) return;
  const count = wsSelectedDrafts.size;
  const info = bar.querySelector('b');
  if (info) info.textContent = `已选 ${count} 条`;
  const btn = bar.querySelector('button.primary');
  if (btn) btn.disabled = !count;
}

function draftPane(bar, target, emptyText) {
  const drafts = wsDrafts.filter((d) => d.target === target && !d.published_id && ['draft', 'approved'].includes(d.status));
  if (!drafts.length) {
    const p = document.createElement('p');
    p.className = 'ws-hint';
    p.textContent = emptyText || '暂无草稿。';
    bar.appendChild(p);
    return;
  }
  const order = { draft: 0, approved: 1, rejected: 2, superseded: 3 };
  drafts
    .slice()
    .sort((a, b) => (order[a.status] ?? 9) - (order[b.status] ?? 9) || a.id - b.id)
    .forEach((d) => bar.appendChild(renderDraftCard(d, true)));
}

function renderWsPane(pane) {
  const f = wsMeta;
  pane.innerHTML = '';
  if (wsTab === 'fileinfo') {
    renderFileInfo(pane, f);
    return;
  }
  if (wsTab === 'outline') {
    loadWsOutline(pane, f.id);
    return;
  }
  if (wsTab === 'published') {
    loadPublishedItems(pane, f.id);
    return;
  }
  // 规则 / 边坡 / 其他资讯草稿
  const bar = document.createElement('div');
  bar.id = 'draft-publish-bar';
  bar.className = 'draft-publish-bar';
  const info = document.createElement('b');
  info.textContent = '已选 0 条';
  const selectAll = document.createElement('button');
  selectAll.className = 'btn link';
  selectAll.textContent = '全选';
  selectAll.addEventListener('click', () => {
    const boxes = [...pane.querySelectorAll('.draft-card input[type="checkbox"]')];
    const allChecked = boxes.length > 0 && boxes.every((b) => b.checked);
    boxes.forEach((b) => { b.checked = !allChecked; });
    selectAll.textContent = allChecked ? '全选' : '取消全选';
    updateDraftBar(pane);
  });
  const publish = document.createElement('button');
  publish.className = 'btn primary';
  publish.textContent = '入库所选';
  publish.disabled = true;
  publish.addEventListener('click', () => {
    const ids = [...pane.querySelectorAll('.draft-card input[type="checkbox"]:checked')]
      .map((b) => Number(b.dataset.draftId));
    commitDrafts(ids);
  });
  const commitAll = document.createElement('button');
  commitAll.className = 'btn';
  commitAll.textContent = '全部入库';
  commitAll.addEventListener('click', () => {
    if (!['rule', 'slope', 'info', 'other_rule'].includes(wsTab)) {
      alert('当前页签不支持入库');
      return;
    }
    commitAllTarget(wsMeta.id, wsTab);
  });
  bar.append(info, selectAll, publish, commitAll);
  pane.appendChild(bar);

  draftPane(pane, wsTab, '还没有草稿，解析完成后会出现在这里。');
  if (wsTab === 'info') {
    loadInfoCandidates(pane, f.id);
  }
  if (wsTab === 'other_rule') {
    loadOtherRuleCandidates(pane, f.id);
  }
}

function renderFileInfo(pane, f) {
  const form = document.createElement('div');
  form.className = 'draft-fields';
  const fields = [
    ['file_name', '文件名', 'text'],
    ['doc_role', '资料类型', 'text'],
    ['standard_level', '标准级别', 'select'],
    ['standard_no', '标准编号', 'text'],
    ['pages', '页数', 'int'],
    ['image_pages', '图片页数', 'int'],
    ['image_count', '图片张数', 'int'],
    ['formula_chunks', '公式段落', 'int'],
    ['summary', '摘要', 'longtext'],
  ];
  fields.forEach(([key, label, type]) => {
    const wrap = document.createElement('label');
    wrap.className = 'draft-field';
    const name = document.createElement('span');
    name.textContent = label;
    wrap.appendChild(name);
    let input;
    if (type === 'select') {
      input = document.createElement('select');
      ['', '国标', '行标', '团标', '地方', '其他'].forEach((v) => {
        const o = document.createElement('option');
        o.value = v;
        o.textContent = v || '—';
        input.appendChild(o);
      });
      input.value = f.standard_level || '';
    } else if (type === 'longtext') {
      input = document.createElement('textarea');
      input.rows = 3;
      input.value = f.summary || '';
    } else {
      input = document.createElement('input');
      input.type = type === 'int' ? 'number' : 'text';
      input.value = f[key] == null ? (key === 'doc_role' ? (f.role || '') : '') : f[key];
    }
    input.dataset.filekey = key;
    wrap.appendChild(input);
    form.appendChild(wrap);
  });
  pane.appendChild(form);
  const actions = document.createElement('div');
  actions.className = 'ws-actions';
  const save = document.createElement('button');
  save.className = 'btn primary';
  save.textContent = '保存资料字段';
  save.addEventListener('click', () => saveFileMeta(pane, f.id));
  actions.appendChild(save);
  pane.appendChild(actions);
  const tip = document.createElement('p');
  tip.className = 'ws-hint';
  tip.textContent = '文件资料不单独审核；缺少内容时在这里改，保存即生效。任一子项入库后，文件自动出现在资料目录。';
  pane.appendChild(tip);
}

async function saveFileMeta(pane, fileId) {
  const payload = {};
  pane.querySelectorAll('[data-filekey]').forEach((el) => {
    const key = el.dataset.filekey;
    if (el.type === 'number') payload[key] = el.value === '' ? null : Number(el.value);
    else payload[key] = el.value;
  });
  try {
    await api(`/api/workspace/files/${fileId}`, { method: 'PATCH', body: JSON.stringify(payload) });
    await openWsFile(fileId);
    loadWorkspace();
  } catch (e) {
    alert(`保存失败：${e.message}`);
  }
}

async function loadPublishedItems(pane, fileId) {
  pane.innerHTML = '<p class="empty">正在读取…</p>';
  try {
    const data = await api(`/api/workspace/files/${fileId}/published`);
    pane.innerHTML = '';
    const items = data.items || [];
    if (!items.length) {
      pane.innerHTML = '<p class="ws-hint">还没有入库内容。在草稿页签里勾选后点「入库所选」。</p>';
      return;
    }
    items.forEach((item) => {
      const row = document.createElement('div');
      row.className = 'published-row';
      const badge = document.createElement('span');
      badge.className = 'chip';
      badge.textContent = item.type;
      const title = document.createElement('b');
      title.textContent = item.title || `#${item.id}`;
      const text = document.createElement('span');
      text.className = 'published-text';
      text.textContent = item.text || '';
      const btn = document.createElement('button');
      btn.className = 'btn link';
      btn.textContent = '撤回';
      btn.addEventListener('click', () => withdrawItem(item, fileId));
      row.append(badge, title, text, btn);
      pane.appendChild(row);
    });
  } catch (e) {
    pane.innerHTML = `<p class="empty">读取失败：${e.message}</p>`;
  }
}

async function loadOtherRuleCandidates(pane, fileId) {
  try {
    const data = await api(`/api/workspace/files/${fileId}/rule-text-candidates`);
    const list = data.candidates || [];
    if (!list.length) return;
    const box = document.createElement('div');
    box.className = 'ws-candidates';
    const title = document.createElement('p');
    title.className = 'ws-hint';
    title.textContent = `未被规则使用的内容块（${list.length}），可加入其他规则文本：`;
    box.appendChild(title);
    list.slice(0, 20).forEach((c) => {
      const row = document.createElement('div');
      row.className = 'candidate-row';
      const code = document.createElement('span');
      code.className = 'chip';
      code.textContent = c.code;
      const text = document.createElement('span');
      text.textContent = c.text;
      const add = document.createElement('button');
      add.className = 'btn link';
      add.textContent = '加入其他规则文本';
      add.addEventListener('click', async () => {
        try {
          await api('/api/rule-text/drafts', {
            method: 'POST',
            body: JSON.stringify({ file_id: fileId, chunk_id: c.chunk_id }),
          });
          await openWsFile(fileId);
        } catch (e) {
          alert(`加入失败：${e.message}`);
        }
      });
      row.append(code, text, add);
      box.appendChild(row);
    });
    pane.appendChild(box);
  } catch (_) {
    /* 候选失败不影响草稿 */
  }
}

async function loadInfoCandidates(pane, fileId) {
  try {
    const data = await api(`/api/workspace/files/${fileId}/info-candidates`);
    const list = data.candidates || [];
    if (!list.length) return;
    const box = document.createElement('div');
    box.className = 'ws-candidates';
    const title = document.createElement('p');
    title.className = 'ws-hint';
    title.textContent = `未被规则/边坡使用的内容块（${list.length}），可加入其他资讯：`;
    box.appendChild(title);
    list.slice(0, 20).forEach((c) => {
      const row = document.createElement('div');
      row.className = 'candidate-row';
      const code = document.createElement('span');
      code.className = 'chip';
      code.textContent = c.code;
      const text = document.createElement('span');
      text.textContent = c.text;
      const add = document.createElement('button');
      add.className = 'btn link';
      add.textContent = '加入其他资讯';
      add.addEventListener('click', async () => {
        try {
          await api('/api/info/drafts', {
            method: 'POST',
            body: JSON.stringify({ file_id: fileId, chunk_id: c.chunk_id }),
          });
          await openWsFile(fileId);
        } catch (e) {
          alert(`加入失败：${e.message}`);
        }
      });
      row.append(code, text, add);
      box.appendChild(row);
    });
    pane.appendChild(box);
  } catch (_) {
    /* 候选失败不影响草稿 */
  }
}

async function commitDrafts(ids) {
  if (!ids.length) {
    alert('还没有选择条目');
    return;
  }
  try {
    const out = await api('/api/drafts/commit', { method: 'POST', body: JSON.stringify({ ids }) });
    const total = (out.rules || 0) + (out.slopes || 0) + (out.info || 0) + (out.other_rule || 0);
    alert(`已入库 ${total} 条。`);
    wsSelectedDrafts = new Set();
    await openWsFile(wsMeta.id);
    loadWorkspace();
  } catch (e) {
    alert(`入库失败：${e.message}`);
  }
}

async function commitAllTarget(fileId, target) {
  if (!confirm('把当前类型全部草稿入库？')) return;
  try {
    const out = await api(`/api/workspace/files/${fileId}/commit-all`, {
      method: 'POST',
      body: JSON.stringify({ target }),
    });
    const total = (out.rules || 0) + (out.slopes || 0) + (out.info || 0) + (out.other_rule || 0);
    alert(`已入库 ${total} 条。`);
    wsSelectedDrafts = new Set();
    await openWsFile(fileId);
    loadWorkspace();
  } catch (e) {
    alert(`入库失败：${e.message}`);
  }
}

async function withdrawItem(item, fileId) {
  if (!confirm(`撤回「${item.title}」？`)) return;
  try {
    const list = wsDrafts.filter((d) => d.published_id === item.id);
    const draft = list[0];
    if (!draft) {
      alert('找不到对应草稿');
      return;
    }
    await api(`/api/drafts/${draft.id}/withdraw`, { method: 'POST', body: '{}' });
    await openWsFile(fileId);
    loadWorkspace();
  } catch (e) {
    alert(`撤回失败：${e.message}`);
  }
}

async function saveDraft(card, draftId) {
  try {
    await api(`/api/drafts/${draftId}`, {
      method: 'PATCH',
      body: JSON.stringify({ payload: collectDraftPayload(card) }),
    });
    await openWsFile(wsMeta.id);
  } catch (e) {
    alert(`保存失败：${e.message}`);
  }
}

async function reviewDraft(draftId, action) {
  if (action === 'approve') {
    const card = document.querySelector(`.draft-card[data-id="${draftId}"]`);
    const draft = wsDrafts.find((x) => x.id === draftId);
    if (card && draft) {
      const missing = validateDraftCard(card, draft);
      if (missing.length) {
        alert(`以下必填项还没填：${missing.join('、')}`);
        return;
      }
    }
  }
  try {
    await api(`/api/drafts/${draftId}/${action}`, { method: 'POST', body: '{}' });
    await openWsFile(wsMeta.id);
    loadWorkspace();
  } catch (e) {
    alert(`操作失败：${e.message}`);
  }
}

async function extractRuleDrafts(fileId, btn) {
  if (!confirm('重新对该标准做全量自动抽取？已有自动草稿会作废。')) return;
  const old = btn.textContent;
  btn.disabled = true;
  btn.textContent = '抽取中…';
  try {
    const out = await api('/api/extract/auto', {
      method: 'POST',
      body: JSON.stringify({ file_id: fileId }),
    });
    const item = (out.results || [])[0] || {};
    alert(`抽取完成：规则草稿 ${item.drafts || 0} 条（模型：${item.llm || '兜底'}）。`);
    await openWsFile(fileId);
    loadWorkspace();
  } catch (e) {
    alert(`抽取失败：${e.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
}

async function loadWsOutline(pane, fileId) {
  pane.innerHTML = '<p class="empty">正在读取提纲…</p>';
  try {
    const data = await api(`/api/knowledge/files/${fileId}/outline`);
    pane.innerHTML = '';
    (data.sections || []).forEach((sec) => {
      const item = document.createElement('div');
      item.className = 'ws-outline';
      const t = document.createElement('b');
      t.textContent = sec.title || '未命名章节';
      const pages = document.createElement('span');
      pages.textContent = (sec.pages || []).length ? ` · 第 ${sec.pages.join('、')} 页` : '';
      t.appendChild(pages);
      const sm = document.createElement('p');
      sm.textContent = sec.summary || '';
      item.append(t, sm);
      pane.appendChild(item);
    });
    if (!(data.sections || []).length) pane.innerHTML = '<p class="empty">没有解析出提纲。</p>';
  } catch (e) {
    pane.innerHTML = `<p class="empty">读取提纲失败：${e.message}</p>`;
  }
}

async function loadTree(publishedOnly = false) {
  const box = $('knowledge-tree');
  if (!box) return;
  box.innerHTML = '<p class="empty">正在读取…</p>';
  try {
    const tree = await api(`/api/knowledge/tree?library=${activeLib}`);
    box.innerHTML = '';

    if (!(tree.children || []).length) {
      box.innerHTML = `<div class="kb-empty">
        <h3>${activeLib === 'rule' ? '规则库还是空的' : '边坡档案库还是空的'}</h3>
        <p>点右上角「添加资料」上传 PDF，解析完成后会按 文件 → 段落 出现在这里。${activeLib === 'rule' ? '也可以点「批量导入」直接贴规则。' : ''}</p>
      </div>`;
      $('tree-count').textContent = '0';
      docCount = 0;
      return;
    }

    const wrap = document.createElement('div');
    wrap.className = 'tree';
    tree.children.forEach((node) => renderNode(node, wrap, 0));
    box.appendChild(wrap);

    docCount = countChunks(tree);
    $('tree-count').textContent = tree.summary || `${docCount} 段`;
    $('doc-hint').textContent = `资料 ${docCount} 内容块`;

    ensureParsingPoll(hasParsing(tree));
  } catch (e) {
    box.innerHTML = `<p class="empty">目录读取失败：${e.message}</p>`;
  }
}

async function loadCatalogFiles() {
  const box = $('catalog-files');
  if (!box) return;
  box.innerHTML = '<p class="empty">正在读取…</p>';
  try {
    const tree = await api(`/api/knowledge/tree?library=${activeLib}`);
    const files = (tree.children || []).filter((n) => n.kind === 'file');
    $('catalog-count').textContent = `${files.length} 份`;
    if ($('tree-count')) $('tree-count').textContent = `${files.length} 份`;
    box.innerHTML = '';
    if (!files.length) {
      box.innerHTML = `<div class="kb-empty"><h3>${activeLib === 'rule' ? '规则库还是空的' : '边坡档案库还是空的'}</h3><p>审核入库后，文件会出现在这里。</p></div>`;
      $('catalog-detail').innerHTML = '<div class="ws-empty">暂无已入库资料。</div>';
      return;
    }
    const current = window.__catalogFileId;
    files.forEach((node) => {
      const row = document.createElement('button');
      row.className = `catalog-file${Number(node.file_id) === Number(current) ? ' active' : ''}`;
      const name = document.createElement('b');
      name.textContent = node.label || '';
      const meta = document.createElement('span');
      meta.textContent = `${node.library === 'rule' ? '标准规范' : (node.doc_type || '资料')} · ${node.chunks || 0} 段 · ${node.pages || 0} 页`;
      row.append(name, meta);
      row.addEventListener('click', () => {
        window.__catalogFileId = node.file_id;
        box.querySelectorAll('.catalog-file').forEach((el) => el.classList.remove('active'));
        row.classList.add('active');
        openCatalogFile(node.file_id);
      });
      box.appendChild(row);
    });
    const first = files.find((n) => Number(n.file_id) === Number(window.__catalogFileId)) || files[0];
    window.__catalogFileId = first.file_id;
    box.querySelectorAll('.catalog-file').forEach((el) => el.classList.remove('active'));
    [...box.querySelectorAll('.catalog-file')][files.indexOf(first)]?.classList.add('active');
    await openCatalogFile(first.file_id);
  } catch (e) {
    box.innerHTML = `<p class="empty">目录读取失败：${e.message}</p>`;
  }
}

async function openCatalogFile(fileId) {
  const detail = $('catalog-detail');
  if (!detail) return;
  detail.innerHTML = '<p class="empty">正在读取…</p>';
  try {
    const [data, outline, v5] = await Promise.all([
      api(`/api/knowledge/files/${fileId}`),
      api(`/api/knowledge/files/${fileId}/outline`).catch(() => ({ sections: [], pages: 0 })),
      api(`/api/v5/files/${fileId}`).catch(() => null),
    ]);
    detail.innerHTML = '';
    if (v5 && v5.outline) {
      const h = document.createElement('div');
      h.className = 'catalog-detail-head';
      const t = document.createElement('h2');
      t.textContent = data.file_name;
      const controls = document.createElement('div');
      controls.className = 'catalog-detail-controls';
      const openBtn = document.createElement('button');
      openBtn.className = 'btn';
      openBtn.textContent = '打开完整资料';
      openBtn.addEventListener('click', () => openFile(fileId));
      controls.append(openBtn);
      h.append(t, controls);
      detail.appendChild(h);
      const tags = document.createElement('div');
      tags.className = 'ws-tags';
      [data.library === 'rule' ? '规则库' : '边坡档案库', data.doc_type, data.standard_level].filter(Boolean).forEach((x) => {
        const sp = document.createElement('span'); sp.className = 'chip'; sp.textContent = x; tags.appendChild(sp);
      });
      detail.appendChild(tags);
      renderV5Tree(detail, v5);
      return;
    }
    const head = document.createElement('div');
    head.className = 'catalog-detail-head';
    const title = document.createElement('h2');
    title.textContent = data.file_name;
    const controls = document.createElement('div');
    controls.className = 'catalog-detail-controls';
    const filter = document.createElement('select');
    filter.className = 'catalog-filter';
    filter.title = '按章节筛选内容块';
    const open = document.createElement('button');
    open.className = 'btn';
    open.textContent = '打开完整资料';
    open.addEventListener('click', () => openFile(fileId));
    controls.append(filter, open);
    head.append(title, controls);
    detail.appendChild(head);

    const tags = document.createElement('div');
    tags.className = 'ws-tags';
    [data.library === 'rule' ? '规则库' : '边坡档案库', data.doc_type, data.standard_level, `${data.chunks.length} 段`]
      .filter(Boolean)
      .forEach((t) => {
        const c = document.createElement('span');
        c.className = 'chip';
        c.textContent = t;
        tags.appendChild(c);
      });
    detail.appendChild(tags);

    if (data.summary) {
      const p = document.createElement('p');
      p.className = 'ws-summary';
      p.textContent = data.summary;
      detail.appendChild(p);
    }

    const sections = outline.sections || [];
    const chunkBox = document.createElement('div');
    chunkBox.className = 'catalog-chunks';
    const ch = document.createElement('h3');
    const renderChunks = (sectionIndex) => {
      chunkBox.querySelectorAll('.catalog-chunk').forEach((el) => el.remove());
      let list = data.chunks;
      if (sectionIndex >= 0 && sections[sectionIndex]) {
        const ids = new Set((sections[sectionIndex].chunks || []).map((c) => Number(c.id)));
        list = data.chunks.filter((c) => ids.has(Number(c.id)));
      }
      ch.textContent = `内容块（${list.length}）`;
      list.slice(0, 200).forEach((c, i) => {
        const row = document.createElement('div');
        row.className = 'catalog-chunk';
        row.title = '点击查看完整资料';
        const no = document.createElement('span');
        no.className = 'chip';
        no.textContent = `${c.code || '#' + (i + 1)} · p${c.page || '?'}`;
        const body = document.createElement('div');
        body.className = 'catalog-chunk-body';
        const sum = document.createElement('p');
        sum.className = 'catalog-chunk-summary';
        sum.textContent = c.summary || (c.text || '').split('\n')[0] || '（无概述）';
        const snippet = document.createElement('p');
        snippet.className = 'catalog-chunk-text';
        snippet.textContent = (c.text || '').replace(/\s+/g, ' ').slice(0, 160);
        body.append(sum, snippet);
        row.append(no, body);
        row.addEventListener('click', () => openFile(fileId));
        chunkBox.appendChild(row);
      });
    };
    chunkBox.appendChild(ch);

    filter.innerHTML = '';
    const allOpt = document.createElement('option');
    allOpt.value = '-1';
    allOpt.textContent = '全部内容块';
    filter.appendChild(allOpt);
    sections.forEach((sec, idx) => {
      const o = document.createElement('option');
      o.value = String(idx);
      o.textContent = sec.title || `第 ${idx + 1} 章`;
      filter.appendChild(o);
    });
    filter.addEventListener('change', () => renderChunks(Number(filter.value)));
    renderChunks(-1);

    const outlineBox = document.createElement('div');
    outlineBox.className = 'catalog-outline';
    const oh = document.createElement('h3');
    oh.textContent = `文档提纲（${sections.length} 章）`;
    outlineBox.appendChild(oh);
    sections.forEach((sec, idx) => {
      const row = document.createElement('div');
      row.className = 'catalog-sec';
      const left = document.createElement('div');
      left.className = 'catalog-sec-body';
      const t = document.createElement('b');
      t.textContent = sec.title || '';
      const sm = document.createElement('p');
      sm.className = 'catalog-sec-summary';
      sm.textContent = sec.summary || '（暂无概述）';
      left.append(t, sm);
      const right = document.createElement('span');
      const pages = (sec.pages || []).join('、');
      right.textContent = pages ? `p${pages}` : '';
      row.append(left, right);
      row.addEventListener('click', () => {
        filter.value = String(idx);
        renderChunks(idx);
        document.querySelector('.catalog-chunks')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
      });
      outlineBox.appendChild(row);
    });
    detail.appendChild(outlineBox);
    detail.appendChild(chunkBox);
  } catch (e) {
    detail.innerHTML = `<p class="empty">读取失败：${e.message}</p>`;
  }
}

function hasParsing(node) {
  if (node.parsing) return true;
  return (node.children || []).some(hasParsing);
}

let parsingTimer = null;

function ensureParsingPoll(active) {
  if (active && !parsingTimer) {
    parsingTimer = setInterval(pollParsing, 1000);
  } else if (!active && parsingTimer) {
    clearInterval(parsingTimer);
    parsingTimer = null;
  }
}

async function pollParsing() {
  try {
    const data = await api('/api/knowledge/parsing');
    const tasks = data.tasks || [];
    if (!tasks.length) {
      ensureParsingPoll(false);
      loadKnowledge();
      return;
    }
    tasks.forEach((task) => {
      const key = `${task.project || ''}||${task.file || ''}`;
      const row = document.querySelector(`.node-row[data-key="${CSS.escape(key)}"]`);
      if (!row) return;
      const pct = Math.max(4, Math.min(100, task.progress || 0));
      row.classList.add('parsing');
      row.style.setProperty('--p', `${pct}%`);
      const meta = row.querySelector('.node-meta');
      if (meta) {
        meta.textContent = task.total_pages
          ? `解析中 ${task.done_pages}/${task.total_pages} 页 · ${pct}%`
          : `解析中 ${pct}%`;
      }
    });
  } catch (_) {
    // 单次请求失败忽略，下一轮继续
  }
}

async function addNode(fileId, parentId, level) {
  const label = level === 1 ? '新章标题' : level === 2 ? '新节标题' : '新条标题';
  const title = prompt(label);
  if (!title) return;
  try {
    await api(`/api/knowledge/files/${fileId}/nodes`, {
      method: 'POST',
      body: JSON.stringify({ parent_id: parentId, title }),
    });
    loadTree();
  } catch (e) {
    alert(e.message);
  }
}

async function renameNode(nodeId, oldLabel) {
  const title = prompt('新标题', oldLabel);
  if (!title) return;
  try {
    await api(`/api/knowledge/nodes/${nodeId}`, { method: 'PATCH', body: JSON.stringify({ title }) });
    loadTree();
  } catch (e) {
    alert(e.message);
  }
}

async function deleteNode(nodeId, label) {
  if (!confirm(`删除「${label}」及其下内容？`)) return;
  try {
    await api(`/api/knowledge/nodes/${nodeId}?mode=cascade`, { method: 'DELETE' });
    loadTree();
  } catch (e) {
    alert(e.message);
  }
}

function countChunks(node) {
  if (node.kind === 'file') return node.chunks || 0;
  return (node.children || []).reduce((sum, child) => sum + countChunks(child), 0);
}

function countNodeChunks(node) {
  if (node.kind === 'chunk') return 1;
  return (node.children || []).reduce((sum, child) => sum + countNodeChunks(child), 0);
}

function renderNode(node, parent, depth, fileId = 0) {
  const ownerFile = node.file_id || fileId;
  const hasKids = (node.children || []).length > 0;
  const wrap = document.createElement('div');
  wrap.className = `node kind-${node.kind}${hasKids ? ' has-children' : ''}`;

  const details = document.createElement('details');
  // 默认全部收起，需要时逐层展开
  details.open = false;

  const summary = document.createElement('summary');
  summary.className = 'node-row';
  if (node.kind === 'file') {
    summary.dataset.key = `${node.project || ''}||${node.label || ''}`;
  }

  const label = document.createElement('span');
  label.className = 'node-label';
  label.textContent = node.kind === 'chunk' ? `内容块 ${node.index || ''}`.trim() : node.label;

  const text = document.createElement('span');
  text.className = 'node-summary';
  text.textContent = node.summary || '';

  const meta = document.createElement('span');
  meta.className = 'node-meta';
  if (node.kind === 'file') {
    meta.textContent = `${node.pages} 页 · ${node.chunks} 段 · ${node.tokens || 0} tokens`;
  } else if (node.kind === 'chapter' || node.kind === 'section' || node.kind === 'clause') {
    meta.textContent = `${countNodeChunks(node)} 段`;
  } else if (node.kind === 'chunk') {
    meta.textContent = `${pageRange(node)} · ${node.tokens || 0} tokens`;
  } else if (node.kind === 'pending') {
    meta.textContent = `${node.progress || 0}%`;
  }

  if (node.parsing) {
    const pct = Math.max(1, Math.min(100, node.parsing.progress || 0));
    summary.classList.add('parsing');
    summary.style.setProperty('--p', `${pct}%`);
    const message = node.parsing.message || '';
    meta.textContent = message || (node.parsing.total_pages
      ? `解析中 ${node.parsing.done_pages}/${node.parsing.total_pages} 页 · ${pct}%`
      : `解析中 ${pct}%`);
  }

  summary.append(label, text, meta);

  const acts = document.createElement('span');
  acts.className = 'node-actions';

  if (node.kind === 'file') {
    const open = document.createElement('button');
    open.className = 'btn link node-open';
    open.textContent = '打开';
    open.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      openFile(node.file_id);
    });
    acts.appendChild(open);
  }
  if (node.kind === 'file') {
    const add = document.createElement('button');
    add.className = 'btn link node-open';
    add.textContent = '＋章';
    add.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      addNode(ownerFile, null, 1);
    });
    acts.appendChild(add);
  }
  if (node.kind === 'chapter' || node.kind === 'section' || node.kind === 'clause') {
    const level = node.kind === 'chapter' ? 1 : node.kind === 'section' ? 2 : 3;
    if (level < 3) {
      const add = document.createElement('button');
      add.className = 'btn link node-open';
      add.textContent = '＋';
      add.title = '新建下一级';
      add.addEventListener('click', (e) => {
        e.preventDefault();
        e.stopPropagation();
        addNode(ownerFile, node.nid, level + 1);
      });
      acts.appendChild(add);
    }
    const rename = document.createElement('button');
    rename.className = 'btn link node-open';
    rename.textContent = '✎';
    rename.title = '重命名';
    rename.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      renameNode(node.nid, node.label);
    });
    acts.appendChild(rename);

    const del = document.createElement('button');
    del.className = 'btn link node-open danger';
    del.textContent = '✕';
    del.title = '删除';
    del.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      deleteNode(node.nid, node.label);
    });
    acts.appendChild(del);
  }
  if (node.kind === 'chunk') {
    const open = document.createElement('button');
    open.className = 'btn link node-open';
    open.textContent = '查看';
    open.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      openChunk(node.chunk_id);
    });
    acts.appendChild(open);
  }

  summary.appendChild(acts);
  details.appendChild(summary);

  if (hasKids) {
    const kids = document.createElement('div');
    kids.className = 'node-children';
    node.children.forEach((child) => renderNode(child, kids, depth + 1, ownerFile));
    details.appendChild(kids);
  }

  wrap.appendChild(details);
  parent.appendChild(wrap);
}

/* ---------------- 浮窗预览 ---------------- */
async function extractRules(fileId) {
  const btn = $('extract-rules');
  btn.disabled = true;
  btn.textContent = '正在抽取…';
  try {
    const out = await api(`/api/knowledge/files/${fileId}/extract-rules`, { method: 'POST' });
    alert(`抽取完成：新增 ${out.extracted} 条，规则库共 ${out.total_rules} 条`);
    loadKnowledge();
  } catch (e) {
    alert(e.message);
  } finally {
    btn.disabled = false;
    btn.textContent = '抽取规则';
  }
}

function closePreview() {
  $('preview-mask').classList.remove('show');
  $('pdf-frame').src = 'about:blank';
  currentFile = null;
}

async function openFile(fileId) {
  try {
    const [data, links, v5] = await Promise.all([
      api(`/api/knowledge/files/${fileId}`),
      api(`/api/knowledge/files/${fileId}/chunk-links`).catch(() => ({ published: {}, drafts: {} })),
      api(`/api/v5/files/${fileId}`).catch(() => null),
    ]);
    currentFile = data;
    $('preview-title').textContent = data.file_name;
    $('preview-sub').textContent =
      `${data.doc_type} · ${data.chunks.length} 段${data.summary ? ' · ' + data.summary : ''}`;
    $('preview-delete').style.display = '';

    const body = $('preview-body');
    body.innerHTML = '';
    if (v5 && v5.outline) {
      renderV5Tree(body, v5);
      $('pdf-frame').src = `/api/knowledge/files/${fileId}/pdf`;
      const ruleBtn = $('extract-rules');
      ruleBtn.style.display = data.library === 'rule' ? '' : 'none';
      ruleBtn.onclick = () => extractRules(fileId);
      $('preview-mask').classList.add('show');
      return;
    }
    if (!data.chunks.length) {
      body.innerHTML = '<p class="empty">这份资料还没有解析出文本。</p>';
    }

    const pubMap = links.published || {};
    const draftMap = links.drafts || {};
    let showDrafts = false;

    const bar = document.createElement('div');
    bar.className = 'chunk-filter-bar';
    const label = document.createElement('label');
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    const text = document.createElement('span');
    text.textContent = '显示未入库内容块';
    cb.addEventListener('change', () => {
      showDrafts = cb.checked;
      renderList();
    });
    label.append(cb, text);
    const stat = document.createElement('span');
    stat.className = 'chunk-filter-stat';
    stat.textContent = `已入库内容块 ${Object.keys(pubMap).length} · 草稿内容块 ${Object.keys(draftMap).length}`;
    bar.append(label, stat);
    body.appendChild(bar);

    const list = document.createElement('div');
    list.className = 'chunk-list';
    body.appendChild(list);

    const renderList = () => {
      list.innerHTML = '';
      let lastSummary = null;
      let shown = 0;
      data.chunks.forEach((chunk) => {
        const pub = pubMap[String(chunk.id)] || [];
        const drf = draftMap[String(chunk.id)] || [];
        if (!showDrafts && !pub.length) return;
        const badge = pub.length ? '已入库' : '草稿';
        list.appendChild(chunkBlock(chunk, shown + 1, lastSummary, badge, pub));
        shown += 1;
        if (chunk.summary) lastSummary = chunk.summary;
      });
      if (!shown) {
        const p = document.createElement('p');
        p.className = 'empty';
        p.textContent = showDrafts ? '这份资料还没有任何内容块。' : '还没有已入库内容块；可勾选「显示未入库内容块」查看全部。';
        list.appendChild(p);
      }
      const outline = body.querySelector('.outline-box');
      if (!outline && data.chunks.length) loadOutline(fileId, body);
    };
    renderList();

    $('pdf-frame').src = `/api/knowledge/files/${fileId}/pdf`;
    const ruleBtn = $('extract-rules');
    ruleBtn.style.display = data.library === 'rule' ? '' : 'none';
    ruleBtn.onclick = () => extractRules(fileId);
    $('preview-mask').classList.add('show');
  } catch (e) {
    alert(e.message);
  }
}

function v5Md(text, fileId) {
  return String(text || '').replace(/!\[([^\]]*)\]\((media\/[^)]+)\)/g, (m, alt, p) => `![${alt}](/api/v5-media/${fileId}/${p.replace(/^media\//, '')})`);
}

function renderV5Tree(container, v5, editable = false) {
  const fileId = (v5.file || {}).id;
  const head = document.createElement('div');
  head.className = 'v5-tree-head';
  const c = v5.counts || {};
  head.innerHTML = `<b>解析结果</b><span>有效率 ${Math.round((c.effective_text_ratio || 0) * 100)}% · 条目 ${(c.rule_text || 0) + (c.slope_text || 0) + (c.content_table || 0) + (c.other_info_text || 0)}</span>`;
  container.appendChild(head);
  const meta = document.createElement('p');
  meta.className = 'v5-tree-meta';
  meta.textContent = `大纲节点 ${c.outline_node || 0} · 规则 ${c.rule_text || 0} · 边坡 ${c.slope_text || 0} · 表格 ${c.content_table || 0} · 图片 ${c.content_image || 0}`;
  container.appendChild(meta);

  const renderImages = (list) => {
    if (!list || !list.length) return null;
    const ig = document.createElement('div');
    ig.className = 'v5-images';
    list.slice(0, 8).forEach((im) => {
      const mm = String(im.file || '').match(/v5-all[\\/](\d+)[\\/]media[\\/](.+)$/);
      if (!mm) return;
      const img = document.createElement('img');
      img.src = `/api/v5-media/${mm[1]}/${mm[2]}`;
      img.alt = `图片 p${im.page}`;
      img.title = `p${im.page}`;
      ig.appendChild(img);
    });
    if (list.length > 8) {
      const more = document.createElement('span');
      more.className = 'v5-more';
      more.textContent = `+${list.length - 8}`;
      ig.appendChild(more);
    }
    return ig;
  };

  const renderItem = (it) => {
    if (!String(it.markdown || '').trim() && !(it.images || []).length) return null;
    const card = document.createElement('details');
    card.className = 'v5-item';
    const sum = document.createElement('summary');
    const badge = document.createElement('span');
    badge.className = 'chip';
    badge.textContent = it.paradigm_id || '';
    sum.appendChild(badge);
    const titleText = String(it.title || '').trim();
    if (titleText) {
      const t = document.createElement('b');
      t.textContent = titleText.length > 80 ? titleText.slice(0, 80) + '…' : titleText;
      sum.appendChild(t);
    }
    if (editable) {
      const eb = document.createElement('button');
      eb.className = 'btn link v5-edit';
      eb.textContent = '编辑';
      eb.addEventListener('click', (ev) => { ev.preventDefault(); ev.stopPropagation(); window.__v5ItemEditor && window.__v5ItemEditor(it); });
      sum.appendChild(eb);
    }
    card.appendChild(sum);
    const body = document.createElement('div');
    body.className = 'v5-item-body';
    const md = document.createElement('div');
    md.className = 'md-body';
    md.innerHTML = mdToHtml(v5Md(it.markdown || '', fileId));
    body.appendChild(md);
    const gal = it.paradigm_id === 'content.image' ? null : renderImages(it.images || []);
    if (gal) body.appendChild(gal);
    card.appendChild(body);
    return card;
  };

  const renderNode = (node, parent, depth) => {
    const wrap = document.createElement('details');
    wrap.className = `v5-node v5-depth-${Math.min(depth, 3)}`;
    wrap.open = false;
    const sum = document.createElement('summary');
    const title = document.createElement('b');
    title.textContent = node.title || '';
    const pages = document.createElement('span');
    pages.className = 'v5-node-pages';
    pages.textContent = node.page_start ? `p${node.page_start}${node.page_end && node.page_end !== node.page_start ? '–' + node.page_end : ''}` : '';
    sum.append(title, pages);
    if (editable) {
      const eb = document.createElement('button');
      eb.className = 'btn link v5-edit';
      eb.textContent = '编辑';
      eb.addEventListener('click', (ev) => { ev.preventDefault(); ev.stopPropagation(); window.__v5NodeEditor && window.__v5NodeEditor(node); });
      sum.appendChild(eb);
    }
    wrap.appendChild(sum);
    if (node.summary) {
      const s = document.createElement('p');
      s.className = 'v5-node-summary';
      s.textContent = node.summary;
      wrap.appendChild(s);
    }
    const gal = (node.items || []).length ? null : renderImages(node.images || []);
    if (gal) wrap.appendChild(gal);
    const items = node.items || [];
    if (items.length) {
      if (depth === 0) {
        const d = document.createElement('details');
        d.className = 'v5-root-items';
        const ds = document.createElement('summary');
        ds.textContent = `文件级条目（${items.length}）`;
        d.appendChild(ds);
        items.forEach((it) => { const card = renderItem(it); if (card) d.appendChild(card); });
        wrap.appendChild(d);
      } else {
        items.forEach((it) => { const card = renderItem(it); if (card) wrap.appendChild(card); });
      }
    }
    (node.children || []).forEach((ch) => renderNode(ch, wrap, depth + 1));
    parent.appendChild(wrap);
  };
  renderNode(v5.outline, container, 0);
}

async function loadOutline(fileId, container) {
  try {
    const outline = await api(`/api/knowledge/files/${fileId}/outline`);
    const box = document.createElement('div');
    box.className = 'outline-box';
    const head = document.createElement('div');
    head.className = 'outline-head';
    head.innerHTML = `<b>文档提纲</b><span>${outline.sections.length} 章 · ${outline.pages} 页</span>`;
    box.appendChild(head);
    outline.sections.forEach((section) => {
      const item = document.createElement('div');
      item.className = 'outline-item';
      const title = document.createElement('div');
      title.className = 'outline-title';
      title.textContent = section.title || '未命名章节';
      const pages = document.createElement('span');
      pages.className = 'outline-pages';
      pages.textContent = section.pages && section.pages.length ? `第 ${section.pages.join('、')} 页` : '';
      title.appendChild(pages);
      const summary = document.createElement('p');
      summary.className = 'outline-summary';
      summary.textContent = section.summary || '';
      item.append(title, summary);
      box.appendChild(item);
    });
    container.prepend(box);
  } catch (e) {
    /* 没有提纲就正常显示段落 */
  }
}

async function openChunk(chunkId) {
  try {
    const c = await api(`/api/knowledge/chunks/${chunkId}`);
    $('preview-title').textContent = c.file_name || '资料内容块';
    $('preview-sub').textContent = `${pageRange(c)} · ${c.tokens || 0} tokens · v${c.version}`;
    $('preview-delete').style.display = 'none';
    $('extract-rules').style.display = 'none';

    const body = $('preview-body');
    body.innerHTML = '';
    body.appendChild(chunkBlock({
      id: c.chunk_id,
      code: c.code,
      text: c.text,
      page: c.page,
      page_end: c.page_end,
      tokens: c.tokens,
      version: c.version,
    }));
    if (c.file_id) {
      $('pdf-frame').src = `/api/knowledge/files/${c.file_id}/pdf#page=${c.page || 1}`;
      const full = document.createElement('button');
      full.className = 'btn';
      full.textContent = '查看完整资料（提纲 + 全部内容块）';
      full.style.margin = '10px 0';
      full.onclick = () => openFile(c.file_id);
      body.appendChild(full);
    }
    $('preview-mask').classList.add('show');
  } catch (e) {
    alert(e.message);
  }
}

function pageRange(chunk) {
  if (chunk.page == null) return '未标注页码';
  if (chunk.page_end == null || chunk.page_end === chunk.page) return `第 ${chunk.page} 页`;
  return `第 ${chunk.page}–${chunk.page_end} 页`;
}

function chunkBlock(chunk, index, previousSummary = null, badge = '', refs = []) {
  const block = document.createElement('div');
  block.className = 'chunk';
  block.dataset.id = chunk.id;

  const head = document.createElement('div');
  head.className = 'chunk-head';
  const no = document.createElement('b');
  no.textContent = index ? `内容块 ${index}` : '内容块';
  const page = document.createElement('span');
  page.className = 'chunk-page';
  page.textContent = `${chunk.code ? chunk.code + ' · ' : ''}${pageRange(chunk)} · ${chunk.tokens || 0} tokens`;
  head.append(no, page);
  if (badge) {
    const b = document.createElement('span');
    b.className = `chunk-badge${badge === '草稿' ? ' draft' : ''}`;
    b.textContent = badge;
    if (refs && refs.length) b.title = refs.map((r) => r.title).join('、');
    head.appendChild(b);
  }
  block.appendChild(head);

  const text = document.createElement('p');
  text.className = 'chunk-text';
  text.textContent = chunk.text;

  const summary = document.createElement('p');
  summary.className = 'chunk-summary';
  summary.hidden = true;  // 内容块卡片不再显示梗概

  const tools = document.createElement('div');
  tools.className = 'chunk-tools';

  const edit = document.createElement('button');
  edit.className = 'btn link';
  edit.textContent = '编辑';
  edit.addEventListener('click', () => startEdit(block, chunk));

  const del = document.createElement('button');
  del.className = 'btn link danger';
  del.textContent = '删除';
  del.addEventListener('click', () => removeChunk(chunk.id));

  const hist = document.createElement('button');
  hist.className = 'btn link';
  hist.textContent = `历史 v${chunk.version || 1}`;
  hist.addEventListener('click', () => showVersions(block, chunk.id));

  tools.append(edit, del, hist);
  block.append(text, summary, tools);
  return block;
}

function startEdit(block, chunk) {
  if (block.querySelector('textarea')) return;
  const original = block.querySelector('.chunk-text');
  const originalSummary = block.querySelector('.chunk-summary');
  const area = document.createElement('textarea');
  area.className = 'chunk-editor';
  area.value = chunk.text;
  area.rows = Math.min(16, Math.max(4, chunk.text.length / 60));

  const actions = document.createElement('div');
  actions.className = 'chunk-tools';

  const save = document.createElement('button');
  save.className = 'btn primary';
  save.textContent = '保存';
  save.addEventListener('click', async () => {
    save.disabled = true;
    try {
      const out = await api(`/api/knowledge/chunks/${chunk.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: area.value }),
      });
      original.textContent = out.text;
      original.style.display = '';
      chunk.version = out.version;
      block.querySelector('.chunk-tools').replaceWith(originalTools(block, chunk));
      area.remove();
      actions.remove();
      loadTree();
    } catch (e) {
      alert(e.message);
      save.disabled = false;
    }
  });

  const cancel = document.createElement('button');
  cancel.className = 'btn';
  cancel.textContent = '取消';
  cancel.addEventListener('click', () => {
    area.remove();
    actions.remove();
    original.style.display = '';
    if (originalSummary) originalSummary.style.display = '';
  });

  actions.append(save, cancel);
  original.style.display = 'none';
  if (originalSummary) originalSummary.style.display = 'none';
  block.insertBefore(area, block.querySelector('.chunk-tools'));
  block.appendChild(actions);
}

function originalTools(block, chunk) {
  return chunkBlock(chunk).querySelector('.chunk-tools');
}

async function removeChunk(chunkId) {
  if (!confirm('删除这一段？删除后无法恢复。')) return;
  try {
    await api(`/api/knowledge/chunks/${chunkId}`, { method: 'DELETE' });
    const block = document.querySelector(`.chunk[data-id="${chunkId}"]`);
    if (block) block.remove();
    loadTree();
  } catch (e) {
    alert(e.message);
  }
}

async function refreshChunkBlock(block, chunkId) {
  const c = await api(`/api/knowledge/chunks/${chunkId}`);
  const text = block.querySelector('.chunk-text');
  if (text) text.textContent = c.text;
  block.dataset.version = c.version;
  const old = block.querySelector('.versions');
  if (old) old.remove();
  await showVersions(block, chunkId);
}

async function showVersions(block, chunkId) {
  let data;
  try {
    data = await api(`/api/versions?entity_type=chunk&entity_id=${chunkId}`);
  } catch (e) {
    alert(e.message);
    return;
  }
  const old = block.querySelector('.versions');
  if (old) {
    old.remove();
    return;
  }
  const box = document.createElement('div');
  box.className = 'versions';
  const head = document.createElement('p');
  head.className = 'versions-title';
  head.textContent = `历史版本（${data.versions.length}）· 点标题展开内容`;
  box.appendChild(head);
  if (!data.versions.length) {
    const empty = document.createElement('p');
    empty.className = 'empty';
    empty.textContent = '还没有版本记录。';
    box.appendChild(empty);
    block.appendChild(box);
    return;
  }

  data.versions.forEach((item) => {
    const row = document.createElement('div');
    row.className = 'version-row';

    const title = document.createElement('button');
    title.type = 'button';
    title.className = 'version-head';
    const rev = document.createElement('b');
    rev.textContent = `v${item.rev}`;
    const action = document.createElement('span');
    action.textContent = item.action_label || item.action;
    const when = document.createElement('span');
    when.className = 'version-time';
    when.textContent = (item.created_at || '').replace('T', ' ').slice(0, 16);
    title.append(rev, action, when);

    const body = document.createElement('pre');
    body.className = 'version-body';
    body.hidden = true;
    title.addEventListener('click', async () => {
      if (!body.hidden) {
        body.hidden = true;
        return;
      }
      try {
        const detail = await api(`/api/versions/${item.id}`);
        let snap = {};
        try {
          snap = JSON.parse(detail.snapshot || '{}');
        } catch (_) {
          snap = {};
        }
        body.textContent = snap.chunk_text || '（该版本没有正文快照）';
      } catch (err) {
        body.textContent = err.message;
      }
      body.hidden = false;
    });

    const rollback = document.createElement('button');
    rollback.className = 'btn link rollback';
    rollback.textContent = '回滚';
    rollback.addEventListener('click', async (e) => {
      e.stopPropagation();
      if (!confirm(`回滚到 v${item.rev}？`)) return;
      rollback.disabled = true;
      try {
        await api(`/api/versions/${item.id}/restore`, { method: 'POST' });
        await refreshChunkBlock(block, chunkId);
      } catch (err) {
        alert(err.message);
        rollback.disabled = false;
      }
    });

    row.append(title, rollback, body);
    box.appendChild(row);
  });
  block.appendChild(box);
}

async function resumeRun(runId) {
  if (activeChat) return;
  activeChat = true;
  $('send-btn').disabled = true;
  const hero = $('hero');
  if (hero) hero.classList.add('hidden');
  const pending = addPending();
  $('chat-status').textContent = '继续生成…';
  await followRun(runId, pending, 0);
  $('chat-status').textContent = '已完成';
  activeChat = false;
  $('send-btn').disabled = false;
  loadSessions();
}

async function removeFile() {
  if (!currentFile) return;
  if (!confirm(`删除「${currentFile.file_name}」及其全部内容块？`)) return;
  try {
    await api(`/api/knowledge/files/${currentFile.id}`, { method: 'DELETE' });
    closePreview();
    loadTree();
  } catch (e) {
    alert(e.message);
  }
}

/* ---------------- 检索 ---------------- */
async function searchTree() {
  const q = $('tree-query').value.trim();
  const box = $('knowledge-tree');
  if (!q) { loadTree(); return; }

  box.innerHTML = '<p class="empty">正在查找…</p>';
  try {
    const d = await api(`/api/knowledge/search?q=${encodeURIComponent(q)}&top_k=30`);
    const items = d.results || [];
    $('tree-count').textContent = `${items.length} 条命中`;
    if (!items.length) {
      box.innerHTML = '<div class="kb-empty"><h3>没有匹配内容</h3><p>换个关键词，或者上传更多资料。</p></div>';
      return;
    }
    box.innerHTML = '';
    const list = document.createElement('div');
    list.className = 'search-list';
    items.forEach((r) => {
      const row = document.createElement('button');
      row.className = 'search-row';
      row.innerHTML = `<span class="path"></span><b></b><p></p>`;
      row.querySelector('.path').textContent = (r.path || []).join(' / ');
      row.querySelector('b').textContent = `P${r.page ?? '—'} · ${r.spec || ''}`;
      row.querySelector('p').textContent = r.text || '';
      row.addEventListener('click', () => r.chunk_id && openChunk(r.chunk_id));
      list.appendChild(row);
    });
    box.appendChild(list);
  } catch (e) {
    box.innerHTML = `<p class="empty">${e.message}</p>`;
  }
}

/* ---------------- 设置 ---------------- */
const ROLE_LABEL = { laya: '决策服务', embed: '文本编码', gen: '回答生成' };

async function loadSettings() {
  try {
    settingsData = await api('/api/settings');
    const health = await api('/api/health');
    renderModelList(health.models || {});
    renderTasks();
    renderSystemInfo(health);
  } catch (e) {
    $('settings-status').textContent = e.message;
  }
}

async function renderSystemInfo(health) {
  const skills = (await api('/api/skills')).skills || [];
  const models = health.models || {};
  const online = Object.values(models).filter(Boolean).length;
  const info = $('system-info');
  info.innerHTML = '';
  [
    ['版本', `v${health.version || '3.0.0'}`],
    ['已加载技能', `${skills.length} 个`],
    ['资料内容块', docCount != null ? `${docCount} 段` : '—'],
    ['模型在线', `${online}/${Object.keys(models).length || 3}`],
    ['数据库', 'data/sqlite/slope.db', 'mono'],
  ].forEach(([k, v, extra]) => {
    const row = document.createElement('div');
    row.className = 'row';
    const name = document.createElement('span');
    name.textContent = k;
    const val = document.createElement('b');
    if (extra) val.className = extra;
    val.textContent = v;
    row.append(name, val);
    info.appendChild(row);
  });
}

/* -------- 模型库 -------- */
function renderModelList(healthModels = {}) {
  const box = $('model-list');
  const models = (settingsData.models || []);
  $('model-count').textContent = `${models.length} 个`;

  if (!models.length) {
    box.innerHTML = '<p class="empty">还没有配置模型。填下面的信息添加一个。</p>';
    return;
  }

  box.innerHTML = '';
  models.forEach((m) => box.appendChild(modelRow(m)));
}

function modelRow(m) {
  const row = document.createElement('div');
  row.className = 'model-item';
  row.dataset.id = m.id;
  row.innerHTML = `
    <div class="model-item-main">
      <b>${escapeHtml(m.name)}</b>
      <span class="model-item-meta">${escapeHtml(m.model)} · ${escapeHtml(hostOf(m.base_url))}${m.has_key ? ' · 已存密钥' : ''}</span>
    </div>
    <div class="model-item-tools">
      <button class="btn link" data-edit>编辑</button>
      <button class="btn link danger" data-del>删除</button>
    </div>`;

  row.querySelector('[data-edit]').addEventListener('click', () => startModelEdit(row, m));
  row.querySelector('[data-del]').addEventListener('click', () => deleteModel(m));
  return row;
}

function escapeHtml(text) {
  return String(text ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
}

function hostOf(url) {
  return (url || '').replace(/^https?:\/\//, '');
}

function startModelEdit(row, m) {
  const form = document.createElement('div');
  form.className = 'model-form inline-edit';
  form.innerHTML = `
    <div class="model-grid">
      <label class="field">名称<input data-k="name" /></label>
      <label class="field">服务地址<input data-k="base_url" /></label>
      <label class="field">密钥<input data-k="api_key" type="password" placeholder="${m.has_key ? '已保存，留空不改' : '可留空'}" /></label>
    </div>
    <div class="model-grid">
      <label class="field">探测到的模型<select data-k="probe"><option value="">可先填地址再探测</option></select></label>
      <label class="field">模型名<input data-k="model" /></label>
    </div>
    <p class="model-tip" data-tip></p>
    <div class="model-actions">
      <button class="btn" data-cancel>取消</button>
      <button class="btn primary" data-save>保存</button>
    </div>`;

  form.querySelector('[data-k="name"]').value = m.name || '';
  form.querySelector('[data-k="base_url"]').value = m.base_url || '';
  form.querySelector('[data-k="model"]').value = m.model || '';

  const baseInput = form.querySelector('[data-k="base_url"]');
  baseInput.addEventListener('change', () => probeModels(form, m.base_url));
  probeModels(form, m.base_url);

  form.querySelector('[data-cancel]').addEventListener('click', () => {
    form.replaceWith(modelRow(m));
  });
  form.querySelector('[data-save]').addEventListener('click', async () => {
    const payload = {
      name: form.querySelector('[data-k="name"]').value.trim(),
      base_url: baseInput.value.trim(),
      model: form.querySelector('[data-k="model"]').value.trim(),
      api_key: form.querySelector('[data-k="api_key"]').value.trim(),
    };
    if (!payload.model) { flash('请填写模型名'); return; }
    try {
      settingsData = await api(`/api/models/${m.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      await refreshSettingsViews();
      flash('已保存');
    } catch (e) {
      flash(e.message);
    }
  });

  row.replaceWith(form);
}

async function probeModels(form, currentBase) {
  const base = form.querySelector('[data-k="base_url"]').value.trim();
  const sel = form.querySelector('[data-k="probe"]');
  const tip = form.querySelector('[data-tip]');
  const current = form.querySelector('[data-k="model"]').value.trim();
  if (!base) return;

  sel.innerHTML = '<option value="">探测中…</option>';
  try {
    const d = await api(`/api/models?base_url=${encodeURIComponent(base)}`);
    sel.innerHTML = '';
    (d.models || []).forEach((name) => {
      const opt = document.createElement('option');
      opt.value = name;
      opt.textContent = name;
      sel.appendChild(opt);
    });
    if (!(d.models || []).length) {
      const opt = document.createElement('option');
      opt.value = '';
      opt.textContent = '未探测到模型';
      sel.appendChild(opt);
    }
    if (current && (d.models || []).includes(current)) sel.value = current;
    if (tip) tip.textContent = d.detail ? `探测失败：${d.detail}` : `该服务上有 ${(d.models || []).length} 个模型`;
  } catch (e) {
    if (tip) tip.textContent = e.message;
  }

  sel.addEventListener('change', () => {
    if (sel.value) form.querySelector('[data-k="model"]').value = sel.value;
  });
}

async function deleteModel(m) {
  if (!confirm(`删除模型「${m.name}」？正在使用它的任务会自动改用第一个模型。`)) return;
  try {
    settingsData = await api(`/api/models/${m.id}`, { method: 'DELETE' });
    await refreshSettingsViews();
    flash('已删除，任务分配已同步');
  } catch (e) {
    flash(e.message);
  }
}

async function addModel() {
  const form = $('model-form');
  const payload = {
    name: form.querySelector('[data-k="name"]').value.trim(),
    base_url: form.querySelector('[data-k="base_url"]').value.trim(),
    model: form.querySelector('[data-k="model"]').value.trim(),
    api_key: form.querySelector('[data-k="api_key"]').value.trim(),
  };
  if (!payload.model) { flash('请填写模型名'); return; }
  try {
    settingsData = await api('/api/models', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    form.querySelectorAll('input').forEach((el) => { el.value = ''; });
    form.querySelector('[data-tip]').textContent = '';
    await refreshSettingsViews();
    flash('模型已添加');
  } catch (e) {
    flash(e.message);
  }
}

async function refreshSettingsViews() {
  const health = await api('/api/health');
  if (!settingsData.models) settingsData = await api('/api/settings');
  renderModelList(health.models || {});
  renderTasks();
  renderSystemInfo(health);
  refreshStatus();
}

/* -------- 任务分配 -------- */
function renderTasks() {
  const box = $('task-assign');
  box.innerHTML = '';
  const models = settingsData.models || [];
  const tasks = settingsData.tasks || {};
  $('task-hint').textContent = models.length ? `${models.length} 个可选` : '无模型';

  Object.entries(ROLE_LABEL).forEach(([role, label]) => {
    const row = document.createElement('div');
    row.className = 'task-row';

    const name = document.createElement('span');
    name.className = 'task-name';
    name.textContent = label;

    const sel = document.createElement('select');
    sel.className = 'task-select';
    models.forEach((m) => {
      const opt = document.createElement('option');
      opt.value = m.id;
      opt.textContent = `${m.name} · ${m.model}`;
      sel.appendChild(opt);
    });
    if (!models.length) {
      const opt = document.createElement('option');
      opt.value = '';
      opt.textContent = '先添加模型';
      sel.appendChild(opt);
    }
    sel.value = tasks[role] || (models[0] ? models[0].id : '');
    sel.disabled = !models.length;
    sel.addEventListener('change', () => saveTasks(role, sel.value));

    row.append(name, sel);
    box.appendChild(row);
  });
}

async function saveTasks(role, modelId) {
  try {
    settingsData = await api('/api/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ tasks: { [role]: modelId } }),
    });
    await refreshSettingsViews();
    flash('任务分配已保存');
  } catch (e) {
    flash(e.message);
  }
}

function flash(msg) {
  $('settings-status').textContent = msg;
  setTimeout(() => { $('settings-status').textContent = ''; }, 2400);
}

/* ---------------- 上传 ---------------- */
let manageTimer = null;

function startManagerPoll() {
  if (manageTimer) clearInterval(manageTimer);
  manageTimer = setInterval(loadTaskQueue, 1500);
}

function stopManagerPoll() {
  if (manageTimer) {
    clearInterval(manageTimer);
    manageTimer = null;
  }
}

function openUpload() {
  activeViewId = 'manager';
  localStorage.setItem(viewStorageKey(), activeViewId);
  viewParams = {};
  crumbSelection = '';
  location.hash = `#${activeLib === 'rule' ? 'rule' : 'case'}:manager`;
  renderViewTabs();
  loadKnowledge();
}

async function loadTaskQueue() {
  const box = $('task-queue');
  if (!box) return;
  try {
    const data = await api('/api/knowledge/tasks');
    const tasks = (data.tasks || []).filter((t) => !t.library || t.library === activeLib);
    const active = tasks.filter((t) => t.status === 'queued' || t.status === 'running').length;
    box.innerHTML = '';
    if (!tasks.length) {
      box.innerHTML = '<p class="empty">暂无上传任务。</p>';
      return;
    }
    tasks.slice(0, 20).forEach((t) => {
      const row = document.createElement('div');
      row.className = 'task-row';
      const info = document.createElement('div');
      info.className = 'task-info';
      const name = document.createElement('b');
      name.textContent = t.file || t.task_id;
      const meta = document.createElement('span');
      const pct = t.progress == null ? 0 : Math.max(0, Math.min(100, Number(t.progress) || 0));
      meta.textContent = `${pct}% · ${t.message || t.status}`;
      const bar = document.createElement('div');
      bar.className = 'task-bar';
      const fill = document.createElement('i');
      fill.style.width = `${pct}%`;
      bar.appendChild(fill);
      info.append(name, bar, meta);
      const actions = document.createElement('div');
      actions.className = 'task-actions';
      if (t.status === 'queued' || t.status === 'running') {
        const cancel = document.createElement('button');
        cancel.className = 'btn link';
        cancel.textContent = '终止';
        cancel.addEventListener('click', async () => {
          try {
            await api(`/api/knowledge/tasks/${t.task_id}/cancel`, { method: 'POST', body: '{}' });
            loadTaskQueue();
          } catch (e) { alert(`终止失败：${e.message}`); }
        });
        actions.appendChild(cancel);
      }
      const del = document.createElement('button');
      del.className = 'btn link danger';
      del.textContent = '删除';
      del.addEventListener('click', async () => {
        if (!confirm(`从队列删除「${t.file || t.task_id}」？运行中的任务会一并终止。`)) return;
        try {
          await api(`/api/knowledge/tasks/${t.task_id}`, { method: 'DELETE' });
          loadTaskQueue();
        } catch (e) { alert(`删除失败：${e.message}`); }
      });
      actions.appendChild(del);
      row.append(info, actions);
      box.appendChild(row);
    });
    if (active) $('upload-message').textContent = `${active} 个任务进行中`;
  } catch (e) {
    box.innerHTML = `<p class="empty">读取失败：${e.message}</p>`;
  }
}

async function loadFileManager() {
  const box = $('file-manager');
  if (!box) return;
  try {
    const [data, v5data] = await Promise.all([
      api(`/api/workspace/files?library=${activeLib}`),
      api('/api/v5/files').catch(() => ({ files: [] })),
    ]);
    wsV5Map = {};
    (v5data.files || []).forEach((x) => { wsV5Map[x.id] = x.counts || {}; });
    const files = data.files || [];
    $('file-manager-count').textContent = `${files.length} 份`;
    box.innerHTML = '';
    if (!files.length) {
      box.innerHTML = '<p class="empty">还没有资料。</p>';
      return;
    }
    files.forEach((f) => {
      const row = document.createElement('div');
      row.className = 'manage-file-row';
      const name = document.createElement('b');
      name.textContent = f.file_name;
      const meta = document.createElement('span');
      meta.textContent = `${f.library === 'rule' ? '规则库' : '边坡档案库'} · ${f.chunks} 段`;
      const actions = document.createElement('div');
      actions.className = 'task-actions';
      const dl = document.createElement('a');
      dl.className = 'btn link';
      dl.target = '_blank';
      dl.href = `/api/knowledge/files/${f.id}/pdf?download=1`;
      dl.textContent = '下载';
      const del = document.createElement('button');
      del.className = 'btn link danger';
      del.textContent = '删除';
      del.addEventListener('click', async () => {
        if (!confirm(`删除资料「${f.file_name}」及其全部内容块/草稿？此操作不可撤销。`)) return;
        try {
          await api(`/api/knowledge/files/${f.id}`, { method: 'DELETE' });
          loadFileManager();
          loadTaskQueue();
          loadWorkspace();
        } catch (e) { alert(`删除失败：${e.message}`); }
      });
      actions.append(dl, del);
      row.append(name, meta, actions);
      box.appendChild(row);
    });
  } catch (e) {
    box.innerHTML = `<p class="empty">读取失败：${e.message}</p>`;
  }
}

const UPLOAD_CONCURRENCY = 2;

function makeJobRow(name) {
  const row = document.createElement('div');
  row.className = 'job-row';
  row.innerHTML = '<div class="job-head"><span class="job-name"></span><span class="job-pct">0%</span></div>'
    + '<div class="job-bar"><i></i></div><p class="job-msg">排队中</p>';
  row.querySelector('.job-name').textContent = name;
  $('upload-tasks').appendChild(row);
  const bar = row.querySelector('.job-bar i');
  const pct = row.querySelector('.job-pct');
  const msg = row.querySelector('.job-msg');
  return {
    set(percent, message) {
      const value = Math.max(0, Math.min(100, Math.round(percent)));
      pct.textContent = `${value}%`;
      bar.style.width = `${value}%`;
      if (message !== undefined) msg.textContent = message;
      return value;
    },
    finish(ok, message) {
      row.classList.add(ok ? 'done' : 'failed');
      pct.textContent = ok ? '100%' : '失败';
      bar.style.width = '100%';
      msg.textContent = message;
    },
  };
}

async function runPool(items, limit, fn) {
  const queue = items.slice();
  const workers = Array.from({ length: Math.max(1, Math.min(limit, queue.length)) }, async () => {
    while (queue.length) {
      const item = queue.shift();
      await fn(item);
    }
  });
  await Promise.all(workers);
}

async function upload() {
  if (activeUpload) return;
  const library = activeLib;
  const ruleText = library === 'rule' ? $('rules-text').value.trim() : '';
  const files = pendingFiles.slice();
  if (!files.length && !ruleText) {
    $('upload-result').textContent = '先选文件，或在规则库下粘贴规则内容';
    return;
  }

  activeUpload = true;
  $('upload-btn').disabled = true;
  $('upload-progress').classList.remove('hidden');
  $('upload-tasks').innerHTML = '';
  $('upload-result-list').innerHTML = '';
  $('upload-result').textContent = '';

  const total = files.length + (ruleText ? 1 : 0);
  const percents = new Map();
  const overall = () => {
    const sum = [...percents.values()].reduce((a, b) => a + b, 0);
    return total ? sum / (total * 100) : 1;
  };
  const setOverall = (message) => {
    const fraction = overall();
    const percent = fraction >= 1 ? 100 : Math.round(Math.max(1, Math.min(99, fraction * 100)));
    $('upload-percent').textContent = `${percent}%`;
    $('upload-bar').style.width = `${percent}%`;
    if (message) $('upload-message').textContent = message;
  };
  setOverall('准备中');

  try {
    if (ruleText) {
      const out = await importRuleText(ruleText);
      percents.set('text', 100);
      addResultRow(`粘贴的规则：导入 ${out.imported} 条，跳过 ${out.skipped} 条`);
      setOverall('规则已导入');
    }

    await runPool(files, Math.max(files.length, 1), async (file) => {
      const key = `${file.name}:${file.size}`;
      const row = makeJobRow(file.name);
      percents.set(key, 0);
      const lower = file.name.toLowerCase();

      try {
        if (lower.endsWith('.pdf')) {
          row.set(3, '正在上传');
          const form = new FormData();
          form.append('file', file);
          form.append('library', library);
          const task = await api('/api/upload-pdf', { method: 'POST', body: form });
          const final = await waitTask(task.task_id, (d) => {
            const inner = Math.max(1, Math.min(99, d.progress || 0));
            percents.set(key, inner);
            row.set(inner, d.message || '处理中');
            setOverall(`正在处理中`);
          });
          if (final.status === 'succeeded') {
            const result = final.result || {};
            const failed = (result.failed_pages || []).length;
            percents.set(key, 100);
            row.finish(true, `${result.chunks || 0} 段${failed ? `，${failed} 页未识别` : ''}`);
            addResultRow(`《${file.name}》：${result.chunks || 0} 段${failed ? `，${failed} 页未识别` : ''}`);
          } else {
            row.finish(false, final.error || '处理失败');
            addResultRow(`《${file.name}》：${final.error || '处理失败'}`, false);
          }
        } else if (library === 'rule' && /\.(txt|csv|json)$/.test(lower)) {
          row.set(30, '正在读取规则文件');
          const text = await file.text();
          const out = await importRuleText(text);
          percents.set(key, 100);
          row.finish(true, `导入 ${out.imported} 条，跳过 ${out.skipped} 条`);
          addResultRow(`《${file.name}》：导入 ${out.imported} 条，跳过 ${out.skipped} 条`);
        } else {
          percents.set(key, 100);
          row.finish(false, '只支持 PDF；规则文件请归入规则库');
          addResultRow(`《${file.name}》：只支持 PDF；规则文件请归入规则库`, false);
        }
      } catch (e) {
        percents.set(key, 100);
        row.finish(false, e.message);
        addResultRow(`《${file.name}》：${e.message}`, false);
      }
      setOverall('处理中');
    });

    setOverall('全部完成');
    $('upload-percent').textContent = '100%';
    $('upload-bar').style.width = '100%';
    $('upload-result').textContent = `共处理 ${total} 项`;
    pendingFiles = [];
    renderPendingFiles();
    $('rules-text').value = '';
    loadKnowledge();
    refreshStatus();
    refreshRulesCount();
  } catch (e) {
    $('upload-result').textContent = e.message;
  } finally {
    activeUpload = false;
    $('upload-btn').disabled = false;
    if (currentViewId() === 'manager') {
      loadTaskQueue();
      loadFileManager();
    }
  }
}

/* ---------------- 绑定 ---------------- */
function bind() {
  document.querySelectorAll('[data-view]').forEach((b) =>
    b.addEventListener('click', () => showView(b.dataset.view)),
  );
  window.addEventListener('hashchange', initView);

  $('send-btn').addEventListener('click', send);
  $('question').addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); }
  });
  $('question').addEventListener('input', (e) => {
    e.target.style.height = 'auto';
    e.target.style.height = `${Math.min(e.target.scrollHeight, 140)}px`;
  });

    $('queue-refresh')?.addEventListener('click', () => { loadTaskQueue(); loadFileManager(); });
    $('upload-btn').addEventListener('click', upload);

  $('preview-close').addEventListener('click', closePreview);
  $('preview-delete').addEventListener('click', removeFile);
  $('preview-mask').addEventListener('click', (e) => { if (e.target === $('preview-mask')) closePreview(); });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { closePreview(); }
  });

  $('pdf-file').addEventListener('change', (e) => addFiles(e.target.files));
    $('attach-btn').addEventListener('click', () => $('chat-file').click());
  $('chat-file').addEventListener('change', (e) => {
    attachedFile = e.target.files[0] || null;
    renderAttachChip();
  });

  const dz = $('dropzone');
  ['dragenter', 'dragover'].forEach((ev) =>
    dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add('drag'); }),
  );
  ['dragleave', 'drop'].forEach((ev) =>
    dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.remove('drag'); }),
  );
  dz.addEventListener('drop', (e) => addFiles(e.dataTransfer.files));

  ['tree-count', 'rules-count'].forEach((id) => {
    const el = $(id);
    if (!el) return;
    el.classList.add('clickable-count');
    el.title = '点击查看全部';
  });
  $('tree-count').addEventListener('click', () => {
    if (currentViewId() === 'catalog') return;
    viewParams = {};
    loadView(currentViewId());
  });
  $('rules-count').addEventListener('click', () => {
    if (activeLib !== 'rule') return;
    goView('rule_item', {});
  });

  const wsRefresh = $('ws-refresh');
  if (wsRefresh) wsRefresh.addEventListener('click', () => loadWorkspace());

  $('tree-refresh').addEventListener('click', () => {
    if (currentViewId() === 'catalog') loadTree();
    else loadView(currentViewId());
  });
  $('tree-query').addEventListener('input', () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      if (currentViewId() === 'catalog') searchTree();
      else loadView(currentViewId());
    }, 320);
  });

  const saveWorkers = $('save-workers');
  if (saveWorkers) {
    api('/api/settings/workers')
      .then((d) => { $('upload-workers').value = d.workers; })
      .catch(() => {});
    saveWorkers.addEventListener('click', async () => {
      const workers = Number($('upload-workers').value) || 2;
      try {
        const out = await api('/api/settings/workers', {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ workers }),
        });
        $('workers-hint').textContent = `已设为 ${out.workers} 个并发，后续上传生效`;
      } catch (e) {
        $('workers-hint').textContent = e.message;
      }
    });
  }

  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') resumeActiveRun();
  });

  $('new-chat').addEventListener('click', newChat);
  $('add-model').addEventListener('click', addModel);
  const probeSelect = document.querySelector('#model-form [data-k="probe"]');
  if (probeSelect) {
    probeSelect.addEventListener('change', () => {
      if (probeSelect.value) $('model-form').querySelector('[data-k="model"]').value = probeSelect.value;
    });
  }
  const baseField = document.querySelector('#model-form [data-k="base_url"]');
  if (baseField) baseField.addEventListener('change', () => probeModels($('model-form'), ''));

  document.querySelectorAll('[data-question]').forEach((b) =>
    b.addEventListener('click', () => {
      $('question').value = b.dataset.question;
      $('question').focus();
    }),
  );
}

bind();
initView();
loadSessions();
if (sessionId) {
  switchSession(sessionId);
} else {
  ensureSession()
    .then(() => {
      loadSessions();
      const ask = new URLSearchParams(location.search).get('ask');
      if (ask) { $('question').value = ask; send(); }
    })
    .catch((e) => { $('chat-status').textContent = e.message; });
}
refreshStatus();
loadKnowledge();
resumeActiveRun();
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible') loadKnowledge();
});
window.addEventListener('focus', () => loadKnowledge());




function openImageLightbox(src, alt) {
  document.querySelectorAll('.v5-lightbox').forEach((x) => x.remove());
  const mask = document.createElement('div');
  mask.className = 'v5-lightbox';
  const img = document.createElement('img');
  img.src = src;
  img.alt = alt || '';
  const close = document.createElement('button');
  close.className = 'v5-lightbox-close';
  close.textContent = '×';
  close.addEventListener('click', () => mask.remove());
  mask.append(img, close);
  mask.addEventListener('click', (e) => { if (e.target === mask) mask.remove(); });
  document.body.appendChild(mask);
}
document.addEventListener('click', (e) => {
  const img = e.target.closest && e.target.closest('img');
  if (!img) return;
  if (!img.closest('.md-body, .v5-images')) return;
  e.preventDefault();
  openImageLightbox(img.src, img.alt);
});
document.addEventListener('error', (e) => {
  const img = e.target;
  if (img && img.tagName === 'IMG' && img.closest('.md-body, .v5-images')) {
    img.style.display = 'none';
  }
}, true);
