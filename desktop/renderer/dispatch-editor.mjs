import { t, language } from './i18n.mjs';
import { bindOrdering, grip, moveRow } from './dispatch-order.mjs';
import { icon } from './icons.mjs';
import { escape as h, pools, tools, reason } from './personal.mjs';

const tabs = { roles:'角色与模型', ask:'先问我', preview:'派发预览' };
const options = (items, chosen) => Object.entries(items).map(([key, label])=>
  `<option value="${h(key)}" ${key === chosen?'selected':''}>${h(label)}</option>`).join('');
const candidates = role => role.models.map((row,i) => ({...row,priority:row.priority ?? (role.pick === 'spare' ? 1 : i+1)}));
const title = role => h(role.name || t('未命名角色'));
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

function models(role, settings) {
  const available = {lead:t('同端'), ...Object.fromEntries(Object.keys(settings.tools).filter(key=>Object.hasOwn(tools,key)).map(key=>[key, tools[key]]))};
  return `<div class="dp-between"><h3>${t('候选模型')}</h3><button class="small-button" data-edit="add">${icon('plus')}${t('添加候选')}</button></div>
    <p>${t('数字小的优先。同级外派按周额度富余排序，同端保留原位。')}</p>
    <div class="dp-candidates">
      ${candidates(role).map((row,i)=>{
        const type = Object.hasOwn(row,'model') ? 'model' : 'family', local = row.tool === 'lead';
        const exactAgy = row.tool === 'agy' && type === 'model';
        const alias = row.tool === 'claude';
        const placeholder = type === 'model' ? t('输入完整型号') : alias ? t('输入别名') : t('输入系列名');
        return `<div class="dp-model" data-index="${i}">
          ${grip('model',role.models.length<2)}
          <label>${t('优先级')}<input type="number" data-key="priority" value="${row.priority}" min="1" step="1" required></label>
          <label>${t('平台')}<select data-key="tool">${options({...available,[row.tool]:available[row.tool] || row.tool},row.tool)}</select></label>
          ${local ? `<span class="dp-local">${t('使用主智能体所在工具')}</span>` :
            `<label>${t('匹配方式')}<select data-key="kind">${options({family:alias?t('系列别名'):t('系列最新版'),model:t('指定型号')},type)}</select></label>
            <label>${type === 'model' ? t('完整型号') : alias ? t('模型别名') : t('模型系列')}<input data-key="name" required value="${h(row[type])}" autocomplete="off" spellcheck="false" placeholder="${placeholder}"></label>`}
          <label>${t('强度')}<input data-key="effort" value="${h(row.effort)}" list="dp-efforts" placeholder="${exactAgy?t('由型号决定'):t('默认')}" ${exactAgy?'disabled':''} ${row.tool==='agy' && !exactAgy?'required':''}></label>
          <button data-edit="remove" class="icon-button" aria-label="${t('移除候选')}" ${role.models.length<2?'disabled':''}>${icon('trash')}</button>
        </div>`;
      }).join('')}
    </div><datalist id="dp-efforts"><option>low</option><option>medium</option><option>high</option><option>xhigh</option><option>max</option></datalist>
    <label class="dp-fallback">${t('没有可用候选时')}<select data-field="fallback">${options({ask:t('先询问用户'),lead:t('交回主智能体')},role.fallback || 'ask')}</select></label>`;
}

