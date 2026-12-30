"use strict";
const $=id=>document.getElementById(id);
const roleDefaults={
 empress:{name:"Аурэйя",title:"Императрица",description:"Гордая, проницательная, рассудительная.",letter:"A",greeting:"Я выслушаю тебя и, если нужно, призову сестёр. С чего начнём, хозяин?"},
 elder:{name:"Сэйра",title:"Старшая сестра",description:"Спокойная, внимательная и строгая к деталям.",letter:"S",greeting:"Позволь мне помочь с твоими делами. Мы разберёмся спокойно и по порядку."},
 younger:{name:"Мию",title:"Младшая сестра",description:"Любопытная, находчивая, с искрой озорства.",letter:"M",greeting:"У меня уже столько вопросов к миру! Что сегодня будем искать, изучать или придумывать?"}
};
let currentAgent="empress", currentTab="chat", data=null,csrf="",loadVersion=0,busy=false;
const drafts={}, contextByAgent={}, councilByAgent={};
let modalVersion=0;
const e=(tag,cls="",content)=>{const x=document.createElement(tag);if(cls)x.className=cls;if(content!==undefined)x.textContent=String(content);return x};
const button=(text,handler,cls="secondary")=>{const b=e("button",cls,text);b.type="button";b.addEventListener("click",handler);return b};
const append=(p,...children)=>{for(const child of children){if(child!=null)p.append(child)}return p};
const rows=(x)=>Array.isArray(x)?x:[];
const roles=()=>data?.roles||data?.conversation?.roles||roleDefaults;
const role=id=>({...roleDefaults[id],...(roles()[id]||{})});
const state=()=>data?.conversation||{};
const mem=()=>data?.memory||{};
const work=()=>data?.tools||{};
const formatDate=v=>{if(!v)return"Без срока";const d=new Date(v);return Number.isNaN(d.getTime())?String(v):d.toLocaleString("ru-RU",{day:"2-digit",month:"short",year:"numeric",hour:"2-digit",minute:"2-digit"})};
const labelKind={fact:"Факт",preference:"Предпочтение",archive:"Архив",result:"Результат беседы"};
function readDraft(id){try{return localStorage.getItem("aureiya-draft-"+id)||""}catch{return""}}
function saveDraft(){drafts[currentAgent]=$("message").value;try{localStorage.setItem("aureiya-draft-"+currentAgent,drafts[currentAgent])}catch{}}
async function api(path,body){
 const opts={cache:"no-store"};
 if(body!==undefined){opts.method="POST";opts.headers={"Content-Type":"application/json","X-CSRF-Token":csrf};opts.body=JSON.stringify(body)}
 const res=await fetch(path,opts);
 let json;try{json=await res.json()}catch{throw Error("Сервер вернул неожиданный ответ")}
 if(!res.ok||json.ok===false)throw Error(json.error||"Ошибка сервера "+res.status);
 return json.data??json;
}
function status(text="",error=false){$("status").textContent=text;$("status").classList.toggle("error",error)}
function error(err){status(err?.message||String(err),true)}
function setBusy(next){busy=next;$("send").disabled=next;$("message").readOnly=next;for(const c of document.querySelectorAll("[data-agent]"))c.disabled=next;for(const c of document.querySelectorAll(".tabs button"))c.disabled=next;$("settings").disabled=next;document.querySelector(".core[data-agent='"+currentAgent+"']").classList.toggle("working",next)}
function header(){
 const r=role(currentAgent);$("role-avatar").textContent=r.letter;$("role-avatar").className="role-avatar "+currentAgent;$("role-name").textContent=r.name;$("role-caption").textContent=String(r.title||"").toUpperCase();$("role-desc").textContent=r.description;
 const c=state();$("model-indicator").textContent=c.configured?c.model+(c.price==="free"?" · Бесплатно":c.price==="public_preview"?" · Preview":""):(c.model?"Нужен API-ключ":"Модель не выбрана");$("model-indicator").classList.toggle("free-model",c.price==="free");$("model-indicator").title=c.model||"Настройте модель Cloud.ru";
 $("council-field").hidden=currentAgent!=="empress";
 $("include-memory").checked=Boolean(contextByAgent[currentAgent]?.length);
 for(const b of document.querySelectorAll("[data-agent]")){const selected=b.dataset.agent===currentAgent;b.classList.toggle("selected",selected);b.setAttribute("aria-pressed",String(selected))}
 $("footer-status").textContent=data?"Хранение на этом компьютере":"Нет соединения с локальным сервером"
}
async function refresh(render=true){
 const version=++loadVersion,agent=currentAgent;
 const incoming=await api("/api/state?agent="+encodeURIComponent(agent));
 if(version!==loadVersion||agent!==currentAgent)return;
 data=incoming;pruneContext();header();if(render)renderPanel();
}
function renderPanel(){if(currentTab==="chat")renderChat();if(currentTab==="memory")renderMemory();if(currentTab==="tools")renderTools();if(currentTab==="growth")renderGrowth()}
function showTab(tab){currentTab=tab;for(const b of document.querySelectorAll(".tabs button")){const active=b.dataset.tab===tab;b.classList.toggle("active",active);b.setAttribute("aria-selected",String(active))}for(const name of ["chat","memory","tools","growth"])$(name+"-panel").hidden=name!==tab;renderPanel()}
async function selectAgent(agent){if(agent===currentAgent||busy)return;saveDraft();councilByAgent[currentAgent]=$("council").checked;currentAgent=agent;data=null;status();$("message").value=drafts[agent]??readDraft(agent);$("council").checked=!!councilByAgent[agent];header();showTab("chat");try{await refresh()}catch(err){error(err)}}
function empty(text){return e("div","empty",text)}
function tag(text,cls=""){return e("span","tag "+cls,text)}
function panelHeading(title,description,action){const div=e("div","panel-heading"),copy=append(e("div"),e("h3","",title),e("p","",description));return append(div,copy,action)}
function section(title){return e("h4","section-title",title)}
function reportCard(report){const c=e("div","report-card");return append(c,e("div","msg-label",role(report.agent).name+" · доклад"),e("div","message-text",report.content||report.answer||""))}
function renderChat(){
 const host=$("messages"),atEnd=host.scrollHeight-host.scrollTop-host.clientHeight<50;host.replaceChildren();
 const messages=rows(state().messages);
 if(!messages.length){const welcome=e("div","welcome");append(welcome,e("div","welcome-mark","✧"),e("h3","","Добро пожаловать"),e("p","",role(currentAgent).greeting));host.append(welcome)}
 const requests=new Map(rows(state().requests).map(x=>[x.request_id,x]));
 for(const m of messages){const user=m.role==="user",node=e("article","message "+(user?"user":"assistant"));append(node,e("div","msg-label",user?"Хозяин":role(currentAgent).name),e("div","message-text",m.content||""),m.created_at?e("time","",formatDate(m.created_at)):null);if(!user){const q=requests.get(m.request_id);if(q&&rows(q.reports).length){const details=e("details","preview-block");details.append(e("summary","","Доклады сестёр · "+q.reports.length));for(const rep of q.reports)details.append(reportCard(rep));node.append(details)}}host.append(node)}
 for(const q of rows(state().requests).filter(x=>["unknown","failed","cancelled","partial"].includes(x.status))){
  const item=e("article","card");append(item,e("div","meta","Поручение · "+q.status),e("p","",q.error||"Результат не подтверждён. Повторный вызов не выполняется автоматически."));for(const rep of rows(q.reports))item.append(reportCard(rep));host.append(item)
 }
 if(atEnd||messages.length<=2)host.scrollTop=host.scrollHeight;
}
function modal(title){modalVersion++;$("modal-title").textContent=title;$("modal-content").replaceChildren();if(!$("modal").open)$("modal").showModal();return $("modal-content")}
function closeModal(){modalVersion++;if($("modal").open)$("modal").close()}
function field(label,input,hint){return append(e("label","form-field"),e("span","",label),input,hint?e("span","fine",hint):null)}
function input(type="text",value="",placeholder=""){const x=e("input");x.type=type;x.value=value??"";x.placeholder=placeholder;return x}
function textarea(value="",placeholder="",rowsCount=4){const x=e("textarea");x.rows=rowsCount;x.value=value??"";x.placeholder=placeholder;return x}
function select(options,value){const s=e("select");for(const [v,t] of options){const o=e("option","",t);o.value=v;s.append(o)}if(value!==undefined)s.value=value;return s}
function checkbox(label,value=false){const x=input("checkbox");x.checked=value;return {node:append(e("label","check"),x,e("span","",label)),input:x}}
function formFooter(form,caption="Сохранить"){const submit=e("button","primary",caption);submit.type="submit";form.append(append(e("div","form-actions"),button("Отмена",closeModal,"secondary"),submit));return submit}
function formDialog(title,fields,onSubmit,caption="Сохранить"){
 const host=modal(title),form=e("form"),version=modalVersion;append(form,...fields);const submit=formFooter(form,caption);const msg=e("p","field-hint");form.append(msg);
 form.addEventListener("submit",async evt=>{evt.preventDefault();submit.disabled=true;msg.textContent="";try{await onSubmit();if(modalVersion===version)closeModal()}catch(err){msg.textContent=err.message;msg.style.color="#f2a4a4"}finally{submit.disabled=false}});
 host.append(form);return form
}
async function mutate(path,payload,message){const agent=currentAgent,result=await api(path,{agent,...payload});if(agent===currentAgent){await refresh();if(message)status(message)}return result}
function configure(){
 const model=input("text",state().model||"","Точный ID модели Cloud.ru"),key=input("password","","API-ключ"),clear=checkbox("Удалить сохранённый в памяти ключ");
 key.autocomplete="off"; model.required=true; model.maxLength=200;
 const free=checkbox("Только бесплатные и Preview по тарифу",true),manual=checkbox("Разрешаю выбор платной или непроверенной модели",false),previewConsent=checkbox("Проверил в Cloud.ru: входные и выходные токены GigaChat Preview стоят 0 ₽",!!state().preview_confirmed);
 const search=input("search","","Поиск по названию или ID"),list=e("select","catalog-list"),catalogStatus=e("p","field-hint","Каталог ещё не загружен."),details=e("p","fine"),stats=e("div","catalog-stats");
 const refreshButton=button("Загрузить модели",()=>load(true),"secondary");
 let result=null,loading=false;
 const pricing=append(e("a","","Тарифы Cloud.ru"));pricing.href="https://cloud.ru/products/evolution-ai-factory/catalog-foundation-models";pricing.target="_blank";pricing.rel="noopener noreferrer";
 const catalog=append(e("div","catalog-box"),append(e("div","panel-heading"),e("h4","","Модели Cloud.ru"),refreshButton),catalogStatus,stats,free.node,search,list,details,pricing);
 const rowFor=()=>rows(result?.models).find(x=>x.id===model.value.trim()&&(result?.fresh||x.price==="public_preview"))||null;
 const paintDetails=()=>{const r=rowFor();details.textContent=r?(r.price==="free"?"Бесплатно: обе ставки API равны 0.":r.price==="public_preview"?"Бесплатный Preview по публичному тарифу Cloud.ru на "+r.tariff_checked_date+". Текущий доступ и цена по API не подтверждены.":r.price==="paid"?"В каталоге указана ненулевая стоимость.":"Цена не подтверждена однозначно.")+(r.context_length?" Контекст: "+r.context_length.toLocaleString("ru-RU"):""):"Вручную введённый ID не подтверждён свежим каталогом.";const isFree=Boolean(r?.price==="free"&&r.chat),isPreview=Boolean(r?.price==="public_preview");list.classList.toggle("free-model",isFree);details.classList.toggle("free-text",isFree);manual.node.hidden=isFree||isPreview;previewConsent.node.hidden=!isPreview;if(manual.node.hidden)manual.input.checked=false};
 function render(){
  const all=rows(result?.models),q=search.value.toLowerCase().trim(),filtered=all.filter(x=>(!free.input.checked||(x.chat&&(x.price==="free"||x.price==="public_preview")))&&(!q||(x.id+" "+x.name).toLowerCase().includes(q)));
  list.replaceChildren();const neutral=e("option","","Выбрать модель…");neutral.value="";list.append(neutral);
  for(const [label,pred] of [["Бесплатные по API",x=>x.chat&&x.price==="free"],["Бесплатный Preview по публичному тарифу",x=>x.chat&&x.price==="public_preview"],["Платные",x=>x.chat&&x.price==="paid"],["Цена не подтверждена",x=>x.chat&&!["free","paid","public_preview"].includes(x.price)],["Не для чата / маршрутизаторы",x=>!x.chat]]){
   const group=e("optgroup");group.label=label;for(const m of filtered.filter(pred)){const o=e("option","",m.id+(m.price==="free"?" · 0 ₽":m.price==="public_preview"?" · Preview, тариф 0 ₽":""));o.value=m.id;o.disabled=!m.chat;group.append(o)}if(group.children.length)list.append(group);
  }
  list.value=filtered.some(x=>x.id===model.value.trim()&&x.chat)?model.value.trim():"";
  list.disabled=!filtered.length;stats.replaceChildren();append(stats,tag("Всего: "+all.length),tag("Бесплатных по API: "+(result?.fresh?result.free_count??0:0),result?.fresh&&result.free_count?"free-tag":""),result?.preview_count?tag("Preview по тарифу: "+result.preview_count):null);
  catalogStatus.textContent=(result?.error?"Не удалось обновить API. "+result.error:result?.fresh?"Обновлено: "+formatDate(result.checked_at):"Нет актуальных данных API.")+(result?.preview_count?" GigaChat Preview можно выбрать по публичным тарифам.":result?.preview_conflict?" API сообщил платную или противоречивую цену GigaChat: Free First заблокирован.":result?.fresh&&!result.free_count?" Подтверждённых бесплатных чат-моделей нет.":"");
  paintDetails();
 }
 async function load(saveKey=false){
  if(loading)return;loading=true;refreshButton.disabled=true;catalogStatus.textContent="Загружаю список моделей…";
  try{
   if(saveKey&&(key.value||clear.input.checked)){await api("/api/chat/configure",{key:clear.input.checked?"":key.value});key.value="";clear.input.checked=false;}
   result=await api("/api/chat/catalog",{});
   if(result.loading){catalogStatus.textContent="Каталог уже обновляется. Повтори загрузку через несколько секунд.";return}
   render();return true;
  }catch(err){result=null;render();catalogStatus.textContent=err.message;return false}finally{loading=false;refreshButton.disabled=false}
 }
 list.addEventListener("change",()=>{if(list.value){model.value=list.value;manual.input.checked=false;previewConsent.input.checked=false;paintDetails()}});model.addEventListener("input",()=>{manual.input.checked=false;previewConsent.input.checked=false;paintDetails()});search.addEventListener("input",render);free.input.addEventListener("change",render);
 formDialog("Настройки модели",[field("API-ключ",key,"Ключ находится только в памяти сервера. Пустое поле сохраняет текущий ключ."),clear.node,catalog,field("Выбранная модель",model,"Можно ввести точный ID вручную, если каталог недоступен."),manual.node,previewConsent.node,e("p","field-hint","Загрузка каталога не вызывает генерацию. Бесплатность по API основана на двух явных нулевых ставках. Preview по публичному тарифу требует твоего подтверждения. Тарифы и лимиты могут изменяться.")],async()=>{
  if(loading)throw Error("Дождись загрузки каталога");
  const changed=Boolean(key.value||clear.input.checked);
  if(changed&&!(await load(true)))throw Error("Не удалось обновить ключ или каталог.");
  const r=rowFor(),isFree=r?.price==="free"&&r.chat,isPreview=r?.price==="public_preview";
  if(r&&!r.chat)throw Error("Эта модель не подходит для чата.");
  if(isPreview&&!previewConsent.input.checked)throw Error("Подтверди актуальный тариф 0 ₽ для GigaChat Preview.");
  if(!isFree&&!isPreview&&!manual.input.checked)throw Error("Выбери бесплатную модель или явно разреши неподтверждённую стоимость.");
  await api("/api/chat/configure",{model:model.value.trim(),free_only:Boolean(isFree||isPreview),...(isPreview?{preview_confirm:true}:{})});
  key.value="";await refresh();status(isFree||isPreview?"Модель выбрана. Free First включён.":"Настройки сохранены. Модель не вызывалась.");
 },"Сохранить");
 paintDetails();
 // Catalog is public and read-only; it is loaded automatically when settings open.
 load(false);
}
function lessonContext(l){return "Урок ("+(l.outcome==="helped"?"Помогло":"Не помогло")+", оценка "+l.rating+"/5): "+l.method}
function pruneContext(){const available=new Map(contextItems().map(x=>[x.id,x.text]));contextByAgent[currentAgent]=(contextByAgent[currentAgent]||[]).filter(x=>available.get(x.id)===x.text)}
function contextItems(){const out=[];for(const r of rows(mem().records).filter(x=>x.active!==false)){out.push({id:"r:"+r.id,text:(r.title||labelKind[r.kind]||"Запись")+": "+(r.text||"")})}for(const l of [...rows(mem().lessons),...rows(mem().shared)].filter(x=>x.active!==false)){out.push({id:"l:"+l.id,text:lessonContext(l)})}return out}
async function chooseContext(){const agent=currentAgent,host=modal("Контекст беседы"),version=modalVersion,items=contextItems(),chosen=new Set((contextByAgent[currentAgent]||[]).map(x=>x.id)),checks=[];host.append(e("p","field-hint","Выбери только те записи, которые разрешаешь передать модели. Остальной архив останется на компьютере."));
 const q=$("message").value.trim().slice(0,500);if(q){try{const ranked=await api("/api/memory/search",{agent,query:q});if(version!==modalVersion||agent!==currentAgent)return;const rank=new Map(rows(ranked.matches).map((x,i)=>[(x.type==="lesson"?"l:":"r:")+x.id,i]));items.sort((a,b)=>(rank.get(a.id)??10000)-(rank.get(b.id)??10000));if(rank.size)host.append(e("p","fine","Сначала показаны совпадения с текущим сообщением."))}catch{}}
 const list=e("div");for(const item of items){const row=checkbox(item.text,chosen.has(item.id));row.node.className="card check";row.node.style.display="flex";row.node.style.alignItems="flex-start";row.node.style.overflowWrap="anywhere";row.node.querySelector("span").style.whiteSpace="pre-wrap";checks.push({item,input:row.input});list.append(row.node)}if(!items.length)list.append(empty("Сначала сохрани факты или уроки во вкладке «Память»."));host.append(list,append(e("div","form-actions"),button("Отмена",()=>{closeModal();header()}),button("Применить",()=>{const selected=checks.filter(x=>x.input.checked).map(x=>x.item);if(selected.map(x=>x.text).join("\n\n").length>12000){host.append(e("p","field-hint","Контекст длиннее 12 000 символов. Выбери меньше записей."));return}contextByAgent[currentAgent]=selected;header();closeModal()},"primary"))); }
