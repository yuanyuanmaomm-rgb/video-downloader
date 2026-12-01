'use strict';

/* ---------------- 状态 ---------------- */
const state = {
  result: null,        // 后端解析结果
  tab: 'video',
  tasks: [],           // 任务列表
  timer: null,
  busy: false,
  cardTasks: {},       // itemKey -> taskId
};

const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));

/* ---------------- 工具 ---------------- */
function esc(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

let toastTimer = null;
function toast(msg) {
  const el = $('#toast');
  el.textContent = msg;
  el.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), 2200);
}

function proxyImg(u, ref) {
  if (!u) return '';
  if (u.startsWith('data:')) return u;
  return '/api/proxy_image?u=' + encodeURIComponent(u) +
         (ref ? '&ref=' + encodeURIComponent(ref) : '');
}

const QUALITY_LABEL = {
  best: '最高画质', '8K': 'best', '4K': 'best', '2K': 'best',
  '1080P': '1080p', '720P': '720p', '480P': '480p', '音频': 'audio',
  '原始画质': 'best', '最高': 'best',
};

function defaultQuality() {
  return localStorage.getItem('defQuality') || '1080p';
}

/* ---------------- 视图切换 ---------------- */
function switchView(name) {
  if (name === 'help') { openHelp(); return; }
  $$('.view').forEach(v => v.classList.toggle('active', v.id === 'view-' + name));
  $$('.tabbar button').forEach(b => b.classList.toggle('active', b.dataset.view === name));
  window.scrollTo({ top: 0, behavior: 'smooth' });
  if (name === 'tasks') renderTasks();
}

$$('.tabbar button').forEach(b => b.addEventListener('click', () => switchView(b.dataset.view)));

/* ---------------- 输入区 ---------------- */
const input = $('#linkInput');
const clearBtn = $('#clearInput');

input.addEventListener('input', () => {
  clearBtn.classList.toggle('show', input.value.trim().length > 0);
});
clearBtn.addEventListener('click', () => {
  input.value = '';
  clearBtn.classList.remove('show');
  input.focus();
});

$('#btnPaste').addEventListener('click', async () => {
  try {
    const txt = await navigator.clipboard.readText();
    if (!txt) { toast('剪贴板是空的'); return; }
    input.value = txt;
    clearBtn.classList.add('show');
    toast('已粘贴');
    runExtract();
  } catch (e) {
    input.focus();
    toast('请按 Ctrl+V 粘贴');
  }
});

$('#qPasteRaw').addEventListener('click', async () => {
  try {
    const txt = await navigator.clipboard.readText();
    input.value = txt;
    clearBtn.classList.add('show');
    toast('已粘贴整段文案，点击「一键提取」');
  } catch (e) { toast('请按 Ctrl+V 粘贴'); }
});

/* ---------------- 提取 ---------------- */
$('#btnExtract').addEventListener('click', runExtract);
input.addEventListener('keydown', (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') runExtract();
});

async function runExtract() {
  const text = input.value.trim();
  if (!text) { toast('请先粘贴链接'); input.focus(); return; }
  if (state.busy) return;

  state.busy = true;
  const btn = $('#btnExtract');
  btn.disabled = true;
  btn.innerHTML = '<span class="spinner"></span>提取中';
  renderSkeleton();

  try {
    const res = await fetch('/api/parse', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text }),
    });
    const data = await res.json();
    if (!data.ok) {
      renderError(data.error || '解析失败', data.hint);
    } else {
      state.result = data;
      state.cardTasks = {};
      const videos = (data.items || []).filter(i => i.kind === 'video');
      autoTabFor(videos, data.images || [], data.text || '');
      renderPanel();
    }
  } catch (e) {
    renderError('请求失败：' + e.message, '请确认本地服务仍在运行');
  } finally {
    state.busy = false;
    btn.disabled = false;
    btn.textContent = '一键提取';
  }
}

function autoTabFor(videos, images, text) {
  if (videos.length) state.tab = 'video';
  else if (images.length) state.tab = 'image';
  else state.tab = 'text';
}

function renderSkeleton() {
  $('#panel').innerHTML = '<div class="skeleton"></div><div class="skeleton"></div>';
  $('#cntVideo').textContent = '0';
  $('#cntImage').textContent = '0';
  $('#cntText').textContent = '0';
}

