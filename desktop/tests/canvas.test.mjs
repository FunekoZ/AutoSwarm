import test from 'node:test';
import assert from 'node:assert/strict';
import { createDemo } from '../electron/sample.mjs';
import { project } from '../renderer/model.mjs';
import { CARD, assignmentPath, boundsOf, canvasTasks, groupKey, layoutTasks, linkPath } from '../renderer/canvas-layout.mjs';

const now = Date.parse('2026-11-07T12:00:00Z'), ago = hours => new Date(now - hours * 3_600_000).toISOString();
/** Records with a human controller; each row is [id, owner, hours since start, state]. */
function records(rows) {
  const data = { agents: {}, calls: {}, requests: {}, messages: {}, desk: { controller_id: 'main' } };
  for (const [id, owner, hours, state = 'completed', provider = 'codex'] of rows) {
    data.agents[id] = { agent_id: id, call_id: id, owner_id: owner };
    data.calls[id] = { id, agent_id: id, state, task: { controller_id: owner, provider, prompt: 'Task ' + id, created_at: ago(hours) },
      result: state === 'completed' ? { outcome: state, finished_at: ago(hours - .1) } : null };
  }
  return data;
}
const tasksOf = (data, options = {}) => canvasTasks(project(data), data.messages, { hours: 24, now, ...options });
const ids = ({ tasks }) => tasks.map(task => task.id).sort();
const overlaps = positions => {
  const boxes = [...positions];
  return boxes.flatMap(([a, p], i) => boxes.slice(i + 1).filter(([, q]) => p.x < q.x + q.w && p.x + p.w > q.x && p.y < q.y + q.h && p.y + p.h > q.y).map(([b]) => [a, b]));
};
const crowd = [['lead', 'main', 5, 'running'], ...Array.from({ length: 7 }, (_, i) => [`kid${i}`, 'lead', 4 - i / 10])];

test('the time range keeps what was active in it, with older agents that assigned it', () => {
  const data = records([['old', 'main', 100], ['lead', 'main', 60, 'completed'], ['kid', 'lead', 2], ['stale', 'lead', 59], ['fresh', 'main', 1]]);
  const day = tasksOf(data);
  assert.deepEqual(ids(day), ['fresh', 'kid', 'lead']);
  assert.equal(day.total, 3);
  assert.deepEqual(ids(tasksOf(data, { hours: 168 })), ['fresh', 'kid', 'lead', 'old', 'stale']);
});

test('running only keeps the agents above and below running work', () => {
  const data = records([['lead', 'main', 3], ['busy', 'lead', 2, 'running'], ['below', 'busy', 1], ['beside', 'lead', 1], ['other', 'main', 1]]);
  const shown = tasksOf(data, { live: true });
  assert.deepEqual(ids(shown), ['below', 'busy', 'lead']);
  assert.deepEqual([shown.total, shown.running], [5, 1]);
});

test('conversations run left to right by start, subtasks beside their agent, without overlaps', () => {
  const data = records([['c', 'main', 1], ['a', 'main', 20], ['b', 'main', 9], ['a1', 'a', 19.5], ['a2', 'a', 19.4], ['a11', 'a1', 19.2], ['b1', 'b', 8]]);
  const { positions, edges, days, gaps } = layoutTasks(tasksOf(data).tasks);
  const x = id => positions.get(id).x;
  assert.ok(x('a') < x('b') && x('b') < x('c'));
  assert.ok(x('a') < x('a1') && x('a1') === x('a2') && x('a1') < x('a11'));
  assert.ok(positions.get('a1').y < positions.get('a2').y);
  assert.deepEqual(overlaps(positions), []);
  assert.deepEqual(edges.map(edge => edge.from + '>' + edge.to).sort(), ['a1>a11', 'a>a1', 'a>a2', 'b>b1']);
  assert.ok(days.every((day, i) => !i || day.left === days[i - 1].right));
  assert.ok(gaps.length > 0, 'the quiet hours between conversations are marked');
});

test('conversations that start together stack in one column', () => {
  const { positions, slots } = layoutTasks(tasksOf(records([['a', 'main', 2], ['b', 'main', 1.95], ['b1', 'b', 1.9]])).tasks);
  assert.equal(slots.length, 1);
  assert.equal(positions.get('a').x, positions.get('b').x);
  assert.deepEqual(overlaps(positions), []);
});

test('many subtasks of one agent share a card that opens into a frame', () => {
  const { tasks } = tasksOf(records(crowd)), key = groupKey('lead');
  const closed = layoutTasks(tasks);
  assert.deepEqual([...closed.positions.keys()].sort(), [key, 'lead']);
  assert.equal(closed.shown.get('kid3'), key);
  const open = layoutTasks(tasks, { expanded: new Set(['lead']) }), frame = open.positions.get(key);
  assert.equal(open.positions.size, 9);
  for (let i = 0; i < 7; i++) {
    const box = open.positions.get(`kid${i}`);
    assert.ok(box.x > frame.x && box.y > frame.y && box.x + box.w < frame.x + frame.w && box.y + box.h < frame.y + frame.h);
  }
  const cards = [...open.positions].filter(([id]) => id !== key);
  assert.deepEqual(overlaps(cards), []);
  assert.equal(open.groups.get('lead').columns.flatMap(column => column.tasks).map(task => task.id).join(), 'kid0,kid1,kid2,kid3,kid4,kid5,kid6');
});

