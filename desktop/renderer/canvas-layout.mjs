// The assistant's canvas: which tasks it shows and where they go. Main conversations run left to right by
// start time; subtasks sit to the right of the agent that assigned them. Plain data and geometry, no DOM.
export const CARD = { w: 240, h: 112 };
const COLUMN_GAP = 88, ROW_GAP = 18, BRANCH_GAP = 24;
const LEFT = 48, TOP = 64, STEP = CARD.w + 48, TREE_GAP_X = 48, TREE_GAP_Y = 38, PAUSE_GAP = 104, DAY_GAP = 128;
// Six or more subtasks of one agent, none with subtasks of its own, share one card that opens into a frame.
const GROUP_SIZE = 6, FRAME = { side: 16, top: 64, bottom: 16, column: 24, row: 14 };
const MINUTE = 60_000, HOUR = 60 * MINUTE, DAY = 24 * HOUR;
const LIVE = new Set(['running', 'waiting', 'delegated']);
export const isLive = state => LIVE.has(state);
export const groupKey = id => 'group:' + id;

const time = value => Date.parse(value || '') || 0;
const midnight = ms => new Date(ms).setHours(0, 0, 0, 0);
const startOf = node => time(node.calls[0].task.created_at);
const lastOf = (node, now) => LIVE.has(node.state) ? now : time(node.latest.result?.finished_at) || time(node.latest.task.created_at);

/**
 * The tasks active in the last `hours`, with the agents that assigned them even when those are older.
 * `live` keeps only running work: what runs, everything above and below it, and the task it took over.
 */
export function canvasTasks(view, messages, { hours, live = false, now }) {
  const all = new Map(), address = new Map();  // address: agent, call or outside conversation ID -> task ID
  for (const session of view.sessions) {
    if (session.external) {
      const busy = session.native?.busy === true;
      all.set(session.id, { id: session.id, session, node: null, parent: null, provider: session.provider, name: session.name,
        state: busy || session.members.some(node => LIVE.has(node.state)) ? 'running' : 'completed',
        start: Math.min(...session.members.map(startOf)), last: busy ? now : Math.max(...session.members.map(node => lastOf(node, now))) });
      if (session.target) address.set(session.target, session.id);
    }
    for (const node of session.members) {
      const parent = node === session ? null : session.members.includes(node.parent) ? node.parent.id : session.id;
      all.set(node.id, { id: node.id, session, node, parent, provider: node.provider, name: node.name, state: node.state, start: startOf(node), last: lastOf(node, now) });
      for (const id of [node.id, ...node.calls.map(call => call.id)]) address.set(id, node.id);
    }
  }
  const withParents = (ids, kept = new Set()) => {
    for (let id of ids) for (; id && !kept.has(id); id = all.get(id).parent) kept.add(id);
    return kept;
  };
  const recent = withParents([...all.values()].filter(task => task.last >= now - hours * HOUR).map(task => task.id));
  const source = task => address.get(task.node?.handoffFrom?.source.id);
  const running = [...recent].filter(id => LIVE.has(all.get(id).state));
  let shown = recent;
  if (live) {
    const below = new Set(running);
    for (const id of below) for (const kid of recent) if (all.get(kid).parent === id) below.add(kid);
    shown = withParents([...below].map(id => source(all.get(id))).filter(id => recent.has(id)), withParents(below));
  }
  const tasks = [...shown].map(id => all.get(id));
  const handoffs = tasks.map(task => ({ from: source(task), to: task.id })).filter(link => shown.has(link.from) && link.from !== link.to);
  const talks = new Map();
  for (const { message } of Object.values(messages)) {
    const from = address.get(message.from), to = address.get(message.to);
    if (message.kind === 'user_message' || !message.content || from === to || !shown.has(from) || !shown.has(to)) continue;
    const [a, b] = [from, to].sort(), key = a + '\n' + b;
    if (!talks.has(key)) talks.set(key, { a, b, messages: [] });
    talks.get(key).messages.push({ from, to, at: time(message.created_at), content: message.content });
  }
  for (const talk of talks.values()) talk.messages.sort((a, b) => a.at - b.at);
  return { tasks, total: recent.size, running: running.length, handoffs, talks: [...talks.values()] };
}

/**
 * Positions for `tasks`. `expanded` holds the agents whose grouped subtasks are open; `manual` maps a task ID or
 * group key to the { x, y } the user dragged it to. Returned positions use the same keys: an open group's key is
 * its frame, a closed group's is its card, and the members of a closed group have no position of their own.
 */