function renderError(msg, hint) {
  state.result = null;
  $('#panel').innerHTML =
    '<div class="err-box"><b>没能提取到内容</b>' + esc(msg) +
    (hint ? '<div class="hint">' + esc(hint) + '</div>' : '') + '</div>';
  ['Video', 'Image', 'Text'].forEach(k => $('#cnt' + k).textContent = '0');
}

/* ---------------- Tab ---------------- */
$$('.tab').forEach(t => t.addEventListener('click', () => {
  state.tab = t.dataset.tab;
  renderPanel();
}));

function setTabs(v, i, t) {
  $('#cntVideo').textContent = v;
  $('#cntImage').textContent = i;
  $('#cntText').textContent = t;
  $$('.tab').forEach(b => b.classList.toggle('active', b.dataset.tab === state.tab));
}

/* ---------------- 面板渲染 ---------------- */
function renderPanel() {
  const r = state.result;
  const panel = $('#panel');
  if (!r) return;

  const videos = (r.items || []).filter(x => x.kind === 'video' && x.url);
  const images = r.images || [];
  const text = (r.text || '').trim();
  setTabs(videos.length, images.length, text ? 1 : 0);

  if (state.tab === 'video') {
    if (!videos.length) {
      panel.innerHTML = emptyBlock('暂无视频', '这个链接里没有解析到视频，可以看看图片 / 文案');
      return;
    }
    panel.innerHTML = videos.map((it, idx) => videoCard(it, idx, r)).join('');
    bindVideoCards();
  } else if (state.tab === 'image') {
    if (!images.length) {
      panel.innerHTML = emptyBlock('暂无图片', '这个链接里没有解析到图片');
      return;
    }
    panel.innerHTML =
      `<div class="bulk-bar"><span>共 ${images.length} 张图</span>
        <button class="mini primary" id="dlAllImg">全部下载</button></div>
       <div class="img-grid">` +
      images.map((u, i) =>
        `<div class="img-item" data-img="${esc(u)}" data-idx="${i}">
           <img loading="lazy" src="${esc(proxyImg(u, r.url))}" alt="">
           <div class="pick">下载</div>
         </div>`).join('') + '</div>';
    bindImages();
  } else {
    if (!text) {
      panel.innerHTML = emptyBlock('暂无文案', '这个链接里没有解析到文字内容');
      return;
    }
    panel.innerHTML =
      `<div class="bulk-bar"><span>正文 / 描述</span>
        <button class="mini primary" id="copyText">复制文案</button></div>
       <textarea class="text-box" id="textBox" readonly>${esc(text)}</textarea>`;
    $('#copyText').addEventListener('click', () => {
      navigator.clipboard.writeText(text).then(() => toast('文案已复制'))
        .catch(() => toast('复制失败，请手动选中'));
    });
  }
}

function emptyBlock(title, sub) {
  return `<div class="empty">
    <svg width="42" height="42" viewBox="0 0 24 24" fill="none" stroke="#C9C9CE" stroke-width="1.4">
      <rect x="2.5" y="4.5" width="19" height="15" rx="2.5"/>
      <path d="M10 9.5l5 2.5-5 2.5z" fill="#C9C9CE" stroke="none"/>
    </svg>
    <span>${esc(title)}</span>
    <span style="font-size:12px;color:#C2C2C7">${esc(sub)}</span>
  </div>`;
}

function videoCard(it, idx, r) {
  const qs = it.qualities || ['最高', '1080P', '720P', '音频'];
  const opts = qs.map(q => {
    const val = QUALITY_LABEL[q] || 'best';
    return `<option value="${esc(val)}">${esc(q)}</option>`;
  }).join('');
  const dur = it.duration ? `<span class="dur">${esc(it.duration)}</span>` : '';
  const cover = it.cover
    ? `<img loading="lazy" src="${esc(proxyImg(it.cover, r.url))}" alt="">`
    : `<div style="width:100%;height:100%;display:flex;align-items:center;justify-content:center;color:#CFCFD4;font-size:11px">无封面</div>`;
  const badge = it.extractor ? `<span class="badge">${esc(it.extractor)}</span>` : '';
  const site = (r.site && r.site !== it.extractor) ? `<span>${esc(r.site)}</span>` : '';

  return `<div class="vcard" data-idx="${idx}">
    <div class="thumb">${cover}${dur}</div>
    <div class="vmeta">
      <div class="vtitle">${esc(it.title || '未命名视频')}</div>
      <div class="vsub">${badge}${site}</div>
      <div class="vactions">
        <select class="q" data-role="quality">${opts}</select>
        <button class="btn-dl" data-idx="${idx}">下载</button>
      </div>
      <div class="card-progress" data-role="bar" style="display:none"><i></i></div>
    </div>
  </div>`;
}

