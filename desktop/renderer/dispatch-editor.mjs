import { t, language } from './i18n.mjs';
import { bindOrdering, grip, moveRow } from './dispatch-order.mjs';
import { bindModelPicker, combo } from './dispatch-picker.mjs';
import { icon } from './icons.mjs';
import { escape as h, pools, tools, reason } from './personal.mjs';

const tabs = { roles:'角色与模型', ask:'先问我', preview:'派发预览' };
const LEGACY_FAMILY_TOOLS = new Set(['codex', 'agy', 'claude']);
const NO_EFFORT_TOOLS = new Set(['cursor', 'jiuwen']);
const LIMIT_FIELDS = [['stop_5h','5 小时'], ['stop_weekly','每周'], ['stop_monthly','每月']];
const options = (items, chosen) => Object.entries(items).map(([key, label])=>
  `<option value="${h(key)}" ${key === chosen?'selected':''}>${h(label)}</option>`).join('');
const candidates = role => role.models.map((row,i) => ({...row,priority:row.priority ?? (role.pick === 'spare' ? 1 : i+1)}));
const title = role => h(role.name || t('未命名角色'));

export function nextPriority(role) {
  return Math.max(0, ...candidates(role).map(row => row.priority)) + 1;
}

export function removeCandidate(role, at) {
  if (!role.models[at] || (role.id === 'lead' && role.models.length === 1)) return false;
  role.models.splice(at, 1);
  if (!role.models.length) role.enabled = false;
  return true;
}

export function findEnabledWithoutModels(roles) {
  return roles.findIndex(role => role.enabled !== false && role.models.length === 0);
}

export function effortDisabled(tool, kind) {
  return NO_EFFORT_TOOLS.has(tool) || (tool === 'agy' && kind === 'model');
}

export function applyModelField(row, key, raw) {
  if (key === 'tool') {
    row.tool = raw;
    delete row.model;
    delete row.family;
    delete row.effort;
    if (row.tool !== 'lead') {
      if (LEGACY_FAMILY_TOOLS.has(row.tool)) row.family = '';
      else row.model = '';
    }
    if (row.tool === 'agy') row.effort = 'high';
  } else if (key === 'kind') {
    const next = raw;
    const name = row.model ?? row.family ?? '';
    delete row.model;
    delete row.family;
    row[next] = name;
    if (effortDisabled(row.tool, next)) delete row.effort;
    else if (row.tool === 'agy' && next === 'family' && !row.effort) row.effort = 'high';
  } else if (key === 'priority') {
    row.priority = raw === '' ? null : Number(raw);
  } else if (key === 'effort') {
    if (effortDisabled(row.tool, Object.hasOwn(row, 'model') ? 'model' : 'family')) delete row.effort;
    else if (raw.trim()) row.effort = raw.trim();
    else delete row.effort;
  } else if (key === 'name') {
    const kind = Object.hasOwn(row, 'model') ? 'model' : 'family';
    row[kind] = raw.trim();
    if (effortDisabled(row.tool, kind)) delete row.effort;
  }
}

export function resetLimitsDefaults(limits, defaultLimits) {
  for (const [pool, values] of Object.entries(limits)) {
    const fallback = defaultLimits?.[pool];
    for (const [key] of LIMIT_FIELDS) {
      if (Object.hasOwn(values, key)) values[key] = fallback?.[key] ?? 1;
    }
  }
}

function roleMenu(roles, selected, editable) {
  const add = editable ? `<button class="small-button" data-edit="add-role">${icon('plus')}${t('新增角色')}</button>` : '';
  return add + roles.map((role, i) => {
    const label = role.id === 'lead' ? t('主智能体必须启用') : t('启用角色 {name}',{name:title(role)});
    const on = role.enabled !== false;
    const check = editable ? `<input type="checkbox" data-enabled title="${label}" aria-label="${label}" ${on?'checked':''} ${role.id==='lead'?'disabled':''}>` : '';
    return `<div class="dp-role-row" data-index="${i}" data-on="${on}">
      ${editable ? grip('role', roles.length<2) : ''}${check}
      <button data-role="${i}" aria-pressed="${i===selected}">${title(role)}</button>
    </div>`;
  }).join('');
}

