'use strict';
const $ = s => document.querySelector(s);
const esc = v => String(v ?? '').replace(/[&<>"']/g, x => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[x]));
const stateNames = {new:'Новое',analyzing:'Анализируется',queued:'В очереди',offered:'Ждёт принятия',assigned:'Принято',in_progress:'В работе',awaiting_clarification:'Нужно уточнение',advice_sent:'Рекомендация автору',needs_review:'Ручной разбор',blocked:'Заблокировано',resolved:'Решено',closed:'Закрыто с причиной'};
const priorities = {1:'Обычный',2:'Средний',3:'Высокий'};
const impactNames = {unknown:'Неизвестно',none:'Отгрузки продолжаются',at_least_one:'Хотя бы одна заблокирована',all_site:'Все отгрузки площадки стоят'};
const noticeNames = {offer:'Предложение задачи',changed:'Задача переназначена',expired:'Предложение истекло',cancelled:'Предложение отменено',received:'Обращение принято',assigned:'Специалист принял',resolved:'Обращение завершено',advice:'Рекомендация автору',review:'Нужна проверка',analysis_error:'Ошибка анализа',no_candidate:'Нет исполнителя',long_wait:'Длительное ожидание',clarification:'Запрос уточнения',blocked:'Работа заблокирована',closed:'Обращение закрыто'};
let data, view='queue', selected=null, tab='active', search='', group='', site='', stateFilter='', timer, loading=false, busy=false, authorId=localStorage.getItem('radar-author') || 'Т-демо';
const disclosures = new Map();
let filtersOpen = false;
function disclosure(key, label, body, initiallyOpen=false, cls='fold') {
 const open = disclosures.has(key) ? disclosures.get(key) : initiallyOpen;
 return `<details class="${cls}" data-disclosure="${esc(key)}" ${open?'open':''}><summary>${label}</summary><div class="fold-body">${body}</div></details>`;
}
const role = () => $('#role').value;
const identity = () => role()==='dispatcher'?'dispatcher':role()==='author'?authorId:$('#identity').value;
const fmt = (v, full=false) => v ? new Intl.DateTimeFormat('ru-RU',{timeZone:'Europe/Moscow', ...(full?{day:'2-digit',month:'2-digit',year:'numeric'}:{}),hour:'2-digit',minute:'2-digit'}).format(new Date(v)) : '—';
const ago = sec => sec<60?`${Math.floor(sec)} сек.`:sec<3600?`${Math.floor(sec/60)} мин.`:`${Math.floor(sec/3600)} ч. ${Math.floor(sec%3600/60)} мин.`;
const initials = name => name.split(' ').slice(0,2).map(v=>v[0]).join('');
const groupName = id => data?.groups.find(g=>g.id===id)?.name || 'Не определена';
const pill = p => `<span class="priority p${p}">${p===3?'↑↑':p===2?'↑':'–'} ${priorities[p]}</span>`;
const activeAssignment = t => t.assignments.find(a=>!a.finished_at);
const pendingOffer = t => t.offers.find(o=>o.state==='pending');
function toast(text){$('#toast').textContent=text;$('#toast').hidden=false;clearTimeout(timer);timer=setTimeout(()=>$('#toast').hidden=true,4200);}
async function request(path, body={}, options={}){
 const headers=options.headers || {'Content-Type':'application/json'};
 const response=await fetch(path,{method:'POST',headers,body:options.raw || JSON.stringify(body)});
 const result=await response.json();
 if(!response.ok || result.ok===false || result.error || result.errors?.length) throw new Error(result.error || result.errors.join('\n'));
 return result;
}
async function act(fn, success='Изменения сохранены'){
 if(busy)return;
 busy=true;
 try{await fn(); if(success)toast(success); await refresh();return true;}
 catch(e){const err=$('#form-error');if($('#modal').open&&err)err.textContent=e.message;else toast(e.message);return false;}
 finally{busy=false;}
}
async function refresh(){
 if(loading)return;loading=true;
 try{const r=await fetch('/api/state');if(!r.ok)throw Error();data=await r.json();render();$('#connection').textContent='● Локально';}
 catch(e){$('#connection').textContent='○ Нет связи';if(!data)$('#content').innerHTML='<div class="empty">Не удалось связаться с сервером. Проверьте, что приложение запущено.</div>';}
 finally{loading=false;}
}
function scopedTickets(){
 if(role()==='author')return data.tickets.filter(t=>t.author_id===authorId);
 if(role()==='agent')return data.tickets.filter(t=>pendingOffer(t)?.agent_id===identity()||activeAssignment(t)?.agent_id===identity());
 return data.tickets;
}
function focusSelector(){
 const element=document.activeElement;
 if(!element)return null;
 if(element.id)return '#'+element.id;
 if(element.tagName==='SUMMARY'&&element.parentElement?.dataset?.disclosure)return `[data-disclosure="${element.parentElement.dataset.disclosure}"] > summary`;
 if(element.dataset?.action)return `[data-action="${element.dataset.action}"][data-id="${element.dataset.id}"]`;
 if(element.dataset?.offerAction)return `[data-offer-action="${element.dataset.offerAction}"][data-offer="${element.dataset.offer}"]`;
 return null;
}
function restoreFocus(selector){if(selector)$(selector)?.focus({preventScroll:true});}
function render(){
 const previousFocus=focusSelector();
 const m=data.metrics;
 $('#mode-label').textContent=data.mode==='demo'?'DEMO · ЛОКАЛЬНЫЕ ПРАВИЛА':'LIVE · API + ПРОВЕРКА ПРАВИЛ';
 $('#demo-toolbar').hidden=data.mode!=='demo';
 $('#stats').hidden=view!=='queue'||role()!=='dispatcher';
 $('#case-clock').textContent=`${fmt(data.now,true)} · МСК${data.settings.clock_mode==='replay'?' · часы демо':''}`;
 $('#nav-count').textContent=scopedTickets().filter(t=>!['resolved','closed'].includes(t.state)).length;
 const selectedDataset=data.datasets.find(d=>d.id===data.settings.replay_dataset)||data.datasets[0];
 $('#replay-progress').textContent=selectedDataset?`${selectedDataset.arrived} из ${selectedDataset.total} сообщений`:'Импортируйте исходный Excel';
 $('#advance').disabled=data.settings.clock_mode!=='replay';
 const notices=data.notifications.filter(n=>role()==='dispatcher'||n.recipient===identity());
 $('#notice-count').textContent=notices.length;
 const identities=$('#identity');
 if(role()==='agent'){
  const old=identities.value;identities.hidden=false;
  if(identities.dataset.signature!==data.agents.map(a=>a.id+a.name).join('|')){
   identities.innerHTML=data.agents.map(a=>`<option value="${esc(a.id)}">${esc(a.name)}</option>`).join('');
   identities.dataset.signature=data.agents.map(a=>a.id+a.name).join('|');
   if(data.agents.some(a=>a.id===old))identities.value=old;
  }
 }else if(role()==='author'){
  identities.hidden=false;
  const authors=[...new Set([authorId,...data.tickets.map(t=>t.author_id)])];
  const sig=authors.join('|');
  if(identities.dataset.signature!==sig){identities.innerHTML=authors.map(a=>`<option value="${esc(a)}">${esc(a)}</option>`).join('');identities.dataset.signature=sig;}
  identities.value=authorId;
 }else identities.hidden=true;
 $('#profile-name').innerHTML=role()==='dispatcher'?'Диспетчер смены<small>Локальный пилот</small>':role()==='author'?`${esc(authorId)}<small>Автор обращения</small>`:`${esc(data.agents.find(a=>a.id===identity())?.name||'Специалист')}<small>Демонстрационный профиль</small>`;
 const stats=[['Без исполнителя',m.queued],['Высокий приоритет',m.high],['Предложений',m.pending]];
 $('#stats').innerHTML=stats.map(([label,value])=>`<span class="stat"><b>${value}</b> ${label}</span>`).join('')+`<button class="team-shortcut" id="team-shortcut">Команда <span>${m.available}/${data.agents.length} доступны</span> →</button>`;
 const names={queue:'Обращения',team:'Команда смены',notifications:'Уведомления',metrics:'Показатели',sources:'База знаний'};
 $('#page-breadcrumb').textContent=names[view];
 $('#page-title').innerHTML=view==='queue'?`${role()==='agent'?'Мои задачи':role()==='author'?'Мои обращения':'Обращения'}<span class="title-dot">.</span>`:esc(names[view])+'<span class="title-dot">.</span>';
 $('#page-description').textContent={queue:role()==='agent'?'Принимайте предложения, уточняйте детали и отмечайте результат.':role()==='author'?'Статус, следующий шаг и ответ поддержки — в одном месте.':'Очередь, исполнители и следующий шаг.',team:'Демонстрационный состав и нагрузка. Компетенции важнее свободного места.',notifications:'Внутренний центр и журнал доставки. Внешние отправки выключены.',metrics:'Измерения локального пилота. Экономия времени пока не измерена.',sources:'Исходные инструкции компании и справочник зон ответственности.'}[view];
 document.querySelectorAll('.nav-item').forEach(b=>b.classList.toggle('active',b.dataset.view===view));
 if(view==='queue')renderQueue();
 else if(view==='team')renderTeam();
 else if(view==='notifications')renderNotices(notices);
 else if(view==='metrics')renderMetrics();
 else renderSources();
 if(selected!==null&&!$('#modal').open)renderDrawer();
 restoreFocus(previousFocus);
}
function renderQueue(){
 const all=scopedTickets();
 let tickets=all.filter(t=>tab==='all'||(tab==='active'?!['resolved','closed'].includes(t.state):tab==='attention'?['queued','needs_review','blocked','awaiting_clarification'].includes(t.state):t.state==='resolved'));
 tickets=tickets.filter(t=>(!group||t.group_id===group)&&(!site||t.site===site)&&(!stateFilter||t.state===stateFilter)&&(!search||`${t.id} ${t.summary} ${t.author_id} ${t.messages.map(m=>m.text).join(' ')}`.toLowerCase().includes(search.toLowerCase())));
 const previousFocus=focusSelector();
 const focus=document.activeElement?.id;const cursor=focus==='search'?$('#search').selectionStart:null;
 const count=[group,site,stateFilter].filter(Boolean).length;
 const filterFields=`<label>Группа<select class="filter-select" id="group-filter"><option value="">Все группы</option>${data.groups.map(g=>`<option value="${esc(g.id)}" ${group===g.id?'selected':''}>${esc(g.name)}</option>`).join('')}</select></label><label>Площадка<select class="filter-select" id="site-filter"><option value="">Все площадки</option>${[...new Set(data.tickets.map(t=>t.site))].map(v=>`<option ${site===v?'selected':''}>${esc(v)}</option>`).join('')}</select></label><label>Состояние<select class="filter-select" id="state-filter"><option value="">Все состояния</option>${Object.entries(stateNames).map(([v,l])=>`<option value="${v}" ${stateFilter===v?'selected':''}>${l}</option>`).join('')}</select></label><button class="text-button" id="clear-filters">Сбросить</button>`;
 $('#content').innerHTML=`<section class="panel queue-panel"><div class="queue-tools"><div class="tabs" aria-label="Список обращений">${[['active','Активные'],['attention','Требуют внимания'],['all','Все']].map(([v,l])=>`<button class="tab ${tab===v?'active':''}" data-tab="${v}" aria-pressed="${tab===v}">${l}</button>`).join('')}</div><div class="search-tools"><input id="search" class="search" placeholder="Поиск…" value="${esc(search)}" aria-label="Поиск обращения"><button id="toggle-filters" class="filter-toggle ${count?'has-filters':''}" aria-expanded="${filtersOpen}" aria-controls="extra-filters">Фильтры${count?' · '+count:''}</button></div></div><div class="extra-filters" id="extra-filters" ${filtersOpen?'':'hidden'}>${filterFields}</div><div class="table-head"><span class="ticket-id-col">№</span><span>${role()==='agent'?'Мои задачи':role()==='author'?'Ваши обращения':'Поток обращений'}</span><span class="assignee-col">Исполнитель</span><span>Статус / приоритет</span></div>${tickets.length?tickets.map(ticketRow).join(''):`<div class="empty"><div class="empty-icon">⌁</div><h3>${all.length?'Ничего не найдено':'Можно начинать'}</h3>${all.length?'Измените поиск или фильтры.':role()==='agent'?'Предложения новых задач появятся здесь.':role()==='author'?'Создайте обращение — поддержка увидит его.':'Создайте обращение или добавьте первое сообщение из кейса.'}${!all.length&&role()==='dispatcher'?'<br><button data-replay="next" class="small">Начать демонстрацию</button>':''}</div>`}<div class="panel-bottom"><span>${tickets.length} из ${all.length} обращений</span><span>По приоритету и времени · МСК</span></div></section>`;
 if(focus==='search'&&$('#search')){$('#search').focus();$('#search').setSelectionRange(cursor,cursor);}
 else restoreFocus(previousFocus);
}
function ticketRow(t){
 const assignment=activeAssignment(t), offer=pendingOffer(t), person=assignment||offer;
 return `<article class="ticket-row" role="button" tabindex="0" data-ticket="${t.id}" aria-label="Открыть обращение ${t.id}: ${esc(stateNames[t.state])}"><div class="ticket-id-col"><span class="ticket-number">${String(t.id).padStart(3,'0')}</span></div><div class="ticket-subject"><div class="ticket-title">${esc(t.summary)}</div><div class="ticket-meta"><span>${esc(t.site)}</span><span>·</span><span>${esc(groupName(t.group_id))}</span>${t.messages.length>1?`<span>· ${t.messages.length} сообщ.</span>`:''}</div></div><div class="assignee-col"><div class="assignee-name">${esc(person?.agent_name||'Не назначен')}</div><div class="ticket-time">${t.state==='queued'?'Ожидает '+ago(t.wait_seconds):offer?'Ожидает принятия':fmt(t.created_at)}</div></div><div class="row-status"><span class="ticket-state state-${t.state}">${esc(stateNames[t.state]||t.state)}</span>${t.priority>1?pill(t.priority):'<span class="ordinary-priority">Обычный приоритет</span>'}${t.state==='queued'?`<span class="mobile-wait">${ago(t.wait_seconds)}</span>`:''}</div></article>`;
}
function renderTeam(){
 $('#content').innerHTML=`<p class="section-note">Демонстрационный состав и нагрузка · условные единицы сложности, не минуты.</p><div class="cards-grid">${data.agents.map(a=>`<section class="full-team-card"><div class="team-top"><span class="avatar">${esc(initials(a.name))}</span><div><div class="team-name">${esc(a.name)}</div><div class="team-caption">${a.active&&a.on_shift?(a.available?'Принимает новые задачи':'Не принимает новые задачи'):'Вне смены / отключён'}</div></div><span class="team-status ${a.available&&a.on_shift&&a.active?'':'off'}"></span></div><div class="pill-row">${a.groups.map(g=>`<span>${esc(groupName(g))}</span>`).join('')||'<span>Нет разрешённых компетенций</span>'}</div><div class="load-label"><span>${a.active_tasks} принятых · ${a.reserved_tasks} предложений · лимит ${a.max_tasks}</span><b>${a.load.toLocaleString('ru')} / ${a.capacity} усл. ед.</b></div><div class="load-track"><div class="load-fill ${a.load/a.capacity>.7?'busy':''}" style="width:${Math.min(100,a.load/a.capacity*100)}%"></div></div><div class="actions">${role()==='dispatcher'||(role()==='agent'&&identity()===a.id)?`<button class="small" data-availability="${esc(a.id)}">${a.available?'Не принимаю новые':'Принимаю новые'}</button>`:''}${role()==='dispatcher'?`<button class="small" data-edit-agent="${esc(a.id)}">Компетенции и смена</button>`:''}</div></section>`).join('')}</div>`;
}
function renderNotices(notices){
 $('#content').innerHTML=`<section class="panel"><div class="panel-heading"><h2>Центр уведомлений <small>${notices.length}</small></h2><div><span class="tag">Внутренние</span>${role()==='dispatcher'&&notices.some(n=>n.state==='failed')?'<button class="small" id="retry-notices">Повторить доставку</button>':''}</div></div><div class="notices">${notices.length?notices.map(n=>`<article class="notice"><div class="notice-top"><strong>${esc(noticeNames[n.type]||n.type)}</strong><span class="delivery">${n.state==='delivered'?'✓ Внутренний центр':n.state==='failed'?'Ошибка доставки':'Ожидает доставки'}</span></div><p>${esc(n.content)}</p><small>${fmt(n.created_at,true)} МСК · Получатель: ${esc(n.recipient==='dispatcher'?'Диспетчер':data.agents.find(a=>a.id===n.recipient)?.name||n.recipient)} · #${n.id}</small>${disclosure(`notice-${n.id}`,'Журнал доставки',`<small>Доставка: ${fmt(n.delivered_at,true)} · ключ ${esc(n.idempotency_key)}${n.error?' · '+esc(n.error):''}</small>`)}</article>`).join(''):'<div class="empty">Уведомлений пока нет. Они появятся при поступлении обращений.</div>'}</div></section>`;
}
function renderMetrics(){
 const m=data.metrics;
 const values=[['Среднее время до предложения',m.mean_seconds_to_offer===null?'—':ago(m.mean_seconds_to_offer),'По всем предложениям, включая повторные; в replay — по демонстрационным часам.'],['Среднее время до принятия',m.mean_seconds_to_accept===null?'—':ago(m.mean_seconds_to_accept),'От регистрации обращения до принятия специалистом.'],['Без подходящего кандидата',m.without_candidate_share===null?'—':`${Math.round(m.without_candidate_share*100)}%`,'Доля обращений, хотя бы раз не нашедших кандидата.'],['Отказы специалистов',m.declined,'Резерв освобождается; кандидат исключается в текущем цикле.'],['Истекшие предложения',m.expired,`Срок в демо: ${data.settings.offer_seconds} сек. Это допущение, не SLA.`],['Ручные исправления',m.manual_edits,'Исправления анализа диспетчером с обязательной причиной.']];
 $('#content').innerHTML=`<div class="metrics-grid">${values.map(([label,v,note])=>`<div class="metric-card"><span>${label}</span><strong>${v}</strong><p>${note}</p></div>`).join('')}</div><div class="side-note"><h3>Эффект нужно измерить</h3><p>Исходный набор содержит 30 сообщений, но не содержит трудозатрат и времени решения. Снижение времени распределения, экономия часов и точность LLM пока не измерены. Счётчик задач и условная нагрузка не являются объективной трудоёмкостью. Эталон, сценарий сравнения и ограничения описаны в README.</p></div><section class="panel" style="margin-top:22px"><div class="panel-heading"><h2>Журнал событий</h2><span class="tag">ПОСЛЕДНИЕ 300</span></div><div class="notices">${data.events.slice(0,100).map(e=>`<div class="event">${esc(e.type)}${e.ticket_id?' · #'+e.ticket_id:''}: ${esc(e.reason)}<small>${fmt(e.created_at,true)} · ${esc(e.actor)}${e.before_state?' · '+esc(stateNames[e.before_state])+' → '+esc(stateNames[e.after_state]):''}</small></div>`).join('')||'<div class="empty">Событий пока нет</div>'}</div></section>`;
}
function renderSources(){
 $('#content').innerHTML=`<section class="panel"><div class="panel-heading"><h2>Инструкции компании</h2><span class="tag">ИСТОЧНИК: EXCEL</span></div><div class="source-list">${data.instructions.map(i=>disclosure(`instruction-${i.id}`,`${esc(i.id)} · ${esc(i.title)}`,`<p>${esc(i.text)}</p><small>Версия набора: ${esc(i.version.slice(0,12))}</small>`,false,'source fold')).join('')||'<div class="empty">Сначала импортируйте Excel</div>'}</div></section><section class="panel" style="margin-top:22px"><div class="panel-heading"><h2>Кто за что отвечает</h2></div><div class="source-list">${data.groups.map(g=>disclosure(`group-${g.id}`,esc(g.name),`<p>${esc(g.scope)}</p><p>${esc(g.restriction)}</p>`,false,'source fold')).join('')}</div></section>`;
}
function closeDrawer(){selected=null;$('#drawer').hidden=true;$('#drawer-overlay').hidden=true;document.body.style.overflow='';}
function openDrawer(id){selected=Number(id);$('#drawer').hidden=false;$('#drawer-overlay').hidden=false;document.body.style.overflow='hidden';renderDrawer();$('#drawer').scrollTop=0;$('#close-drawer').focus();}
function renderDrawer(){
 const t=data.tickets.find(t=>t.id===selected);if(!t){closeDrawer();return;}
 const a=t.analysis||{}, offer=pendingOffer(t), assignment=activeAssignment(t), isAuthor=identity()===t.author_id, isAgent=assignment?.agent_id===identity(), myOffer=offer?.agent_id===identity();
 const links=data.links.filter(l=>l.ticket_a===t.id||l.ticket_b===t.id);
 const buttons=[];
 const btn=(label,action,cls='')=>`<button class="${cls}" data-action="${action}" data-id="${t.id}">${label}</button>`;
 if(role()==='agent'&&myOffer){buttons.push(`<button class="primary" data-offer-action="accept" data-offer="${offer.id}">Принять задачу</button>`,`<button data-offer-action="decline" data-offer="${offer.id}">Отказаться</button>`);}
 if(role()==='agent'&&isAgent){
  if(t.state==='assigned')buttons.push(btn('Начать работу','start','primary'));
  if(['blocked','awaiting_clarification'].includes(t.state))buttons.push(btn('Возобновить','resume','primary'));
  if(['assigned','in_progress','blocked','awaiting_clarification'].includes(t.state))buttons.push(btn('Запросить сведения','clarify'),btn('Заблокировать','block'),btn('Завершить с комментарием','resolve','primary'));
 }
 if(role()==='author'&&isAuthor){
  if(t.state==='advice_sent')buttons.push(btn('Помогло, вопрос решён','confirm_advice','primary'),btn('Не помогло','not_helped'));
  if(!['resolved','closed'].includes(t.state))buttons.push(btn('Добавить уточнение','reply'));
 }
 if(role()==='dispatcher'&&!['resolved','closed'].includes(t.state)){
  if(t.state==='needs_review')buttons.push(btn('Повторить анализ','reanalyze'));
  if(t.state==='queued')buttons.push(btn('Повторить подбор','retry','primary'));
  buttons.push(btn('Исправить анализ','edit'),btn('Назначить вручную','reassign'),btn('Закрыть с причиной','close'));
 }
 const drawer=$('#drawer'), scroll=drawer.scrollTop;
 const primary=[];const secondary=[];
 const preferred = role()==='dispatcher'?(t.state==='queued'?'retry':t.state==='needs_review'?'edit':'reassign'):role()==='agent'?(myOffer?'accept':t.state==='assigned'?'start':['blocked','awaiting_clarification'].includes(t.state)?'resume':'resolve'):'confirm_advice';
 for(const html of buttons){
  if(html.includes(`data-action="${preferred}"`)||html.includes(`data-offer-action="${preferred}"`))primary.push(html.replace(/class="[^"]*"/, 'class="primary"'));
  else secondary.push(html.replace('class="primary"','class=""'));
 }
 // Acceptance, decline and author feedback form a single decision and remain side by side.
 if(myOffer&&role()==='agent'||isAuthor&&t.state==='advice_sent')primary.push(...secondary.splice(0,1));
 if(!primary.length&&secondary.length)primary.push(secondary.shift());
 const nextStep=['resolved','closed'].includes(t.state)?t.reason:a.advice&&t.state==='advice_sent'?a.advice:a.next_action||a.review_reason||'Требуется проверка диспетчера';
 const messageHtml=m=>`<div class="message"><small>${esc(m.source_id||m.metadata.author||t.author_id)} · ${fmt(m.created_at,true)} МСК</small>${esc(m.text)}${m.metadata.document?`<small>Документ: ${esc(m.metadata.document)}</small>`:''}</div>`;
 const latest=t.messages[t.messages.length-1];
 const evidence=(a.evidence||[]).map(e=>disclosure(`ticket-${t.id}-instruction-${e.source_id}`,`${esc(e.source_id)} · инструкция`,`<p>${esc(e.supporting_quote)}</p>`,false,'source fold')).join('');
 const facts=`<div class="facts"><div class="fact"><small>Сотрудников затронуто</small>${a.affected_count??'Неизвестно'}</div><div class="fact"><small>Отгрузки</small>${esc(impactNames[a.shipment_impact]||'Неизвестно')}</div><div class="fact"><small>Документы</small>${esc(a.document_ids?.join(', ')||'Не указаны')}</div><div class="fact"><small>Точная ошибка</small>${esc(a.error_text||'Не указана')}</div></div><p class="detail-text">${esc(a.priority_reason||'Требуется ручной разбор')}</p>${evidence||'<p class="section-note">Нет подтверждённых ссылок на инструкции.</p>'}${a.facts?.length?disclosure(`ticket-${t.id}-quotes`,'Цитаты из сообщений',a.facts.map(f=>`<div class="source"><strong>${esc(f.field)}</strong>: ${esc(typeof f.value==='object'?JSON.stringify(f.value):f.value)}<br>«${esc(f.supporting_quote)}»</div>`).join('')):''}${a.missing_fields?.length?'<h3>Что уточнить</h3><ul class="clarification-list">'+a.missing_fields.map(f=>`<li>${esc(f)}</li>`).join('')+'</ul>':''}`;
 const candidates=t.candidates.map(c=>`<div class="candidate"><strong>${esc(c.name)} · ${c.load}/${c.capacity} усл. ед.</strong><small>${c.eligible?'Допустимый кандидат':esc(c.exclusions.join('; '))}</small></div>`).join('');
 const history=t.events.map(e=>`<div class="event">${esc(e.reason)}<small>${fmt(e.created_at,true)} · ${esc(e.actor)}</small></div>`).join('');
 drawer.innerHTML=`<div class="drawer-header"><span class="drawer-number">Обращение #${String(t.id).padStart(3,'0')}</span><button class="icon-button" id="close-drawer" aria-label="Закрыть карточку">×</button></div><h2>${esc(t.summary)}</h2><div class="drawer-info"><span class="ticket-state state-${t.state}">${esc(stateNames[t.state])}</span>${pill(t.priority)}</div><p class="drawer-meta">${esc(t.author_id)} · ${esc(t.site)} · ${esc(groupName(t.group_id))}</p>${t.state==='queued'?`<div class="explanation warning">Нет подходящего исполнителя · ожидание ${ago(t.wait_seconds)}</div>`:''}${a.needs_human_review?`<div class="explanation warning">Нужна проверка: ${esc(a.review_reason)}</div>`:''}<section class="next-step"><h3>${['resolved','closed'].includes(t.state)?'Результат':t.state==='advice_sent'?'Попробуйте этот шаг':'Следующий шаг'}</h3><p>${esc(nextStep)}</p>${offer?`<p class="assignment-line">Предложено: <b>${esc(offer.agent_name)}</b> · осталось ${ago(Math.max(0,(new Date(offer.expires_at)-new Date(data.now))/1000))}</p>`:''}${assignment?`<p class="assignment-line">Исполнитель: <b>${esc(assignment.agent_name)}</b></p>`:''}<div class="actions main-actions">${primary.join('')}</div>${secondary.length?disclosure(`ticket-${t.id}-actions`,'Другие действия',`<div class="actions">${secondary.join('')}</div>`,false,'action-fold'):''}</section>${t.state==='awaiting_clarification'?`<div class="explanation warning">${esc(t.reason)}</div>`:''}<section class="drawer-section"><h3>Исходные сообщения${t.messages.length>1?' · последнее':''}</h3>${latest?messageHtml(latest):''}${t.messages.length>1?disclosure(`ticket-${t.id}-messages`,`Предыдущие сообщения · ${t.messages.length-1}`,t.messages.slice(0,-1).map(messageHtml).join('')):''}</section>${links.length?disclosure(`ticket-${t.id}-links`,`Связанные обращения · ${links.length}`,links.map(l=>`<div class="link-card">Обращение #${l.ticket_a===t.id?l.ticket_b:l.ticket_a}<p>${esc(l.evidence)}</p>${l.confirmed===1?'Связь подтверждена':l.confirmed===-1?'Связь отклонена':role()==='dispatcher'?`<button class="small" data-link="${l.id}" data-confirm="true">Подтвердить</button> <button class="small" data-link="${l.id}" data-confirm="false">Отклонить</button>`:'Ожидает подтверждения диспетчера'}</div>`).join(''),links.some(l=>!l.confirmed)):''}${disclosure(`ticket-${t.id}-analysis`,'Факты и основания решения',facts)}${disclosure(`ticket-${t.id}-candidates`,'Почему выбран этот специалист',`<p class="detail-text">${esc(offer?.explanation||'Допуск по компетенции, смене и нагрузке. При равенстве — давность назначения и ID.')}</p><p class="section-note">Сложность: ${t.complexity} усл. ед. · демонстрационная шкала</p>${candidates}`)}${disclosure(`ticket-${t.id}-history`,`История · ${t.events.length}`,history)}${disclosure(`ticket-${t.id}-technical`,'Технические сведения',`<p class="section-note">Версия ${t.version} · режим ${esc(t.analysis_mode)}<br>${esc(a.complexity_reason||'Сложность исправлена диспетчером')}</p>${a.llm_proposal?`<pre>${esc(JSON.stringify(a.llm_proposal,null,2))}</pre>`:''}`)}`;
 drawer.scrollTop=scroll;
}

function showModal(html){$('#modal-body').innerHTML=html;$('#modal').showModal();}
function closeModal(){$('#modal').close();}
function options(values,selected){return Object.entries(values).map(([v,l])=>`<option value="${v}" ${String(selected)===v?'selected':''}>${esc(l)}</option>`).join('');}
const formError='<div id="form-error" class="form-error" role="alert"></div>';
function newTicket(reply=null){
 const author=reply?.author_id||authorId;
 showModal(`<h2>${reply?'Уточнение к #'+reply.id:'Новое обращение'}</h2><p>Расскажите, что произошло. Мы определим маршрут и уточним недостающее.</p><form id="ticket-form" class="form-grid"><label class="field full">Что произошло?<textarea name="text" required maxlength="12000" placeholder="Что делали, что пошло не так и как это влияет на работу?"></textarea></label><label class="field">Площадка<select name="site">${['Склад-1 (Клин)','Склад-2 (Тосно)','Офис (Москва)'].map(v=>`<option ${reply?.site===v?'selected':''}>${v}</option>`).join('')}</select></label><label class="field">Табельный номер<input name="author" required maxlength="80" value="${esc(author)}" ${reply?'readonly':''}></label><div class="field full">${disclosure('new-ticket-extra','Добавить реквизиты и масштаб',`<div class="form-grid"><label class="field">Должность<input name="job" maxlength="100" placeholder="Например, оператор"></label><label class="field">Документ<input name="document" maxlength="80" placeholder="Z-118"></label><label class="field">Сотрудников затронуто<input name="affected_count" type="number" min="0" max="100000" placeholder="Не знаю"><small>Если неизвестно, оставьте пустым</small></label><label class="field">Отгрузки<select name="shipment_impact">${options(impactNames,'unknown')}</select></label></div>`)}</div>${formError}<div class="form-buttons"><button type="button" data-close-modal>Отмена</button><button class="primary" type="submit">${reply?'Добавить уточнение':'Отправить обращение'}</button></div></form>`);

 const commandKey=crypto.randomUUID();
 $('#ticket-form').onsubmit=async e=>{e.preventDefault();const f=Object.fromEntries(new FormData(e.target));f.affected_count=f.affected_count===''?null:Number(f.affected_count);if(reply)f.ticket_id=reply.id;
 const submit=e.target.querySelector('[type=submit]');submit.disabled=true;
 const success=await act(async()=>{const r=await request('/api/tickets',f,{headers:{'Content-Type':'application/json','Idempotency-Key':commandKey}});authorId=f.author;localStorage.setItem('radar-author',authorId);closeModal();selected=r.ticket_id;},reply?'Уточнение сохранено':'Обращение зарегистрировано');
 if(success){view='queue';render();openDrawer(selected);}else submit.disabled=false;
 };
}
function reasonModal(title,description,callback,label='Подтвердить'){
 showModal(`<h2>${esc(title)}</h2><p>${esc(description)}</p><form id="reason-form" class="form-grid"><label class="field full">Комментарий / причина<textarea name="reason" required maxlength="4000"></textarea></label>${formError}<div class="form-buttons"><button type="button" data-close-modal>Отмена</button><button class="primary">${esc(label)}</button></div></form>`);
 $('#reason-form').onsubmit=async e=>{e.preventDefault();const success=await act(()=>callback(new FormData(e.target).get('reason')));if(success)closeModal();};
}
function editTicket(t){
 const a=t.analysis||{};
 showModal(`<h2>Исправить анализ #${t.id}</h2><p>Диспетчер подтверждает факты с причиной. Приоритет будет пересчитан по И-5.</p><form id="edit-form" class="form-grid"><label class="field">Компетенция<select name="group_id">${options(Object.fromEntries(data.groups.map(g=>[g.id,g.name])),t.group_id)}</select></label><label class="field">Сложность<select name="complexity">${options({1:'1 усл. ед.',2:'2 усл. ед.',3:'3 усл. ед.'},t.complexity)}</select></label><label class="field">Число затронутых<input name="affected_count" type="number" min="0" max="100000" placeholder="Неизвестно" value="${a.affected_count??''}"></label><label class="field">Влияние на отгрузки<select name="shipment_impact">${options(impactNames,a.shipment_impact||'unknown')}</select></label><label class="field full">Причина исправления<textarea name="reason" required></textarea></label>${formError}<div class="form-buttons"><button type="button" data-close-modal>Отмена</button><button class="primary">Сохранить и подобрать</button></div></form>`);
 $('#edit-form').onsubmit=async e=>{e.preventDefault();const f=Object.fromEntries(new FormData(e.target));f.complexity=Number(f.complexity);f.affected_count=f.affected_count===''?null:Number(f.affected_count);const success=await act(()=>request(`/api/tickets/${t.id}/edit`,{...f,actor:'dispatcher'}));if(success){closeModal();renderDrawer();}};
}
function reassignTicket(t){
 showModal(`<h2>Назначить вручную #${t.id}</h2><p>Будет создано предложение, которое специалист должен принять. Компетенция, смена и доступность проверяются сервером.</p><form id="assign-form" class="form-grid"><label class="field full">Специалист<select name="agent_id">${data.agents.map(a=>`<option value="${esc(a.id)}">${esc(a.name)} · ${a.load}/${a.capacity}${a.groups.includes(t.group_id)?'':' · нет компетенции'}</option>`).join('')}</select></label><label class="field full"><span><input name="allow_overload" type="checkbox"> Разрешить перегрузку и превышение лимита задач</span><small>Это явное действие диспетчера, причина обязательна.</small></label><label class="field full">Причина<textarea name="reason" required></textarea></label>${formError}<div class="form-buttons"><button type="button" data-close-modal>Отмена</button><button class="primary">Предложить задачу</button></div></form>`);
 $('#assign-form').onsubmit=async e=>{e.preventDefault();const f=Object.fromEntries(new FormData(e.target));f.allow_overload=f.allow_overload==='on';const success=await act(()=>request(`/api/tickets/${t.id}/reassign`,{...f,actor:'dispatcher'}));if(success){closeModal();renderDrawer();}};
}
function editAgent(a){
 const shift=a.shifts[0];
 showModal(`<h2>${esc(a.name)}</h2><p>Вымышленный профиль. Смена задаётся в формате ISO с часовым поясом; пример: 2026-11-16T09:00:00+03:00.</p><form id="agent-form" class="form-grid"><label class="field">Ёмкость, усл. ед.<input name="capacity" type="number" min="1" max="100" value="${a.capacity}" required></label><label class="field">Параллельных задач<input name="max_tasks" type="number" min="1" max="50" value="${a.max_tasks}" required></label><label class="field full">Начало смены<input name="shift_start" value="${esc(shift?.starts_at||'2026-11-16T09:00:00+03:00')}" required></label><label class="field full">Конец смены<input name="shift_end" value="${esc(shift?.ends_at||'2026-11-16T21:00:00+03:00')}" required></label><div class="field full">Разрешённые компетенции<div class="checkbox-grid">${data.groups.map(g=>`<label><input type="checkbox" name="groups" value="${esc(g.id)}" ${a.groups.includes(g.id)?'checked':''}>${esc(g.name)}</label>`).join('')}</div></div><label class="field"><span><input type="checkbox" name="active" ${a.active?'checked':''}> Профиль активен</span></label><label class="field"><span><input type="checkbox" name="available" ${a.available?'checked':''}> Принимает новые</span></label>${formError}<div class="form-buttons"><button type="button" data-close-modal>Отмена</button><button class="primary">Сохранить профиль</button></div></form>`);
 $('#agent-form').onsubmit=async e=>{e.preventDefault();const fd=new FormData(e.target),f=Object.fromEntries(fd);f.capacity=Number(f.capacity);f.max_tasks=Number(f.max_tasks);f.groups=fd.getAll('groups');f.active=fd.has('active');f.available=fd.has('available');const success=await act(()=>request(`/api/agents/${a.id}`,f));if(success)closeModal();};
}
function demoSettings(){
 showModal(`<h2>Управление демонстрацией</h2><p>Исходные сообщения импортированы, но поступают только по вашему шагу. «Весь Excel» — отдельный режим анализа. Сброс удаляет все текущие обращения, включая введённые вручную.</p><form id="settings-form" class="form-grid"><label class="field full">Набор исходных данных<select name="dataset_id">${data.datasets.map(d=>`<option value="${esc(d.id)}" ${d.id===data.settings.replay_dataset?'selected':''}>${esc(d.name)} · ${d.arrived}/${d.total}</option>`).join('')}</select></label><label class="field">Срок предложения, сек.<input name="offer_seconds" type="number" min="5" max="3600" value="${data.settings.offer_seconds}" required></label><label class="field">Сигнал ожидания, сек.<input name="long_wait_seconds" type="number" min="10" max="86400" value="${data.settings.long_wait_seconds}" required></label><label class="field">Вес задач в ожидании ответа<input name="waiting_weight" type="number" min="0" max="1" step="0.1" value="${data.settings.waiting_weight}" required></label><label class="field">Сложность по умолчанию<select name="default_complexity">${options({1:'1',2:'2',3:'3'},data.settings.default_complexity)}</select></label>${formError}<div class="form-buttons"><button class="primary">Сохранить настройки</button></div></form><div class="actions"><button id="all-excel">Анализ всего Excel</button><button id="wall-clock">Реальное время</button><button class="danger" id="reset-demo">Сбросить демо…</button></div><label class="field">Импорт исходного XLSX<input id="import-file" type="file" accept=".xlsx"><small>Импорт атомарный и идемпотентный. Группы и инструкции входят в файл.</small></label>`);
 $('#settings-form').onsubmit=async e=>{e.preventDefault();const f=Object.fromEntries(new FormData(e.target));delete f.dataset_id;for(const k of Object.keys(f))f[k]=Number(f[k]);const success=await act(()=>request('/api/settings',f));if(success)closeModal();};
 $('#all-excel').onclick=()=>act(async()=>{await request('/api/replay',{action:'all',dataset_id:new FormData($('#settings-form')).get('dataset_id')});closeModal();},'Обработан весь Excel; это не пошаговый replay');
 $('#wall-clock').onclick=()=>act(async()=>{await request('/api/replay',{action:'wall'});closeModal();},'Включено реальное время');
 $('#reset-demo').onclick=()=>{showModal(`<h2>Сбросить демонстрацию?</h2><p>Будут удалены все текущие обращения, назначения, уведомления и настройки профилей. Введённые вручную заявки тоже удалятся. Исходные Excel останутся. Введите <b>СБРОСИТЬ</b>.</p><form id="reset-form" class="form-grid"><label class="field full">Подтверждение<input name="confirmation" required autocomplete="off"></label>${formError}<div class="form-buttons"><button type="button" data-close-modal>Отмена</button><button class="danger">Удалить текущие данные</button></div></form>`);$('#reset-form').onsubmit=async e=>{e.preventDefault();const success=await act(()=>request('/api/reset',Object.fromEntries(new FormData(e.target))),'Демонстрация сброшена');if(success){selected=null;closeDrawer();closeModal();}};};
 $('#import-file').onchange=async e=>{const f=e.target.files[0];if(!f)return;await act(async()=>{const r=await request('/api/import',{}, {raw:await f.arrayBuffer(),headers:{'Content-Type':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}});toast(r.duplicate?'Этот набор уже импортирован':`Импортировано ${r.messages} сообщений`);closeModal();},'');};
}
$('#navigation').onclick=e=>{const b=e.target.closest('[data-view]');if(b){view=b.dataset.view;closeDrawer();render();}};
$('#role').onchange=()=>{tab='active';search='';group='';site='';stateFilter='';selected=null;closeDrawer();$('#identity').dataset.signature='';view='queue';render();};
$('#identity').onchange=()=>{if(role()==='author'){authorId=$('#identity').value;localStorage.setItem('radar-author',authorId);}closeDrawer();render();};
$('#new-ticket').onclick=()=>newTicket();
$('#replay-next').onclick=()=>act(()=>request('/api/replay',{action:'next'}),'Поступило следующее сообщение');
$('#advance').onclick=()=>act(()=>request('/api/replay',{action:'advance',seconds:60}),'Демонстрационные часы продвинуты до следующего поступления');
$('#demo-menu').onclick=demoSettings;
$('#stats').onclick=e=>{if(e.target.closest('#team-shortcut')){view='team';render();}};
$('#drawer-overlay').onclick=closeDrawer;
$('#content').oninput=e=>{if(e.target.id==='search'){search=e.target.value;renderQueue();}};
$('#content').onchange=e=>{if(e.target.id==='group-filter'){group=e.target.value;renderQueue();}if(e.target.id==='site-filter'){site=e.target.value;renderQueue();}if(e.target.id==='state-filter'){stateFilter=e.target.value;renderQueue();}};
$('#content').onkeydown=e=>{if((e.key==='Enter'||e.key===' ')&&e.target.matches('[data-ticket]')){e.preventDefault();openDrawer(e.target.dataset.ticket);}};
$('#content').onclick=e=>{
 const ticket=e.target.closest('[data-ticket]');if(ticket){openDrawer(ticket.dataset.ticket);return;}
 const b=e.target.closest('button');if(!b)return;
 if(b.id==='toggle-filters'){filtersOpen=!filtersOpen;renderQueue();$('#toggle-filters').focus();}
 if(b.id==='clear-filters'){group='';site='';stateFilter='';renderQueue();}
 if(b.id==='retry-notices')act(()=>request('/api/notifications/retry'));
 if(b.dataset.tab){tab=b.dataset.tab;renderQueue();}
 if(b.dataset.go){view=b.dataset.go;render();}
 if(b.dataset.replay)act(()=>request('/api/replay',{action:b.dataset.replay}),'Поступило первое сообщение');
 if(b.dataset.availability){const a=data.agents.find(a=>a.id===b.dataset.availability);act(()=>request(`/api/agents/${a.id}`,{available:!a.available}));}
 if(b.dataset.editAgent)editAgent(data.agents.find(a=>a.id===b.dataset.editAgent));
};
$('#drawer').onclick=e=>{
 const b=e.target.closest('button');if(!b)return;
 if(b.id==='close-drawer'){closeDrawer();return;}
 if(b.dataset.offerAction){const fn=reason=>request(`/api/offers/${b.dataset.offer}/${b.dataset.offerAction}`,{agent_id:identity(),reason});if(b.dataset.offerAction==='decline')reasonModal('Отказаться от предложения','Резерв освободится, система попробует следующего допустимого кандидата.',fn,'Отказаться');else act(()=>fn(''),'Задача принята');return;}
 if(b.dataset.link){act(()=>request(`/api/links/${b.dataset.link}`,{confirmed:b.dataset.confirm==='true'}),'Решение о связи сохранено');return;}
 if(b.dataset.action){const t=data.tickets.find(t=>t.id===Number(b.dataset.id)),action=b.dataset.action;
  if(action==='reply'){newTicket(t);return;}
  if(action==='edit'){editTicket(t);return;}
  if(action==='reassign'){reassignTicket(t);return;}
  const fn=reason=>request(`/api/tickets/${t.id}/${action}`,{actor:identity(),reason});
  if(['clarify','block','resolve','close'].includes(action)){reasonModal({clarify:'Запросить сведения',block:'Заблокировать задачу',resolve:'Завершить обращение',close:'Закрыть без подтверждения решения'}[action],'Комментарий сохранится в истории и будет виден автору.',fn);return;}
  act(()=>fn(''));
 }
};
document.addEventListener('toggle',e=>{if(e.target.dataset?.disclosure)disclosures.set(e.target.dataset.disclosure,e.target.open);},true);
document.addEventListener('click',e=>{if(e.target.closest('[data-close-modal]'))closeModal();});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!$('#modal').open)closeDrawer();});
$('#modal').addEventListener('close',()=>{if(selected!==null)renderDrawer();});
$('#content').innerHTML='<div class="loading">Загружаем смену…</div>';
refresh();setInterval(()=>{if(!$('#modal').open&&!busy)refresh();},3000);