function bindVideoCards() {
  $$('.btn-dl').forEach(btn => {
    btn.addEventListener('click', () => startVideoDownload(Number(btn.dataset.idx), btn));
  });
}

function bindImages() {
  $$('.img-item').forEach(el => {
    el.addEventListener('click', () => {
      startImageDownload(el.dataset.img);
    });
  });
  const all = $('#dlAllImg');
  if (all) all.addEventListener('click', () => {
    const imgs = state.result.images || [];
    imgs.forEach((u, i) => setTimeout(() => startImageDownload(u), i * 350));
    toast(`已加入 ${imgs.length} 张图片`);
  });
}

/* ---------------- 下载 ---------------- */
async function startVideoDownload(idx, btn) {
  const r = state.result;
  const it = (r.items || []).filter(x => x.kind === 'video')[idx];
  if (!it) return;

  const card = btn.closest('.vcard');
  const sel = card.querySelector('[data-role="quality"]');
  const quality = sel ? sel.value : defaultQuality();
  const mode = it.mode || (it.referer ? 'direct' : 'ytdlp');

  btn.disabled = true;
  btn.textContent = '提交中';
  try {
    const res = await fetch('/api/download', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        url: it.download_url || it.url,
        title: it.title, cover: it.cover, quality, mode,
        kind: 'video', referer: it.referer || '', site: r.site || '',
        alt_urls: it.alt_urls || [],
        source: r.url || r.raw_input || '',
      }),
    });
    const data = await res.json();
    if (!data.ok) throw new Error(data.error || '提交失败');
    state.cardTasks[idx] = data.task.id;
    btn.classList.add('running');
    btn.textContent = '下载中';
    card.querySelector('[data-role="bar"]').style.display = 'block';
    ensurePolling();
    toast('已开始下载');
  } catch (e) {
    btn.disabled = false;
    btn.textContent = '下载';
    toast(e.message);
  }
}

async function startImageDownload(url) {
  const r = state.result || {};
  try {
    const res = await fetch('/api/download', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        url, kind: 'image', mode: 'direct',
        title: guessName(url), referer: r.url || '',
      }),
    });
    const d = await res.json();
    if (d.ok) { toast('已加入下载'); ensurePolling(); }
    else toast(d.error || '失败');
  } catch (e) { toast('下载失败'); }
}

function guessName(u) {
  try {
    const p = decodeURIComponent(new URL(u).pathname.split('/').pop() || '');
    return p.replace(/\.[a-z0-9]+$/i, '').slice(0, 60) || 'image';
  } catch (e) { return 'image'; }
}

/* ---------------- 轮询任务 ---------------- */
function ensurePolling() {
  if (state.timer) return;
  pollTasks();
  state.timer = setInterval(pollTasks, 1200);
}

async function pollTasks() {
  try {
    const res = await fetch('/api/tasks');
    const data = await res.json();
    state.tasks = data.tasks || [];
    updateBadge(data.active || 0);
    updateCardProgress();
    if ($('#view-tasks').classList.contains('active')) renderTasks();
    if (!data.active && state.timer) {
      // 没有活跃任务了就停止轮询，省资源
      clearInterval(state.timer);
      state.timer = null;
    }
  } catch (e) { /* 静默 */ }
}

function updateBadge(n) {
  const el = $('#taskBadge');
  if (n > 0) { el.textContent = n; el.style.display = 'block'; }
  else el.style.display = 'none';
}

function updateCardProgress() {
  const byId = {};
  state.tasks.forEach(t => byId[t.id] = t);
  Object.entries(state.cardTasks).forEach(([idx, tid]) => {
    const t = byId[tid];
    if (!t) return;
    const card = document.querySelector(`.vcard[data-idx="${idx}"]`);
    if (!card) return;
    const bar = card.querySelector('[data-role="bar"]');
    const fill = bar.querySelector('i');
    const btn = card.querySelector('.btn-dl');
    bar.style.display = 'block';
    fill.style.width = (t.status === 'done' ? 100 : t.progress || 0) + '%';
    if (t.status === 'done') {
      btn.textContent = '已保存';
      btn.classList.remove('running');
      btn.classList.add('done');
      btn.disabled = false;
      btn.onclick = () => window.open('/api/file/' + t.id, '_blank');
    } else if (t.status === 'failed') {
      btn.textContent = '重试';
      btn.classList.remove('running');
      btn.disabled = false;
    } else if (t.status === 'canceled') {
      btn.textContent = '已取消';
      btn.classList.remove('running');
      btn.disabled = false;
    } else {
      btn.textContent = Math.round(t.progress || 0) + '%';
    }
  });
}