function formatCalls(preview,host){for(const [i,call] of rows(preview.calls).entries()){const block=e("details","preview-block");block.open=true;block.append(e("summary","",String(i+1)+". "+role(call.agent).name));for(const m of rows(call.messages)){block.append(e("div","meta",m.role),e("pre","",typeof m.content==="string"?m.content:JSON.stringify(m,null,2)))}host.append(block)}}
function sendPreview(preview,original,agent){const host=modal("Подтверждение отправки");append(host,e("p","",preview.model+" · "+preview.call_count+" вызов(а)"),e("p","field-hint",(preview.price==="free"?"По свежему каталогу API обе цены нулевые. Free First: "+(preview.free_only?"включён":"не включён")+". ":preview.price==="public_preview"?"GigaChat Preview: публичный тариф на "+preview.public_tariff_date+" и подтверждение владельца. Текущий тариф по API не подтверждён. ":preview.price==="paid"?"В каталоге указана платная модель. ":"Стоимость не подтверждена. ")+ "Выбранные сообщения будут переданы Cloud.ru. Если ответ потеряется, повторной отправки автоматически не будет."));if(preview.mode==="council")host.append(e("p","field-hint","Доклады выбранных сестёр создаются независимо и будут вставлены в указанные места итогового запроса императрицы."));formatCalls(preview,host);host.append(append(e("div","form-actions"),button("Отмена",closeModal),button("Подтвердить",async()=>{closeModal();setBusy(true);status("Поручение отправляется…");try{const result=await api("/api/chat/send",{agent,request_id:preview.request_id});if(result.status==="completed"||result.status==="complete"||result.status==="success"){if($("message").value.trim()===original){$("message").value="";saveDraft()}contextByAgent[agent]=[];status(result.memory_warning||"Ответ сохранён локально.",Boolean(result.memory_warning));}else status(result.error||"Статус: "+result.status,true);await refresh()}catch(err){error(err);try{await refresh()}catch{}}finally{setBusy(false);}},"primary")))}
async function prepare(text,agent,agents,history){
 if(!state().configured){configure();return}
 try{setBusy(true);status("Подготовка контекста…");await refresh(false);const context=(contextByAgent[agent]||[]).map(x=>x.text).join("\n\n");if(context.length>12000)throw Error("Контекст длиннее 12 000 символов. Выбери меньше записей.");const request={agent,text,mode:agents.length?"council":"direct",agents,context,history};if(context)request.context_refs=(contextByAgent[agent]||[]).map(x=>x.id);const preview=await api("/api/chat/preview",request);status();sendPreview(preview,text,agent)}catch(err){error(err)}finally{setBusy(false)}
}
$("composer").addEventListener("submit",evt=>{evt.preventDefault();if(busy)return;const text=$("message").value.trim();if(!text)return;saveDraft();const agent=currentAgent;if(agent==="empress"&&$("council").checked){const a=checkbox("Сэйра · анализ и проверка",true),b=checkbox("Мию · поиск идей",true),h=checkbox("Включить историю беседы императрицы",true);formDialog("Состав совета",[a.node,b.node,h.node,e("p","field-hint","Сёстры увидят только исходное поручение и явно выбранный контекст, затем императрица соберёт ответ.")],async()=>{if(!a.input.checked&&!b.input.checked)throw Error("Выбери хотя бы одну сестру");const picked=[];if(a.input.checked)picked.push("elder");if(b.input.checked)picked.push("younger");await prepare(text,agent,picked,h.input.checked)},"Посмотреть контекст")}else prepare(text,agent,[],true)});
$("message").addEventListener("input",saveDraft);$("message").addEventListener("keydown",evt=>{if(evt.key==="Enter"&&(evt.ctrlKey||evt.metaKey)&&!busy){evt.preventDefault();$("composer").requestSubmit()}});
$("include-memory").addEventListener("change",()=>{if($("include-memory").checked)chooseContext();else contextByAgent[currentAgent]=[]});
function addMemory(){
 const kind=select([["fact","Факт"],["preference","Предпочтение"],["archive","Архивная запись"]],"fact"),title=input("text","","Короткое название"),text=textarea();
 title.required=true;text.required=true;title.maxLength=180;text.maxLength=12000;
 formDialog("Сохранить в память",[field("Тип",kind),field("Название",title),field("Содержание",text)],()=>mutate("/api/memory/add",{kind:kind.value,title:title.value.trim(),text:text.value.trim()},"Запись сохранена."));}