export function models(role, settings) {
  const available = {
    lead: t('与主智能体相同'),
    ...Object.fromEntries(Object.keys(tools).filter(key => Object.hasOwn(settings.tools, key)).map(key => [key, tools[key]]))
  };
  const rows = candidates(role);
  const keepOne = role.id === 'lead' && rows.length < 2;
  const emptyHint = role.enabled === false
    ? t('添加候选模型后，勾选此角色即可启用。')
    : t('请添加候选模型，或取消勾选此角色。');
  const list = rows.length ? rows.map((row,i)=>{
        const type = Object.hasOwn(row,'model') ? 'model' : 'family', local = row.tool === 'lead';
        const alias = row.tool === 'claude';
        const inModel = (row.tool === 'agy' && type === 'model') || row.tool === 'cursor';
        const noEffort = effortDisabled(row.tool, type);
        const placeholder = type === 'model' ? t('输入完整型号') : alias ? t('输入别名') : t('输入系列名');
        const effortPlaceholder = inModel ? t('由型号决定') : row.tool === 'jiuwen' ? t('无强度') : t('默认');
        const effortAttrs = noEffort ? 'disabled' : row.tool === 'agy' ? 'required' : '';
        const kindOptions = { family: alias ? t('系列别名') : t('系列最新版'), model: t('指定型号') };
        const nameInput = combo('name', row[type], placeholder, 'required');
        const effortInput = (local || noEffort)
          ? `<input data-key="effort" value="${h(row.effort)}" autocomplete="off" spellcheck="false" placeholder="${h(effortPlaceholder)}" ${effortAttrs}>`
          : combo('effort', row.effort, effortPlaceholder, effortAttrs);
        return `<div class="dp-model" data-index="${i}">
          ${grip('model',rows.length<2)}
          <label>${t('优先级')}<input type="number" data-key="priority" value="${row.priority}" min="1" step="1" required></label>
          <label>${t('平台')}<select data-key="tool">${options({...available,[row.tool]:available[row.tool] || row.tool},row.tool)}</select></label>
          ${local ? `<span class="dp-local">${t('使用主智能体所在工具')}</span>` :
            `<label>${t('匹配方式')}<select data-key="kind">${options(kindOptions,type)}</select></label>
            <label>${type === 'model' ? t('完整型号') : alias ? t('模型别名') : t('模型系列')}${nameInput}</label>`}
          <label>${t('强度')}${effortInput}</label>
          <button data-edit="remove" class="icon-button" aria-label="${t('移除候选')}" ${keepOne?'disabled':''}>${icon('trash')}</button>
        </div>`;
      }).join('') : `<p class="dp-empty-candidates${role.enabled===false?'':' is-warn'}">${emptyHint}</p>`;
  return `<div class="dp-between"><h3>${t('候选模型')}</h3><button class="small-button" data-edit="add">${icon('plus')}${t('添加候选')}</button></div>
    ${rows.length ? `<p>${t('数字越小优先级越高，优先级相同时按周额度富余派发。')}</p>` : ''}
    <div class="dp-candidates">${list}</div>
    <label class="dp-fallback">${t('没有可用候选时')}<select data-field="fallback">${options({ask:t('先询问用户'),lead:t('交回主智能体')},role.fallback || 'ask')}</select></label>`;
}