/* ---------------- 任务页 ---------------- */
function renderTasks() {
  const box = $('#taskList');
  if (!state.tasks.length) {
    box.innerHTML = `<div class="empty" style="background:#fff;border-radius:10px;">
      <svg width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="#C9C9CE" stroke-width="1.5">
        <path d="M12 4v11m0 0l-4-4m4 4l4-4"/><path d="M4.5 18.5h15"/></svg>
      <span>还没有下载任务</span></div>`;
    return;
  }
  box.innerHTML = state.tasks.map(t => {
    const st = {
      queued: '排队中', starting: '准备中', downloading: '下载中',
      done: '已完成', failed: '失败', canceled: '已取消',
    }[t.status] || t.status;

    let sub = st;
    if (t.status === 'downloading') {
      sub = `${st} ${Math.round(t.progress || 0)}%` +
            (t.speed ? ` · ${t.speed}` : '') + (t.size ? ` · ${t.size}` : '');
    }
    if (t.status === 'done' && t.filename) sub = '已完成 · ' + t.filename;
    if (t.status === 'failed') sub = '失败 · ' + (t.error || '');

    const cls = t.status === 'failed' ? 'err' : (t.status === 'done' ? 'ok' : '');
    const pct = t.status === 'done' ? 100 : (t.progress || 0);

    let btns = '';
    if (t.status === 'done') {
      btns = `<button class="mini primary" data-act="file" data-id="${t.id}">保存到本地</button>
              <button class="mini" data-act="reveal" data-id="${t.id}">打开文件夹</button>`;
    } else if (t.status === 'failed') {
      btns = `<button class="mini primary" data-act="retry" data-id="${t.id}">重试</button>`;
    } else if (t.status === 'downloading' || t.status === 'queued') {
      btns = `<button class="mini" data-act="cancel" data-id="${t.id}">取消</button>`;
    }
    const q = t.quality && t.quality !== '1080p' ? ' · ' + t.quality.toUpperCase() : '';

    return `<div class="task">
      <div class="task-top">
        <div style="flex:1;min-width:0">
          <div class="task-name">${esc(t.title || '未命名')}</div>
          <div class="task-state ${cls}">${esc(sub)}${q}</div>
        </div>
      </div>
      <div class="bar"><i style="width:${pct}%"></i></div>
      ${btns ? `<div class="task-btns">${btns}</div>` : ''}
    </div>`;
  }).join('');

  box.querySelectorAll('[data-act]').forEach(b => {
    b.addEventListener('click', () => taskAction(b.dataset.act, b.dataset.id));
  });
}

async function taskAction(act, id) {
  const t = state.tasks.find(x => x.id === id);
  if (act === 'file') { window.open('/api/file/' + id, '_blank'); return; }
  if (act === 'reveal') {
    fetch('/api/reveal', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id }) });
    return;
  }
  if (act === 'cancel') {
    await fetch('/api/cancel', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id }) });
    pollTasks();
    return;
  }
  if (act === 'retry' && t) {
    const res = await fetch('/api/download', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        url: t.url, title: t.title, cover: t.cover, quality: t.quality,
        mode: t.mode, kind: t.kind, referer: t.referer, site: t.site,
      }),
    });
    const d = await res.json();
    if (d.ok) { toast('已重新下载'); ensurePolling(); }
  }
}

$('#btnClearAll').addEventListener('click', async () => {
  await fetch('/api/clear', { method: 'POST' });
  state.tasks = [];
  state.cardTasks = {};
  renderTasks();
  toast('已清空记录');
});

/* ---------------- 快捷操作 ---------------- */
async function openFolder() {
  const res = await fetch('/api/reveal', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}',
  });
  const d = await res.json();
  if (!d.ok) toast('打不开文件夹：' + (d.error || ''));
}

$('#qFolder').addEventListener('click', openFolder);
$('#sFolder').addEventListener('click', openFolder);
$('#qClearTask').addEventListener('click', () => $('#btnClearAll').click());
$('#qHelp').addEventListener('click', openHelp);
$('#sHelp').addEventListener('click', openHelp);