function rolePane(role, draft, detail) {
  const {settings, guides} = draft;
  const prefs = role.id==='secretary' ? `<div class="dp-prefs">${[['prefer_same_tool','优先与执行者同端'],['prefer_group_dispatch','优先整组派发']].map(([key,name])=>
    `<label><input type="checkbox" data-pref="${key}" ${role.coordination?.[key]?'checked':''}>${t(name)}</label>`).join('')}</div>` : '';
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
      <textarea class="dp-guide" data-field="guide" aria-label="${t('详细职责')}" spellcheck="false" ${builtin?'required':''}>${h(guide)}</textarea>
      ${builtin ? `<button class="small-button" data-edit="reset">${t('恢复内置职责')}</button>` : ''}` :
      `<label class="dp-label">${t('启用条件')}<textarea rows="3" data-field="what">${h(role.what)}</textarea></label>
      ${prefs}${transfer}${models(role,settings)}`}`;
}
function limitsPane(settings) {
  const rows = Object.keys(pools).filter(key => Object.hasOwn(settings.limits,key));
  return `<p>${t('任一已知周期的剩余额度低于对应百分比时停止自动派发。按量计费的账号仍需授权。')}</p>
    ${rows.map(pool=>`<div class="dp-limit">
      <strong>${h(pools[pool] || pool)}</strong>
      ${[['stop_5h','5 小时'],['stop_weekly','每周']].map(([k,label])=>`<label>${t(label)} (%)<input data-pool="${h(pool)}" data-limit="${k}" type="number" min="0" max="100" step="any" required value="${h(settings.limits[pool][k])}"></label>`).join('')}
    </div>`).join('')}`;
}
function previewPane(role, preview, dirty) {
  if (role.enabled===false) return `<h2>${title(role)}</h2><p>${t('此角色已停用，不参与派发。')}</p>`;
  return `<div class="dp-between"><h2>${title(role)}</h2><button class="secondary" data-edit="preview" ${dirty?'disabled':''}>${icon('reload')}${t('预览选人')}</button></div>
    <p>${dirty?t('先保存修改，再预览选人。'):t('按已保存的规则查询当前候选和额度，不发送任务。')}</p>
    ${!preview?'':`<div class="dp-result"><strong>${preview.fallback?(preview.decision==='ask'?t('无可用候选，先询问用户'):t('无可用候选，交回主智能体')):t('当前派发顺序')}</strong>
      ${preview.candidates.map(c=>`<div class="${c.selected?'dp-chosen':''}"><span>${h(c.priority)}</span>
        <b>${h(c.tool==='lead'?t('同端'):tools[c.tool] || c.tool)} ${h(c.model)} <small>${h(c.effort)}</small></b>
        <span>${c.selected?t('首选'):c.reason?h(reason(c.reason)):t('备选')}</span></div>`).join('')}</div>`}`;
}

// Subagent settings and quota limits share the revision check, not a draft.
export function createEditor(root, {limitsOnly = false, onSave} = {}) {
  let renderedLanguage;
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
      <fieldset>${headings ? `<div class="dp-tabs">${headings}</div>` : ''}<div class="dp-scroll">${content}</div></fieldset>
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
    clearDrag(); epoch++; draft=null; preview=null; busy=false;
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
    else if (d.pref) (role.coordination ??= {})[d.pref]=el.checked;
    else if (d.limit) draft.settings.limits[d.pool][d.limit]=el.value===''?null:Number(el.value);
    else if (d.key) {
      const row=role.models[Number(el.closest('[data-index]').dataset.index)];
      if (d.key==='tool') {
        row.tool=el.value;
        delete row.model; delete row.family;
        if(row.tool!=='lead')row.family='';
        if(row.tool==='agy' && !row.effort)row.effort='high';
      } else if (d.key==='kind') {
        const name=row.model ?? row.family;
        delete row.model;delete row.family;row[el.value]=name;
        if(row.tool==='agy' && el.value==='model')delete row.effort;
        if(row.tool==='agy' && el.value==='family' && !row.effort)row.effort='high';
      } else if (d.key==='priority') row.priority=el.value===''?null:Number(el.value);
      else if (d.key==='effort') {if(el.value.trim())row.effort=el.value.trim();else delete row.effort;}
      else if (d.key==='name')row[Object.hasOwn(row,'model')?'model':'family']=el.value.trim();
      if (['tool','kind'].includes(d.key)) draw();
    }
    preview=null;controls();
  });
  function restoreDefaults() {
    const {settings, defaults} = draft;
    if (limitsOnly) {
      for (const values of Object.values(settings.limits)) {
        values.stop_5h=1; values.stop_weekly=1;
      }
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
    roles.push({id,name,what:'',enabled:true,pick:'order',fallback:'lead',models:[{tool:'lead',priority:1}]});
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
    else if (edit==='save' || edit==='preview') {run(edit);return;}
    else if (edit==='detail') detail=!detail;
    else if (edit==='reset') draft.guides[r.id]=draft.defaults.guides[r.id];
    else if (edit==='add') r.models.push({tool:'lead',priority:Math.max(...candidates(r).map(c=>c.priority))+1});
    else if (edit==='remove' && r.models.length>1) r.models.splice(Number(button.closest('[data-index]').dataset.index),1);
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
