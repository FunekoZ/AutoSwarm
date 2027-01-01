import { icon } from './icons.mjs';
import { t } from './i18n.mjs';

export function grip(kind, disabled=false) {
  const label = t(kind === 'role' ? '拖动角色排序，或使用方向键' : '拖动模型排序，或使用方向键');
  return `<button type="button" class="dp-grip" data-sort="${kind}" draggable="${!disabled}" title="${label}"
    aria-label="${label}" aria-keyshortcuts="ArrowUp ArrowDown ArrowLeft ArrowRight" ${disabled?'disabled':''}>${icon('grip')}</button>`;
}

// Both lists use the drop target's final index. A model moves into the target
// priority slot, so a reorder changes the actual dispatch preference.
export function moveRow(roles, selected, kind, from, to) {
  const items = kind === 'role' ? roles : selected.models;
  if (!items[from] || !items[to] || from === to) return false;
  const ranks = kind === 'model' && items.map(row => row.priority);
  items.splice(to, 0, items.splice(from, 1)[0]);
  if (ranks) items.forEach((row,i)=>{
    if (ranks[i] === undefined) delete row.priority;
    else row.priority = ranks[i];
  });
  return true;
}

export function bindOrdering(root, move) {
  let origin, target;
  const clear = () => {
    origin?.classList.remove('dp-dragging');
    target?.classList.remove('dp-before','dp-after');
    origin = target = null;
  };
  const index = row => Number(row.dataset.index);
  root.addEventListener('dragstart', event => {
    const handle = event.target.closest('[data-sort]');
    if (!handle || handle.disabled || handle.closest('fieldset:disabled')) return;
    origin = handle.closest('[data-index]');
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('text/plain','');
    origin.classList.add('dp-dragging');
  });
  root.addEventListener('dragover', event => {
    if (!origin) return;
    event.preventDefault();
    const row = event.target.closest('[data-index]');
    target?.classList.remove('dp-before','dp-after');
    target = row && row.parentElement === origin.parentElement && row !== origin ? row : null;
    event.dataTransfer.dropEffect = target ? 'move' : 'none';
    if (target) target.classList.add(index(target)<index(origin)?'dp-before':'dp-after');
  });
  root.addEventListener('drop', event => {
    if (!origin) return;
    event.preventDefault();
    const row = event.target.closest('[data-index]');
    const kind = origin.querySelector('[data-sort]').dataset.sort;
    const from = index(origin), to = row && row === target ? index(row) : from;
    clear();
    if (from !== to) move(kind,from,to);
  });
  root.addEventListener('dragend',clear);
  root.addEventListener('keydown', event => {
    const handle = event.target.closest('[data-sort]');
    const step = {ArrowUp:-1,ArrowLeft:-1,ArrowDown:1,ArrowRight:1}[event.key];
    if (!handle || !step) return;
    event.preventDefault(); event.stopPropagation();
    const from = index(handle.closest('[data-index]'));
    move(handle.dataset.sort,from,from+step);
  });
  return clear;
}