function rolePane(role, draft, detail) {
  const {settings, guides} = draft;
  const transfer = role.id==='lead' ? `<div class="dp-transfer">
    <label>${t('接近额度停派线时')}<select data-field="transfer_mode">${options({
      auto:t('自行决定'), ask:t('每次问我'), off:t('不转移')
    },role.transfer_mode || 'ask')}</select></label>
    <p>${t('主智能体可把剩余任务和进度交给下方的候选模型，在新会话中继续。原会话保留。')}</p>
  </div>` : '';
  const guide = guides[role.id];
  const builtin = Object.hasOwn(draft.defaults.guides, role.id);
  const fixed = role.id==='lead' || settings.roles.length===1;
  return `<div class="dp-between dp-role-header">
    <label class="dp-name">${t('角色名称')}<input data-field="name" value="${h(role.name)}" required autocomplete="off"></label>
    <button class="small-button" data-edit="detail">${detail?t('返回选人规则'):t('详细职责')}${icon(detail?'back':'chevron')}</button>
    <button class="icon-button" data-edit="delete-role" aria-label="${t('删除角色')}" title="${fixed?t('必须保留此角色'):t('删除角色')}" ${fixed?'disabled':''}>${icon('trash')}</button>
  </div>
    ${role.enabled===false?`<p class="dp-disabled">${t('此角色已停用，仍可编辑。')}</p>`:''}
    ${detail ? `<p>${t('Markdown 正文只在使用这个角色时读取。')} ${role.id==='lead'?t('保留 &lt;!-- role-selection --&gt;，这里会自动插入各角色的启用条件。'):''}</p>
      <textarea class="dp-guide" data-field="guide" placeholder="${t('写明接手后的执行步骤、权限和交付要求')}" aria-label="${t('详细职责')}" spellcheck="false" ${builtin?'required':''}>${h(guide)}</textarea>
      ${builtin ? `<button class="small-button" data-edit="reset">${t('恢复内置职责')}</button>` : ''}` :
      `<label class="dp-label">${t('启用条件')}<textarea rows="3" data-field="what" placeholder="${t('写明启用门槛和例外情况')}">${h(role.what)}</textarea></label>
      ${transfer}${models(role,settings)}`}`;
}
export function limitsPane(settings) {
  const rows = [
    ...Object.keys(pools).filter(key => Object.hasOwn(settings.limits, key)),
    ...Object.keys(settings.limits).filter(key => !Object.hasOwn(pools, key))
  ];
  const hasMonthly = rows.some(pool => Object.hasOwn(settings.limits[pool], 'stop_monthly'));
  return `<p>${t('任一已知周期的剩余额度低于对应百分比时停止自动派发。按量计费的账号仍需授权。')}</p>
    <div class="dp-limits${hasMonthly ? ' dp-limits-monthly' : ''}">
      <div class="dp-limit dp-limit-head"><span>${t('额度池')}</span>
        ${LIMIT_FIELDS.slice(0,hasMonthly?3:2).map(([,label])=>`<span>${t(label)} (%)</span>`).join('')}
      </div>
    ${rows.map(pool=>{
      const entry = settings.limits[pool];
      const fields = LIMIT_FIELDS.filter(([k]) => Object.hasOwn(entry, k));
      return `<div class="dp-limit">
        <strong>${h(pools[pool] || pool)}</strong>
        ${fields.map(([k,label])=>`<label data-label="${t(label)} (%)"><input data-pool="${h(pool)}" data-limit="${k}" aria-label="${h(pools[pool] || pool)} · ${t(label)} (%)" type="number" min="0" max="100" step="any" required value="${h(entry[k])}"></label>`).join('')}
      </div>`;
    }).join('')}</div>`;
}
export function previewPane(role, preview, dirty) {
  if (role.enabled===false) return `<h2>${title(role)}</h2><p>${t('此角色已停用，不参与派发。')}</p>`;
  return `<div class="dp-between"><h2>${title(role)}</h2><button class="secondary" data-edit="preview" ${dirty?'disabled':''}>${icon('reload')}${t('预览选人')}</button></div>
    <p>${dirty?t('先保存修改，再预览选人。'):t('按已保存的规则查询当前候选和额度，不发送任务。')}</p>
    ${!preview?'':`<div class="dp-result"><strong>${preview.fallback?(preview.decision==='ask'?t('无可用候选，先询问用户'):t('无可用候选，交回主智能体')):t('当前派发顺序')}</strong>
      ${preview.candidates.map(c=>`<div class="${c.selected?'dp-chosen':''}"><span>${h(c.priority)}</span>
        <b>${h(c.tool==='lead'?t('与主智能体相同'):tools[c.tool] || c.tool)}${c.model?` ${h(c.model)}`:''}${c.effort?` <small>${h(c.effort)}</small>`:''}</b>
        <span>${c.selected?t('首选'):c.reason?h(reason(c.reason)):t('备选')}</span></div>`).join('')}</div>`}`;
}

