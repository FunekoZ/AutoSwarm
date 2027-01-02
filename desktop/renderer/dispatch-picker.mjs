import { icon } from './icons.mjs';
import { t } from './i18n.mjs';
import { escape as h } from './personal.mjs';

const natural = new Intl.Collator('en', { numeric:true, sensitivity:'base' });
const fold = value => (value || '').toLowerCase();
const NO_EFFORT = new Set(['cursor', 'jiuwen']);
const effortOnly = /^(?:none|minimal|low|medium|high|xhigh|max)(?:[-_.:](?:fast|thinking))?$/i;

// Suggest a literal fragment of a listed ID. Drop version numbers and a
// provider prefix, keeping compound names intact. Never synthesize a model ID.
function parts(tool, id) {
  const effort = tool === 'agy' && id.match(/-(minimal|low|medium|high|xhigh|max)$/i)?.[1];
  const base = effort ? id.slice(0,-effort.length-1) : id;
  const stem = base.replace(/[-_.:]v?\d+(?:[.-]\d+)*$/i,'');
  const tail = stem.replace(/^[a-z]+[-_.:/](?:v?\d+(?:\.\d+)*[-_.:/])?/i,'');
  const family = tool === 'claude' ? id : (/[a-z]/i.test(tail) && !effortOnly.test(tail)) ? tail : stem || base;
  return { family, effort };
}

export function choices(catalog, tool, kind, field, name = '', effort = '') {
  const family = kind === 'family';
  if (field === 'effort' && (NO_EFFORT.has(tool) || (tool === 'agy' && !family))) return [];
  const entries = new Map(), strengths = new Set();
  const needle = fold(name.trim());
  const globalEfforts = Array.isArray(catalog?.efforts) ? catalog.efforts : [];
  for (const model of catalog?.models || []) {
    const {id, label} = model;
    const pieces = parts(tool,id);
    if (field === 'effort') {
      if (needle && !(family ? fold(id).includes(needle) : fold(id)===needle)) continue;
      if (pieces.effort) strengths.add(pieces.effort);
      for (const value of model.efforts || []) strengths.add(value);
      continue;
    }
    // Dispatch matches an agy family together with a final effort token.
    // Models without that token are still available under the exact ID mode.
    if (tool==='agy' && family && !pieces.effort) continue;
    const value = family ? pieces.family : id;
    const key = fold(value);
    const hint = value !== id ? id : (label && label!==id ? label : '');
    const supported = pieces.effort ? [pieces.effort] : (model.efforts?.length ? model.efforts : globalEfforts);
    const sameEffort = !effort || !supported?.length || supported.some(level=>fold(level)===fold(effort));
    const prior = entries.get(key);
    if (!prior || (prior.sameEffort !== sameEffort ? sameEffort : natural.compare(id, prior.id)>0)) {
      entries.set(key,{value, hint, id, sameEffort});
    }
  }
  if (field === 'effort') {
    const available = strengths.size ? [...strengths] : globalEfforts;
    return available.map(value=>({value}));
  }
  return [...entries.values()];
}

export function combo(key, value, placeholder, attrs='') {
  return `<span class="dp-combo"><input data-key="${key}" role="combobox" aria-expanded="false"
    aria-autocomplete="list" value="${h(value)}" autocomplete="off" spellcheck="false"
    placeholder="${h(placeholder)}" ${attrs}>${icon('down')}</span>`;
}