export function layoutTasks(tasks, { expanded = new Set(), manual = new Map() } = {}) {
  const children = new Map(tasks.map(task => [task.id, []])), roots = [];
  for (const task of [...tasks].sort((a, b) => a.start - b.start || (a.id < b.id ? -1 : 1))) (children.get(task.parent) || roots).push(task);

  const groups = new Map();
  for (const [parent, kids] of children) {
    const members = kids.filter(kid => !children.get(kid.id).length);
    if (members.length < GROUP_SIZE) continue;
    // Columns in time order; a pause of 20 minutes starts a new one, without spreading the group too far.
    const rows = members.length > 20 ? 5 : 4, limit = Math.ceil(members.length / rows) + 1, columns = [[]];
    members.forEach((kid, i) => {
      const column = columns.at(-1), paused = column.length >= 2 && kid.start - members[i - 1].start >= 20 * MINUTE;
      if (column.length === rows || (paused && columns.length + Math.ceil((members.length - i) / rows) <= limit)) columns.push([kid]);
      else column.push(kid);
    });
    groups.set(parent, { key: groupKey(parent), parent, members, expanded: expanded.has(parent),
      columns: columns.map((column, i) => ({ x: FRAME.side + i * (CARD.w + FRAME.column), start: column[0].start, tasks: column })) });
  }
  const groupSize = ({ expanded, columns }) => {
    if (!expanded) return CARD;
    const rows = Math.max(...columns.map(column => column.tasks.length));
    return { w: columns.at(-1).x + CARD.w + FRAME.side, h: FRAME.top + rows * (CARD.h + FRAME.row) - FRAME.row + FRAME.bottom };
  };
  const inGroup = (group, row, column) => ({ x: column.x, y: FRAME.top + row * (CARD.h + FRAME.row) });

  /** A task with everything below it, measured from the block's top left corner. */
  function block(task) {
    const group = groups.get(task.id), parts = [];
    if (group) {
      const size = groupSize(group);
      parts.push({ ...size, middle: Math.min(size.h / 2, 160), branch: true, boxes: [[group.key, { x: 0, y: 0, ...size }]], tasks: group.members });
    }
    for (const kid of children.get(task.id)) if (!group?.members.includes(kid)) parts.push(block(kid));
    if (!parts.length) return { ...CARD, middle: CARD.h / 2, branch: false, boxes: [[task.id, { x: 0, y: 0, ...CARD }]], tasks: [task] };
    const boxes = [], middles = [];
    let height = 0;
    parts.forEach((part, i) => {
      if (i) height += part.branch || parts[i - 1].branch ? BRANCH_GAP : ROW_GAP;
      for (const [key, box] of part.boxes) boxes.push([key, { ...box, x: box.x + CARD.w + COLUMN_GAP, y: box.y + height }]);
      middles.push(height + part.middle);
      height += part.h;
    });
    // Beside the middle of its subtasks, but never far down a long column.
    const y = Math.round(Math.max(0, Math.min(height - CARD.h, 2 * (CARD.h + ROW_GAP), (middles[0] + middles.at(-1) - CARD.h) / 2)));
    return { w: CARD.w + COLUMN_GAP + Math.max(...parts.map(part => part.w)), h: height, middle: y + CARD.h / 2, branch: true,
      boxes: [[task.id, { x: 0, y, ...CARD }], ...boxes], tasks: [task, ...parts.flatMap(part => part.tasks)] };
  }

  // Conversations that start close together share a column; quiet hours and skipped days are compressed.
  const span = roots.length ? (roots.at(-1).start - roots[0].start) / HOUR : 0;
  const [together, pause] = span > 240 ? [60, 360] : span > 96 ? [30, 240] : span > 36 ? [15, 180] : [8, 120];
  const trees = [], slots = [], days = [], gaps = [], placed = [], automatic = [];
  let slot = null, right = LEFT;
  for (const root of roots) {
    const { w, h, boxes, tasks: members } = block(root), day = midnight(root.start);
    if (!slot || slot.day !== day || root.start - slot.start > together * MINUTE) {
      let x = LEFT;
      if (slot && slot.day !== day) {
        x = Math.max(slot.x + STEP, right + DAY_GAP);
        const edge = Math.round((right + x) / 2), skipped = Math.round((day - slot.day) / DAY) - 1;
        days.at(-1).right = edge;
        if (skipped > 0) gaps.push({ x: edge, days: skipped });
        days.push({ start: day, left: edge, right: edge });
      } else if (slot) {
        const minutes = (root.start - slot.start) / MINUTE;
        x = slot.x + STEP + Math.min(180, Math.round(Math.log1p(Math.max(0, minutes - 10) / 20) * 52));
        if (minutes >= pause) {
          x = Math.max(x, right + PAUSE_GAP);
          gaps.push({ x: Math.round((right + x) / 2), minutes });
        }
      } else days.push({ start: day, left: LEFT - 24, right: LEFT });
      slots.push(slot = { start: root.start, day, x, live: false });
    }
    const beside = placed.filter(box => slot.x < box.x + box.w + TREE_GAP_X && slot.x + w + TREE_GAP_X > box.x);
    const y = [TOP, ...beside.map(box => box.y + box.h + TREE_GAP_Y)].sort((a, b) => a - b)
      .find(y => !beside.some(box => y < box.y + box.h + TREE_GAP_Y && y + h + TREE_GAP_Y > box.y));
    placed.push({ x: slot.x, y, w, h });
    for (const [key, box] of boxes) automatic.push([key, { ...box, x: box.x + slot.x, y: box.y + y }]);
    const live = members.some(task => LIVE.has(task.state));
    slot.live ||= live;
    trees.push({ root: root.id, day, live, last: Math.max(...members.map(task => task.last)), keys: boxes.map(([key]) => key) });
    right = Math.max(right, slot.x + w);
    days.at(-1).right = right + 36;
  }

  // Dragged cards stay where the user put them; the others step down when one is in the way.
  const positions = new Map();
  const moved = (key, box) => { const { x, y } = manual.get(key) || box; return { ...box, x, y }; };
  const blocked = box => [...positions.values()].some(other => box.x < other.x + other.w + 14 && box.x + box.w + 14 > other.x && box.y < other.y + other.h + 14 && box.y + box.h + 14 > other.y);
  for (const [key, box] of automatic) if (manual.has(key)) positions.set(key, moved(key, box));
  for (const [key, box] of automatic) if (!manual.has(key)) {
    while (blocked(box)) box.y += CARD.h + ROW_GAP;
    positions.set(key, box);
  }
  const shown = new Map(tasks.map(task => [task.id, task.id]));  // task ID -> the key that stands for it on the canvas
  const edges = [], byId = new Map(tasks.map(task => [task.id, task])), attached = new Set();
  for (const group of groups.values()) {
    const frame = positions.get(group.key), parent = byId.get(group.parent);
    edges.push({ from: group.parent, to: group.key, cross: group.members.some(task => task.provider !== parent.provider) });
    for (const column of group.columns) column.tasks.forEach((task, row) => {
      if (!group.expanded) { shown.set(task.id, group.key); return; }
      const offset = inGroup(group, row, column);
      positions.set(task.id, moved(task.id, { x: frame.x + offset.x, y: frame.y + offset.y, ...CARD }));
      if (manual.has(task.id)) edges.push({ from: group.parent, to: task.id, cross: task.provider !== parent.provider });
      else attached.add(task.id);
    });
  }
  for (const [parent, kids] of children) for (const kid of kids) if (!groups.get(parent)?.members.includes(kid)) {
    edges.push({ from: parent, to: kid.id, cross: kid.provider !== byId.get(parent).provider });
  }
  const branch = id => [id, ...(groups.has(id) ? [groups.get(id).key] : []), ...children.get(id).flatMap(kid => positions.has(kid.id) ? branch(kid.id) : [])];
  /**
   * Dragging `key`: the positions that move with it (`whole`: everything below it too), and the ones that then
   * remember a place of their own. Cards still inside an open group follow its frame instead.
   */
  const drag = (key, whole = false) => {
    const group = [...groups.values()].find(group => group.key === key);
    const move = group ? [key, ...(group.expanded ? group.members.map(task => task.id) : [])] : whole ? branch(key) : [key];
    return { move, keep: move.filter(id => id === key || !attached.has(id)) };
  };
  return { positions, groups, children, shown, edges, trees, slots, days, gaps, drag };
}