function openHelp() {
  const html = `<div style="font-size:13px;line-height:1.75;color:#3A3A3E">
    <p style="margin-bottom:10px"><b>怎么用</b><br>1. 复制视频链接，或整段分享文字<br>2. 点「一键提取」，等 2~10 秒<br>3. 选好画质点「下载」，去「任务」看进度</p>
    <p style="margin-bottom:10px"><b>支持哪些链接</b><br>抖音、小红书、B站、快手、微博、视频号、YouTube、TikTok 等 1000+ 站点。<br>淘宝/拼多多商品页这类会走页面嗅探，能抓到视频和主图。</p>
    <p style="margin-bottom:10px"><b>提取失败怎么办</b><br>抖音、小红书、B站基本都能直接解析。<b>拼多多</b>需要先去「设置」页点「登录拼多多」登录一次，因为它的接口只对登录用户下发视频地址。</p>
    <p><b>注意</b><br>下载内容仅供个人学习收藏，别用于搬运和商用。</p>
  </div>`;
  modal('使用说明', html);
}

function modal(title, bodyHtml) {
  const wrap = document.createElement('div');
  wrap.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.42);z-index:100;display:flex;align-items:flex-end;justify-content:center;';
  wrap.innerHTML = `<div style="background:#fff;width:100%;max-width:520px;border-radius:16px 16px 0 0;padding:20px 18px 28px;max-height:80vh;overflow:auto;animation:up .22s ease">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:14px">
      <b style="font-size:16px">${esc(title)}</b>
      <button style="border:0;background:#F1F1F3;width:26px;height:26px;border-radius:50%;font-size:13px;color:#777;cursor:pointer" data-close>✕</button>
    </div>${bodyHtml}</div>`;
  document.body.appendChild(wrap);
  wrap.addEventListener('click', (e) => {
    if (e.target === wrap || e.target.hasAttribute('data-close')) wrap.remove();
  });
}

/* ---------------- 设置 ---------------- */
async function loadEnv() {
  try {
    const res = await fetch('/api/env');
    const d = await res.json();
    $('#envEngine').textContent = d.ready ? 'yt-dlp ' + d.ytdlp : '未安装';
    $('#envDir').textContent = d.download_dir;
    renderPddState(d.pdd_logged_in, d.pdd_logging);
  } catch (e) {
    $('#envEngine').textContent = '未连接';
  }
}

const dq = $('#defaultQuality');
dq.value = defaultQuality();
dq.addEventListener('change', () => {
  localStorage.setItem('defQuality', dq.value);
  toast('默认画质已保存');
});

/* ---------------- 拼多多登录 ---------------- */
function renderPddState(logged, running) {
  const el = $('#pddState');
  if (!el) return;
  if (running) {
    el.textContent = '请在弹出窗口里登录…';
    el.classList.remove('ok');
  } else if (logged) {
    el.textContent = '已登录';
    el.classList.add('ok');
  } else {
    el.textContent = '未登录';
    el.classList.remove('ok');
  }
}

async function refreshPdd() {
  try {
    const r = await fetch('/api/pdd/status');
    const d = await r.json();
    renderPddState(d.logged_in, d.running);
    return d;
  } catch (e) {
    return { logged_in: false, running: false };
  }
}

$('#sPddLogin').addEventListener('click', async () => {
  if ((await refreshPdd()).running) {
    toast('登录窗口已经打开了，请在那个窗口里操作');
    return;
  }
  try {
    await fetch('/api/pdd/login', { method: 'POST' });
    toast('登录窗口已打开，完成登录后会自动保存');
  } catch (e) {
    toast('打开登录窗口失败');
    return;
  }
  let n = 0;
  const timer = setInterval(async () => {
    n += 1;
    const d = await refreshPdd();
    if (d.logged_in) {
      clearInterval(timer);
      toast('拼多多登录成功，现在可以解析了');
    } else if (!d.running || n > 160) {
      clearInterval(timer);
      if (!d.logged_in) toast('登录未完成，可以再点一次');
    }
  }, 3000);
});

$('#sPddLogout').addEventListener('click', async () => {
  await fetch('/api/pdd/logout', { method: 'POST' });
  renderPddState(false, false);
  toast('已清除拼多多登录态');
});

/* ---------------- 初始化 ---------------- */
loadEnv().then(refreshPdd);
pollTasks();
setInterval(pollTasks, 5000);   // 空闲时低频兜底
