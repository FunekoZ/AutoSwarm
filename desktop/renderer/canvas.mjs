// Task canvas inside the Assistant view: renders sessions and subtasks from canvas-layout.mjs,
// preserving DOM nodes, focus, selection, camera state and active drags across live updates.
import { CARD, assignmentPath, boundsOf, canvasTasks, groupKey, isLive, layoutTasks, linkPath } from './canvas-layout.mjs';
import { providers, labels, logoFile } from './model.mjs';
import { elapsed } from './worker-view.mjs';
import { icon } from './icons.mjs';
import { t, language, locale } from './i18n.mjs';

const STORAGE_KEY = 'autoswarm-desk-canvas';
const POS_TTL_MS = 60 * 24 * 60 * 60 * 1000;
const POS_MAX = 800;
const HOURS_LIST = [24, 72, 168, 720];
const HOURS_LABELS = { 24: '最近 24 小时', 72: '最近 3 天', 168: '最近 7 天', 720: '最近 30 天' };
const LINK_MODES = ['selected', 'all', 'off'];
const LINK_LABELS = { selected: '协作线：选中时', all: '协作线：全部', off: '协作线：隐藏' };
const RULER_H = 44;
const DRAG_THRESHOLD = 5;
const MIN_SCALE = 0.14;
const MAX_SCALE = 2.5;
const SVG_NS = 'http://www.w3.org/2000/svg';
const STATE_ICONS = { waiting: 'approval', delegated: 'clock', completed: 'check', failed: 'alert', cancelled: 'minus', interrupted: 'pause' };

const clampScale = s => Math.max(MIN_SCALE, Math.min(MAX_SCALE, s));
const reducedMotion = () => typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
const el = (tag, cls = '', text = '') => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== '') node.textContent = text;
  return node;
};
const svgEl = (tag, attrs = {}) => {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
  return node;
};
const displayPath = value => String(value || '').replace(/^\\\\\?\\/, '');
const providerName = provider => providers[provider] || provider || 'Agent';
const makeLogo = (provider, cls = 'provider-logo') => {
  const img = document.createElement('img');
  img.className = cls;
  img.src = `../assets/agents/${logoFile(provider)}`;
  img.alt = '';
  return img;
};
const makeIcon = name => {
  const wrap = document.createElement('span');
  wrap.className = 'canvas-icon';
  wrap.innerHTML = icon(name);
  return wrap;
};
const dayOrdinal = ms => {
  const d = new Date(ms);
  return Math.floor(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()) / 86_400_000);
};
const formatClock = ms => Number.isFinite(ms) && ms > 0
  ? new Date(ms).toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit', hour12: false })
  : '';
const formatDateTime = ms => Number.isFinite(ms) && ms > 0
  ? new Date(ms).toLocaleString(locale(), { year: 'numeric', month: language() === 'zh' ? '2-digit' : 'short', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })
  : '—';
function formatTimeRange(minMs, maxMs) {
  const a = Number.isFinite(minMs) && minMs > 0, b = Number.isFinite(maxMs) && maxMs > 0;
  if (!a && !b) return '';
  if (a && (!b || Math.abs(maxMs - minMs) < 60_000)) return formatClock(minMs);
  if (!a) return formatClock(maxMs);
  if (dayOrdinal(minMs) === dayOrdinal(maxMs)) return `${formatClock(minMs)}–${formatClock(maxMs)}`;
  const shortDate = ms => { const d = new Date(ms); return `${d.getMonth() + 1}/${d.getDate()} ${formatClock(ms)}`; };
  return `${shortDate(minMs)}–${shortDate(maxMs)}`;
}
const WEEKDAYS_ZH = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];
function formatDayHeader(ms, now) {
  const d = new Date(ms), nowDate = new Date(now);
  const diff = dayOrdinal(now) - dayOrdinal(ms);
  const zh = language() === 'zh';
  const m = d.getMonth() + 1, day = d.getDate();
  if (zh) {
    const wk = WEEKDAYS_ZH[d.getDay()];
    if (diff === 0) return { title: t('今天'), compact: t('今天'), tiny: t('今天'), sub: `${m}月${day}日`, isToday: true };
    if (diff === 1) return { title: t('昨天'), compact: t('昨天'), tiny: t('昨天'), sub: `${m}月${day}日`, isToday: false };
    if (d.getFullYear() === nowDate.getFullYear()) return { title: `${m}月${day}日`, compact: `${m}/${day}`, tiny: `${day}日`, sub: wk, isToday: false };
    return { title: `${d.getFullYear()}年${m}月${day}日`, compact: `${m}/${day}`, tiny: `${day}日`, sub: wk, isToday: false };
  }
  const md = d.toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
  const wk = d.toLocaleDateString('en-US', { weekday: 'short' });
  if (diff === 0) return { title: t('今天'), compact: t('今天'), tiny: t('今天'), sub: md, isToday: true };
  if (diff === 1) return { title: t('昨天'), compact: 'Yest.', tiny: 'Yest.', sub: md, isToday: false };
  if (d.getFullYear() === nowDate.getFullYear()) return { title: md, compact: `${m}/${day}`, tiny: String(day), sub: wk, isToday: false };
  return { title: `${md}, ${d.getFullYear()}`, compact: `${m}/${day}`, tiny: String(day), sub: wk, isToday: false };
}
function formatGap(gap) {
  if (gap.days) return t('间隔 {count} 天', { count: gap.days });
  const total = Math.round(gap.minutes), hours = Math.floor(total / 60), minutes = total % 60;
  return minutes ? t('空档 {hours} 小时 {minutes} 分', { hours, minutes }) : t('空档 {hours} 小时', { hours });
}
function taskElapsed(task, now) {
  if (task.node) return elapsed(task.node.latest, now);
  return elapsed({ task: { created_at: task.start }, result: isLive(task.state) ? null : { finished_at: task.last }, state: task.state }, now);
}
function modelSummary(task) {
  if (!task.node) return '';
  const call = task.node.latest?.task;
  return [call?.model, call?.effort].filter(Boolean).join(' · ');
}
function taskWorkspace(task) {
  if (task.node) return task.node.latest?.task?.workspace || task.session?.binding?.workspace || '';
  return task.session?.binding?.workspace || task.session?.native?.workspace || '';
}
function taskPrompt(task) {
  if (task.node) return task.node.handoffFrom?.source?.task?.prompt || task.node.calls[0]?.task?.prompt || '';
  const turns = task.session?.native?.turns;
  if (Array.isArray(turns) && turns.length) return turns[0]?.user?.text || '';
  const messages = task.session?.native?.messages;
  return Array.isArray(messages) ? (messages.find(m => m.role === 'user')?.text || '') : '';
}
function taskOutput(task) {
  if (task.node) {
    const res = task.node.latest?.result;
    const rawError = res?.error ? (typeof res.error === 'string' ? res.error : JSON.stringify(res.error, null, 2)) : '';
    const error = res?.outcome === 'cancelled' ? '' : rawError;
    let reply = res?.content ? String(res.content) : '';
    if (!reply) {
      for (let i = task.node.calls.length - 1; i >= 0; i--) {
        if (task.node.calls[i].result?.content) { reply = String(task.node.calls[i].result.content); break; }
      }
    }
    return { reply, error };
  }
  const lastTurn = task.session?.native?.turns?.at(-1);
  if (lastTurn) return { reply: lastTurn.final?.text || '', error: lastTurn.error || '' };
  const messages = task.session?.native?.messages || [];
  const lastAssistant = [...messages].reverse().find(m => m.role !== 'user');
  return { reply: lastAssistant?.text || '', error: '' };
}
function pathEndpoints(pathStr) {
  const nums = pathStr.match(/-?[\d.]+/g);
  if (!nums || nums.length < 4) return null;
  return { x1: Number(nums[0]), y1: Number(nums[1]), x2: Number(nums.at(-2)), y2: Number(nums.at(-1)) };
}
function isTypingTarget(node) {
  if (!node) return false;
  return ['INPUT', 'TEXTAREA', 'SELECT'].includes(node.tagName) || Boolean(node.isContentEditable);
}
function fillStatusNode(container, state) {
  container.className = `state canvas-state ${state}`;
  container.textContent = '';
  if (state === 'running') {
    container.appendChild(el('span', 'state-dot'));
  } else {
    const sym = el('span', 'state-symbol');
    sym.innerHTML = icon(STATE_ICONS[state] || 'clock');
    container.appendChild(sym);
  }
  container.appendChild(el('span', 'canvas-state-label', t(labels[state] || state)));
}

function loadStorage() {
  const out = { hours: 24, links: 'selected', positions: new Map() };
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return out;
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== 'object') return out;
    if (HOURS_LIST.includes(Number(parsed.hours))) out.hours = Number(parsed.hours);
    if (LINK_MODES.includes(parsed.links)) out.links = parsed.links;
    const items = parsed.positions && typeof parsed.positions === 'object' ? parsed.positions : null;
    if (items) {
      const cutoff = Date.now() - POS_TTL_MS;
      for (const [key, entry] of Object.entries(items)) {
        if (!entry || typeof entry !== 'object') continue;
        const x = Number(entry.x), y = Number(entry.y), stamp = Number(entry.t);
        if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
        if (Number.isFinite(stamp) && stamp < cutoff) continue;
        out.positions.set(key, { x: Math.round(x), y: Math.round(y), t: Number.isFinite(stamp) ? stamp : Date.now() });
      }
    }
  } catch { /* Storage unavailable or malformed. */ }
  return out;
}