/** The box around these positions, or null without any. */
export function boundsOf(boxes) {
  const list = [...boxes];
  if (!list.length) return null;
  const x = Math.min(...list.map(box => box.x)), y = Math.min(...list.map(box => box.y));
  return { x, y, w: Math.max(...list.map(box => box.x + box.w)) - x, h: Math.max(...list.map(box => box.y + box.h)) - y };
}

const round = value => Math.round(value * 10) / 10;
const point = (x, y) => `${round(x)} ${round(y)}`;
/** From an agent's right edge to a subtask's left edge; around the cards when the subtask was dragged to the left. */
export function assignmentPath(from, to) {
  const x1 = from.x + from.w, y1 = from.y + from.h / 2, x2 = to.x, y2 = to.y + Math.min(to.h / 2, 160);
  if (x2 - x1 >= 24) {
    const bend = Math.max(36, Math.min(160, (x2 - x1) * .46));
    return `M${point(x1, y1)}C${point(x1 + bend, y1)} ${point(x2 - bend, y2)} ${point(x2, y2)}`;
  }
  const between = to.y >= from.y + from.h + 22 ? (from.y + from.h + to.y) / 2 : from.y >= to.y + to.h + 22 ? (to.y + to.h + from.y) / 2 : Math.min(from.y, to.y) - 32;
  // Where the line leaves and arrives: past the other card when that one is in the way.
  const crosses = (card, x, a, b) => x > card.x - 18 && x < card.x + card.w + 18 && Math.min(a, b) < card.y + card.h && Math.max(a, b) > card.y;
  const out = crosses(to, x1 + 28, y1, between) ? to.x + to.w + 26 : x1 + 28;
  const back = crosses(from, x2 - 28, between, y2) ? from.x - 26 : x2 - 28;
  const points = [[x1, y1], [out, y1], [out, between], [back, between], [back, y2], [x2, y2]];
  let path = `M${point(x1, y1)}`;
  for (let i = 1; i < points.length - 1; i++) {
    const [[ax, ay], [bx, by], [cx, cy]] = points.slice(i - 1, i + 2), before = Math.hypot(bx - ax, by - ay), after = Math.hypot(cx - bx, cy - by);
    const r = Math.min(14, before / 2, after / 2);
    path += r < 1 ? `L${point(bx, by)}` : `L${point(bx - (bx - ax) / before * r, by - (by - ay) / before * r)}Q${point(bx, by)} ${point(bx + (cx - bx) / after * r, by + (cy - by) / after * r)}`;
  }
  return path + `L${point(x2, y2)}`;
}
/**
 * Between two cards that did not assign each other (a handoff, or messages): from their facing sides, or for
 * cards of one column around its right side, clear of the cards between them.
 */