// Subagent settings and quota limits share the revision check, not a draft.
export function createEditor(root, {limitsOnly = false, onSave} = {}) {
  let renderedLanguage;
  const picker = limitsOnly ? null : bindModelPicker(root, tool=>call('models',tool));
  const clearDrag = bindOrdering(root, (kind, from, to) => {
    if (!draft || busy || pane!=='roles' || limitsOnly) return;
    const selected=activeRole(), roles=draft.settings.roles;
    if (!moveRow(roles, selected, kind, from, to)) return;
    index = roles.indexOf(selected);
    preview=null;
    draw();
    root.querySelectorAll(`[data-sort="${kind}"]`)[to]?.focus();
  });
  function changes() {
    const {revision, settings:{limits, roles, ask_first}, guides} = draft;
    return limitsOnly ? {revision, settings:{limits}} : {revision, settings:{roles, ask_first}, guides};
  }
  let pane, index, detail, draft, original, preview, busy, epoch = 0, call;
  const dirty = () => draft && JSON.stringify(changes()) !== original;
  const activeRole = () => limitsOnly ? null : draft.settings.roles[index];
  function validateName(input) {
    const role=activeRole(), name=role.name.toLowerCase();
    const duplicate=draft.settings.roles.some(other=>other!==role && other.name.trim().toLowerCase()===name);
    input.setCustomValidity(!name?t('请填写角色名称'):duplicate?t('角色名称已存在'):'');
  }
  function controls(message='', error=false) {
    const status = root.querySelector('.dp-status');
    status.textContent = message || (dirty()?t('有未保存的修改'):'');
    status.classList.toggle('q-error',error);
    root.querySelector('[data-edit="save"]').disabled = !!busy || !dirty();
    root.querySelector('fieldset').disabled = !!busy;
    root.querySelector('[data-edit="reload"]').disabled = !!busy;
    if (limitsOnly) root.querySelector('[data-edit="close"]').disabled = busy === 'save';
    const defaults=root.querySelector('[data-edit="defaults"]');
    if(defaults) defaults.disabled=!!busy || !draft;
  }
  function draw(message='', error=false) {
    picker?.close();
    renderedLanguage = language();
    const headings = limitsOnly ? '' : Object.entries(tabs).map(([key,label])=>`<button data-pane="${key}" aria-pressed="${pane===key}">${t(label)}</button>`).join('');
    let content = '';
    if (draft) {
      const {settings} = draft;
      if (limitsOnly) content = `<div class="dp-body">${limitsPane(settings)}</div>`;
      else if (pane==='roles' || pane==='preview') {
        const menu = roleMenu(settings.roles,index,pane==='roles');
        content = `<div class="dp-split"><nav>${menu}</nav><div class="dp-body">${pane==='roles'?rolePane(activeRole(),draft,detail):previewPane(activeRole(),preview,dirty())}</div></div>`;
      } else content = `<div class="dp-body"><h2>${t('先问我')}</h2><p>${t('这段文字会发给主智能体。原生权限与付费确认单独生效。')}</p><textarea class="dp-guide" data-field="ask_first" aria-label="${t('先问我')}">${h(settings.ask_first)}</textarea></div>`;
    }
    const titleBar = limitsOnly ? `<div class="dialog-heading"><h2 id="quota-limits-title">${t('额度停派线')}</h2><button data-edit="close" class="icon-button" aria-label="${t('关闭')}">${icon('close')}</button></div>` : '';
    root.innerHTML = `${titleBar}
      ${limitsOnly ? `<div class="dp-scroll"><fieldset>${content}</fieldset></div>`
        : `<fieldset><div class="dp-tabs">${headings}</div><div class="dp-scroll">${content}</div></fieldset>`}
      <div class="dp-foot">
        ${pane==='preview' && !limitsOnly?'':`<button class="secondary dp-defaults" data-edit="defaults">${t('恢复默认')}</button>`}
        <span role="status" class="dp-status"></span><button data-edit="reload" class="secondary">${t('重新读取')}</button>
        <button data-edit="save" class="primary">${t('保存修改')}</button></div>`;
    const name = root.querySelector('[data-field=name]');
    if (name) validateName(name);
    controls(message,error);
    const menu = root.querySelector('.dp-split nav');
    if (menu && menu.scrollWidth > menu.clientWidth) {
      const active = menu.querySelector('[aria-pressed=true]');
      if (active) active.scrollIntoView({block:'nearest',inline:'nearest'});
    }
  }
  async function run(action) {
    if (busy) return;
    if (action==='load') picker?.reset();
    const ticket = ++epoch;
    busy = action;
    controls(action==='preview'?t('正在查询候选…'):action==='save'?t('正在保存…'):t('正在读取…'));
    try {
      const result = await call(action, action==='preview'?activeRole().id:action==='save'?changes():undefined);
      if (ticket!==epoch) return;
      if (action==='preview') preview=result;
      else {
        draft=result; original=JSON.stringify(changes()); preview=null;
        if (action==='load') {index=0;detail=false;}
        if (action==='save') onSave?.();
      }
      busy=false;
      draw(action==='save'?t('已保存，下一次派发生效'):'');
    } catch (err) {
      if (ticket!==epoch) return;
      busy=false;
      const msg = err.message.replace(/^Error invoking remote method '[^']+': (Error: )?/,'');
      controls(msg.includes('Dispatch settings changed')?t('其他窗口已经修改配置，请重新读取后再编辑。'):msg.includes('Import dispatch settings')?t('当前记录目录还没有角色配置，请先导入派发规则。'):msg,true);
    }
  }
  const discard = () => !dirty() || window.confirm(t('放弃尚未保存的修改？'));
  const canLeave = () => busy !== 'save' && discard();
  function reset() {
    picker?.reset(); clearDrag(); epoch++; draft=null; preview=null; busy=false;
    if (limitsOnly && root.open) root.close();
    root.replaceChildren();
  }
  if (limitsOnly) root.addEventListener('cancel',e=>{e.preventDefault();if(canLeave())reset();});
  root.addEventListener('input',e=>{
    const el=e.target, d=el.dataset, role=activeRole();
    if (d.enabled!==undefined) {
      const item=draft.settings.roles[Number(el.closest('[data-index]').dataset.index)];
      if (item.id==='lead') return;
      item.enabled=el.checked;
      el.closest('[data-index]').dataset.on=String(el.checked);
      if (item===role) {
        draw();
        root.querySelectorAll('[data-enabled]')[index]?.focus();
      }
    } else if (d.field==='name') {
      role.name=el.value.trim();
      validateName(el);
      root.querySelector(`[data-role="${index}"]`).textContent=role.name || t('未命名角色');
    } else if (d.field==='ask_first') draft.settings.ask_first=el.value;
    else if (d.field==='guide') draft.guides[role.id]=el.value;
    else if (d.field==='what' || d.field==='fallback' || d.field==='transfer_mode') role[d.field]=el.value;
    else if (d.limit) draft.settings.limits[d.pool][d.limit]=el.value===''?null:Number(el.value);
    else if (d.key) {
      const rowEl=el.closest('[data-index]');
      const row=role.models[Number(rowEl.dataset.index)];
      const hadEffort=Object.hasOwn(row,'effort');
      applyModelField(row, d.key, el.value);
      if (['tool','kind'].includes(d.key)) draw();
      else if (hadEffort && !Object.hasOwn(row,'effort')) {
        const effortInput=rowEl.querySelector('[data-key="effort"]');
        if (effortInput && effortInput.disabled) effortInput.value='';
      }
    }
    preview=null;controls();
  });
  function restoreDefaults() {
    const {settings, defaults} = draft;
    if (limitsOnly) {
      resetLimitsDefaults(settings.limits, defaults?.limits);
    } else if (pane==='ask') settings.ask_first=defaults.ask_first;
    else {
      if (!window.confirm(t('恢复默认角色会移除新增角色，并重置角色、模型和详细职责。保存修改后生效。'))) return;
      settings.roles=structuredClone(defaults.roles);
      draft.guides=structuredClone(defaults.guides);
      index=0; detail=false;
    }
    preview=null;
    draw(dirty()?t('已恢复默认，保存后生效。'):t('已是默认设置'));
  }

  function addRole() {
    const {roles}=draft.settings;
    const id='custom_'+crypto.randomUUID().replaceAll('-','');
    let name=t('新角色');
    for(let i=2;roles.some(r=>r.name===name);i++) name=t('新角色')+' '+i;
    roles.push({id,name,what:'',enabled:false,pick:'order',fallback:'lead',models:[]});
    draft.guides[id]='';
    index=roles.length-1; detail=false; preview=null;
    draw();
    const field=root.querySelector('[data-field=name]');
    field.focus(); field.select();
  }

  root.addEventListener('click',e=>{
    e.stopPropagation();
    const button=e.target.closest('button');
    if (!button || button.dataset.sort) return;
    const {edit,pane:next,role}=button.dataset;
    if (edit==='close') {if(canLeave())reset();return;}
    if (busy) return;
    if (edit==='reload') {if(discard())run('load');return;}
    if (!draft) return;
    if (edit==='defaults') { restoreDefaults(); return; }
    if (edit==='delete-role') {
      const selected=activeRole(), roles=draft.settings.roles;
      if (selected.id==='lead' || roles.length===1) return;
      if (!window.confirm(t('删除角色「{name}」及其模型配置？保存后生效。',{name:selected.name || selected.id}))) return;
      delete draft.guides[selected.id];
      roles.splice(index,1);
      index=Math.min(index,roles.length-1); detail=false; preview=null; draw(); return;
    }
    if (edit!=='remove' && edit!=='reset') {
      const invalid=root.querySelector(':invalid:not(fieldset)');
      if(invalid){invalid.reportValidity();return;}
    }
    if (edit==='add-role') {addRole();return;}
    const r=activeRole();
    if (next) {pane=next;detail=false;preview=null;}
    else if (role!==undefined) {index=Number(role);detail=false;preview=null;}
    else if (edit==='save') {
      if (!limitsOnly) {
        const missing=findEnabledWithoutModels(draft.settings.roles);
        if (missing>=0) {
          const target=draft.settings.roles[missing];
          pane='roles'; index=missing; detail=false; preview=null;
          const msg=target.id==='lead'
            ? t('请为主智能体添加至少一个候选模型。')
            : t('请为已启用的角色「{name}」添加至少一个候选模型，或先取消勾选。',{name:target.name || t('未命名角色')});
          draw(msg,true);
          const addButton=root.querySelector('[data-edit="add"]');
          addButton?.scrollIntoView({block:'nearest'});
          addButton?.focus();
          return;
        }
      }
      run('save');return;
    }
    else if (edit==='preview') {run('preview');return;}
    else if (edit==='detail') detail=!detail;
    else if (edit==='reset') draft.guides[r.id]=draft.defaults.guides[r.id];
    else if (edit==='add') r.models.push({tool:'lead',priority:nextPriority(r)});
    else if (edit==='remove' && !removeCandidate(r, Number(button.closest('[data-index]').dataset.index))) return;
    draw();
    if (edit==='add') root.querySelector('.dp-model:last-child [data-key=tool]')?.focus();
  });
  return {
    reset,
    canLeave,
    syncLanguage() {
      if (language() !== renderedLanguage) draw();
    },
    open(invoke) {
      reset();
      call=invoke; index=0; pane='roles'; detail=false;
      draw();
      if (limitsOnly) root.showModal();
      run('load');
    }
  };
}