function memoryCard(r){const card=e("article","card");append(card,append(e("div","card-head"),e("h4","",r.title||"Запись"),tag(labelKind[r.kind]||r.kind||"Память")),e("p","detail",r.text||""),e("div","meta",r.created_at?formatDate(r.created_at):""));const actions=e("div","actions");actions.append(button("В контекст",()=>{const item={id:"r:"+r.id,text:(r.title||labelKind[r.kind]||"Запись")+": "+(r.text||"")};const list=contextByAgent[currentAgent]||[];if(!list.some(x=>x.id===item.id))list.push(item);contextByAgent[currentAgent]=list;header();status("Запись выбрана. Передача только после подтверждения.")},"chip-button"));if(r.kind==="result"||r.kind==="archive")actions.append(button("Извлечь урок",()=>reviewDialog(r),"chip-button"));actions.append(button("Отозвать",()=>confirmAction("Отозвать запись?","Связанные уроки потеряют актуальность. Это не удалит сообщения чата.",()=>mutate("/api/memory/revoke",{kind:"record",id:r.id},"Запись отозвана.")),"danger"));card.append(actions);return card}
function confirmAction(title,text,action){const host=modal(title);host.append(e("p","",text),append(e("div","form-actions"),button("Отмена",closeModal),button("Подтвердить",async evt=>{const trigger=evt.currentTarget;trigger.disabled=true;try{await action();closeModal()}catch(err){host.append(e("p","field-hint",err.message));trigger.disabled=false}},"primary")))}
function reviewDialog(record){const method=textarea("","Какой способ работы нужно запомнить?"),outcome=select([["helped","Помогло"],["failed","Не помогло"]]),rating=select([["5","5 — отлично"],["4","4 — хорошо"],["3","3 — недостаточно"],["2","2 — плохо"],["1","1 — ошибка"]],"5");method.required=true;method.maxLength=1500;outcome.addEventListener("change",()=>rating.value=outcome.value==="helped"?"5":"3");formDialog("Урок из результата",[e("p","field-hint","Источник: "+record.title),field("Метод / вывод",method),field("Результат",outcome),field("Твоя оценка",rating),e("p","field-hint","Оценка подтверждает твой опыт, а не переобучает модель.")],()=>mutate("/api/memory/review",{source_id:record.id,method:method.value.trim(),outcome:outcome.value,rating:Number(rating.value)},"Урок сохранён."))}
function lessonCard(l,shared=false){const card=e("article","card");append(card,append(e("div","card-head"),e("h4","",l.method||"Урок"),tag(l.outcome==="helped"?"Помогло":"Не помогло")),e("p","detail","Оценка: "+(l.rating??"—")+" / 5"),e("div","meta",(shared?"От "+role(l.agent).name:"Личный опыт")+" · "+(l.created_at?formatDate(l.created_at):"")));const acts=e("div","actions");acts.append(button("В контекст",()=>{const item={id:"l:"+l.id,text:lessonContext(l)};const list=contextByAgent[currentAgent]||[];if(!list.some(x=>x.id===item.id))list.push(item);contextByAgent[currentAgent]=list;header();status("Урок выбран для следующего подтверждения.")},"chip-button"));if(!shared){if(l.outcome==="helped")acts.append(button("Поделиться",()=>shareDialog(l),"chip-button"));if(rows(l.recipients).length){card.append(e("p","fine","Доступ: "+l.recipients.map(a=>role(a).name).join(", ")));acts.append(button("Закрыть доступ",()=>confirmAction("Прекратить обмен?","Личный урок сохранится.",()=>mutate("/api/memory/revoke",{kind:"share",id:l.id},"Обмен отозван.")),"chip-button"))}acts.append(button("Отозвать урок",()=>confirmAction("Отозвать урок?","Урок и доступ к нему станут неактивными.",()=>mutate("/api/memory/revoke",{kind:"lesson",id:l.id},"Урок отозван.")),"danger"))}card.append(acts);return card}
function shareDialog(l){const others=Object.keys(roleDefaults).filter(a=>a!==currentAgent),checks=others.map(a=>({a,...checkbox(role(a).name,rows(l.recipients).includes(a))}));formDialog("Обмен опытом",[e("p","field-hint","Сёстры получат только выбранный урок, не его личный источник."),...checks.map(x=>x.node)],()=>mutate("/api/memory/share",{id:l.id,recipients:checks.filter(x=>x.input.checked).map(x=>x.a)},"Доступ обновлён."),"Поделиться")}
function renderMemory(){
 const host=$("memory-panel");host.replaceChildren(panelHeading("Личный архив","Факты, предпочтения и источники опыта. Данные разделены по личностям.",button("+ Запись",addMemory,"primary")));
 const query=input("search","","Найти в личной памяти"),form=e("form","search-row"),results=e("div");const submit=e("button","secondary","Найти");submit.type="submit";form.append(query,submit);form.addEventListener("submit",async evt=>{evt.preventDefault();if(!query.value.trim())return;try{const r=await api("/api/memory/search",{agent:currentAgent,query:query.value.trim()});results.replaceChildren(section("Результаты поиска"));for(const item of rows(r.matches))results.append(item.type==="lesson"?lessonCard(item,item.agent!==currentAgent):memoryCard(item));if(!rows(r.matches).length)results.append(empty("Совпадения не найдены."))}catch(err){error(err)}});host.append(form,results);
 const records=rows(mem().records).filter(x=>x.active!==false);if(!records.length)host.append(empty("Пока нет сохранённых записей."));else for(const r of records)host.append(memoryCard(r));
 const shared=rows(mem().shared).filter(x=>x.active!==false);host.append(section("Общий опыт"));if(!shared.length)host.append(empty("Подтверждённые уроки других личностей появятся здесь после обмена."));else for(const l of shared)host.append(lessonCard(l,true));
}
function metric(label,value){return append(e("div","metric"),e("strong","",value??0),e("small","",label))}
function renderGrowth(){
 const host=$("growth-panel");host.replaceChildren(panelHeading("Летопись развития","Измеряем подтверждённые результаты, а не вымышленные уровни силы."));
 const m=mem().metrics||{},grid=e("div","metric-grid");for(const [title,key] of [["Результаты бесед","completed_results"],["Проверено уроков","reviewed"],["Удачный опыт","helped"],["Ошибки","failed"],["Получено уроков","received_lessons"],["Средняя оценка","mean_rating"]])grid.append(metric(title,m[key]??(key==="mean_rating"?"—":0)));host.append(grid,e("p","field-hint","Рост основан на оценках хозяина и сохранённом опыте. Самообучение не изменяет параметры модели Cloud.ru."),section("Личные уроки"));
 const lessons=rows(mem().lessons).filter(x=>x.active!==false);if(!lessons.length)host.append(empty("После завершённой беседы или архивной записи выбери «Извлечь урок» в памяти."));else for(const l of lessons)host.append(lessonCard(l));
 const shared=rows(mem().shared).filter(x=>x.active!==false);host.append(section("Уроки других личностей"));if(!shared.length)host.append(empty("Пока никто не поделился своим опытом."));else for(const l of shared)host.append(lessonCard(l,true))
}
function addTask(t=null){
 const title=input("text",t?.title||""),note=textarea(t?.note||""),due=input("datetime-local"),priority=select([["low","Низкий"],["normal","Обычный"],["high","Высокий"]],t?.priority||"normal");title.required=true;title.maxLength=180;
 if(t?.due_at){const d=new Date(t.due_at);if(!Number.isNaN(d.getTime()))due.value=new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,16)}
 formDialog(t?"Изменить поручение":"Новое поручение",[field("Название",title),field("Описание",note),field("Срок (местное время)",due),field("Приоритет",priority)],()=>mutate("/api/tools/action",{action:t?"task_update":"task_add",...(t?{id:t.id}:{}),title:title.value.trim(),note:note.value.trim(),due_at:due.value?new Date(due.value).toISOString():"",priority:priority.value},"Поручение сохранено."));
}
function taskCard(t){const c=e("article","card");append(c,append(e("div","card-head"),e("h4","",t.title),tag(t.overdue?"Просрочено":({done:"Выполнено",open:"Открыто",in_progress:"В работе",cancelled:"Отменено"})[t.status]||t.status,t.overdue?"overdue":"")),e("p","detail",t.note||""),e("div","meta",formatDate(t.due_at)+" · Приоритет: "+({high:"высокий",normal:"обычный",low:"низкий"})[t.priority]));const acts=e("div","actions");if(t.status!=="done")acts.append(button("Выполнено",()=>mutate("/api/tools/action",{action:"task_update",id:t.id,status:"done"},"Отмечено выполненным.").catch(error),"chip-button"));if(t.status!=="in_progress"&&t.status!=="done")acts.append(button("В работу",()=>mutate("/api/tools/action",{action:"task_update",id:t.id,status:"in_progress"},"Поручение в работе.").catch(error),"chip-button"));acts.append(button("Изменить",()=>addTask(t),"chip-button"),button("Удалить",()=>confirmAction("Удалить поручение?","Запись будет удалена из личного списка.",()=>mutate("/api/tools/action",{action:"task_delete",id:t.id},"Удалено.")),"danger"));c.append(acts);return c}
function addDocument(){
 const name=input("text","","Например, План.md"),content=textarea("","Вставьте текст или выберите локальный файл.",8),file=input("file");file.accept=".txt,.md,.csv,text/plain,text/markdown,text/csv";name.required=true;content.required=true;content.maxLength=48000;
 file.addEventListener("change",async()=>{const chosen=file.files[0];if(!chosen)return;try{if(chosen.size>160000)throw Error("Выбери файл до 160 КБ.");const body=await chosen.text();if(body.length>48000)throw Error("Документ длиннее 48 000 символов.");content.value=body;name.value=chosen.name}catch(err){error(err)}});
 formDialog("Локальный документ",[field("Файл TXT, MD или CSV",file,"Файл читается в браузере и сохраняется только на локальном сервере."),field("Название",name),field("Текст",content)],()=>mutate("/api/tools/action",{action:"document_add",name:name.value.trim(),text:content.value},"Документ сохранён локально."));
}
function summaryDocument(host,res){
 const grid=e("div","metric-grid");for(const [title,key] of [["Символы","chars"],["Строки","lines"],["Слова","words"]])grid.append(metric(title,res[key]));if(res.kind==="csv"){grid.append(metric("Строки данных",res.rows),metric("Столбцы",res.columns))}host.append(grid);
 if(res.note)host.append(e("p","field-hint",res.note));for(const col of rows(res.numeric)){const c=e("div","card");c.append(e("h4","",col.name),e("p","detail","Чисел: "+col.count+" · пустых: "+col.blank+" · нечисловых: "+col.non_numeric));if(col.count)c.append(e("p","detail","Сумма: "+col.sum+" · Среднее: "+col.mean+" · Мин: "+col.min+" · Макс: "+col.max));host.append(c)}if(res.excerpt)host.append(section("Отрывок"),e("pre","document-read",res.excerpt))
}
async function showDocument(doc,summary=false){try{const res=await api("/api/tools/action",{agent:currentAgent,action:summary?"document_summary":"document_read",id:doc.id});const host=modal(summary?"Локальный разбор документа":doc.name);if(summary){host.append(e("p","field-hint","Статистика и структурные сведения вычисляются локально, без модели."));summaryDocument(host,res)}else host.append(e("pre","document-read",res.text||""));host.append(append(e("div","form-actions"),button("Закрыть",closeModal)))}catch(err){error(err)}}
async function projectReview(doc){try{const res=await api("/api/tools/action",{agent:currentAgent,action:"project_review",id:doc.id}),host=modal("Возможности проекта");host.append(e("p","field-hint",res.note));if(!rows(res.suggestions).length)host.append(empty("Явных отметок для предложений не найдено."));for(const x of rows(res.suggestions)){host.append(append(e("article","card"),e("h4","",x.title),e("div","meta",x.category+" · строка "+x.line),e("p","detail",x.quote),e("p","",x.idea)))}host.append(append(e("div","form-actions"),button("Закрыть",closeModal)))}catch(err){error(err)}}
function documentCard(doc){return append(e("article","card"),append(e("div","card-head"),e("h4","",doc.name),tag(doc.kind||"Текст")),e("div","meta",(doc.chars??0)+" символов · "+formatDate(doc.created_at)),append(e("div","actions"),button("Читать",()=>showDocument(doc),"chip-button"),button("Анализ",()=>showDocument(doc,true),"chip-button"),currentAgent!=="elder"?button("Возможности",()=>projectReview(doc),"chip-button"):null,button("Удалить",()=>confirmAction("Удалить документ?","Убедись, что оригинал сохранён отдельно.",()=>mutate("/api/tools/action",{action:"document_delete",id:doc.id},"Документ удалён.")),"danger")))}
async function report(period){try{const r=await api("/api/tools/action",{agent:currentAgent,action:"report",period,offset_minutes:600});const host=modal(period==="morning"?"Утренний доклад":"Вечернее письмо");append(host,e("p","field-hint","Доклад сформирован локально по фактическим записям. Ничего не отправлено."),e("pre","document-read",typeof r==="string"?r:r.text??r.content??JSON.stringify(r,null,2)),append(e("div","form-actions"),button("Закрыть",closeModal)))}catch(err){error(err)}}
function safeLink(url){try{const u=new URL(String(url));if(!["http:","https:"].includes(u.protocol))return null;return u.href}catch{return null}}
function findingCard(f,saved){const card=e("article","card"),url=safeLink(f.url),title=e("h4","",f.title||"Источник");if(url){const a=e("a","",f.title||url);a.href=url;a.target="_blank";a.rel="noopener noreferrer";title.replaceChildren(a)}append(card,title,e("div","meta",(f.source||"Источник")+(f.date?" · "+f.date:"")),e("p","detail",f.excerpt||""));const act=e("div","actions");if(saved)act.append(button("Удалить",()=>confirmAction("Удалить источник?","Сохранённая копия сведений будет удалена.",()=>mutate("/api/tools/action",{action:"finding_delete",id:f.id},"Источник удалён.")),"danger"));else act.append(button("В личный архив",()=>mutate("/api/tools/action",{action:"finding_add",title:f.title,url:f.url,source:f.source,date:f.date||"",excerpt:f.excerpt||""},"Источник сохранён.").catch(error),"chip-button"));card.append(act);return card}
function searchPanel(){
 const query=input("search","","Что найти в открытых источниках?"),source=select([["wikipedia","Википедия"],["crossref","Исследования"],["github","GitHub"],["news","Новости"]]),form=e("form","search-row"),results=e("div","results"),submit=e("button","secondary","Искать");submit.type="submit";query.required=true;query.maxLength=250;append(form,query,source,submit);
 form.addEventListener("submit",evt=>{evt.preventDefault();const q=query.value.trim(),s=source.value,agent=currentAgent;if(!q)return;const host=modal("Поиск в интернете");host.append(e("p","",q),e("p","field-hint","Только этот запрос отправится выбранному публичному источнику. История чата, память, документы и ключ Cloud.ru не передаются."),append(e("div","form-actions"),button("Отмена",closeModal),button("Подтвердить поиск",async evt=>{const trigger=evt.currentTarget;trigger.disabled=true;try{const response=await api("/api/tools/search",{agent,query:q,source:s});closeModal();const list=Array.isArray(response)?response:rows(response.results||response.items);results.replaceChildren(e("p","fine","Найденные сведения не являются независимой проверкой фактов."));if(!list.length)results.append(empty("Результатов нет."));for(const f of list)results.append(findingCard(f,false))}catch(err){host.append(e("p","field-hint",err.message));trigger.disabled=false}},"primary")))});return append(e("div"),form,results)
}
function renderTools(){
 const host=$("tools-panel");host.replaceChildren(panelHeading("Рабочий кабинет","Реальные задачи, документы, открытые источники. Никаких фоновых платных вызовов."));
 const reminders=work().reminders||{},tasks=rows(work().tasks),grid=e("div","metric-grid");grid.append(metric("Открытые дела",tasks.filter(x=>x.status!=="done"&&x.status!=="cancelled").length),metric("Просрочено",Array.isArray(reminders.overdue)?reminders.overdue.length:reminders.overdue??tasks.filter(x=>x.overdue).length),metric("Напоминания",reminders.count??0));host.append(grid);
 if(rows(work().overview).length){const c=e("div","card");c.append(e("h4","","Состояние двора"));for(const q of work().overview)c.append(e("p","detail",role(q.agent).name+" · открыто "+q.open+" · выполнено "+q.done+" · просрочено "+q.overdue));host.append(c)}
 host.append(append(e("div","panel-heading"),e("h4","","Поручения"),button("+ Новое",()=>addTask(),"primary")));if(!tasks.length)host.append(empty("Пока нет поручений."));else for(const t of tasks)host.append(taskCard(t));
 host.append(append(e("div","panel-heading"),e("h4","","Документы"),button("+ Документ",addDocument,"secondary")));const docs=rows(work().documents);if(!docs.length)host.append(empty("Личный архив документов пуст."));else for(const doc of docs)host.append(documentCard(doc));
 const availability=work().report_availability||{};append(host,section("Утро и вечер"),availability.morning?e("p","fine","Есть записи для утреннего доклада."):availability.evening?e("p","fine","Есть записи для вечернего письма."):null,append(e("div","inline"),button("Утренний доклад",()=>report("morning")),button("Вечернее письмо",()=>report("evening"))),e("p","field-hint","Доклады доступны по запросу. Напоминания отображаются, когда приложение открыто."));
 if(currentAgent!=="elder")host.append(section("Открытые источники"),searchPanel());const findings=rows(work().findings);host.append(section("Сохранённые находки"));if(!findings.length)host.append(empty("Сохраняй полезные технологии, идеи и новости из поиска."));else for(const f of findings)host.append(findingCard(f,true))
}
$("settings").addEventListener("click",configure);$("modal-close").addEventListener("click",()=>{closeModal();header()});$("modal").addEventListener("cancel",()=>{modalVersion++;header()});
for(const b of document.querySelectorAll("[data-agent]"))b.addEventListener("click",()=>selectAgent(b.dataset.agent));
for(const b of document.querySelectorAll(".tabs button"))b.addEventListener("click",()=>showTab(b.dataset.tab));
async function start(){try{const session=await api("/api/session");csrf=session.csrf;if(!csrf)throw Error("Не удалось получить локальную сессию");$("message").value=readDraft(currentAgent);await refresh()}catch(err){error(err);header()}}
start();