test('dragged cards keep their place, others step aside, and clearing the places restores the order', () => {
  const { tasks } = tasksOf(records([['a', 'main', 9], ['a1', 'a', 8], ['b', 'main', 2]])), auto = layoutTasks(tasks);
  const spot = { x: auto.positions.get('b').x + 20, y: auto.positions.get('b').y + 10 };
  const moved = layoutTasks(tasks, { manual: new Map([['a1', spot]]) });
  assert.deepEqual(moved.positions.get('a1'), { ...spot, ...CARD });
  assert.deepEqual(moved.positions.get('a'), auto.positions.get('a'));
  assert.ok(moved.positions.get('b').y >= spot.y + CARD.h);
  assert.deepEqual(layoutTasks(tasks).positions, auto.positions);
});

test('a group moves as a whole; a card pulled out of it keeps its own place', () => {
  const { tasks } = tasksOf(records(crowd)), key = groupKey('lead'), expanded = new Set(['lead']);
  const open = layoutTasks(tasks, { expanded });
  assert.deepEqual(open.drag('kid1'), { move: ['kid1'], keep: ['kid1'] });
  assert.deepEqual(open.drag('lead', true), { move: ['lead', key, ...Array.from({ length: 7 }, (_, i) => `kid${i}`)], keep: ['lead', key] });
  const moved = layoutTasks(tasks, { expanded, manual: new Map([[key, { x: 900, y: 500 }], ['kid1', { x: 0, y: 900 }]]) });
  const [from, to] = [open, moved].map(({ positions }) => positions.get('kid0').x - positions.get(key).x);
  assert.equal(from, to);
  assert.equal(moved.positions.get('kid1').y, 900);
  assert.deepEqual(moved.drag(key).keep, [key, 'kid1']);
  assert.ok(moved.edges.some(edge => edge.from === 'lead' && edge.to === 'kid1'));
  assert.deepEqual(layoutTasks(tasks, { manual: new Map([[key, { x: 900, y: 500 }]]) }).positions.get(key), { x: 900, y: 500, ...CARD });
});

test('the demo shows outside conversations, handoffs and messages, but not the assistant itself', () => {
  const data = createDemo({ showcase: true }), view = project(data);
  const { tasks, handoffs, talks } = canvasTasks(view, data.messages, { hours: 24, now: Date.parse(data.observed_at) });
  const outside = tasks.find(task => !task.node);
  assert.equal(outside.name, '调研 Terminal 轨迹数据覆盖');
  assert.deepEqual(tasks.filter(task => task.parent === outside.id).map(task => task.id).sort(), ['call_10', 'call_11']);
  assert.ok(!tasks.some(task => task.id === 'call_meta'));
  assert.ok(tasks.filter(task => ['call_01', 'call_08', 'call_09'].includes(task.id)).every(task => task.parent === null));
  assert.deepEqual(handoffs, [{ from: 'call_design', to: 'call_resume' }]);
  assert.deepEqual(talks.map(talk => [talk.a, talk.b, talk.messages.length]), [['call_01', 'call_05', 1], ['call_02', 'call_03', 2]]);
  assert.deepEqual(overlaps(layoutTasks(tasks).positions), []);
});

test('lines start and end at the cards, also when a subtask was dragged to the left', () => {
  const at = (x, y) => ({ x, y, ...CARD }), numbers = path => path.match(/-?[\d.]+/g).map(Number);
  for (const to of [at(400, 0), at(-500, 20), at(40, 300), at(40, -300)]) {
    const path = numbers(assignmentPath(at(0, 0), to));
    assert.deepEqual(path.slice(0, 2), [CARD.w, CARD.h / 2]);
    assert.deepEqual(path.slice(-2), [to.x, to.y + CARD.h / 2]);
  }
  assert.deepEqual(numbers(linkPath(at(0, 0), at(400, 0)).path).slice(0, 2), [CARD.w, CARD.h / 2]);
  const beside = linkPath(at(0, 0), at(0, 300));
  assert.deepEqual(numbers(beside.path).slice(0, 2), [CARD.w, CARD.h / 2]);
  assert.ok(beside.middle.x > CARD.w, 'a link within a column passes beside the cards between its ends');
  assert.deepEqual(boundsOf([at(0, 0), at(300, 50)]), { x: 0, y: 0, w: 540, h: 162 });
  assert.equal(boundsOf([]), null);
});