export function createCanvas(pane, { open, isStopping }) {
  const stored = loadStorage();
  const state = {
    hours: stored.hours,
    links: stored.links,
    filter: 'all',
    realManual: stored.positions,
    demoManual: new Map(),
    expanded: new Set(),
    view: { tx: 0, ty: 0, scale: 1 },
    zoomLod: 'near',
    userMoved: false,
    hasFramed: false,
    selectedId: null,
    selectedSnapshot: null,
    detailFp: '',
    lastLang: language(),
    lastHome: undefined,
    lastDemo: undefined,
    latestPayload: null,
    pendingPayload: null,
    currentData: null,
    layout: null,
    taskMap: new Map(),
    svgBounds: { x: 0, y: 0, w: 1000, h: 700 },
    edgeRefs: { assignments: [], handoffs: [], talks: [] },
    rulerItems: { days: [], ticks: [], gaps: [] },
    rulerFp: '',
    cardEls: new Map(),
    groupEls: new Map(),
    frameEls: new Map(),
    activeInteraction: null,
    suppressClickUntil: 0,
    cameraAnim: null,
    arrangeTimer: 0,
    spacePanning: false,
    spaceDidPan: false,
    spaceCardKey: null,
    widenAction: null,
  };

  const activeManual = () => (state.latestPayload?.demo ? state.demoManual : state.realManual);

  function saveStorage() {
    const cutoff = Date.now() - POS_TTL_MS;
    const entries = [];
    for (const [key, entry] of state.realManual.entries()) {
      if (!entry || !Number.isFinite(entry.x) || !Number.isFinite(entry.y)) continue;
      const stamp = Number.isFinite(entry.t) ? entry.t : Date.now();
      if (stamp < cutoff) continue;
      entries.push([key, { x: Math.round(entry.x), y: Math.round(entry.y), t: stamp }]);
    }
    if (entries.length > POS_MAX) {
      entries.sort((a, b) => b[1].t - a[1].t);
      entries.length = POS_MAX;
      state.realManual = new Map(entries);
    }
    try {
      const obj = { v: 1, hours: state.hours, links: state.links, positions: Object.fromEntries(entries) };
      localStorage.setItem(STORAGE_KEY, JSON.stringify(obj));
    } catch { /* Storage unavailable. */ }
    syncArrangeButton();
  }

  // Build persistent DOM skeleton inside `pane`.
  pane.textContent = '';
  pane.classList.add('canvas-pane');
  pane.setAttribute('aria-label', t('任务画布'));

  // Top toolbar
  const bar = el('div', 'canvas-bar');
  const barLeft = el('div', 'canvas-bar-group');
  const filterGroup = el('div', 'canvas-filter');
  filterGroup.setAttribute('role', 'group');
  const btnAll = el('button', 'canvas-filter-btn');
  btnAll.type = 'button';
  btnAll.dataset.canvasFilter = 'all';
  btnAll.setAttribute('aria-pressed', 'true');
  const btnLive = el('button', 'canvas-filter-btn');
  btnLive.type = 'button';
  btnLive.dataset.canvasFilter = 'live';
  btnLive.setAttribute('aria-pressed', 'false');
  filterGroup.append(btnAll, btnLive);

  const hoursSelect = el('select', 'canvas-hours');
  hoursSelect.dataset.canvasHours = '';
  for (const h of HOURS_LIST) {
    const opt = document.createElement('option');
    opt.value = String(h);
    hoursSelect.appendChild(opt);
  }
  hoursSelect.value = String(state.hours);
  barLeft.append(filterGroup, hoursSelect);

  const barRight = el('div', 'canvas-bar-group canvas-bar-actions');
  const zoomGroup = el('div', 'canvas-zoom-group');
  const btnZoomOut = el('button', 'canvas-btn canvas-btn-icon', '−');
  btnZoomOut.type = 'button';
  btnZoomOut.dataset.canvas = 'zoom-out';
  const btnZoomReset = el('button', 'canvas-btn canvas-btn-pct', '100%');
  btnZoomReset.type = 'button';
  btnZoomReset.dataset.canvas = 'zoom-reset';
  const btnZoomIn = el('button', 'canvas-btn canvas-btn-icon', '+');
  btnZoomIn.type = 'button';
  btnZoomIn.dataset.canvas = 'zoom-in';
  zoomGroup.append(btnZoomOut, btnZoomReset, btnZoomIn);

  const btnFit = el('button', 'canvas-btn');
  btnFit.type = 'button';
  btnFit.dataset.canvas = 'fit';
  const btnLatest = el('button', 'canvas-btn');
  btnLatest.type = 'button';
  btnLatest.dataset.canvas = 'latest';
  const btnArrange = el('button', 'canvas-btn');
  btnArrange.type = 'button';
  btnArrange.dataset.canvas = 'arrange';
  const btnLinks = el('button', 'canvas-btn');
  btnLinks.type = 'button';
  btnLinks.dataset.canvas = 'links';

  barRight.append(zoomGroup, btnFit, btnLatest, btnArrange, btnLinks);
  bar.append(barLeft, barRight);

  // Main workspace
  const workspace = el('div', 'canvas-workspace');
  const viewEl = el('div', 'canvas-view');
  viewEl.tabIndex = -1;
  const stage = el('div', 'canvas-stage');
  stage.dataset.zoomLod = 'near';

  const edgeSvg = svgEl('svg', { class: 'canvas-edges', 'aria-hidden': 'true' });
  const frameLayer = el('div', 'canvas-frames');
  const nodeLayer = el('div', 'canvas-nodes');
  stage.append(edgeSvg, frameLayer, nodeLayer);
  viewEl.appendChild(stage);

  // Sticky timeline ruler
  const ruler = el('div', 'canvas-ruler');
  ruler.hidden = true;
  const rulerDays = el('div', 'canvas-ruler-days');
  const rulerTicks = el('div', 'canvas-ruler-ticks');
  ruler.append(rulerDays, rulerTicks);

  // Legend
  const legend = el('div', 'canvas-legend');
  const legendItems = [
    ['same', '同平台派发'],
    ['cross', '跨平台派发'],
    ['handoff', '断额接续'],
    ['talk', '协作消息'],
  ].map(([kind, key]) => {
    const item = el('span', 'canvas-legend-item');
    item.appendChild(el('span', `canvas-swatch is-${kind}`));
    const label = el('span', '', t(key));
    item.appendChild(label);
    legend.appendChild(item);
    return { key, label };
  });

  // Empty state overlay
  const emptyEl = el('div', 'canvas-empty');
  emptyEl.hidden = true;
  const emptyCard = el('div', 'canvas-empty-card');
  const emptyTitle = el('h2', 'canvas-empty-title');
  const emptyDesc = el('p', 'canvas-empty-desc');
  const emptyBtn = el('button', 'secondary canvas-empty-btn');
  emptyBtn.type = 'button';
  emptyBtn.dataset.canvas = 'widen';
  emptyBtn.hidden = true;
  emptyCard.append(emptyTitle, emptyDesc, emptyBtn);
  emptyEl.appendChild(emptyCard);

  // Floating details panel
  const detailsEl = el('aside', 'canvas-details');
  detailsEl.hidden = true;
  const detailsHead = el('div', 'canvas-details-head');
  const detailsHeadTop = el('div', 'canvas-details-top');
  const detailsBadges = el('div', 'canvas-details-badges');
  const btnClose = el('button', 'icon-button canvas-details-close');
  btnClose.type = 'button';
  btnClose.dataset.canvas = 'close';
  btnClose.innerHTML = icon('close');
  detailsHeadTop.append(detailsBadges, btnClose);
  const detailsTitle = el('h2', 'canvas-details-title');
  const detailsActions = el('div', 'canvas-details-actions');
  detailsHead.append(detailsHeadTop, detailsTitle, detailsActions);
  const detailsBody = el('div', 'canvas-details-body');
  detailsEl.append(detailsHead, detailsBody);

  workspace.append(viewEl, ruler, legend, emptyEl, detailsEl);
  pane.append(bar, workspace);

  function syncStaticLabels() {
    pane.setAttribute('aria-label', t('任务画布'));
    hoursSelect.setAttribute('aria-label', t('时间范围'));
    for (const opt of hoursSelect.options) opt.textContent = t(HOURS_LABELS[Number(opt.value)]);
    btnZoomOut.title = t('缩小');
    btnZoomOut.setAttribute('aria-label', t('缩小'));
    btnZoomReset.title = t('重置为 100%');
    btnZoomIn.title = t('放大');
    btnZoomIn.setAttribute('aria-label', t('放大'));
    btnFit.textContent = t('看全部');
    btnLatest.textContent = t('定位最新');
    btnArrange.textContent = t('重新排齐');
    syncLinksButton();
    ruler.setAttribute('aria-label', t('时间标尺'));
    legend.setAttribute('aria-label', t('图例'));
    for (const item of legendItems) item.label.textContent = t(item.key);
    detailsEl.setAttribute('aria-label', t('任务详情'));
    btnClose.title = t('关闭详情');
    btnClose.setAttribute('aria-label', t('关闭详情'));
  }

  function syncFilterLabels(total = 0, running = 0) {
    btnAll.textContent = t('全部 {count}', { count: total });
    btnLive.textContent = t('进行中 {count}', { count: running });
    btnAll.setAttribute('aria-pressed', String(state.filter === 'all'));
    btnLive.setAttribute('aria-pressed', String(state.filter === 'live'));
  }

  function syncLinksButton() {
    btnLinks.textContent = t(LINK_LABELS[state.links] || LINK_LABELS.selected);
    btnLinks.classList.toggle('is-active', state.links === 'all');
    btnLinks.classList.toggle('is-off', state.links === 'off');
  }

  function syncArrangeButton() {
    btnArrange.classList.toggle('has-manual', activeManual().size > 0);
  }

  syncStaticLabels();
  syncFilterLabels(0, 0);

  function currentNow() {
    if (!state.latestPayload) return Date.now();
    return state.latestPayload.demo ? state.latestPayload.now : Date.now();
  }

  function getAvailableRect() {
    const vw = viewEl.clientWidth || 800;
    const vh = viewEl.clientHeight || 500;
    const drawerW = !detailsEl.hidden && vw > 720 ? detailsEl.offsetWidth + 16 : 0;
    return { w: Math.max(220, vw - drawerW), h: Math.max(180, vh) };
  }

  function cancelCameraAnim() {
    if (state.cameraAnim?.rafId) cancelAnimationFrame(state.cameraAnim.rafId);
    state.cameraAnim = null;
  }

  function applyTransform() {
    const { tx, ty, scale } = state.view;
    stage.style.transform = `translate(${tx.toFixed(1)}px, ${ty.toFixed(1)}px) scale(${scale.toFixed(4)})`;
    btnZoomReset.textContent = `${Math.round(scale * 100)}%`;

    let gridWorld = 24;
    if (scale < 0.32) gridWorld = 96;
    else if (scale < 0.62) gridWorld = 48;
    const gridPx = gridWorld * scale;
    const offX = ((tx % gridPx) + gridPx) % gridPx;
    const offY = ((ty % gridPx) + gridPx) % gridPx;
    viewEl.style.backgroundSize = `${gridPx.toFixed(2)}px ${gridPx.toFixed(2)}px`;
    viewEl.style.backgroundPosition = `${offX.toFixed(1)}px ${offY.toFixed(1)}px`;

    const lod = scale < 0.38 ? 'far' : scale < 0.62 ? 'mid' : 'near';
    if (state.zoomLod !== lod) {
      state.zoomLod = lod;
      stage.dataset.zoomLod = lod;
    }
    syncTimeRuler();
  }

  function setView(target, animate = false) {
    cancelCameraAnim();
    const clamped = { tx: target.tx, ty: target.ty, scale: clampScale(target.scale) };
    if (!animate || reducedMotion()) {
      state.view = clamped;
      applyTransform();
      return;
    }
    const start = { ...state.view };
    const duration = 180;
    const t0 = performance.now();
    const anim = { rafId: 0, target: clamped };
    state.cameraAnim = anim;
    const step = ts => {
      if (state.cameraAnim !== anim) return;
      const p = Math.min(1, (ts - t0) / duration);
      const ease = 1 - Math.pow(1 - p, 3);
      state.view = {
        tx: start.tx + (clamped.tx - start.tx) * ease,
        ty: start.ty + (clamped.ty - start.ty) * ease,
        scale: start.scale + (clamped.scale - start.scale) * ease,
      };
      applyTransform();
      if (p < 1) anim.rafId = requestAnimationFrame(step);
      else state.cameraAnim = null;
    };
    anim.rafId = requestAnimationFrame(step);
  }

  function contentBounds() {
    return state.layout ? boundsOf(state.layout.positions.values()) : null;
  }

  function treeBounds(tree) {
    if (!state.layout) return null;
    const boxes = [];
    for (const key of tree.keys) {
      const box = state.layout.positions.get(key);
      if (box) boxes.push(box);
      if (key.startsWith('group:')) {
        const grp = state.layout.groups.get(key.slice(6));
        if (grp?.expanded) {
          for (const member of grp.members) {
            const mb = state.layout.positions.get(member.id);
            if (mb) boxes.push(mb);
          }
        }
      }
    }
    return boundsOf(boxes);
  }

  function focusBox(box, opts = {}) {
    if (!box) return;
    const { w: availW, h: availH } = getAvailableRect();
    const padX = opts.padX ?? 32;
    const padTop = opts.padTop ?? (RULER_H + 26);
    const padBottom = opts.padBottom ?? 56;
    const usableW = Math.max(200, availW - padX * 2);
    const usableH = Math.max(140, availH - padTop - padBottom);
    const bw = Math.max(CARD.w, box.w);
    const bh = Math.max(CARD.h, box.h);
    const raw = Math.min(usableW / bw, usableH / bh, opts.maxScale ?? 1);
    const scale = clampScale(Math.max(opts.minScale ?? MIN_SCALE, raw));
    const sw = bw * scale, sh = bh * scale;
    const tx = sw <= usableW ? Math.round(padX + (usableW - sw) / 2 - box.x * scale) : Math.round(padX - box.x * scale);
    const ty = sh <= usableH ? Math.round(padTop + (usableH - sh) / 2 - box.y * scale) : Math.round(padTop - box.y * scale);
    if (opts.markMoved !== false) state.userMoved = true;
    setView({ tx, ty, scale }, Boolean(opts.animate));
  }

  function fitAll(markMoved = true, animate = false) {
    const box = contentBounds();
    if (!box) return;
    const { w: availW, h: availH } = getAvailableRect();
    const padX = 28, padTop = RULER_H + 26, padBottom = 56;
    const contentW = Math.max(100, box.w), contentH = Math.max(80, box.h);
    const scale = clampScale(Math.min((availW - padX * 2) / contentW, (availH - padTop - padBottom) / contentH, 1.02));
    const tx = Math.round((availW - contentW * scale) / 2 - box.x * scale);
    const ty = Math.round(padTop + ((availH - padTop - padBottom) - contentH * scale) / 2 - box.y * scale);
    if (markMoved) state.userMoved = true;
    setView({ tx, ty, scale }, animate);
  }

  function focusLatest(animate = true, markMoved = true) {
    if (!state.layout || !state.layout.positions.size) return;
    const { trees } = state.layout;
    const liveTrees = trees.filter(tr => tr.live);
    const pool = liveTrees.length ? liveTrees : trees;
    if (!pool.length) { fitAll(markMoved, animate); return; }

    const { w: availW, h: availH } = getAvailableRect();
    const padX = 32, padTop = RULER_H + 26, padBottom = 56;
    const usableW = Math.max(220, availW - padX * 2);
    const usableH = Math.max(150, availH - padTop - padBottom);

    const ranked = pool
      .map(tr => ({ tr, box: treeBounds(tr) }))
      .filter(item => item.box)
      .sort((a, b) => (b.box.x + b.box.w) - (a.box.x + a.box.w) || b.tr.last - a.tr.last);
    if (!ranked.length) { fitAll(markMoved, animate); return; }

    const minReadable = 0.76;
    const maxW = usableW / minReadable, maxH = usableH / minReadable;
    let x1 = ranked[0].box.x, y1 = ranked[0].box.y;
    let x2 = ranked[0].box.x + ranked[0].box.w, y2 = ranked[0].box.y + ranked[0].box.h;
    for (let i = 1; i < ranked.length; i++) {
      const b = ranked[i].box;
      const nx1 = Math.min(x1, b.x), ny1 = Math.min(y1, b.y);
      const nx2 = Math.max(x2, b.x + b.w), ny2 = Math.max(y2, b.y + b.h);
      if (nx2 - nx1 <= maxW && ny2 - ny1 <= maxH) { x1 = nx1; y1 = ny1; x2 = nx2; y2 = ny2; }
    }
    const focusW = Math.max(CARD.w, x2 - x1), focusH = Math.max(CARD.h, y2 - y1);
    const raw = Math.min(usableW / focusW, usableH / focusH, 1);
    const scale = clampScale(Math.max(Math.min(raw, 1), Math.min(minReadable, usableW / CARD.w)));
    const sw = focusW * scale, sh = focusH * scale;
    const tx = sw <= usableW
      ? Math.round(availW - padX - x2 * scale - Math.min(48, (usableW - sw) / 2))
      : Math.round(availW - padX - x2 * scale);
    const ty = sh <= usableH
      ? Math.round(padTop + Math.min(28, (usableH - sh) / 2) - y1 * scale)
      : Math.round(padTop - y1 * scale);
    if (markMoved) state.userMoved = true;
    setView({ tx, ty, scale }, animate);
  }

  function fitInitialView(animate = false) {
    const box = contentBounds();
    if (!box) return;
    const { w: availW, h: availH } = getAvailableRect();
    const padX = 28, padTop = RULER_H + 26, padBottom = 56;
    const fitScale = Math.min((availW - padX * 2) / Math.max(100, box.w), (availH - padTop - padBottom) / Math.max(80, box.h), 1);
    if (fitScale >= 0.72) fitAll(false, animate);
    else focusLatest(animate, false);
    state.hasFramed = true;
  }

  function zoomAt(factor, clientX, clientY, animate = false) {
    const base = state.cameraAnim?.target || state.view;
    cancelCameraAnim();
    const rect = viewEl.getBoundingClientRect();
    const px = clientX !== undefined ? clientX - rect.left : getAvailableRect().w / 2;
    const py = clientY !== undefined ? clientY - rect.top : rect.height / 2;
    const prev = base.scale;
    const next = clampScale(prev * factor);
    if (Math.abs(next - prev) < 0.0001) return;
    const wx = (px - base.tx) / prev;
    const wy = (py - base.ty) / prev;
    state.userMoved = true;
    setView({ scale: next, tx: px - wx * next, ty: py - wy * next }, animate);
  }

  function panToDay(day) {
    if (!state.layout) return;
    const boxes = state.layout.trees.filter(tr => tr.day === day.start).map(treeBounds).filter(Boolean);
    const box = boundsOf(boxes) || { x: day.left + 24, y: 64, w: CARD.w, h: CARD.h };
    const { w: availW, h: availH } = getAvailableRect();
    const usableW = Math.max(220, availW - 64);
    const usableH = Math.max(150, availH - RULER_H - 84);
    const fitDay = Math.min(usableW / Math.max(CARD.w, box.w), usableH / Math.max(CARD.h, box.h), 0.96);
    const scale = clampScale(Math.max(0.8, fitDay));
    state.userMoved = true;
    setView({ tx: Math.round(32 - box.x * scale), ty: Math.round(RULER_H + 26 - box.y * scale), scale }, true);
  }

  function panToKey(key) {
    const pos = state.layout?.positions.get(key);
    if (!pos) return;
    const { w: availW, h: availH } = getAvailableRect();
    const s = state.view.scale;
    const sx1 = pos.x * s + state.view.tx, sy1 = pos.y * s + state.view.ty;
    const sx2 = (pos.x + pos.w) * s + state.view.tx, sy2 = (pos.y + pos.h) * s + state.view.ty;
    const marginX = 40, marginTop = RULER_H + 28, marginBottom = 64;
    let dx = 0, dy = 0;
    if (sx1 < marginX) dx = marginX - sx1;
    else if (sx2 > availW - marginX) dx = (availW - marginX) - sx2;
    if (sy1 < marginTop) dy = marginTop - sy1;
    else if (sy2 > availH - marginBottom) dy = (availH - marginBottom) - sy2;
    if (dx || dy) {
      state.userMoved = true;
      setView({ tx: state.view.tx + dx, ty: state.view.ty + dy, scale: s }, true);
    }
  }

  function ensureCardVisible(id) {
    const pos = state.layout?.positions.get(id);
    if (!pos) { syncTimeRuler(); return; }
    const { w: availW, h: availH } = getAvailableRect();
    const s = state.view.scale;
    const sx1 = pos.x * s + state.view.tx, sy1 = pos.y * s + state.view.ty;
    const sx2 = (pos.x + pos.w) * s + state.view.tx, sy2 = (pos.y + pos.h) * s + state.view.ty;
    const padX = 24, padTop = RULER_H + 24, padBottom = 56;
    if (sx1 >= padX && sx2 <= availW - padX && sy1 >= padTop && sy2 <= availH - padBottom) {
      syncTimeRuler();
      return;
    }
    panToKey(id);
  }

  function focusGroup(parentId, animate = true) {
    if (!state.layout) return;
    const grp = state.layout.groups.get(parentId);
    if (!grp) return;
    const boxes = [];
    const pPos = state.layout.positions.get(parentId);
    if (pPos) boxes.push(pPos);
    const gPos = state.layout.positions.get(grp.key);
    if (gPos) boxes.push(gPos);
    const box = boundsOf(boxes);
    if (box) focusBox(box, { animate, minScale: 0.66, maxScale: 0.96 });
  }

  function expandGroup(parentId, focus = true) {
    if (!parentId) return;
    state.expanded.add(parentId);
    renderCanvas();
    if (focus) focusGroup(parentId, true);
  }

  function collapseGroup(parentId) {
    if (!parentId) return;
    state.expanded.delete(parentId);
    renderCanvas();
    const boxes = [state.layout?.positions.get(parentId), state.layout?.positions.get(groupKey(parentId))].filter(Boolean);
    const box = boundsOf(boxes);
    if (box) focusBox(box, { animate: true, minScale: 0.72, maxScale: 1 });
  }

  function updateSvgBounds(layout) {
    const boxes = [...layout.positions.values()];
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (const p of boxes) {
      if (p.x < minX) minX = p.x;
      if (p.y < minY) minY = p.y;
      if (p.x + p.w > maxX) maxX = p.x + p.w;
      if (p.y + p.h > maxY) maxY = p.y + p.h;
    }
    for (const d of layout.days) {
      if (d.left < minX) minX = d.left;
      if (d.right > maxX) maxX = d.right;
    }
    if (!Number.isFinite(minX)) { minX = 0; minY = 0; maxX = 800; maxY = 600; }
    const pad = 280;
    const x = Math.floor(minX - pad), y = Math.floor(minY - pad);
    const w = Math.max(1000, Math.ceil(maxX - minX + pad * 2));
    const h = Math.max(700, Math.ceil(maxY - minY + pad * 2));
    state.svgBounds = { x, y, w, h };
    edgeSvg.style.left = `${x}px`;
    edgeSvg.style.top = `${y}px`;
    edgeSvg.setAttribute('width', String(w));
    edgeSvg.setAttribute('height', String(h));
    edgeSvg.setAttribute('viewBox', `${x} ${y} ${w} ${h}`);
  }

  function ensureSvgCoversBox(x, y, w, h) {
    const sb = state.svgBounds, margin = 120;
    if (x - margin >= sb.x && y - margin >= sb.y && x + w + margin <= sb.x + sb.w && y + h + margin <= sb.y + sb.h) return;
    const nx1 = Math.min(sb.x, Math.floor(x - 360)), ny1 = Math.min(sb.y, Math.floor(y - 360));
    const nx2 = Math.max(sb.x + sb.w, Math.ceil(x + w + 360)), ny2 = Math.max(sb.y + sb.h, Math.ceil(y + h + 360));
    state.svgBounds = { x: nx1, y: ny1, w: nx2 - nx1, h: ny2 - ny1 };
    edgeSvg.style.left = `${nx1}px`;
    edgeSvg.style.top = `${ny1}px`;
    edgeSvg.setAttribute('width', String(state.svgBounds.w));
    edgeSvg.setAttribute('height', String(state.svgBounds.h));
    edgeSvg.setAttribute('viewBox', `${nx1} ${ny1} ${state.svgBounds.w} ${state.svgBounds.h}`);
  }

  function renderTimeRuler(layout, now) {
    // Unchanged labels stay, so a live update does not take the focus from a date.
    const fp = JSON.stringify([language(), dayOrdinal(now), layout.days, layout.slots, layout.gaps]);
    if (fp === state.rulerFp) { syncTimeRuler(); return; }
    state.rulerFp = fp;
    rulerDays.textContent = '';
    rulerTicks.textContent = '';
    state.rulerItems = { days: [], ticks: [], gaps: [] };
    if (!layout.days.length) { ruler.hidden = true; return; }
    ruler.hidden = false;

    layout.days.forEach((day, idx) => {
      const info = formatDayHeader(day.start, now);
      const band = el('div', 'canvas-ruler-band' + (idx % 2 === 1 ? ' is-alt' : ''));
      rulerDays.appendChild(band);

      const btn = el('button', 'canvas-ruler-day' + (info.isToday ? ' is-today' : ''));
      btn.type = 'button';
      btn.dataset.day = String(day.start);
      const titleSpan = el('span', '', info.title);
      const subSpan = el('span', 'canvas-ruler-sub', info.sub || '');
      subSpan.hidden = !info.sub;
      btn.append(titleSpan, subSpan);
      btn.title = t('定位到 {day}', { day: [info.title, info.sub].filter(Boolean).join(' ') });
      btn.addEventListener('click', e => {
        e.stopPropagation();
        panToDay(day);
      });
      rulerDays.appendChild(btn);
      state.rulerItems.days.push({ day, info, band, btn, titleSpan, subSpan, tier: 'full', cachedW: 0 });
    });

    for (const slot of layout.slots) {
      const tick = el('div', 'canvas-ruler-tick' + (slot.live ? ' is-live' : ''), formatClock(slot.start));
      rulerTicks.appendChild(tick);
      state.rulerItems.ticks.push({ slot, el: tick });
    }
    for (const gap of layout.gaps) {
      const pill = el('div', 'canvas-ruler-gap', formatGap(gap));
      rulerTicks.appendChild(pill);
      state.rulerItems.gaps.push({ gap, el: pill });
    }
    syncTimeRuler();
  }

  function syncTimeRuler() {
    if (ruler.hidden || !state.layout) return;
    const { tx, scale } = state.view;
    const rulerW = getAvailableRect().w;

    let prevDay = null;
    for (const item of state.rulerItems.days) {
      const { day, info, band, btn, titleSpan, subSpan } = item;
      const sx1 = day.left * scale + tx;
      const sx2 = day.right * scale + tx;
      const visible = sx2 > -10 && sx1 < rulerW + 10;
      band.hidden = !visible;
      if (!visible) { btn.hidden = true; continue; }

      const cl = Math.max(-2, sx1), cr = Math.min(rulerW + 2, sx2);
      const visW = Math.max(0, Math.min(rulerW, sx2) - Math.max(0, sx1));
      band.style.left = `${cl.toFixed(1)}px`;
      band.style.width = `${Math.max(0, cr - cl).toFixed(1)}px`;

      let tier = 'full';
      if (visW < 34 && !info.isToday) { btn.hidden = true; continue; }
      else if (visW < 72) tier = 'tiny';
      else if (visW < 124) tier = 'compact';

      if (item.tier !== tier) {
        item.tier = tier;
        titleSpan.textContent = tier === 'full' ? info.title : tier === 'compact' ? info.compact : info.tiny;
        subSpan.hidden = tier !== 'full' || !info.sub;
        item.cachedW = 0;
      }

      btn.hidden = false;
      const labelW = item.cachedW || (item.cachedW = btn.offsetWidth || (tier === 'full' ? 96 : tier === 'compact' ? 52 : 36));
      const minX = sx1 + 6, maxX = Math.max(minX, sx2 - labelW - 6);
      let stickyX = Math.max(minX, Math.min(maxX, 8));

      if (prevDay && stickyX < prevDay.right + 8) {
        const nudged = prevDay.right + 8;
        if (nudged + labelW <= Math.min(sx2 + 4, rulerW - 4)) {
          stickyX = nudged;
        } else if (info.isToday) {
          prevDay.btn.hidden = true;
          stickyX = Math.max(6, Math.min(rulerW - labelW - 6, stickyX));
        } else {
          btn.hidden = true;
          continue;
        }
      }
      if (stickyX + labelW > rulerW + 6 || stickyX < -labelW) { btn.hidden = true; continue; }
      btn.style.transform = `translateX(${stickyX.toFixed(1)}px)`;
      prevDay = { btn, right: stickyX + labelW };
    }

    const tickRanges = [];
    let lastTick = null;
    const minTickGap = 64;
    for (const item of state.rulerItems.ticks) {
      const sx = item.slot.x * scale + tx;
      if (sx < -24 || sx > rulerW - 24) { item.el.hidden = true; continue; }
      if (lastTick && sx < lastTick.x + minTickGap) {
        if (item.slot.live && !lastTick.live) {
          lastTick.el.hidden = true;
          tickRanges.pop();
        } else {
          item.el.hidden = true;
          continue;
        }
      }
      item.el.hidden = false;
      item.el.style.transform = `translateX(${sx.toFixed(1)}px)`;
      lastTick = { el: item.el, x: sx, live: Boolean(item.slot.live) };
      tickRanges.push([sx - 4, sx + 52]);
    }

    for (const item of state.rulerItems.gaps) {
      const sx = item.gap.x * scale + tx;
      if (sx < 36 || sx > rulerW - 36 || scale < 0.36) { item.el.hidden = true; continue; }
      item.el.hidden = false; // A hidden label has no width.
      const pw = item.el.offsetWidth;
      const next = tickRanges.find(([a]) => a > sx);
      const gL = Math.min(sx - pw / 2, next ? next[0] - pw : Infinity), gR = gL + pw;
      const hit = tickRanges.some(([a, b]) => gR > a && gL < b);
      item.el.hidden = hit;
      if (!hit) item.el.style.transform = `translateX(${gL.toFixed(1)}px)`;
    }
  }

  function createTaskCard(id) {
    const card = el('div', 'canvas-card');
    card.tabIndex = 0;
    card.setAttribute('role', 'button');
    card.dataset.task = id;

    const top = el('div', 'canvas-card-top');
    const prov = el('span', 'canvas-card-provider');
    const logoSlot = el('span', 'canvas-card-logo');
    const provName = el('span', 'canvas-card-provider-name');
    const mainTag = el('span', 'canvas-main-tag');
    prov.append(logoSlot, provName, mainTag);
    const statusEl = el('span', 'state canvas-state');
    top.append(prov, statusEl);

    const title = el('div', 'canvas-card-title');
    const foot = el('div', 'canvas-card-foot');
    const model = el('span', 'canvas-card-model');
    const time = el('span', 'canvas-card-elapsed');
    foot.append(model, time);

    card.append(top, title, foot);
    card._refs = { logoSlot, provName, mainTag, statusEl, title, model, time, provider: '', state: '', lang: '' };

    card.addEventListener('pointerdown', e => {
      if (e.button === 1 || (e.button === 0 && state.spacePanning)) return;
      if (e.button !== 0) return;
      e.stopPropagation();
      startDrag(id, card, e);
    });
    card.addEventListener('click', e => {
      e.stopPropagation();
      if (performance.now() < state.suppressClickUntil) return;
      selectTask(id);
    });
    card.addEventListener('dblclick', e => {
      e.stopPropagation();
      if (performance.now() < state.suppressClickUntil) return;
      const task = state.taskMap.get(id);
      if (task) open(task);
    });
    card.addEventListener('keydown', e => {
      if (e.key === 'Enter') {
        e.preventDefault();
        selectTask(id);
      } else if (['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(e.key)) {
        e.preventDefault();
        moveCardFocus(id, e.key);
      }
    });
    return card;
  }

  function updateTaskCard(card, task, pos, now) {
    const r = card._refs;
    card.style.transform = `translate(${pos.x}px, ${pos.y}px)`;
    card.style.width = `${pos.w}px`;
    card.style.height = `${pos.h}px`;

    const cls = [
      'canvas-card',
      `is-${task.state}`,
      !task.parent ? 'is-main' : '',
      state.selectedId === task.id ? 'is-selected' : '',
      activeManual().has(task.id) ? 'is-manual' : '',
    ].filter(Boolean).join(' ');
    if (card.className !== cls) card.className = cls;

    const lang = language();
    if (r.provider !== task.provider) {
      r.provider = task.provider;
      r.logoSlot.textContent = '';
      r.logoSlot.appendChild(makeLogo(task.provider));
      r.provName.textContent = providerName(task.provider);
    }
    const showMain = !task.parent;
    r.mainTag.hidden = !showMain;
    if (showMain && r.mainTag.textContent !== t('主控')) r.mainTag.textContent = t('主控');

    if (r.state !== task.state || r.lang !== lang) {
      r.state = task.state;
      r.lang = lang;
      fillStatusNode(r.statusEl, task.state);
    }
    if (r.title.textContent !== task.name) r.title.textContent = task.name;
    const modelStr = modelSummary(task);
    if (r.model.textContent !== modelStr) r.model.textContent = modelStr;
    r.model.title = modelStr;
    const timeStr = taskElapsed(task, now);
    if (r.time.textContent !== timeStr) r.time.textContent = timeStr;

    card.setAttribute('aria-pressed', String(state.selectedId === task.id));
    card.setAttribute('aria-label', [providerName(task.provider), showMain ? t('主控') : '', task.name, t(labels[task.state] || task.state), modelStr, timeStr].filter(Boolean).join(', '));
  }

  function groupStats(members) {
    let running = 0, waiting = 0, failed = 0, completed = 0, other = 0;
    let minStart = Infinity, maxStart = -Infinity;
    const provCounts = new Map();
    for (const m of members) {
      if (m.state === 'running') running++;
      else if (m.state === 'waiting') waiting++;
      else if (m.state === 'failed') failed++;
      else if (m.state === 'completed') completed++;
      else other++;
      if (m.start > 0) {
        if (m.start < minStart) minStart = m.start;
        if (m.start > maxStart) maxStart = m.start;
      }
      provCounts.set(m.provider, (provCounts.get(m.provider) || 0) + 1);
    }
    const provs = [...provCounts.entries()].sort((a, b) => b[1] - a[1]);
    return { total: members.length, running, waiting, failed, completed, other, minStart, maxStart, provs };
  }

  function appendGroupPills(container, stats) {
    container.textContent = '';
    if (stats.running) container.appendChild(el('span', 'canvas-pill is-running', t('{count} 运行', { count: stats.running })));
    if (stats.waiting) container.appendChild(el('span', 'canvas-pill is-waiting', t('{count} 等你', { count: stats.waiting })));
    if (stats.failed) container.appendChild(el('span', 'canvas-pill is-failed', t('{count} 失败', { count: stats.failed })));
    if (stats.completed) container.appendChild(el('span', 'canvas-pill is-completed', t('{count} 已返回', { count: stats.completed })));
    if (stats.other) container.appendChild(el('span', 'canvas-pill is-muted', t('{count} 其他', { count: stats.other })));
  }

  function createGroupCard(group) {
    const card = el('div', 'canvas-group');
    card.tabIndex = 0;
    card.setAttribute('role', 'button');
    card.setAttribute('aria-expanded', 'false');
    card.dataset.group = group.parent;

    const head = el('div', 'canvas-group-head');
    const countEl = el('span', 'canvas-group-count');
    const actionEl = el('span', 'canvas-group-action');
    head.append(countEl, actionEl);
    const pills = el('div', 'canvas-group-pills');
    const foot = el('div', 'canvas-group-foot');
    const timeEl = el('span', 'canvas-group-time');
    const provsEl = el('div', 'canvas-group-provs');
    foot.append(provsEl, timeEl);
    card.append(head, pills, foot);
    card._refs = { countEl, actionEl, pills, timeEl, provsEl, fp: '' };

    card.addEventListener('pointerdown', e => {
      if (e.button === 1 || (e.button === 0 && state.spacePanning)) return;
      if (e.button !== 0) return;
      e.stopPropagation();
      startDrag(group.key, card, e);
    });
    card.addEventListener('click', e => {
      e.stopPropagation();
      if (performance.now() < state.suppressClickUntil) return;
      expandGroup(group.parent, true);
    });
    card.addEventListener('keydown', e => {
      if (e.key === 'Enter') {
        e.preventDefault();
        expandGroup(group.parent, true);
      } else if (['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(e.key)) {
        e.preventDefault();
        moveCardFocus(group.key, e.key);
      }
    });
    return card;
  }

  function updateGroupCard(card, group, pos) {
    card.style.transform = `translate(${pos.x}px, ${pos.y}px)`;
    card.style.width = `${pos.w}px`;
    card.style.height = `${pos.h}px`;
    const stats = groupStats(group.members);
    const cls = [
      'canvas-group',
      stats.waiting ? 'has-waiting' : '',
      stats.failed ? 'has-failed' : '',
      stats.running ? 'has-running' : '',
      activeManual().has(group.key) ? 'is-manual' : '',
    ].filter(Boolean).join(' ');
    if (card.className !== cls) card.className = cls;

    const timeStr = formatTimeRange(stats.minStart, stats.maxStart);
    const fp = `${language()}|${stats.total}|${stats.running}|${stats.waiting}|${stats.failed}|${stats.completed}|${stats.other}|${timeStr}|${stats.provs.map(p => p.join(':')).join(',')}`;
    const r = card._refs;
    if (r.fp !== fp) {
      r.fp = fp;
      r.countEl.textContent = t('{count} 个子任务', { count: stats.total });
      r.actionEl.textContent = t('展开');
      appendGroupPills(r.pills, stats);
      r.timeEl.textContent = timeStr;
      r.provsEl.textContent = '';
      for (const [prov, cnt] of stats.provs.slice(0, 4)) {
        const chip = el('span', 'canvas-group-prov');
        chip.title = `${providerName(prov)} ×${cnt}`;
        chip.appendChild(makeLogo(prov));
        if (stats.provs.length <= 2) chip.appendChild(el('span', '', String(cnt)));
        r.provsEl.appendChild(chip);
      }
      card.setAttribute('aria-label', [t('{count} 个子任务', { count: stats.total }), timeStr].filter(Boolean).join(', '));
    }
  }

  function renderGroupFrames(layout) {
    const active = new Set();
    for (const [parentId, group] of layout.groups) {
      if (!group.expanded) continue;
      const pos = layout.positions.get(group.key);
      if (!pos) continue;
      active.add(parentId);
      let frameEl = state.frameEls.get(parentId);
      if (!frameEl) {
        frameEl = el('div', 'canvas-frame');
        frameEl.dataset.group = parentId;
        const head = el('div', 'canvas-frame-head');
        const meta = el('div', 'canvas-frame-meta');
        const title = el('span', 'canvas-frame-title');
        const pills = el('div', 'canvas-frame-pills');
        meta.append(title, pills);
        const btn = el('button', 'small-button canvas-frame-collapse');
        btn.type = 'button';
        btn.dataset.canvas = 'collapse';
        btn.addEventListener('pointerdown', e => e.stopPropagation());
        btn.addEventListener('click', e => { e.stopPropagation(); collapseGroup(parentId); });
        head.append(meta, btn);
        head.addEventListener('pointerdown', e => {
          if (e.button === 1 || (e.button === 0 && state.spacePanning)) return;
          if (e.button !== 0 || e.target.closest('button')) return;
          e.stopPropagation();
          startDrag(group.key, head, e);
        });
        const colsEl = el('div', 'canvas-frame-cols');
        frameEl.append(head, colsEl);
        frameEl._refs = { head, title, pills, btn, colsEl, fp: '' };
        frameLayer.appendChild(frameEl);
        state.frameEls.set(parentId, frameEl);
      }
      frameEl.style.transform = `translate(${pos.x}px, ${pos.y}px)`;
      frameEl.style.width = `${pos.w}px`;
      frameEl.style.height = `${pos.h}px`;

      const stats = groupStats(group.members);
      const colFp = group.columns.map(c => `${c.x}:${c.start}:${c.tasks.length}`).join(',');
      const fp = `${language()}|${stats.total}|${stats.running}|${stats.waiting}|${stats.failed}|${stats.completed}|${stats.other}|${colFp}`;
      const r = frameEl._refs;
      if (r.fp !== fp) {
        r.fp = fp;
        r.title.textContent = t('{count} 个子任务', { count: stats.total });
        appendGroupPills(r.pills, stats);
        r.btn.textContent = t('收起分组');
        r.colsEl.textContent = '';
        for (const col of group.columns) {
          const label = el('div', 'canvas-col-time', formatClock(col.start));
          label.style.left = `${col.x}px`;
          r.colsEl.appendChild(label);
        }
      }
    }
    for (const [parentId, frameEl] of state.frameEls) {
      if (!active.has(parentId)) { frameEl.remove(); state.frameEls.delete(parentId); }
    }
  }

  function renderEdges(layout) {
    const { positions, shown, edges, days, slots } = layout;
    const { handoffs, talks } = state.currentData;
    edgeSvg.textContent = '';
    state.edgeRefs = { assignments: [], handoffs: [], talks: [] };

    const defs = svgEl('defs');
    const addMarker = (id, cls) => {
      const m = svgEl('marker', { id, viewBox: '0 0 10 10', refX: '8.5', refY: '5', markerWidth: '6.5', markerHeight: '6.5', orient: 'auto-start-reverse' });
      m.appendChild(svgEl('path', { d: 'M 1 1.6 L 9 5 L 1 8.4 z', class: cls }));
      defs.appendChild(m);
    };
    addMarker('canvas-arrow-same', 'canvas-marker-same');
    addMarker('canvas-arrow-cross', 'canvas-marker-cross');
    addMarker('canvas-arrow-handoff', 'canvas-marker-handoff');
    edgeSvg.appendChild(defs);

    const gBack = svgEl('g', { class: 'canvas-layer-backdrop' });
    const gAssign = svgEl('g', { class: 'canvas-layer-assign' });
    const gHandoff = svgEl('g', { class: 'canvas-layer-handoff' });
    const gTalk = svgEl('g', { class: 'canvas-layer-talk' });
    edgeSvg.append(gBack, gAssign, gHandoff, gTalk);

    // Subtle world-space day bands and slot lines.
    const sb = state.svgBounds;
    const topY = Math.min(sb.y, -200), height = Math.max(sb.h + 400, 1600);
    days.forEach((day, idx) => {
      if (idx % 2 === 1) {
        gBack.appendChild(svgEl('rect', { x: day.left, y: topY, width: Math.max(0, day.right - day.left), height, class: 'canvas-day-bg' }));
      }
      if (idx > 0) {
        gBack.appendChild(svgEl('line', { x1: day.left, y1: topY, x2: day.left, y2: topY + height, class: 'canvas-day-line' }));
      }
    });
    for (const slot of slots) {
      gBack.appendChild(svgEl('line', { x1: slot.x, y1: topY, x2: slot.x, y2: topY + height, class: 'canvas-slot-line' }));
    }

    const sel = state.selectedId;
    const selShown = sel ? shown.get(sel) : null;

    // 1. Assignment edges
    for (const edge of edges) {
      const fromBox = positions.get(edge.from), toBox = positions.get(edge.to);
      if (!fromBox || !toBox) continue;
      const d = assignmentPath(fromBox, toBox);
      const related = Boolean(sel && (edge.from === sel || edge.to === sel || (selShown && edge.to === selShown)));
      const mod = sel ? (related ? ' is-emph' : ' is-dim') : '';
      let casingEl = null;
      if (edge.cross) {
        casingEl = svgEl('path', { d, class: 'canvas-edge-casing' + mod });
        gAssign.appendChild(casingEl);
      }
      const pathEl = svgEl('path', {
        d,
        'data-edge': `${edge.from}>${edge.to}`,
        class: (edge.cross ? 'canvas-edge-cross' : 'canvas-edge-same') + mod,
        'marker-end': edge.cross ? 'url(#canvas-arrow-cross)' : 'url(#canvas-arrow-same)',
      });
      gAssign.appendChild(pathEl);
      state.edgeRefs.assignments.push({ from: edge.from, to: edge.to, cross: edge.cross, pathEl, casingEl });
    }

    // 2. Handoff edges
    const handoffLabel = t('接续');
    const pillW = Math.max(36, handoffLabel.length * (language() === 'zh' ? 12 : 7) + 14);
    for (const link of handoffs) {
      const visFrom = shown.get(link.from), visTo = shown.get(link.to);
      if (!visFrom || !visTo || visFrom === visTo) continue;
      const a = positions.get(visFrom), b = positions.get(visTo);
      if (!a || !b) continue;
      const { path: d, middle } = linkPath(a, b);
      const related = Boolean(sel && (link.from === sel || link.to === sel));
      const mod = sel ? (related ? ' is-emph' : ' is-dim') : '';
      const casingEl = svgEl('path', { d, class: 'canvas-edge-casing' + mod });
      const pathEl = svgEl('path', {
        d,
        'data-handoff': `${link.from}>${link.to}`,
        class: 'canvas-edge-handoff' + mod,
        'marker-end': 'url(#canvas-arrow-handoff)',
      });
      const hitEl = svgEl('path', { d, class: 'canvas-edge-hit' });
      const onClick = e => {
        e.stopPropagation();
        jumpTo(sel === link.to ? link.from : link.to);
      };
      hitEl.addEventListener('click', onClick);

      const pillEl = svgEl('g', { class: 'canvas-edge-pill' + mod });
      const rect = svgEl('rect', { x: (middle.x - pillW / 2).toFixed(1), y: (middle.y - 9).toFixed(1), width: pillW, height: 18, rx: 9 });
      const labelEl = svgEl('text', { x: middle.x.toFixed(1), y: (middle.y + 3.5).toFixed(1) });
      labelEl.textContent = handoffLabel;
      pillEl.append(rect, labelEl);
      pillEl.addEventListener('click', onClick);

      gHandoff.append(casingEl, pathEl, hitEl, pillEl);
      state.edgeRefs.handoffs.push({ visFrom, visTo, pathEl, casingEl, hitEl, pillEl, rect, labelEl, pillW });
    }

    // 3. Collaboration message edges
    if (state.links !== 'off') {
      for (const talk of talks) {
        const related = Boolean(sel && (talk.a === sel || talk.b === sel));
        if (state.links === 'selected' && !related) continue;
        const visA = shown.get(talk.a), visB = shown.get(talk.b);
        if (!visA || !visB || visA === visB) continue;
        const a = positions.get(visA), b = positions.get(visB);
        if (!a || !b) continue;
        const { path: d } = linkPath(a, b);
        const mod = sel ? (related ? ' is-emph' : ' is-dim') : '';
        const casingEl = svgEl('path', { d, class: 'canvas-edge-casing' + mod });
        const pathEl = svgEl('path', { d, 'data-talk': `${talk.a}>${talk.b}`, class: 'canvas-edge-talk' + mod });
        const hitEl = svgEl('path', { d, class: 'canvas-edge-hit' });
        hitEl.addEventListener('click', e => {
          e.stopPropagation();
          const target = sel === talk.a ? talk.b : sel === talk.b ? talk.a : talk.a;
          jumpTo(target, { scrollToMessages: true });
        });
        const pts = pathEndpoints(d);
        const dotA = svgEl('circle', { cx: pts?.x1 ?? 0, cy: pts?.y1 ?? 0, r: related ? 3.2 : 2.6, class: 'canvas-talk-dot' + mod });
        const dotB = svgEl('circle', { cx: pts?.x2 ?? 0, cy: pts?.y2 ?? 0, r: related ? 3.2 : 2.6, class: 'canvas-talk-dot' + mod });
        gTalk.append(casingEl, pathEl, dotA, dotB, hitEl);
        state.edgeRefs.talks.push({ visA, visB, pathEl, casingEl, hitEl, dotA, dotB });
      }
    }
  }

  function updateEdgesLive(movedSet) {
    if (!state.layout) return;
    const { positions } = state.layout;
    for (const e of state.edgeRefs.assignments) {
      if (!movedSet.has(e.from) && !movedSet.has(e.to)) continue;
      const a = positions.get(e.from), b = positions.get(e.to);
      if (!a || !b) continue;
      const d = assignmentPath(a, b);
      e.pathEl.setAttribute('d', d);
      if (e.casingEl) e.casingEl.setAttribute('d', d);
    }
    for (const e of state.edgeRefs.handoffs) {
      if (!movedSet.has(e.visFrom) && !movedSet.has(e.visTo)) continue;
      const a = positions.get(e.visFrom), b = positions.get(e.visTo);
      if (!a || !b) continue;
      const { path: d, middle } = linkPath(a, b);
      e.pathEl.setAttribute('d', d);
      e.casingEl.setAttribute('d', d);
      e.hitEl.setAttribute('d', d);
      e.rect.setAttribute('x', (middle.x - e.pillW / 2).toFixed(1));
      e.rect.setAttribute('y', (middle.y - 9).toFixed(1));
      e.labelEl.setAttribute('x', middle.x.toFixed(1));
      e.labelEl.setAttribute('y', (middle.y + 3.5).toFixed(1));
    }
    for (const e of state.edgeRefs.talks) {
      if (!movedSet.has(e.visA) && !movedSet.has(e.visB)) continue;
      const a = positions.get(e.visA), b = positions.get(e.visB);
      if (!a || !b) continue;
      const { path: d } = linkPath(a, b);
      e.pathEl.setAttribute('d', d);
      e.casingEl.setAttribute('d', d);
      e.hitEl.setAttribute('d', d);
      const pts = pathEndpoints(d);
      if (pts) {
        e.dotA.setAttribute('cx', pts.x1);
        e.dotA.setAttribute('cy', pts.y1);
        e.dotB.setAttribute('cx', pts.x2);
        e.dotB.setAttribute('cy', pts.y2);
      }
    }
  }

  function clearGraph() {
    edgeSvg.textContent = '';
    frameLayer.textContent = '';
    nodeLayer.textContent = '';
    rulerDays.textContent = '';
    rulerTicks.textContent = '';
    ruler.hidden = true;
    state.rulerFp = '';
    state.cardEls.clear();
    state.groupEls.clear();
    state.frameEls.clear();
    state.edgeRefs = { assignments: [], handoffs: [], talks: [] };
    state.rulerItems = { days: [], ticks: [], gaps: [] };
  }

  function renderEmpty() {
    const { view, data, now, ready } = state.latestPayload;
    const { total } = state.currentData;
    emptyEl.hidden = !ready; // Until the records are read, the page banner says what is happening.
    legend.hidden = true;
    emptyBtn.hidden = true;
    state.widenAction = null;

    const curLabel = t(HOURS_LABELS[state.hours]);
    if (state.filter === 'live' && total > 0) {
      emptyTitle.textContent = t('当前没有进行中的任务');
      emptyDesc.textContent = t('{range}有 {count} 个已结束的任务。', { range: curLabel, count: total });
      emptyBtn.textContent = t('查看全部（{count}）', { count: total });
      emptyBtn.hidden = false;
      state.widenAction = () => {
        state.filter = 'all';
        state.userMoved = false;
        state.hasFramed = false;
        renderCanvas();
      };
      return;
    }

    if (!view.sessions.length) {
      emptyTitle.textContent = t('还没有任务');
      emptyDesc.textContent = t('新会话和它派出的子任务会出现在这里。');
      return;
    }

    // Look for the smallest time range that contains tasks.
    let found = null;
    for (const live of state.filter === 'live' ? [true, false] : [false]) {
      for (const h of HOURS_LIST) {
        if (h <= state.hours && live === (state.filter === 'live')) continue;
        const probe = canvasTasks(view, data.messages || {}, { hours: h, live, now });
        if (probe.tasks.length > 0) { found = { hours: h, live, count: probe.tasks.length }; break; }
      }
      if (found) break;
    }

    emptyTitle.textContent = t('{range}没有任务', { range: curLabel });
    if (found) {
      const nextLabel = t(HOURS_LABELS[found.hours]);
      emptyDesc.textContent = t('{next}有 {count} 个任务。', { next: nextLabel, count: found.count });
      emptyBtn.textContent = t('切到{range}', { range: nextLabel });
      emptyBtn.hidden = false;
      state.widenAction = () => {
        state.hours = found.hours;
        if (!found.live) state.filter = 'all';
        hoursSelect.value = String(state.hours);
        saveStorage();
        state.userMoved = false;
        state.hasFramed = false;
        renderCanvas();
      };
    } else {
      emptyDesc.textContent = t('更早的会话记录已超出 30 天范围。');
    }
  }

  function renderDetails(opts = {}) {
    const id = state.selectedId;
    if (!id) {
      detailsEl.hidden = true;
      workspace.classList.remove('has-details');
      return;
    }
    let task = state.taskMap.get(id);
    if (!task && state.latestPayload) {
      const { view, data, now } = state.latestPayload;
      task = canvasTasks(view, data?.messages || {}, { hours: 720, live: false, now }).tasks.find(tk => tk.id === id) || null;
    }
    task ||= state.selectedSnapshot;
    if (!task) { closeDetails(false); return; }
    state.selectedSnapshot = task;

    detailsEl.hidden = false;
    workspace.classList.add('has-details');

    const now = currentNow();
    const stoppingNow = Boolean(task.node && isStopping(task.node));
    const canStop = Boolean(task.node?.latest?.state === 'running');
    const parentTask = task.parent ? state.taskMap.get(task.parent) : null;
    const childTasks = state.layout?.children.get(task.id) || [];
    const incoming = (state.currentData?.handoffs || []).filter(h => h.to === task.id).map(h => state.taskMap.get(h.from)).filter(Boolean);
    const outgoing = (state.currentData?.handoffs || []).filter(h => h.from === task.id).map(h => state.taskMap.get(h.to)).filter(Boolean);
    const relatedMessages = [];
    for (const talk of state.currentData?.talks || []) {
      if (talk.a !== task.id && talk.b !== task.id) continue;
      for (const m of talk.messages) relatedMessages.push(m);
    }
    relatedMessages.sort((a, b) => a.at - b.at);

    const prompt = taskPrompt(task);
    const { reply, error } = taskOutput(task);
    const workspacePath = displayPath(taskWorkspace(task));
    const modelStr = modelSummary(task);

    const fp = JSON.stringify([
      language(), task.id, task.name, task.provider, task.state, Boolean(task.parent),
      task.start, modelStr, workspacePath, prompt, reply, error, canStop, stoppingNow,
      parentTask?.id, parentTask?.state, parentTask?.name,
      childTasks.map(c => [c.id, c.name, c.state, c.provider]),
      incoming.map(c => [c.id, c.name, c.state]),
      outgoing.map(c => [c.id, c.name, c.state]),
      relatedMessages.map(m => [m.from, m.to, m.at, m.content]),
    ]);

    if (fp === state.detailFp) {
      const liveElapsed = detailsBody.querySelector('[data-live-elapsed]');
      if (liveElapsed) liveElapsed.textContent = taskElapsed(task, now);
      if (opts.scrollToMessages) detailsBody.querySelector('.canvas-details-messages')?.scrollIntoView({ block: 'start' });
      return;
    }

    const savedScroll = detailsBody.scrollTop;
    state.detailFp = fp;

    // Header badges
    detailsBadges.textContent = '';
    const provBadge = el('span', 'canvas-details-provider');
    provBadge.append(makeLogo(task.provider), el('span', '', providerName(task.provider)));
    detailsBadges.appendChild(provBadge);
    if (!task.parent) detailsBadges.appendChild(el('span', 'canvas-main-tag', t('主控')));
    const st = el('span', 'state canvas-state');
    fillStatusNode(st, task.state);
    detailsBadges.appendChild(st);

    detailsTitle.textContent = task.name;

    // Action buttons
    detailsActions.textContent = '';
    const btnOpenSession = el('button', 'secondary', t('打开会话'));
    btnOpenSession.type = 'button';
    btnOpenSession.dataset.session = task.session.id;
    detailsActions.appendChild(btnOpenSession);

    if (task.parent && task.node) {
      const btnOpenTask = el('button', 'secondary', t('查看任务'));
      btnOpenTask.type = 'button';
      btnOpenTask.dataset.canvasOpen = task.id;
      btnOpenTask.addEventListener('click', e => {
        e.stopPropagation();
        open(task);
      });
      detailsActions.appendChild(btnOpenTask);
    }

    if (canStop) {
      const btnStop = el('button', 'secondary stop-text');
      btnStop.type = 'button';
      btnStop.dataset.stop = task.id;
      btnStop.disabled = stoppingNow;
      btnStop.append(makeIcon('stop'), document.createTextNode(stoppingNow ? t('正在停止…') : t('停止')));
      detailsActions.appendChild(btnStop);
    }

    // Body sections
    detailsBody.textContent = '';

    if (task.state === 'waiting') {
      const notice = el('div', 'canvas-details-waiting');
      notice.append(makeIcon('flag'), el('span', '', t('有待你决定的事项，请打开会话处理。')));
      detailsBody.appendChild(notice);
    }

    // Metadata
    const metaSec = el('section', 'canvas-details-sec');
    const grid = el('dl', 'canvas-meta');
    const addMeta = (key, value, { mono = false, liveElapsed = false } = {}) => {
      if (!value) return;
      grid.appendChild(el('dt', '', key));
      const dd = el('dd', mono ? 'canvas-mono' : '', value);
      if (liveElapsed) dd.dataset.liveElapsed = '1';
      grid.appendChild(dd);
    };
    addMeta(t('平台'), providerName(task.provider));
    addMeta(t('模型与思考强度'), modelStr || t('默认'));
    addMeta(t('状态'), t(labels[task.state] || task.state));
    addMeta(t('开始时间'), formatDateTime(task.start));
    addMeta(t('用时'), taskElapsed(task, now), { liveElapsed: true });
    addMeta(t('工作目录'), workspacePath, { mono: true });
    metaSec.appendChild(grid);
    detailsBody.appendChild(metaSec);

    // Relations (parent, children, handoffs)
    if (parentTask || childTasks.length || incoming.length || outgoing.length) {
      const relSec = el('section', 'canvas-details-sec');
      relSec.appendChild(el('h3', '', t('关系')));
      const relList = el('div', 'canvas-rel-list');
      const addRel = (roleText, target) => {
        const btn = el('button', 'canvas-rel-btn');
        btn.type = 'button';
        btn.dataset.canvasJump = target.id;
        btn.append(
          el('span', 'canvas-rel-role', roleText),
          makeLogo(target.provider),
          el('span', 'canvas-rel-name', target.name),
        );
        const targetState = el('span', 'state canvas-state');
        fillStatusNode(targetState, target.state);
        btn.appendChild(targetState);
        btn.addEventListener('click', e => { e.stopPropagation(); jumpTo(target.id); });
        relList.appendChild(btn);
      };
      if (parentTask) addRel(t('上级'), parentTask);
      for (const child of childTasks) addRel(t('下级'), child);
      for (const src of incoming) addRel(t('接续来源'), src);
      for (const dst of outgoing) addRel(t('接续去向'), dst);
      relSec.appendChild(relList);
      detailsBody.appendChild(relSec);
    }

    // Task prompt
    if (prompt) {
      const promptSec = el('section', 'canvas-details-sec');
      promptSec.appendChild(el('h3', '', t('任务说明')));
      promptSec.appendChild(el('pre', 'canvas-plain', prompt));
      detailsBody.appendChild(promptSec);
    }

    // Last reply or error
    if (error) {
      const errSec = el('section', 'canvas-details-sec');
      errSec.appendChild(el('h3', '', t('错误')));
      errSec.appendChild(el('pre', 'canvas-plain is-error', error));
      detailsBody.appendChild(errSec);
    }
    if (reply) {
      const replySec = el('section', 'canvas-details-sec');
      replySec.appendChild(el('h3', '', t('最后回复')));
      replySec.appendChild(el('pre', 'canvas-plain', reply));
      detailsBody.appendChild(replySec);
    }

    // Collaboration messages
    if (relatedMessages.length) {
      const msgSec = el('section', 'canvas-details-sec canvas-details-messages');
      msgSec.appendChild(el('h3', '', `${t('协作消息')} (${relatedMessages.length})`));
      const list = el('div', 'canvas-msg-list');
      for (const m of relatedMessages) {
        const out = m.from === task.id;
        const peerId = out ? m.to : m.from;
        const peer = state.taskMap.get(peerId);
        const item = el('article', 'canvas-msg-item');
        const head = el('div', 'canvas-msg-head');
        head.appendChild(el('span', 'canvas-msg-dir', out ? t('发给') : t('来自')));
        if (peer) {
          const jump = el('button', 'canvas-msg-peer');
          jump.type = 'button';
          jump.dataset.canvasJump = peer.id;
          jump.append(makeLogo(peer.provider), el('span', '', peer.name));
          jump.addEventListener('click', e => { e.stopPropagation(); jumpTo(peer.id); });
          head.appendChild(jump);
        } else {
          head.appendChild(el('span', 'canvas-msg-peer-plain', peerId));
        }
        head.appendChild(el('time', 'canvas-msg-time', formatClock(m.at)));
        item.append(head, el('pre', 'canvas-plain canvas-msg-body', m.content));
        list.appendChild(item);
      }
      msgSec.appendChild(list);
      detailsBody.appendChild(msgSec);
    }

    if (opts.scrollToMessages) detailsBody.querySelector('.canvas-details-messages')?.scrollIntoView({ block: 'start' });
    else detailsBody.scrollTop = savedScroll;
  }

  function selectTask(id, opts = {}) {
    state.selectedId = id;
    state.detailFp = '';
    for (const [tid, card] of state.cardEls) {
      const on = tid === id;
      card.classList.toggle('is-selected', on);
      card.setAttribute('aria-pressed', String(on));
    }
    if (state.layout) renderEdges(state.layout);
    renderDetails(opts);
    ensureCardVisible(id);
  }

  function closeDetails(returnFocus = false) {
    const prev = state.selectedId;
    state.selectedId = null;
    state.selectedSnapshot = null;
    state.detailFp = '';
    detailsEl.hidden = true;
    workspace.classList.remove('has-details');
    for (const card of state.cardEls.values()) {
      card.classList.remove('is-selected');
      card.setAttribute('aria-pressed', 'false');
    }
    if (state.layout) {
      renderEdges(state.layout);
      syncTimeRuler();
    }
    if (returnFocus && prev && state.cardEls.has(prev)) {
      state.cardEls.get(prev).focus({ preventScroll: true });
    }
  }

  function flashCard(id) {
    const card = state.cardEls.get(id);
    if (!card || reducedMotion()) return;
    card.classList.remove('is-flash');
    void card.offsetWidth;
    card.classList.add('is-flash');
    setTimeout(() => card.classList.remove('is-flash'), 900);
  }

  function jumpTo(id, opts = {}) {
    if (!state.latestPayload) return;
    if (!state.taskMap.has(id)) {
      if (state.filter === 'live') {
        state.filter = 'all';
        renderCanvas();
      }
      if (!state.taskMap.has(id)) {
        for (const h of HOURS_LIST) {
          if (h <= state.hours) continue;
          const probe = canvasTasks(state.latestPayload.view, state.latestPayload.data.messages || {}, { hours: h, live: false, now: currentNow() });
          if (probe.tasks.some(tk => tk.id === id)) {
            state.hours = h;
            hoursSelect.value = String(h);
            saveStorage();
            renderCanvas();
            break;
          }
        }
      }
    }
    if (!state.layout) return;
    const shownKey = state.layout.shown.get(id);
    if (shownKey && shownKey !== id && shownKey.startsWith('group:')) {
      state.expanded.add(shownKey.slice(6));
      renderCanvas();
    }
    selectTask(id, opts);
    const pos = state.layout?.positions.get(id);
    if (pos) {
      if (state.view.scale < 0.72) {
        focusBox({ x: pos.x - 40, y: pos.y - 30, w: pos.w + 80, h: pos.h + 60 }, { animate: true, minScale: 0.82, maxScale: 0.96 });
      } else {
        panToKey(id);
      }
      flashCard(id);
    }
  }

  function renderCanvas() {
    if (!state.latestPayload) return;
    const { view, data, now } = state.latestPayload;
    const result = canvasTasks(view, data?.messages || {}, { hours: state.hours, live: state.filter === 'live', now });
    state.currentData = result;
    state.taskMap = new Map(result.tasks.map(task => [task.id, task]));
    syncFilterLabels(result.total, result.running);
    syncArrangeButton();

    if (!result.tasks.length) {
      state.layout = null;
      clearGraph();
      renderEmpty();
      if (state.selectedId && !state.selectedSnapshot) closeDetails(false);
      else if (state.selectedId) renderDetails();
      return;
    }

    emptyEl.hidden = true;
    legend.hidden = false;
    const layout = layoutTasks(result.tasks, { expanded: state.expanded, manual: activeManual() });
    state.layout = layout;

    updateSvgBounds(layout);
    renderGroupFrames(layout);

    // Reconcile task cards and collapsed group cards in place.
    const activeTasks = new Set(), activeGroups = new Set();
    for (const [key, pos] of layout.positions) {
      if (key.startsWith('group:')) {
        const grp = layout.groups.get(key.slice(6));
        if (!grp || grp.expanded) continue;
        activeGroups.add(key);
        let card = state.groupEls.get(key);
        if (!card) {
          card = createGroupCard(grp);
          nodeLayer.appendChild(card);
          state.groupEls.set(key, card);
        }
        updateGroupCard(card, grp, pos);
      } else {
        const task = state.taskMap.get(key);
        if (!task) continue;
        activeTasks.add(key);
        let card = state.cardEls.get(key);
        if (!card) {
          card = createTaskCard(key);
          nodeLayer.appendChild(card);
          state.cardEls.set(key, card);
        }
        updateTaskCard(card, task, pos, now);
      }
    }
    for (const [key, card] of state.cardEls) if (!activeTasks.has(key)) { card.remove(); state.cardEls.delete(key); }
    for (const [key, card] of state.groupEls) if (!activeGroups.has(key)) { card.remove(); state.groupEls.delete(key); }

    renderEdges(layout);
    renderTimeRuler(layout, now);
    if (state.selectedId) renderDetails();

    if (!state.userMoved && !state.hasFramed && viewEl.clientWidth > 0 && viewEl.clientHeight > 0) {
      fitInitialView(false);
    } else {
      applyTransform();
    }
  }

  function focusableEl(key) {
    return key.startsWith('group:') ? state.groupEls.get(key) : state.cardEls.get(key);
  }

  function moveCardFocus(fromKey, arrowKey) {
    if (!state.layout || !state.layout.positions.has(fromKey)) return;
    if (arrowKey === 'ArrowLeft') {
      const parentId = fromKey.startsWith('group:') ? fromKey.slice(6) : state.taskMap.get(fromKey)?.parent;
      if (parentId && focusableEl(parentId)) { panToKey(parentId); focusableEl(parentId).focus({ preventScroll: true }); return; }
    } else if (arrowKey === 'ArrowRight' && !fromKey.startsWith('group:')) {
      const grp = state.layout.groups.get(fromKey);
      if (grp && !grp.expanded && focusableEl(grp.key)) { panToKey(grp.key); focusableEl(grp.key).focus({ preventScroll: true }); return; }
      const firstChild = (state.layout.children.get(fromKey) || []).find(kid => focusableEl(kid.id));
      if (firstChild) { panToKey(firstChild.id); focusableEl(firstChild.id).focus({ preventScroll: true }); return; }
    }

    const cur = state.layout.positions.get(fromKey);
    const cx = cur.x + cur.w / 2, cy = cur.y + cur.h / 2;
    let bestKey = null, bestScore = Infinity;
    for (const [key, p] of state.layout.positions) {
      if (key === fromKey || !focusableEl(key)) continue;
      const dx = p.x + p.w / 2 - cx, dy = p.y + p.h / 2 - cy;
      if (arrowKey === 'ArrowUp' && dy >= -10) continue;
      if (arrowKey === 'ArrowDown' && dy <= 10) continue;
      if (arrowKey === 'ArrowLeft' && dx >= -10) continue;
      if (arrowKey === 'ArrowRight' && dx <= 10) continue;
      const primary = arrowKey === 'ArrowUp' || arrowKey === 'ArrowDown' ? Math.abs(dy) : Math.abs(dx);
      const cross = arrowKey === 'ArrowUp' || arrowKey === 'ArrowDown' ? Math.abs(dx) : Math.abs(dy);
      const score = primary + cross * 2.4;
      if (score < bestScore) { bestScore = score; bestKey = key; }
    }
    if (bestKey) {
      panToKey(bestKey);
      focusableEl(bestKey).focus({ preventScroll: true });
    }
  }

  function startDrag(key, captureEl, e) {
    if (!state.layout || !state.layout.positions.has(key)) return;
    cancelCameraAnim();
    const { move, keep } = state.layout.drag(key, Boolean(e.shiftKey));
    const items = [];
    for (const id of move) {
      const pos = state.layout.positions.get(id);
      if (!pos) continue;
      const domEl = id.startsWith('group:')
        ? (state.groupEls.get(id) || state.frameEls.get(id.slice(6)))
        : state.cardEls.get(id);
      if (!domEl) continue;
      items.push({ id, domEl, pos, origX: pos.x, origY: pos.y });
    }
    if (!items.length) return;

    const drag = {
      mode: 'drag',
      pointerId: e.pointerId,
      captureEl,
      startX: e.clientX,
      startY: e.clientY,
      lastX: e.clientX,
      lastY: e.clientY,
      moved: false,
      rafId: 0,
      items,
      keep,
      movedSet: new Set(items.map(it => it.id)),
    };
    state.activeInteraction = drag;
    try { captureEl.setPointerCapture(e.pointerId); } catch { /* Synthetic pointer event. */ }

    const applyFrame = () => {
      drag.rafId = 0;
      if (state.activeInteraction !== drag || !drag.moved) return;
      const scale = state.view.scale || 1;
      const dx = (drag.lastX - drag.startX) / scale;
      const dy = (drag.lastY - drag.startY) / scale;
      for (const it of drag.items) {
        it.pos.x = Math.round(it.origX + dx);
        it.pos.y = Math.round(it.origY + dy);
        it.domEl.style.transform = `translate(${it.pos.x}px, ${it.pos.y}px)`;
        ensureSvgCoversBox(it.pos.x, it.pos.y, it.pos.w, it.pos.h);
      }
      updateEdgesLive(drag.movedSet);
    };

    const onMove = ev => {
      if (state.activeInteraction !== drag || ev.pointerId !== drag.pointerId) return;
      drag.lastX = ev.clientX;
      drag.lastY = ev.clientY;
      if (!drag.moved) {
        if (Math.hypot(ev.clientX - drag.startX, ev.clientY - drag.startY) <= DRAG_THRESHOLD) return;
        drag.moved = true;
        viewEl.classList.add('is-dragging');
        const assignLayer = edgeSvg.querySelector('.canvas-layer-assign');
        for (const it of drag.items) {
          it.domEl.classList.add('is-dragging');
          // If detaching an attached member from an expanded group, draw a live tether edge right away.
          if (!it.id.startsWith('group:') && assignLayer) {
            const task = state.taskMap.get(it.id);
            const grp = task?.parent && state.layout.groups.get(task.parent);
            if (grp?.expanded && grp.members.some(m => m.id === it.id) && !state.edgeRefs.assignments.some(a => a.from === task.parent && a.to === it.id)) {
              const pBox = state.layout.positions.get(task.parent);
              const parentTask = state.taskMap.get(task.parent);
              if (pBox && parentTask) {
                const cross = task.provider !== parentTask.provider;
                const d = assignmentPath(pBox, it.pos);
                const casingEl = cross ? svgEl('path', { d, class: 'canvas-edge-casing is-emph' }) : null;
                const pathEl = svgEl('path', {
                  d,
                  'data-edge': `${task.parent}>${it.id}`,
                  class: (cross ? 'canvas-edge-cross' : 'canvas-edge-same') + ' is-emph',
                  'marker-end': cross ? 'url(#canvas-arrow-cross)' : 'url(#canvas-arrow-same)',
                });
                if (casingEl) assignLayer.appendChild(casingEl);
                assignLayer.appendChild(pathEl);
                state.edgeRefs.assignments.push({ from: task.parent, to: it.id, cross, pathEl, casingEl });
              }
            }
          }
        }
      }
      if (!drag.rafId) drag.rafId = requestAnimationFrame(applyFrame);
    };

    const cleanup = () => {
      state.activeInteraction = null;
      viewEl.classList.remove('is-dragging');
      for (const it of drag.items) it.domEl.classList.remove('is-dragging');
      try { if (captureEl.hasPointerCapture(drag.pointerId)) captureEl.releasePointerCapture(drag.pointerId); } catch { /* noop */ }
      captureEl.removeEventListener('pointermove', onMove);
      captureEl.removeEventListener('pointerup', onEnd);
      captureEl.removeEventListener('pointercancel', onEnd);
    };

    const onEnd = ev => {
      if (state.activeInteraction !== drag || ev.pointerId !== drag.pointerId) return;
      if (drag.rafId) {
        cancelAnimationFrame(drag.rafId);
        drag.rafId = 0;
        if (drag.moved) applyFrame();
      }
      cleanup();
      if (drag.moved) {
        state.suppressClickUntil = performance.now() + 260;
        state.userMoved = true;
        const stamp = Date.now();
        const manual = activeManual();
        for (const id of drag.keep) {
          const pos = state.layout.positions.get(id);
          if (pos) manual.set(id, { x: pos.x, y: pos.y, t: stamp });
        }
        if (!state.latestPayload?.demo) saveStorage();
        else syncArrangeButton();
        renderCanvas();
      }
      flushPending();
    };

    captureEl.addEventListener('pointermove', onMove);
    captureEl.addEventListener('pointerup', onEnd);
    captureEl.addEventListener('pointercancel', onEnd);
  }

  function flushPending() {
    if (!state.pendingPayload) return;
    const next = state.pendingPayload;
    state.pendingPayload = null;
    update(next);
  }

  // Toolbar event handlers
  btnAll.addEventListener('click', () => {
    if (state.filter === 'all') return;
    state.filter = 'all';
    state.userMoved = false;
    state.hasFramed = false;
    renderCanvas();
  });
  btnLive.addEventListener('click', () => {
    if (state.filter === 'live') return;
    state.filter = 'live';
    state.userMoved = false;
    state.hasFramed = false;
    renderCanvas();
  });
  hoursSelect.addEventListener('change', () => {
    const next = Number(hoursSelect.value);
    if (!HOURS_LIST.includes(next) || next === state.hours) return;
    state.hours = next;
    saveStorage();
    state.userMoved = false;
    state.hasFramed = false;
    renderCanvas();
  });
  btnZoomOut.addEventListener('click', () => zoomAt(1 / 1.22, undefined, undefined, true));
  btnZoomIn.addEventListener('click', () => zoomAt(1.22, undefined, undefined, true));
  btnZoomReset.addEventListener('click', () => {
    const rect = viewEl.getBoundingClientRect();
    const cx = getAvailableRect().w / 2, cy = rect.height / 2;
    const prev = state.view.scale;
    const wx = (cx - state.view.tx) / prev, wy = (cy - state.view.ty) / prev;
    state.userMoved = true;
    setView({ scale: 1, tx: cx - wx, ty: cy - wy }, true);
  });
  btnFit.addEventListener('click', () => fitAll(true, true));
  btnLatest.addEventListener('click', () => focusLatest(true, true));
  btnArrange.addEventListener('click', () => {
    activeManual().clear();
    if (!state.latestPayload?.demo) saveStorage();
    else syncArrangeButton();
    state.userMoved = false;
    state.hasFramed = false;
    if (state.arrangeTimer) clearTimeout(state.arrangeTimer);
    if (!reducedMotion()) {
      stage.classList.add('is-arranging');
      state.arrangeTimer = setTimeout(() => { stage.classList.remove('is-arranging'); state.arrangeTimer = 0; }, 260);
    }
    renderCanvas();
    fitInitialView(true);
  });
  btnLinks.addEventListener('click', () => {
    const next = LINK_MODES[(LINK_MODES.indexOf(state.links) + 1) % LINK_MODES.length];
    state.links = next;
    saveStorage();
    syncLinksButton();
    if (state.layout) renderEdges(state.layout);
  });
  btnClose.addEventListener('click', e => closeDetails(e.detail === 0));
  emptyBtn.addEventListener('click', () => { state.widenAction?.(); });

  // Viewport panning & wheel zoom/pan
  viewEl.addEventListener('mousedown', e => { if (e.button === 1) e.preventDefault(); });
  viewEl.addEventListener('auxclick', e => { if (e.button === 1) e.preventDefault(); });
  viewEl.addEventListener('pointerdown', e => {
    const isMiddle = e.button === 1;
    const isSpace = e.button === 0 && state.spacePanning;
    const isBlank = e.button === 0 && !e.target.closest('.canvas-card, .canvas-group, .canvas-frame-head, .canvas-edge-hit, .canvas-edge-pill');
    if (!isMiddle && !isSpace && !isBlank) return;
    if (isMiddle || isSpace) e.preventDefault();
    cancelCameraAnim();
    if (isBlank) viewEl.focus({ preventScroll: true });

    const pan = {
      mode: 'pan',
      pointerId: e.pointerId,
      isSpace,
      isBlank,
      startX: e.clientX,
      startY: e.clientY,
      origTx: state.view.tx,
      origTy: state.view.ty,
      moved: false,
    };
    state.activeInteraction = pan;
    try { viewEl.setPointerCapture(e.pointerId); } catch { /* Synthetic event. */ }
    viewEl.classList.add('is-panning');
  });
  viewEl.addEventListener('pointermove', e => {
    const pan = state.activeInteraction;
    if (!pan || pan.mode !== 'pan' || e.pointerId !== pan.pointerId) return;
    const dx = e.clientX - pan.startX, dy = e.clientY - pan.startY;
    if (!pan.moved && Math.hypot(dx, dy) > 3) {
      pan.moved = true;
      if (pan.isSpace) state.spaceDidPan = true;
    }
    state.view.tx = pan.origTx + dx;
    state.view.ty = pan.origTy + dy;
    state.userMoved = true;
    applyTransform();
  });
  function endPan(e) {
    const pan = state.activeInteraction;
    if (!pan || pan.mode !== 'pan' || e.pointerId !== pan.pointerId) return;
    const blankClick = pan.isBlank && !pan.moved && !pan.isSpace;
    state.activeInteraction = null;
    viewEl.classList.remove('is-panning');
    try { if (viewEl.hasPointerCapture(e.pointerId)) viewEl.releasePointerCapture(e.pointerId); } catch { /* noop */ }
    if (blankClick && state.selectedId) closeDetails(false);
    flushPending();
  }
  viewEl.addEventListener('pointerup', endPan);
  viewEl.addEventListener('pointercancel', endPan);

  let trackpadPanUntil = 0;
  viewEl.addEventListener('wheel', e => {
    if (isTypingTarget(e.target)) return;
    e.preventDefault();
    cancelCameraAnim();
    const mult = e.deltaMode === 1 ? 28 : e.deltaMode === 2 ? 240 : 1;
    const dx = e.deltaX * mult, dy = e.deltaY * mult;
    const now = performance.now();

    if (e.ctrlKey || e.metaKey) {
      zoomAt(Math.exp(-Math.max(-80, Math.min(80, dy)) * 0.01), e.clientX, e.clientY, false);
      return;
    }
    if (e.shiftKey) {
      state.view.tx -= Math.abs(dx) > Math.abs(dy) ? dx : dy;
      state.userMoved = true;
      applyTransform();
      return;
    }
    if (Math.abs(dx) > 0.8 || now < trackpadPanUntil) {
      if (Math.abs(dx) > 0.8) trackpadPanUntil = now + 220;
      state.view.tx -= dx;
      state.view.ty -= dy;
      state.userMoved = true;
      applyTransform();
      return;
    }
    zoomAt(Math.exp(-Math.max(-180, Math.min(180, dy)) * 0.0017), e.clientX, e.clientY, false);
  }, { passive: false });

  // Keyboard shortcuts
  function clearSpacePan() {
    state.spacePanning = false;
    state.spaceDidPan = false;
    state.spaceCardKey = null;
    viewEl.classList.remove('is-space-pan');
  }

  document.addEventListener('keydown', e => {
    if (!pane.isConnected || document.querySelector('dialog[open]')) return;
    if (e.key === 'Escape') {
      if (e.target.id === 'search' || e.target.closest?.('.menu-anchor')) return;
      if (state.selectedId) {
        e.preventDefault();
        closeDetails(true);
      }
      return;
    }
    if (!pane.contains(document.activeElement) || isTypingTarget(document.activeElement)) return;

    if (e.code === 'Space' && !e.ctrlKey && !e.metaKey && !e.altKey) {
      if (['BUTTON', 'A'].includes(document.activeElement?.tagName)) return;
      e.preventDefault();
      if (!e.repeat && !state.spacePanning) {
        state.spacePanning = true;
        state.spaceDidPan = false;
        const active = document.activeElement;
        state.spaceCardKey = active?.dataset?.task || (active?.dataset?.group ? groupKey(active.dataset.group) : null);
        viewEl.classList.add('is-space-pan');
      }
      return;
    }

    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key === '+' || e.key === '=') { e.preventDefault(); zoomAt(1.22, undefined, undefined, true); }
    else if (e.key === '-') { e.preventDefault(); zoomAt(1 / 1.22, undefined, undefined, true); }
    else if (e.key === '0') { e.preventDefault(); fitAll(true, true); }
    else if (e.key === 'l' || e.key === 'L') { e.preventDefault(); focusLatest(true, true); }
  });

  document.addEventListener('keyup', e => {
    if (e.code === 'Space' && state.spacePanning) {
      const cardKey = state.spaceCardKey, didPan = state.spaceDidPan;
      clearSpacePan();
      if (!didPan && cardKey) {
        if (cardKey.startsWith('group:')) expandGroup(cardKey.slice(6), true);
        else selectTask(cardKey);
      }
    }
  });
  window.addEventListener('blur', clearSpacePan);

  // Sync ruler and defer initial framing until the viewport has real dimensions.
  if (typeof ResizeObserver === 'function') {
    new ResizeObserver(() => {
      if (!pane.isConnected || !state.layout) return;
      if (!state.userMoved && !state.hasFramed && viewEl.clientWidth > 0 && viewEl.clientHeight > 0) {
        fitInitialView(false);
      } else {
        syncTimeRuler();
      }
    }).observe(viewEl);
  }

  // Live 1-second timer for running tasks (disabled in demo mode).
  setInterval(() => {
    if (!pane.isConnected || !state.latestPayload || state.latestPayload.demo || state.activeInteraction || !state.layout) return;
    const now = Date.now();
    for (const [id, card] of state.cardEls) {
      const task = state.taskMap.get(id);
      if (task && isLive(task.state)) {
        const text = taskElapsed(task, now);
        if (card._refs.time.textContent !== text) card._refs.time.textContent = text;
      }
    }
    if (state.selectedId) {
      const task = state.taskMap.get(state.selectedId);
      const liveEl = detailsBody.querySelector('[data-live-elapsed]');
      if (task && liveEl && isLive(task.state)) liveEl.textContent = taskElapsed(task, now);
    }
  }, 1000);

  function update({ view, data, now, ready, demo = false }) {
    const payload = { view, data, now, ready, demo: Boolean(demo) };
    if (state.activeInteraction) {
      state.pendingPayload = payload;
      return;
    }
    const home = data?.home;
    const switchedSource = state.lastHome !== undefined && (home !== state.lastHome || payload.demo !== state.lastDemo);
    state.lastHome = home;
    state.lastDemo = payload.demo;
    state.latestPayload = payload;

    if (switchedSource) {
      state.userMoved = false;
      state.hasFramed = false;
      state.expanded.clear();
      closeDetails(false);
    }
    if (language() !== state.lastLang) {
      state.lastLang = language();
      state.detailFp = '';
      syncStaticLabels();
    }
    renderCanvas();
  }

  return { update };
}