export function bindModelPicker(root, read) {
  const catalogs = new Map(), loading = new Map();
  const menu = document.createElement('div');
  menu.className='dp-choices';
  menu.id='dp-choices';
  menu.setAttribute('role','listbox');
  menu.setAttribute('popover','manual');
  let field, items, active, query, pending;
  const input = 'input[role="combobox"][data-key]';

  function close() {
    if (!field) return;
    field.setAttribute('aria-expanded','false');
    field.removeAttribute('aria-controls');
    field.removeAttribute('aria-activedescendant');
    field=null;
    menu.remove();
  }
  function position() {
    const box=field.getBoundingClientRect();
    const above=box.top, below=innerHeight-box.bottom;
    const up=below<296 && above>below;
    const width=Math.min(innerWidth-24,Math.max(box.width,field.dataset.key==='effort'?150:320));
    Object.assign(menu.style,{
      left: Math.max(12, Math.min(box.left,innerWidth-width-12))+'px',
      width: width+'px', maxHeight:Math.min(280,(up?above:below)-16)+'px',
      top:up?'auto':(box.bottom+5)+'px', bottom:up?(innerHeight-box.top+5)+'px':'auto'
    });
  }
  function highlight(index) {
    active=index;
    const option=menu.children[index];
    menu.querySelector('.active')?.classList.remove('active');
    if (!option) { field.removeAttribute('aria-activedescendant'); return; }
    option.classList.add('active');
    field.setAttribute('aria-activedescendant',option.id);
    option.scrollIntoView({block:'nearest'});
  }
  function render() {
    const row=field.closest('.dp-model');
    const tool=row.querySelector('[data-key=tool]').value;
    const kind=row.querySelector('[data-key=kind]')?.value;
    const effortField=row.querySelector('[data-key=effort]');
    const current=field.value;
    const catalog=catalogs.get(tool);
    const isEffort=field.dataset.key==='effort';
    const list=choices(catalog || {models:[]},tool,kind,field.dataset.key,
      row.querySelector('[data-key=name]')?.value || '', effortField && !effortField.disabled ? effortField.value : '');
    items=list.filter(item=>fold(item.value).includes(query) || fold(item.hint).includes(query));
    const status=pending?t(isEffort?'正在读取可用强度…':'正在读取可用型号…'):list.length?t('未找到匹配项，可直接输入'):t(isEffort?'未读取到强度候选，可直接输入':'未读取到型号，可直接输入');
    menu.innerHTML=items.length ? items.map(({value,hint,sameEffort},i)=>`<div role="option" id="dp-choice-${i}" data-choice="${i}"
      aria-selected="${fold(value)===fold(current)}"><span>${h(value)}${hint?`<small>${h(hint)}</small>`:''}${sameEffort===false?`<small>${t('请选择可用强度')}</small>`:''}</span>
      ${fold(value)===fold(current)?icon('check'):''}</div>`).join('') : `<div class="dp-empty" role="status">${status}</div>`;
    position();
    menu.scrollTop=0;
    highlight(-1);
  }
  function open(el, filter=false) {
    if (el.disabled || el.closest('fieldset:disabled')) return;
    const tool=el.closest('.dp-model').querySelector('[data-key=tool]').value;
    query=filter?fold(el.value.trim()):'';
    if (field===el) { render(); return; }
    close();
    field=el;
    el.setAttribute('aria-controls',menu.id);
    el.setAttribute('aria-expanded','true');
    menu.setAttribute('aria-label',el.labels[0].textContent.trim());
    root.append(menu);
    menu.showPopover();
    pending=tool!=='lead' && !catalogs.has(tool);
    render();
    if (!pending) return;
    if (!loading.has(tool)) {
      const request=read(tool).catch(()=>null);
      loading.set(tool,request);
      request.then(result=>{
        if (loading.get(tool)!==request) return;
        loading.delete(tool);
        if (result?.models?.length || result?.efforts?.length) catalogs.set(tool,result);
        if (field?.closest('.dp-model').querySelector('[data-key=tool]').value===tool) {
          pending=false;
          render();
        }
      });
    }
  }
  function pick(index) {
    const el=field, picked=items[index];
    if (!el || !picked) return;
    close();
    el.value=picked.value;
    el.dispatchEvent(new Event('input',{bubbles:true}));
    el.focus({preventScroll:true});
    if (picked.sameEffort===false) {
      const effort=el.closest('.dp-model').querySelector('[data-key=effort]');
      if (effort && !effort.disabled) {
        effort.focus({preventScroll:true});
        open(effort);
      }
    }
  }
  menu.addEventListener('mousedown',e=>e.preventDefault());
  menu.addEventListener('click',e=>{
    const item=e.target.closest('[data-choice]');
    if (item) pick(Number(item.dataset.choice));
  });
  root.addEventListener('click',e=>{
    if (!e.target.matches(input)) return;
    if (field===e.target && !query) {close(); return;}
    open(e.target);
    e.target.select();
  });
  root.addEventListener('input',e=>{
    if (e.target.matches(input) && (field===e.target || e.isTrusted)) open(e.target,true);
  });
  root.addEventListener('focusout',e=>{if(e.target===field)close();});
  root.addEventListener('keydown',e=>{
    if (!e.target.matches(input) || e.isComposing) return;
    if (e.key==='ArrowDown' || e.key==='ArrowUp') {
      e.preventDefault(); e.stopPropagation();
      if (!field) open(e.target);
      if (items.length) highlight(e.key==='ArrowDown'?(active+1)%items.length:active<=0?items.length-1:active-1);
    } else if (field && (e.key==='Escape' || e.key==='Enter')) {
      e.preventDefault(); e.stopPropagation();
      if (e.key==='Enter' && active>=0) pick(active);
      else close();
    }
  });
  // A narrow window may scroll the row into view just after the click.
  root.addEventListener('scroll',e=>{
    if (!field || !e.target.classList.contains('dp-scroll')) return;
    const box=field.getBoundingClientRect(), viewport=e.target.getBoundingClientRect();
    if (box.bottom<=viewport.top || box.top>=viewport.bottom) close();
    else position();
  },true);
  window.addEventListener('resize',close);
  return { close, reset(){close();catalogs.clear();loading.clear();} };
}