export function linkPath(a, b) {
  if (a.x < b.x + b.w && b.x < a.x + a.w) {
    const [x1, y1, x2, y2] = [a.x + a.w, a.y + a.h / 2, b.x + b.w, b.y + b.h / 2], x = Math.max(x1, x2) + 56;
    return { path: `M${point(x1, y1)}C${point(x, y1)} ${point(x, y2)} ${point(x2, y2)}`, middle: { x: (x1 + x2 + 6 * x) / 8, y: (y1 + y2) / 2 } };
  }
  const dx = b.x + b.w / 2 - a.x - a.w / 2, dy = b.y + b.h / 2 - a.y - a.h / 2, flat = Math.abs(dx) >= Math.abs(dy);
  const side = flat ? Math.sign(dx) || 1 : Math.sign(dy) || 1;
  const start = flat ? [side > 0 ? a.x + a.w : a.x, a.y + a.h / 2] : [a.x + a.w / 2, side > 0 ? a.y + a.h : a.y];
  const end = flat ? [side > 0 ? b.x : b.x + b.w, b.y + b.h / 2] : [b.x + b.w / 2, side > 0 ? b.y : b.y + b.h];
  const bend = side * Math.max(32, Math.min(140, Math.abs(flat ? end[0] - start[0] : end[1] - start[1]) * .45));
  const c1 = flat ? [start[0] + bend, start[1]] : [start[0], start[1] + bend], c2 = flat ? [end[0] - bend, end[1]] : [end[0], end[1] - bend];
  const middle = i => .125 * start[i] + .375 * c1[i] + .375 * c2[i] + .125 * end[i];
  return { path: `M${point(...start)}C${point(...c1)} ${point(...c2)} ${point(...end)}`, middle: { x: middle(0), y: middle(1) } };
}
