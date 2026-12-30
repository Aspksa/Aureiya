"use strict";

// The memory studio renders only a bounded page of metadata. Full text is
// fetched for a single selected item, through a server-scoped detail request.
const memoryStudioState = Object.create(null);
const memorySections = [
 ["all","Вся память","◈"], ["fact","Факты","◇"], ["preference","Предпочтения","♡"],
 ["archive","Архив","▤"], ["result","Результаты бесед","↳"],
 ["lessons","Личные уроки","✦"], ["shared","Общий опыт","⊕"]
];
let memoryRenderVersion = 0;
const MEMORY_PAGE_SIZE = 15;

function memoryViewState(agent){
 if(!memoryStudioState[agent])memoryStudioState[agent]={category:"all",query:"",offset:0};
 return memoryStudioState[agent];
}
function memoryKindText(item){
 if(item.type==="lesson")return item.shared?"Общий опыт · "+role(item.agent).name:"Личный урок";
 return ({fact:"Факт",preference:"Предпочтение",archive:"Архив",result:"Результат беседы"})[item.kind]||"Запись";
}
function memoryDateShort(value){
 if(!value)return"";
 const d=new Date(value);
 return Number.isNaN(d.getTime())?"":d.toLocaleDateString("ru-RU",{day:"2-digit",month:"short",year:"numeric"});
}
function memorySelectContext(item,detailHost){
 const exact=item.type==="lesson"?{id:"l:"+item.id,text:lessonContext(item)}:{id:"r:"+item.id,text:(item.title||labelKind[item.kind]||"Запись")+": "+(item.text||"")};
 const current=contextByAgent[currentAgent]||[];
 const index=current.findIndex(x=>x.id===exact.id);
 if(index>=0){
  // The user can remove an already selected item without opening chat.
  contextByAgent[currentAgent]=current.filter(x=>x.id!==exact.id);
  header();
  status("Запись исключена из контекста.");
 }else{
  const fresh=[...current,exact];
  if(fresh.map(x=>x.text).join("\n\n").length>12000){detailHost.append(e("p","field-hint","Контекст длиннее 12 000 символов. Сначала исключи лишние записи."));return}
  contextByAgent[currentAgent]=fresh;
  header();
  status("Запись выбрана. Передача только после подтверждения.");
 }
 closeModal();
 // Rerender compact footer to reflect current count, not the whole archive.
 renderMemoryStudio();
}
async function memoryOpenItem(item,agent){
 if(currentAgent!==agent||currentTab!=="memory")return;
 const host=modal("Запись памяти"),version=modalVersion;
 host.append(e("p","memory-loading","Открываем запись…"));
 try{
  const detail=await api("/api/memory/detail",{agent,type:item.type,id:item.id});
  if(currentAgent!==agent||version!==modalVersion||!$("modal").open)return;
  host.replaceChildren();
  const result={...detail,type:item.type};
  const shared=result.type==="lesson"&&(result.shared||result.agent!==agent);
  const title=result.type==="lesson"?"Урок из опыта":result.title||"Запись";
  $("modal-title").textContent=title;
  const meta=e("div","memory-detail-meta");
  meta.append(e("span","",memoryKindText({...result,shared})),e("span","",memoryDateShort(result.created_at)));
  if(result.type==="lesson")meta.append(tag(result.outcome==="helped"?"Помогло":"Не помогло"),e("span","","Оценка "+(result.rating??"—")+"/5"));
  host.append(meta);
  const body=e("div","memory-detail-body",result.type==="lesson"?result.method||"":result.text||"");
  host.append(body);
  if(result.type==="lesson"&&!shared&&rows(result.recipients).length)host.append(e("p","field-hint","Доступ: "+result.recipients.map(a=>role(a).name).join(", ")));
  const selected=(contextByAgent[agent]||[]).some(x=>x.id===(result.type==="lesson"?"l:":"r:")+result.id);
  const mainAction=button(selected?"Из контекста":"В контекст",()=>memorySelectContext(result,host),"primary");
  const actions=e("div","memory-detail-actions");actions.append(mainAction);
  if(result.type==="record"&&(result.kind==="result"||result.kind==="archive"))actions.append(button("Извлечь урок",()=>reviewDialog(result),"secondary"));
  if(result.type==="lesson"&&!shared&&result.outcome==="helped")actions.append(button("Поделиться",()=>shareDialog(result),"secondary"));
  // Destructive / access-revoking actions are visually subordinate and
  // deliberate. They do not occupy space on every record row.
  const more=e("details","memory-detail-more");
  more.append(e("summary","","Управление записью"));
  const destructive=e("div","inline");
  if(result.type==="record")destructive.append(button("Отозвать",()=>confirmAction("Отозвать запись?","Связанные уроки потеряют актуальность. Это не удалит сообщения чата.",()=>mutate("/api/memory/revoke",{kind:"record",id:result.id},"Запись отозвана.")),"danger"));
  if(result.type==="lesson"&&!shared){
   if(rows(result.recipients).length)destructive.append(button("Закрыть доступ",()=>confirmAction("Прекратить обмен?","Личный урок сохранится.",()=>mutate("/api/memory/revoke",{kind:"share",id:result.id},"Обмен отозван.")),"secondary"));
   destructive.append(button("Отозвать урок",()=>confirmAction("Отозвать урок?","Урок и доступ к нему станут неактивными.",()=>mutate("/api/memory/revoke",{kind:"lesson",id:result.id},"Урок отозван.")),"danger"));
  }
  more.append(destructive);
  host.append(actions);
  if(destructive.children.length)host.append(more);
 }catch(err){
  if(version===modalVersion&&currentAgent===agent){host.replaceChildren(e("p","field-hint",err.message),button("Закрыть",closeModal))}
 }
}
function renderMemoryStudio(){
 const host=$("memory-panel"),agent=currentAgent,view=memoryViewState(agent),version=++memoryRenderVersion;
 const top=e("div","memory-studio-heading");
 const intro=append(e("div"),e("span","memory-kicker","ЛИЧНОЕ ХРАНИЛИЩЕ"),e("h3","","Память"),e("p","",role(agent).name+" · факты, предпочтения и опыт"));
 top.append(intro,button("+ Запись",addMemory,"primary"));
 const search=input("search",view.query,"Найти в памяти"),form=e("form","memory-search");
 search.setAttribute("aria-label","Найти в памяти");
 search.maxLength=500;
 const submit=e("button","secondary","Найти");submit.type="submit";
 const clear=button("×",()=>{view.query="";view.offset=0;search.value="";clear.hidden=true;loadPage() },"memory-search-clear");
 clear.setAttribute("aria-label","Очистить поиск");clear.hidden=!view.query;
 form.append(search,clear,submit);
 const book=e("div","memory-studio");
 const nav=e("nav","memory-nav");nav.setAttribute("aria-label","Разделы памяти");
 const main=e("section","memory-main");main.setAttribute("aria-label","Записи памяти");
 const navCount={};
 for(const [id,title,symbol] of memorySections){
  const b=button("",()=>{if(view.category===id)return;view.category=id;view.offset=0;loadPage()},"memory-category");
  b.dataset.category=id;
  const marker=e("span","memory-category-icon",symbol);marker.setAttribute("aria-hidden","true");
  const count=e("span","memory-category-count","—");
  b.append(marker,e("span","memory-category-name",title),count);navCount[id]=count;nav.append(b);
 }
 const content=e("div","memory-list"),listHead=e("div","memory-list-head");
 const categoryTitle=e("h4"),matchCount=e("span","memory-list-count");
 listHead.append(categoryTitle,matchCount);
 const pager=e("div","memory-pager");
 const selectedFooter=e("div","memory-selection-footer");
 main.append(listHead,content,pager,selectedFooter);book.append(nav,main);
 const privacy=e("p","memory-privacy","Память хранится локально. Полный текст открывается только по выбору; в модель передаются только выбранные записи после подтверждения.");
 host.replaceChildren(top,form,book,privacy);
 let requestSequence=0;
 function isCurrent(seq){return seq===requestSequence&&version===memoryRenderVersion&&agent===currentAgent&&currentTab==="memory"&&host.contains(main)}
 function drawSelection(){
  selectedFooter.replaceChildren();
  const count=(contextByAgent[agent]||[]).length;
  selectedFooter.hidden=!count;
  if(count){
   selectedFooter.append(e("span","","Выбрано в контекст: "+count),button("Перейти к беседе",()=>showTab("chat"),"secondary"));
  }
 }
 function updateNav(counts){
  for(const node of nav.querySelectorAll("button")){
   const active=node.dataset.category===view.category;
   node.classList.toggle("active",active);node.setAttribute("aria-pressed",String(active));
   const value=counts?.[node.dataset.category];if(Number.isInteger(value))navCount[node.dataset.category].textContent=String(value);
  }
  categoryTitle.textContent=memorySections.find(x=>x[0]===view.category)?.[1]||"Память";
 }
 function fallbackCounts(){
  const m=mem().metrics||{},c=mem().counts||{};
  return {all:(m.records||0)+(m.reviewed||0)+(m.received_lessons||0),fact:m.facts??0,preference:m.preferences??0,archive:m.archive??0,result:m.completed_results??0,lessons:m.reviewed??0,shared:m.received_lessons??0,...c};
 }
 async function loadPage(){
  const seq=++requestSequence;updateNav();clear.hidden=!view.query;
  main.setAttribute("aria-busy","true");matchCount.textContent="";content.replaceChildren(e("p","memory-loading","Загрузка…"));pager.replaceChildren();drawSelection();
  try{
   const result=await api("/api/memory/browse",{agent,category:view.category,query:view.query,offset:view.offset,limit:MEMORY_PAGE_SIZE});
   if(!isCurrent(seq))return;
   const total=Number(result.total)||0;
   // If the user revoked the only item on the last page, return to its
   // nearest nonempty page instead of trapping them on an empty page.
   if(total&&view.offset>=total){view.offset=Math.floor((total-1)/MEMORY_PAGE_SIZE)*MEMORY_PAGE_SIZE;await loadPage();return}
   if(!total)view.offset=0;
   updateNav(result.counts||fallbackCounts());
   matchCount.textContent=total?String(total)+(view.query?" найдено":" записей"):(view.query?"Нет совпадений":"Нет записей");
   content.replaceChildren();
   const items=rows(result.items);
   if(!items.length){
    content.append(append(e("div","memory-empty"),e("span","memory-empty-mark","◇"),e("h4","",view.query?"Ничего не найдено":"Пока здесь пусто"),e("p","",view.query?"Попробуй другую формулировку или раздел.":"Записи появятся по мере общения и сохранения опыта.")));
   }else{
    for(const item of items){
     const id=(item.type==="lesson"?"l:":"r:")+item.id;
     const picked=(contextByAgent[agent]||[]).some(x=>x.id===id);
     const row=button("",()=>memoryOpenItem(item,agent),"memory-row");
     row.dataset.memoryId=item.id;
     const title=e("strong","memory-row-title",item.title||(item.type==="lesson"?"Урок":"Запись"));
     const kind=e("span","memory-row-kind",memoryKindText(item));
     const description=e("span","memory-row-excerpt",String(item.excerpt||"").replace(/\s+/gu," ").slice(0,170));
     const meta=append(e("span","memory-row-meta"),e("span","",memoryDateShort(item.created_at)),picked?e("span","memory-chosen","✓ В контексте"):null);
     row.append(append(e("span","memory-row-text"),kind,title,description),meta,e("span","memory-row-chevron","›"));
     content.append(row);
    }
   }
   if(total>MEMORY_PAGE_SIZE){
    const previous=button("‹ Назад",()=>{view.offset=Math.max(0,view.offset-MEMORY_PAGE_SIZE);loadPage()},"secondary");
    const next=button("Далее ›",()=>{view.offset+=MEMORY_PAGE_SIZE;loadPage()},"secondary");
    previous.disabled=view.offset===0;next.disabled=!result.has_more;
    pager.append(previous,e("span",""," "+(view.offset+1)+"–"+Math.min(view.offset+items.length,total)+" из "+total+" "),next);
   }
  }catch(err){
   if(isCurrent(seq)){content.replaceChildren(append(e("div","memory-empty"),e("h4","","Не удалось открыть память"),e("p","",err.message),button("Повторить",loadPage,"secondary")))}
  }finally{if(isCurrent(seq))main.setAttribute("aria-busy","false")}
 }
 form.addEventListener("submit",evt=>{evt.preventDefault();view.query=search.value.trim();view.offset=0;loadPage()});
 // A native search-field clear action also resets the local query.
 search.addEventListener("search",()=>{if(!search.value&&view.query){view.query="";view.offset=0;loadPage()}});
 updateNav(fallbackCounts());loadPage();
}
