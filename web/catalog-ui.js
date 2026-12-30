/* Cloud.ru chooser: complete returned IDs, honest catalog provenance and explicit price consent. */
function configureCatalogStudio(){
 const config=state();
 const model=input("text",config.model||"","Точный ID модели Cloud.ru");model.required=true;model.maxLength=200;
 const key=input("password","","API-ключ");key.autocomplete="off";
 const clear=checkbox("Удалить ключ из памяти сервера");
 const manual=checkbox("Разрешаю выбор платной или непроверенной модели",false);
 const previewConsent=checkbox("Проверил в Cloud.ru: входные и выходные токены GigaChat Preview стоят 0 ₽",!!config.preview_confirmed);
 const search=input("search","","Поиск по названию, ID, провайдеру…");search.setAttribute("aria-label","Поиск моделей");
 const list=e("div","catalog-model-list");list.id="catalog-model-list";list.setAttribute("role","group");list.setAttribute("aria-label","Модели Cloud.ru");
 const catalogStatus=e("p","catalog-status","Каталог ещё не загружен.");catalogStatus.setAttribute("role","status");catalogStatus.setAttribute("aria-live","polite");
 const stats=e("div","catalog-counts"),diagnostics=e("p","catalog-diagnostics"),resultCount=e("span","catalog-result-count");resultCount.setAttribute("aria-live","polite");
 const details=e("p","catalog-selection-details"),selectionName=e("strong","catalog-selection-name"),selectionBadge=e("span","catalog-selection-badge");
 let result=null,loading=false,initializing=true,filter="all",visibleButtons=[];
 const modelRows=()=>rows(result?.models);
 const chatStatus=r=>r?.chat_status|| (r?.price==="router"?"router":r?.chat===true?"chat":r?.chat===false?"nonchat":"unknown");
 const cannotChoose=r=>!!r&&(chatStatus(r)==="nonchat"||chatStatus(r)==="router"||r.price==="router");
 const publicDoc=r=>r?.source==="docs"||(!r?.source&&r?.available===false);
 const confirmedFree=r=>!!r&&result?.fresh===true&&!publicDoc(r)&&chatStatus(r)==="chat"&&r.price==="free";
 const publicPreview=r=>!!r&&r.price==="public_preview"&&!cannotChoose(r);
 const confirmedPaid=r=>!!r&&result?.fresh===true&&!publicDoc(r)&&r.price==="paid";
 const rowFor=()=>modelRows().find(x=>x.id===model.value.trim())||null;
 const groupOf=r=>cannotChoose(r)?"nonchat":confirmedFree(r)?"free":publicPreview(r)?"preview":publicDoc(r)?"docs":confirmedPaid(r)?"paid":"unknown";
 const filters=[["all","Все"],["free","Бесплатные"],["paid","Платные"],["unknown","Не проверены"],["nonchat","Не для чата"]];
 const groups=[["free","Бесплатные по API"],["preview","Preview по публичному тарифу"],["paid","Платные по API"],["unknown","Цена или тип не подтверждены"],["docs","Публичный справочник · не проверены ключом"],["nonchat","Не для чата и маршрутизаторы"]];
 const matchesFilter=(r,f)=>{const g=groupOf(r);return f==="all"||f==="free"&&(g==="free"||g==="preview")||f==="paid"&&g==="paid"||f==="unknown"&&(g==="unknown"||g==="docs")||f==="nonchat"&&g==="nonchat"};
 const filtersHost=e("div","catalog-filters");filtersHost.setAttribute("role","group");filtersHost.setAttribute("aria-label","Фильтр моделей");
 const filterButtons=new Map();
 for(const [id,title] of filters){const b=button(title,()=>{filter=id;renderList(true)},"catalog-filter");b.dataset.catalogFilter=id;filterButtons.set(id,b);filtersHost.append(b)}
 const link=e("a","catalog-tariff-link","Тарифы Cloud.ru ↗");link.href="https://cloud.ru/products/evolution-ai-factory/catalog-foundation-models";link.target="_blank";link.rel="noopener noreferrer";
 const refreshButton=button("Загрузить модели",()=>load(true),"secondary catalog-refresh");
 const toolbar=append(e("div","catalog-toolbar"),search,filtersHost);
 const catalog=append(e("section","catalog-studio"),append(e("div","catalog-studio-heading"),append(e("div"),e("h4","","Модели Cloud.ru"),e("p","fine","Все идентификаторы из последнего ответа API. Бесплатные — сверху.")),refreshButton),catalogStatus,stats,diagnostics,toolbar,append(e("div","catalog-list-heading"),resultCount,link),list);
 const selected=append(e("section","catalog-selection"),append(e("div","catalog-selection-header"),e("span","catalog-selection-eyebrow","ВЫБРАННАЯ МОДЕЛЬ"),selectionBadge),selectionName,details,field("ID модели",model,"Можно ввести точный ID вручную, если его нет в списке."),manual.node,previewConsent.node);
 const describe=(r)=>{
  if(!r)return model.value.trim()?"Введённый ID не подтверждён каталогом. Перед сохранением проверь тариф и разреши выбор.":"Выбери модель в списке или впиши её точный ID.";
  if(cannotChoose(r))return "Эта запись не подходит для чата; маршрутизаторы и специализированные модели недоступны для выбора.";
  if(confirmedFree(r))return "Бесплатно: обе ставки API равны 0. Free First будет включён.";
  if(publicPreview(r))return "Preview по публичному тарифу Cloud.ru"+(r.tariff_checked_date?" на "+r.tariff_checked_date:"")+". Текущие цена и доступ по ключу не подтверждены. Проверь обе ставки в кабинете.";
  if(publicDoc(r))return "ID из публичной документации Cloud.ru"+(r.source_date?" на "+r.source_date:"")+". Не возвращён твоим API: доступ и цена по ключу не подтверждены. Выбор требует явного разрешения.";
  if(confirmedPaid(r))return "Каталог API показывает ненулевую стоимость. Выбор только с явным разрешением.";
  if(!result?.fresh)return "Сведения из предыдущего ответа API устарели. Текущая стоимость не подтверждена.";
  if(chatStatus(r)==="unknown")return "API не подтвердил пригодность к чату. Ручной выбор возможен только с явным разрешением.";
  return "Стоимость не подтверждена однозначно. Выбор только с явным разрешением.";
 };
 function paintSelection(){
  const r=rowFor(),isFree=confirmedFree(r),isPreview=publicPreview(r),blocked=cannotChoose(r),value=model.value.trim();
  selectionName.textContent=value||"Нет выбора";selectionBadge.textContent=isFree?"0 ₽ · API":isPreview?"Preview":blocked?"Не для чата":confirmedPaid(r)?"Платная":value?"Не проверена":"";
  selectionBadge.className="catalog-selection-badge"+(isFree?" free-tag":isPreview?" preview-badge":"");selectionBadge.hidden=!value;
  details.textContent=describe(r)+(r?.context_length?" Контекст: "+Number(r.context_length).toLocaleString("ru-RU")+" токенов.":"");
  manual.node.hidden=!value||isFree||isPreview||blocked;previewConsent.node.hidden=!isPreview;
  if(manual.node.hidden)manual.input.checked=false;
  for(const [b,id] of visibleButtons){const active=id===value;b.classList.toggle("selected",active);b.setAttribute("aria-pressed",String(active))}
 }
 function choose(r){if(cannotChoose(r))return;const changed=model.value.trim()!==r.id;model.value=r.id;if(changed){manual.input.checked=false;previewConsent.input.checked=false}paintSelection()}
 function renderList(resetScroll=false){
  const all=modelRows(),q=search.value.toLocaleLowerCase().trim();
  const byQuery=all.filter(r=>!q||[r.id,r.name,r.provider,r.kind].map(v=>String(v||"")).join(" ").toLocaleLowerCase().includes(q));
  const filtered=byQuery.filter(r=>matchesFilter(r,filter));
  for(const [id,title] of filters){const b=filterButtons.get(id),n=byQuery.filter(x=>matchesFilter(x,id)).length;b.textContent=title+" · "+n;b.classList.toggle("active",filter===id);b.setAttribute("aria-pressed",String(filter===id))}
  resultCount.textContent="Показано "+filtered.length+" из "+all.length;
  const prevScroll=resetScroll?0:list.scrollTop,fragment=document.createDocumentFragment();visibleButtons=[];
  for(const [group,title] of groups){const matching=filtered.filter(r=>groupOf(r)===group);if(!matching.length)continue;
   const section=e("section","catalog-model-group");section.append(e("h5","catalog-group-title",title+" · "+matching.length));
   for(const r of matching){const b=button("",()=>choose(r),"catalog-model-row");b.dataset.modelId=r.id;b.dataset.catalogGroup=group;b.disabled=cannotChoose(r);b.title=r.id;
    const title=e("strong","catalog-row-title",r.name&&r.name!==r.id?r.name:r.id),identity=e("div","catalog-row-identity");identity.append(title);if(r.name&&r.name!==r.id)identity.append(e("span","catalog-row-id",r.id));
    const meta=[r.provider,r.kind,r.context_length?Number(r.context_length).toLocaleString("ru-RU")+" токенов":null].filter(x=>x&&x!=="Не указан").join(" · ");if(meta)identity.append(e("span","catalog-row-meta",meta));
    const labels=e("div","catalog-row-labels"),priceTag=tag(group==="free"?"0 ₽":group==="preview"?"Preview":group==="paid"?"Платная":group==="nonchat"?"Не для чата":"Не проверена",group==="free"?"free-tag":group==="preview"?"preview-badge":"");labels.append(priceTag);
    if(publicDoc(r))labels.append(e("span","catalog-row-origin","Документация"));else if(!result?.fresh)labels.append(e("span","catalog-row-origin","Устарело"));else labels.append(e("span","catalog-row-origin","В ответе API"));
    if(chatStatus(r)==="unknown")labels.append(e("span","catalog-row-origin","Тип неизвестен"));
    b.append(identity,labels);section.append(b);visibleButtons.push([b,r.id])
   }fragment.append(section)
  }
  if(!filtered.length){const message=loading?"Загружаю каталог…":all.length?"Нет моделей по этому фильтру или запросу.":"Каталог пока пуст. Обнови список или введи точный ID вручную.";fragment.append(e("p","catalog-empty",message));if(all.length&&filter!=="all")fragment.append(button("Показать все",()=>{filter="all";search.value="";renderList(true)},"secondary"))}
  list.replaceChildren(fragment);list.scrollTop=prevScroll;paintSelection();
 }
 function render(){
  const all=modelRows(),d=result?.diagnostics||{},apiCount=all.filter(r=>!publicDoc(r)&&!publicPreview(r)).length,docsCount=all.filter(r=>publicDoc(r)&&!publicPreview(r)).length,previewCount=all.filter(publicPreview).length,freeCount=all.filter(confirmedFree).length;
  const returned=Number.isInteger(d.returned_count)?d.returned_count:apiCount,unique=Number.isInteger(d.unique_count)?d.unique_count:apiCount;
  stats.replaceChildren();append(stats,tag((result?.fresh?"API вернул: ":"Последний ответ API: ")+returned),tag("Уникальных ID: "+unique),tag("Бесплатных по API: "+freeCount,freeCount?"free-tag":""),previewCount?tag("Preview по тарифу: "+previewCount,"preview-badge"):null,docsCount?tag("Справочник: "+docsCount):null);
  const counts=[];if(d.invalid_count)counts.push("Некорректных записей: "+d.invalid_count);if(d.duplicate_count)counts.push("Повторов: "+d.duplicate_count);diagnostics.textContent=(result?.fresh?"Полнота каталога Cloud.ru не подтверждена; показан весь полученный ответ.":"Старые сведения не подтверждают сегодняшнюю стоимость.")+(counts.length?" "+counts.join(" · ")+".":"");
  catalogStatus.textContent=(result?.error?"API не обновился: "+result.error:result?.fresh?"Обновлено: "+formatDate(result.checked_at):"Нет актуального ответа API.")+(previewCount?" GigaChat Preview доступен для выбора по публичному тарифу с подтверждением.":"")+(result?.preview_conflict?" API сообщил платную или противоречивую цену GigaChat: Free First заблокирован.":"");
  catalogStatus.classList.toggle("catalog-warning",!!result?.error||!!result?.preview_conflict);renderList();
 }
 async function load(saveKey=false){
  if(loading)return false;loading=true;refreshButton.disabled=true;list.setAttribute("aria-busy","true");catalogStatus.textContent="Загружаю список моделей…";
  try{
   if(saveKey&&(key.value||clear.input.checked)){await api("/api/chat/configure",{key:clear.input.checked?"":key.value});key.value="";clear.input.checked=false}
   const next=await api("/api/chat/catalog",{});
   if(next.loading){result=next;render();catalogStatus.textContent="Каталог уже обновляется. Повтори загрузку через несколько секунд.";return false}
   result=next;render();return true;
  }catch(err){result={...(result||{}),fresh:false,error:err?.message||"Не удалось загрузить каталог"};render();return false}
  finally{loading=false;refreshButton.disabled=false;list.setAttribute("aria-busy","false")}
 }
 search.addEventListener("input",()=>renderList(true));model.addEventListener("input",()=>{manual.input.checked=false;previewConsent.input.checked=false;paintSelection()});
 key.addEventListener("input",()=>{manual.input.checked=false;previewConsent.input.checked=false});clear.input.addEventListener("change",()=>{manual.input.checked=false;previewConsent.input.checked=false});
 const keyBox=append(e("section","catalog-key-box"),field("API-ключ",key,"Ключ остаётся только в памяти сервера. Пустое поле сохраняет текущий."),clear.node);
 formDialog("Настройки модели",[keyBox,catalog,selected,e("p","field-hint","Загрузка каталога не вызывает генерацию. Бесплатность основана на двух явных нулевых ставках API; публичный Preview требует подтверждения. Тарифы и лимиты меняются.")],async()=>{
  if(loading||initializing)throw Error("Дождись загрузки каталога");
  const changed=Boolean(key.value||clear.input.checked);
  if(changed&&!(await load(true)))throw Error("Не удалось обновить ключ или каталог.");
  const r=rowFor(),isFree=confirmedFree(r),isPreview=publicPreview(r);
  if(cannotChoose(r))throw Error("Эта модель не подходит для чата.");
  if(isPreview&&!previewConsent.input.checked)throw Error("Подтверди актуальный тариф 0 ₽ для GigaChat Preview.");
  if(!isFree&&!isPreview&&!manual.input.checked)throw Error("Выбери бесплатную модель или явно разреши неподтверждённую стоимость.");
  await api("/api/chat/configure",{model:model.value.trim(),free_only:Boolean(isFree||isPreview),...(isPreview?{preview_confirm:true}:{})});
  key.value="";await refresh();status(isFree||isPreview?"Модель выбрана. Free First включён.":"Настройки сохранены. Модель не вызывалась.");
 },"Сохранить");
 paintSelection();refreshButton.disabled=true;
 // A cache-only local request shows old API IDs and documented candidates before
 // a potentially slow network refresh; no credentials or prompts are sent by it.
 (async()=>{
  try{result=await api("/api/chat/catalog/state",{});render()}
  catch{/* Older cache endpoint unavailable; the live request still works. */}
  finally{initializing=false;refreshButton.disabled=false;load(false)}
 })();
}
