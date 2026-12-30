"use strict";
const $=id=>document.getElementById(id);
const roleDefaults={
 empress:{name:"Аурэйя",title:"Императрица",description:"Гордая, проницательная, рассудительная.",letter:"A",greeting:"Я выслушаю тебя и, если нужно, призову сестёр. С чего начнём, хозяин?"},
 elder:{name:"Сэйра",title:"Старшая сестра",description:"Спокойная, внимательная и строгая к деталям.",letter:"S",greeting:"Позволь мне помочь с твоими делами. Мы разберёмся спокойно и по порядку."},
 younger:{name:"Мию",title:"Младшая сестра",description:"Любопытная, находчивая, с искрой озорства.",letter:"M",greeting:"У меня уже столько вопросов к миру! Что сегодня будем искать, изучать или придумывать?"},
 attendant:{name:"Аяри",title:"Личная горничная хозяина",description:"Нежная, внимательная, собранная и чуть шутливая.",letter:"Я",greeting:"Добрый день, хозяин. Чем займёмся сегодня? Твои дела и календарь ждут в моей личной службе."}
};
let currentAgent="empress", currentTab="chat", data=null,csrf="",loadVersion=0,busy=false;
const drafts={}, contextByAgent={}, councilByAgent={};
let modalVersion=0,activeRun=null;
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
function chatReady(){return currentAgent!=="attendant"&&Boolean(data&&data.agent===currentAgent&&data.view==="chat")}
function setBusy(next){busy=next;$("send").disabled=next||!chatReady();$("settings").disabled=next;
 for(const c of document.querySelectorAll(".core,.role-row"))c.classList.toggle("working",Boolean(next&&activeRun&&[activeRun.agent,activeRun.info?.active_agent].includes(c.dataset.agent)));syncComposer();
}
function selectedSisters(){return currentAgent==="empress"&&$("council").checked?[...($("council-elder").checked?["elder"]:[]),...($("council-younger").checked?["younger"]:[]),...($("council-attendant").checked?["attendant"]:[])]:[]}
function syncComposer(){
 const enabled=currentAgent==="empress"&&$("council").checked;
 $("council-options").hidden=!enabled;
 const chosen=selectedSisters(),c=state(),count=enabled?chosen.length+1:1;
 const price=c.price==="free"?"Бесплатно по API":c.price==="public_preview"?"Preview по тарифу · цена API не проверена":c.price==="paid"?"Платная модель":"Тариф не подтверждён";
 const parts=c.configured?[price,enabled&&(!chosen.length||chosen.length>2)?"Выбери 1–2 помощниц":count+" вызов"+(count===1?"":"а"),"Отправка в Cloud.ru"]:[ "Выбери модель в настройках"];
 if(contextByAgent[currentAgent]?.length)parts.push("Память: "+contextByAgent[currentAgent].length);
 $("send-note").textContent=parts.join(" · ");
 $("send-note").classList.toggle("paid-note",c.configured&&c.price!=="free"&&c.price!=="public_preview");
 $("send").disabled=busy||!chatReady()||(enabled&&(!chosen.length||chosen.length>2));
 syncAyariDelegationHint()
}
function header(){
 const desk=currentAgent==="attendant";
 document.body.classList.toggle("attendant-mode",desk);
 ayariThemeApply();
 document.querySelector(".tabs").hidden=desk;
 $("model-indicator").hidden=desk;
 $("send").disabled=busy||!chatReady();
 const r=role(currentAgent);$("role-avatar").textContent=r.letter;$("role-avatar").className="role-avatar "+currentAgent;$("role-name").textContent=r.name;$("role-caption").textContent=String(r.title||"").toUpperCase();$("role-desc").textContent=r.description;
 const c=state();$("model-indicator").textContent=c.configured?c.model+(c.price==="free"?" · Бесплатно":c.price==="public_preview"?" · Preview":""):(c.model?"Нужен API-ключ":"Модель не выбрана");$("model-indicator").classList.toggle("free-model",c.price==="free");$("model-indicator").title=c.model||"Настройте модель Cloud.ru";
 $("council-field").hidden=currentAgent!=="empress";
 document.querySelector("[data-tab=tools]").textContent=currentAgent==="attendant"?"Календарь и дела":"Поручения";
 $("include-memory").checked=Boolean(contextByAgent[currentAgent]?.length);
 for(const b of document.querySelectorAll("[data-agent]")){const selected=b.dataset.agent===currentAgent;b.classList.toggle("selected",selected);b.setAttribute("aria-pressed",String(selected))}
 $("footer-status").textContent=data?"Хранение на этом компьютере":"Нет соединения с локальным сервером";syncComposer()
}
async function refresh(render=true){
 const version=++loadVersion,agent=currentAgent;
 const view=currentTab;
 const incoming=await api("/api/state?agent="+encodeURIComponent(agent)+"&view="+encodeURIComponent(view));
 if(version!==loadVersion||agent!==currentAgent)return;
 data=incoming;header();if(render)renderPanel();if(view==="chat")resumePending();
}
function renderPanel(){if(currentTab==="chat")renderChat();if(currentTab==="memory")renderMemory();if(currentTab==="tools")renderTools();if(currentTab==="growth")renderGrowth()}
function showTab(tab,load=true){if(currentAgent==="attendant")tab="tools";currentTab=tab;header();for(const b of document.querySelectorAll(".tabs button")){const active=b.dataset.tab===tab;b.classList.toggle("active",active);b.setAttribute("aria-selected",String(active))}for(const name of ["chat","memory","tools","growth"])$(name+"-panel").hidden=name!==tab;if(load){if(tab!=="chat")$(tab+"-panel").replaceChildren(empty("Открываю раздел…"));else if(data?.view!=="chat")renderChat();refresh().catch(error)}else if(tab==="tools"&&!data)$(tab+"-panel").replaceChildren(empty("Открываю кабинет…"));else renderPanel()}
async function selectAgent(agent){if(agent===currentAgent){if(agent==="attendant"&&currentTab!=="tools")showTab("tools");return}saveDraft();councilByAgent[currentAgent]=$("council").checked;currentAgent=agent;data=null;for(const tab of ["memory","tools","growth"])$(tab+"-panel").replaceChildren();status();$("message").value=drafts[agent]??readDraft(agent);$("council").checked=!!councilByAgent[agent];header();showTab(agent==="attendant"?"tools":"chat",false);try{await refresh()}catch(err){error(err)}}
function empty(text){return e("div","empty",text)}
function tag(text,cls=""){return e("span","tag "+cls,text)}
function panelHeading(title,description,action){const div=e("div","panel-heading"),copy=append(e("div"),e("h3","",title),e("p","",description));return append(div,copy,action)}
function section(title){return e("h4","section-title",title)}
function reportCard(report){const c=e("div","report-card");return append(c,e("div","msg-label",role(report.agent).name+" · доклад"),e("div","message-text",report.content||report.answer||""))}
function renderChat(){
 const host=$("messages"),atEnd=host.scrollHeight-host.scrollTop-host.clientHeight<50;host.replaceChildren();
 const messages=rows(state().messages);
 if(!messages.length&&!(activeRun&&activeRun.agent===currentAgent)){const welcome=e("div","welcome");append(welcome,e("div","welcome-mark","✧"),e("h3","","Добро пожаловать"),e("p","",role(currentAgent).greeting));host.append(welcome)}
 const requests=new Map(rows(state().requests).map(x=>[x.request_id,x]));
 for(const m of messages){const user=m.role==="user",node=e("article","message "+(user?"user":"assistant"));append(node,e("div","msg-label",user?"Хозяин":role(currentAgent).name),e("div","message-text",m.content||""),m.created_at?e("time","",formatDate(m.created_at)):null);if(!user){const q=requests.get(m.request_id);if(q&&rows(q.reports).length){const details=e("details","preview-block");details.append(e("summary","",(q.reports.some(r=>r.agent==="attendant")?"Доклады двора · ":"Доклады сестёр · ")+q.reports.length));for(const rep of q.reports)details.append(reportCard(rep));node.append(details)}}host.append(node)}
 for(const q of rows(state().requests).filter(x=>["unknown","failed","cancelled","partial"].includes(x.status))){
  const item=e("article","card");append(item,e("div","meta","Поручение · "+q.status),e("p","",q.error||"Результат не подтверждён. Повторный вызов не выполняется автоматически."));for(const rep of rows(q.reports))item.append(reportCard(rep));if(q.partial_text)item.append(e("div","meta","Незавершённый фрагмент (не принят как ответ)"),e("div","message-text",q.partial_text));host.append(item)
 }
 updateLiveChat();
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
function configure(){return configureCatalogStudio()}
function lessonContext(l){return "Урок ("+(l.outcome==="helped"?"Помогло":"Не помогло")+", оценка "+l.rating+"/5): "+l.method}
function contextItem(item){
 return item.type==="lesson"?{id:"l:"+item.id,text:lessonContext(item)}:{id:"r:"+item.id,text:item.title+": "+item.text}
}
async function chooseContext(){
 const agent=currentAgent,host=modal("Контекст беседы"),version=modalVersion;
 const selected=new Map((contextByAgent[agent]||[]).map(x=>[x.id,x])),search=input("search",$("message").value.trim().slice(0,500),"Поиск по памяти");
 const list=e("div","context-list"),count=e("p","fine"),nav=e("div","inline"),searchButton=button("Найти",()=>load(0)),allButton=button("Вся память",()=>{search.value="";load(0)});
 let pageVersion=0,offset=0;
 const updateCount=()=>count.textContent="Выбрано: "+selected.size;
 const live=()=>version===modalVersion&&agent===currentAgent;
 async function load(next=0){
  const n=++pageVersion;list.replaceChildren(e("p","fine","Поиск в локальной памяти…"));nav.replaceChildren();
  try{
   const r=await api("/api/memory/browse",{agent,category:"all",query:search.value.trim().slice(0,500),offset:next,limit:20});
   if(!live()||n!==pageVersion)return;offset=next;list.replaceChildren();
   for(const item of rows(r.items)){
    const id=(item.type==="lesson"?"l:":"r:")+item.id;
    const c=checkbox((item.title||"Урок")+" · "+(item.excerpt||""),selected.has(id));c.node.className="card check";c.node.style.display="flex";c.node.style.alignItems="flex-start";c.node.style.overflowWrap="anywhere";
    c.input.addEventListener("change",()=>{if(c.input.checked){if(selected.size>=40){c.input.checked=false;status("Можно выбрать до 40 источников.",true);return}selected.set(id,selected.get(id)||{id})}else selected.delete(id);updateCount()});list.append(c.node)
   }
   if(!rows(r.items).length)list.append(empty("Совпадений нет. Нажми «Вся память», чтобы увидеть другие записи."));
   const prev=button("‹ Назад",()=>load(Math.max(0,offset-20))),nextBtn=button("Далее ›",()=>load(offset+20));prev.disabled=offset===0;nextBtn.disabled=!r.has_more;nav.append(prev,e("span","fine",r.total?String(offset+1)+"–"+Math.min(offset+20,r.total)+" из "+r.total:"0"),nextBtn);
   updateCount();
  }catch(err){if(live())list.replaceChildren(e("p","field-hint",err.message))}
 }
 search.addEventListener("keydown",ev=>{if(ev.key==="Enter"){ev.preventDefault();load(0)}});
 const apply=button("Применить",async()=>{apply.disabled=true;try{
  const fresh=[];for(const id of selected.keys()){const item=await api("/api/memory/detail",{agent,type:id.startsWith("l:")?"lesson":"record",id:id.slice(2)});fresh.push(contextItem(item))}
  if(!live())return;if(fresh.map(x=>x.text).join("\n\n").length>12000)throw Error("Контекст больше 12 000 символов. Выбери меньше записей.");
  if(!fresh.length){contextByAgent[agent]=[];header();closeModal();return}
  host.replaceChildren(e("p","field-hint","Эти точные записи будут добавлены к следующему сообщению Cloud.ru. Остальная память останется локальной."));
  for(const item of fresh)host.append(e("pre","context-exact",item.text));
  host.append(append(e("div","form-actions"),button("Назад",()=>chooseContext()),button("Добавить в контекст",()=>{if(!live())return;contextByAgent[agent]=fresh;header();closeModal()},"primary")));
 }catch(err){if(live())host.append(e("p","field-hint",err.message))}finally{apply.disabled=false}},"primary");
 append(host,e("p","field-hint","Выбери записи из личной памяти. Модель увидит только выбранные источники после подтверждения."),append(e("div","search-row"),search,searchButton,allButton),count,list,nav,append(e("div","form-actions"),button("Отмена",()=>{closeModal();header()}),button("Очистить",()=>{selected.clear();load(offset);updateCount()}),apply));
 updateCount();await load(0);
}
function updateLiveChat(){
 const host=$("messages"),run=activeRun;
 if(!run||run.agent!==currentAgent||currentTab!=="chat"||run.finished){host.querySelectorAll("[data-live]").forEach(n=>n.remove());return}
 const atEnd=host.scrollHeight-host.scrollTop-host.clientHeight<60;
 host.querySelector(".welcome")?.remove();
 if(!rows(state().messages).some(x=>x.request_id===run.id&&x.role==="user")&&!host.querySelector("[data-live='question']")){
  const q=append(e("article","message user"),e("div","msg-label","Хозяин"),e("div","message-text",run.question));q.dataset.live="question";host.append(q)
 }
 let live=host.querySelector("[data-live='answer']");
 if(!live){live=e("article","message assistant live-answer");live.dataset.live="answer";append(live,e("div","msg-label live-title"),e("div","fine live-stage"),e("div","message-text live-content"),e("div","live-reports"));host.append(live)}
 const info=run.info||{},active=info.active_agent||run.agent;
 live.querySelector(".live-title").textContent=role(active).name;
 live.querySelector(".live-stage").textContent=info.stage==="report"?"Подготовка доклада":info.stage==="synthesis"?"Собирает итог":info.partial_text?"Ответ поступает":"Ожидание ответа Cloud.ru…";
 live.querySelector(".live-content").textContent=info.partial_text||"";
 const reports=rows(info.reports),reps=live.querySelector(".live-reports");
 if(reps.dataset.count!==String(reports.length)){reps.replaceChildren(...reports.map(reportCard));reps.dataset.count=String(reports.length)}
 if(atEnd)host.scrollTop=host.scrollHeight;
}
function clearSentDraft(run){
 const text=run.agent===currentAgent?$("message").value:(drafts[run.agent]??readDraft(run.agent));
 if(text.trim()!==run.question.trim())return;
 drafts[run.agent]="";try{localStorage.setItem("aureiya-draft-"+run.agent,"")}catch{}
 if(run.agent===currentAgent)$("message").value="";
}
async function finishRun(run,result){
 if(run.finished)return;run.finished=true;
 if(result?.status==="complete"){clearSentDraft(run);contextByAgent[run.agent]=[]}
 if(activeRun===run){activeRun=null;setBusy(false)}
 if(run.agent===currentAgent){
  try{await refresh()}catch(err){error(err)}
  if(result?.status==="complete")status(result.memory_warning||"Ответ сохранён локально.",Boolean(result.memory_warning));
  else status(result?.error||"Результат не подтверждён. Автоматического повтора нет.",true)
 }else status(role(run.agent).name+": "+(result?.status==="complete"?"ответ сохранён":"результат не подтверждён"),result?.status!=="complete");
}
async function pollRun(run){
 let failures=0;
 while(!run.finished){
  try{
   const r=await api("/api/chat/progress",{agent:run.agent,request_id:run.id});
   if(run.finished)return;failures=0;run.info=r;
   if(!["ready","pending"].includes(r.status)){await finishRun(run,r);return}
   if(r.status==="ready"&&run.sendFailed){await finishRun(run,{status:"unknown",error:"Отправка не подтверждена. Проверь историю; повтор не выполнялся."});return}
   setBusy(true);updateLiveChat();
  }catch(err){if(++failures>=5&&run.sendFailed){await finishRun(run,{status:"unknown",error:"Не удалось проверить результат. Проверь историю, не повторяй запрос автоматически."});return}}
  await new Promise(resolve=>setTimeout(resolve,300))
 }
}
function beginRun(preview,original,agent){
 if(activeRun&&!activeRun.finished)return;
 const run={id:preview.request_id,agent,question:original,info:null,finished:false,sendFailed:false};activeRun=run;setBusy(true);status("Поручение отправляется…");updateLiveChat();
 pollRun(run);
 api("/api/chat/send",{agent,request_id:run.id}).then(result=>{if(result.status!=="pending")finishRun(run,result)}).catch(()=>{run.sendFailed=true;status("Проверяю состояние запроса…")});
}
function resumePending(){
 if(activeRun)return;
 const pending=rows(state().requests).find(q=>q.status==="pending");
 if(!pending)return;
 const run={id:pending.request_id,agent:currentAgent,question:pending.question,info:pending,finished:false,sendFailed:true};activeRun=run;setBusy(true);updateLiveChat();pollRun(run);
}
async function prepare(text,agent,agents,history){
 if(agent!==currentAgent||!chatReady()){status("Дождись загрузки беседы.");return}
 if(!state().configured){configure();return}
 try{
  setBusy(true);status("Отправляю…");
  const selected=contextByAgent[agent]||[],context=selected.map(x=>x.text).join("\n\n");
  if(context.length>12000)throw Error("Контекст длиннее 12 000 символов. Выбери меньше записей.");
  const request={agent,text,mode:agents.length?"council":"direct",agents,context,history};
  if(context)request.context_refs=selected.map(x=>x.id);
  // One explicit click authorizes this exact consciously chosen model/context.
  // Server still creates one-use snapshot and checks scope, tariff and revision.
  const preview=await api("/api/chat/preview",request);
  beginRun(preview,text,agent);
 }catch(err){error(err)}finally{if(!activeRun)setBusy(false)}
}
$("composer").addEventListener("submit",evt=>{
 evt.preventDefault();if(busy||!chatReady())return;
 const text=$("message").value.trim();if(!text)return;
 saveDraft();const agent=currentAgent,agents=selectedSisters(),council=agent==="empress"&&$("council").checked;
 if(tryAyariDelegation(text,agent))return;
 if(council&&(!agents.length||agents.length>2)){status("Выбери одну или две помощницы.",true);return}
 prepare(text,agent,agents,council?$("chat-history").checked:true)
});
for(const id of ["council","council-elder","council-younger","council-attendant","chat-history"])$(id).addEventListener("change",syncComposer);
$("message").addEventListener("input",()=>{saveDraft();syncComposer()});$("message").addEventListener("keydown",evt=>{if(evt.key==="Enter"&&(evt.ctrlKey||evt.metaKey)&&!busy){evt.preventDefault();$("composer").requestSubmit()}});
$("include-memory").addEventListener("change",()=>{if($("include-memory").checked)chooseContext();else{contextByAgent[currentAgent]=[];syncComposer()}});
function addMemory(){
 const kind=select([["fact","Факт"],["preference","Предпочтение"],["archive","Архивная запись"]],"fact"),title=input("text","","Короткое название"),text=textarea();
 title.required=true;text.required=true;title.maxLength=180;text.maxLength=12000;
 formDialog("Сохранить в память",[field("Тип",kind),field("Название",title),field("Содержание",text)],()=>mutate("/api/memory/add",{kind:kind.value,title:title.value.trim(),text:text.value.trim()},"Запись сохранена."));}
function memoryCard(r){const card=e("article","card");append(card,append(e("div","card-head"),e("h4","",r.title||"Запись"),tag(labelKind[r.kind]||r.kind||"Память")),e("p","detail",r.text||""),e("div","meta",r.created_at?formatDate(r.created_at):""));const actions=e("div","actions");actions.append(button("В контекст",()=>{const item={id:"r:"+r.id,text:(r.title||labelKind[r.kind]||"Запись")+": "+(r.text||"")};const list=contextByAgent[currentAgent]||[];if(!list.some(x=>x.id===item.id))list.push(item);contextByAgent[currentAgent]=list;header();status("Запись выбрана. Передача только после подтверждения.")},"chip-button"));if(r.kind==="result"||r.kind==="archive")actions.append(button("Извлечь урок",()=>reviewDialog(r),"chip-button"));actions.append(button("Отозвать",()=>confirmAction("Отозвать запись?","Связанные уроки потеряют актуальность. Это не удалит сообщения чата.",()=>mutate("/api/memory/revoke",{kind:"record",id:r.id},"Запись отозвана.")),"danger"));card.append(actions);return card}
function confirmAction(title,text,action){const host=modal(title);host.append(e("p","",text),append(e("div","form-actions"),button("Отмена",closeModal),button("Подтвердить",async evt=>{const trigger=evt.currentTarget;trigger.disabled=true;try{await action();closeModal()}catch(err){host.append(e("p","field-hint",err.message));trigger.disabled=false}},"primary")))}
function reviewDialog(record){const method=textarea("","Какой способ работы нужно запомнить?"),outcome=select([["helped","Помогло"],["failed","Не помогло"]]),rating=select([["5","5 — отлично"],["4","4 — хорошо"],["3","3 — недостаточно"],["2","2 — плохо"],["1","1 — ошибка"]],"5");method.required=true;method.maxLength=1500;outcome.addEventListener("change",()=>rating.value=outcome.value==="helped"?"5":"3");formDialog("Урок из результата",[e("p","field-hint","Источник: "+record.title),field("Метод / вывод",method),field("Результат",outcome),field("Твоя оценка",rating),e("p","field-hint","Оценка подтверждает твой опыт, а не переобучает модель.")],()=>mutate("/api/memory/review",{source_id:record.id,method:method.value.trim(),outcome:outcome.value,rating:Number(rating.value)},"Урок сохранён."))}
function lessonCard(l,shared=false){const card=e("article","card");append(card,append(e("div","card-head"),e("h4","",l.method||"Урок"),tag(l.outcome==="helped"?"Помогло":"Не помогло")),e("p","detail","Оценка: "+(l.rating??"—")+" / 5"),e("div","meta",(shared?"От "+role(l.agent).name:"Личный опыт")+" · "+(l.created_at?formatDate(l.created_at):"")));const acts=e("div","actions");acts.append(button("В контекст",()=>{const item={id:"l:"+l.id,text:lessonContext(l)};const list=contextByAgent[currentAgent]||[];if(!list.some(x=>x.id===item.id))list.push(item);contextByAgent[currentAgent]=list;header();status("Урок выбран для следующего подтверждения.")},"chip-button"));if(!shared){if(l.outcome==="helped")acts.append(button("Поделиться",()=>shareDialog(l),"chip-button"));if(rows(l.recipients).length){card.append(e("p","fine","Доступ: "+l.recipients.map(a=>role(a).name).join(", ")));acts.append(button("Закрыть доступ",()=>confirmAction("Прекратить обмен?","Личный урок сохранится.",()=>mutate("/api/memory/revoke",{kind:"share",id:l.id},"Обмен отозван.")),"chip-button"))}acts.append(button("Отозвать урок",()=>confirmAction("Отозвать урок?","Урок и доступ к нему станут неактивными.",()=>mutate("/api/memory/revoke",{kind:"lesson",id:l.id},"Урок отозван.")),"danger"))}card.append(acts);return card}
function shareDialog(l){const others=Object.keys(roleDefaults).filter(a=>a!==currentAgent),checks=others.map(a=>({a,...checkbox(role(a).name,rows(l.recipients).includes(a))}));formDialog("Обмен опытом",[e("p","field-hint","Сёстры получат только выбранный урок, не его личный источник."),...checks.map(x=>x.node)],()=>mutate("/api/memory/share",{id:l.id,recipients:checks.filter(x=>x.input.checked).map(x=>x.a)},"Доступ обновлён."),"Поделиться")}
function renderMemory(){return renderMemoryStudio()}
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
 if(currentAgent==="attendant")return renderAttendantStudio();
 const host=$("tools-panel");host.replaceChildren(panelHeading("Рабочий кабинет","Реальные задачи, документы, открытые источники. Никаких фоновых платных вызовов."));
 const reminders=work().reminders||{},tasks=rows(work().tasks),grid=e("div","metric-grid");grid.append(metric("Открытые дела",tasks.filter(x=>x.status!=="done"&&x.status!=="cancelled").length),metric("Просрочено",Array.isArray(reminders.overdue)?reminders.overdue.length:reminders.overdue??tasks.filter(x=>x.overdue).length),metric("Напоминания",reminders.count??0));host.append(grid,supervisorDelegationSection());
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
