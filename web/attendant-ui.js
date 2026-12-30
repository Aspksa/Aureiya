"use strict";

// All calendar math uses the owner's fixed local offset, not the computer's
// browser timezone. Dates are stored by the backend as ISO timestamps.
const ATTENDANT_TZ_MINUTES=600;
const AT_DAY=86400000;
let attendantSelectedDate="";
let attendantShowAll=false;
let attendantTaskPage=0;
let attendantCalendarVersion=0;
let attendantCalendarMode="month";
let ayariCalendarGroup="all";
const ayariCalendarGroups=[["personal","Личное"],["work","Работа"],["family","Семья"]];
function ayariGroupLabel(group){return ayariCalendarGroups.find(x=>x[0]===group)?.[1]||"Личное"}
function ayariGroupMatch(t){return ayariCalendarGroup==="all"||(t.calendar_group||"personal")===ayariCalendarGroup}
function ayariCalendarControls(selected,includeSchedule=true){
 const bar=e("div","ayari-calendar-controls"),groups=e("div","ayari-calendar-groups");groups.setAttribute("role","group");groups.setAttribute("aria-label","Календари Аяри");
 for(const [id,title] of [["all","Все календари"],...ayariCalendarGroups]){const b=button(title,()=>{ayariCalendarGroup=id;attendantTaskPage=0;renderAttendantStudio();document.querySelector('[data-calendar-group="'+id+'"]')?.focus()},"ayari-calendar-group group-"+id+(ayariCalendarGroup===id?" active":""));b.dataset.calendarGroup=id;b.setAttribute("aria-pressed",String(ayariCalendarGroup===id));groups.append(b)}
 bar.append(groups);if(includeSchedule)bar.append(ayariScheduleControl(selected));return bar
}
let attendantWorkspaceTab="calendar";
const attendantWorkspaceTabs=[["calendar","Календарь"],["tasks","Дела"],["plan","Планирование"],["docs","Документы"]];
let attendantAgendaSection="day";
let attendantDragTask=null;
let attendantPendingDragRefresh=false;
let attendantTimelineScroll=0;
let attendantCategoryFilter="all";
const attendantCalendarCache=new Map();
const ATTENDANT_PAGE_SIZE=15;
const attendantStatuses={open:"Открыто",in_progress:"В работе",done:"Выполнено",cancelled:"Отменено"};
const attendantPriorities={low:"Низкий",normal:"Обычный",high:"Высокий"};
function attendantLocalShift(date=new Date()){return new Date(date.getTime()+ATTENDANT_TZ_MINUTES*60000)}
function attendantDateKey(value){const d=value instanceof Date?value:new Date(value);return Number.isNaN(d.getTime())?"":attendantLocalShift(d).toISOString().slice(0,10)}
function attendantToday(){return attendantDateKey(new Date())}
function attendantKeyDate(key){return new Date(key+"T00:00:00Z")}
function attendantAddDays(key,days){return new Date(attendantKeyDate(key).getTime()+days*AT_DAY).toISOString().slice(0,10)}
function attendantWeekStart(key){return attendantAddDays(key,-((attendantKeyDate(key).getUTCDay()+6)%7))}
function attendantDateText(key,options={day:"numeric",month:"long"}){return attendantKeyDate(key).toLocaleDateString("ru-RU",{...options,timeZone:"UTC"})}
function attendantTimeText(value){
 if(!value)return"Без срока";
 const d=new Date(value);if(Number.isNaN(d.getTime()))return"—";
 return attendantLocalShift(d).toLocaleTimeString("ru-RU",{hour:"2-digit",minute:"2-digit",timeZone:"UTC"});
}
function attendantDueText(value){return value&&attendantDateKey(value)?attendantDateText(attendantDateKey(value))+" · "+attendantTimeText(value):"Без срока"}
function attendantInputDue(value){const d=new Date(value);return value&&!Number.isNaN(d.getTime())?attendantLocalShift(d).toISOString().slice(0,16):""}
function attendantISO(value){return value?new Date(value+"+10:00").toISOString():""}
function attendantOpen(t){return t.status==="open"||t.status==="in_progress"}
function attendantAssignedBy(t){return t.assigned_by||t.assigner||t.requested_by||""}
function attendantFrom(agent){return ({empress:"Аурэйи",elder:"Сэйры",younger:"Мию"})[agent]||role(agent).name}
function attendantStatusText(t){return t.overdue&&attendantOpen(t)?"Просрочено":attendantStatuses[t.status]||"Неизвестно"}
function attendantBadge(t){return e("span","attendant-task-state "+(t.overdue&&attendantOpen(t)?"late":t.status||""),attendantStatusText(t))}
async function attendantTaskMutation(path,payload,message){
 if(currentAgent==="attendant"||payload.action==="task_assign"){
  attendantCalendarCache.clear();
  attendantPlannerResult=null;attendantPlannerResultKey="";
  attendantPlannerRequestVersion++;attendantPlannerInflight.clear();
 }
 const result=await mutate(path,payload,message);
 if(currentAgent==="attendant"||payload.action==="task_assign")ayariMarkTaskChange(result?.id??payload.id,payload.action==="task_assign"||payload.action==="task_add"||payload.action==="task_trash_restore"?"new":payload.action==="task_update"&&payload.status==="done"?"done":null);
 return result
}
function attendantTaskDialog(t=null,assign=false,presetDate="",presetTime=""){
 const title=input("text",t?.title||""),note=textarea(t?.note||""),due=input("datetime-local",attendantInputDue(t?.start_at||t?.due_at)),priority=select([["low","Низкий"],["normal","Обычный"],["high","Высокий"]],t?.priority||"normal");
 title.required=true;title.maxLength=200;note.maxLength=2000;
 const useSplit=!!(presetDate||t?.all_day_date),dateField=input("date",presetDate||t?.all_day_date||""),timeField=input("time",presetTime||"");
 const allDay=checkbox("На весь день (без точного времени)",!!t?.all_day_date);
 const allDate=input("date",t?.all_day_date||presetDate||"");
 const timedGroup=e("div");
 if(useSplit)timedGroup.append(append(e("div","attendant-form-date"),field("Дата · UTC+10",dateField),field("Время · UTC+10",timeField)),e("p","field-hint","Время не назначается автоматически. Можно выбрать «На весь день»."));
 else timedGroup.append(field("Срок · UTC+10 (Владивосток)",due,"Без срока — оставить пустым."));
 const allGroup=field("Дата на весь день · UTC+10",allDate);
 const parseInput=input("text","","Например, завтра в 09:00"),parseStatus=e("p","fine");
 const parseButton=button("Распознать",async()=>{parseButton.disabled=true;try{const parsed=await api("/api/ayari/action",{agent:"attendant",action:"parse",text:parseInput.value,offset_minutes:600});
 if(parsed.kind==="date"||!parsed.time){allDay.input.checked=true;allDate.value=parsed.date;toggleSchedule()}else{allDay.input.checked=false;if(useSplit){dateField.value=parsed.date;timeField.value=parsed.time}else due.value=parsed.date+"T"+parsed.time;toggleSchedule()}parseStatus.textContent="Распознано: "+parsed.date+(parsed.time?" · "+parsed.time:" · весь день")+"; проверь перед сохранением."}catch(err){parseStatus.textContent=err.message}finally{parseButton.disabled=false}},"secondary");
 const parser=append(e("div","attendant-date-parser"),append(e("div","search-row"),parseInput,parseButton),parseStatus);parseInput.setAttribute("aria-label","Распознать дату из фразы");
 const calendarGroup=select(ayariCalendarGroups,t?.calendar_group||(ayariCalendarGroup==="all"?"personal":ayariCalendarGroup));calendarGroup.setAttribute("aria-label","Календарь");
 const category=select(attendantCategoryEntries(),t?.category||"none");category.setAttribute("aria-label","Категория");
 const duration=input("number",t?.duration_minutes||"","Не указано");duration.min="1";duration.max="10080";duration.step="1";duration.setAttribute("aria-label","Длительность, мин");
 const repeat=select([["none","Без повторения"],["daily","Каждый день"],["weekly","Каждую неделю"],["monthly","Каждый месяц"]],t?.repeat||"none");repeat.setAttribute("aria-label","Повторение");
 const until=input("date",t?.repeat_until||"");
 const reminders=input("text",rows(t?.reminder_minutes).join(", "),"Например: 15, 60, 1440");reminders.maxLength=80;reminders.setAttribute("aria-label","Напоминания за N минут");
 const checklist=e("div","attendant-checklist-fields");
 let checklistEntries=[];
 function addCheck(value="",done=false){
  if(checklistEntries.length>=20)return;
  const row=e("div","attendant-checklist-field"),text=input("text",value,"Подзадача");text.maxLength=200;
  const checked=checkbox("Выполнено",done);checked.node.setAttribute("aria-label","Подзадача выполнена");
  const entry={row,text,checked:checked.input};checklistEntries.push(entry);
  const remove=button("×",()=>{row.remove();checklistEntries=checklistEntries.filter(x=>x!==entry)},"icon-button");remove.setAttribute("aria-label","Удалить подзадачу");
  row.append(checked.node,text,remove);checklist.append(row);
 }
 for(const item of rows(t?.checklist))addCheck(item.text,item.done);
 const documents=e("div","attendant-linked-fields"),docChecks=[];
 if(!assign){const own=rows(work().documents),active=new Set(rows(t?.document_ids));for(const doc of own){const box=checkbox(doc.name,active.has(doc.id));docChecks.push({id:doc.id,input:box.input});documents.append(box.node)}if(!own.length)documents.append(e("p","fine","Сначала добавь локальный документ в кабинете Аяри."));for(const id of active)if(!own.some(x=>x.id===id)){const box=checkbox("Недоступный документ #"+id,true);docChecks.push({id,input:box.input,unavailable:true});documents.append(box.node)}}
 const links=textarea(rows(t?.links).map(x=>x.title?x.title+" | "+x.url:x.url).join("\n"),"Название | https://example.com",3);
 const settings=e("details","attendant-task-options");
 settings.append(e("summary","","Дополнительно · категория, повторение, напоминания и подзадачи"));
 settings.open=!!(t?.series_id||t?.category&&t.category!=="none"||rows(t?.checklist).length||rows(t?.reminder_minutes).length);
 settings.append(field("Категория",category));if(!assign)settings.append(parser);settings.append(field("Длительность, мин",duration,"Если указана, время выше — начало; срок вычисляется по длительности."),field("Повторение",repeat),field("Повторять до (включительно)",until,"Пусто — без даты окончания; будущие поручения создаются в ограниченном локальном окне."),field("Напоминания за N минут",reminders,"Через запятую, до пяти. 0 — в момент срока. Уведомления только в открытом кабинете."),e("h4","section-title","Подзадачи"),checklist,button("+ Подзадача",()=>addCheck(),"secondary"));
 if(!assign)settings.append(e("h4","section-title","Локальные документы"),documents);
 links.setAttribute("aria-label","Ссылки");settings.append(field("Ссылки",links,"По одной HTTP(S)-ссылке на строку. Не загружаются автоматически."));
 function toggleSchedule(){timedGroup.hidden=allDay.input.checked;allGroup.hidden=!allDay.input.checked;duration.disabled=allDay.input.checked;if(allDay.input.checked&&!allDate.value)allDate.value=dateField.value||due.value.slice(0,10)||presetDate;}
 toggleSchedule();allDay.input.addEventListener("change",toggleSchedule);
 const fields=[field("Название поручения",title),field("Описание задачи",note),field("Календарь",calendarGroup),allDay.node,timedGroup,allGroup,field("Приоритет",priority),settings];
 const caption=assign?"Поручить Аяри":t?"Сохранить":"Добавить";
 if(assign)fields.unshift(e("p","field-hint","Поручение появится в списке Аяри. Это локальная запись, а не автоматическое выполнение или вызов модели."));
 if(t?.series_id){repeat.disabled=true;until.disabled=true;}
 if(t?.series_id)settings.append(e("p","field-hint","Изменяются только поля текущего поручения; для смены правила повторения останови серию и создай новую."));
 formDialog(assign?"Новое поручение для Аяри":t?"Изменить поручение":"Новое поручение",fields,async()=>{
  let dueValue=due.value;
  if(useSplit&&!allDay.input.checked){if(Boolean(dateField.value)!==Boolean(timeField.value))throw Error("Укажи дату и время либо выбери «На весь день» или оставь оба поля пустыми.");dueValue=dateField.value?dateField.value+"T"+timeField.value:"";}
  if(allDay.input.checked&&!allDate.value)throw Error("Выбери дату для поручения на весь день.");
  const mins=duration.value&&!duration.disabled?Number(duration.value):null;
  if(mins&&!dueValue)throw Error("Для длительности нужно указать время начала.");
  const reminderValues=reminders.value.trim()?reminders.value.split(",").map(x=>{if(!/^\d+$/.test(x.trim()))throw Error("Напоминания: целые минуты через запятую.");return Number(x.trim())}):[];
  if(allDay.input.checked&&reminderValues.length)throw Error("Для поручения на весь день сначала очисти напоминания с точным временем.");
  const items=checklistEntries.filter(x=>x.text.value.trim()).map(x=>({text:x.text.value.trim(),done:x.checked.checked}));
  const linked=docChecks.filter(x=>x.input.checked).map(x=>x.id);
  const urlLinks=links.value.split("\n").map(x=>x.trim()).filter(Boolean).map(x=>{const parts=x.split("|");const url=parts.length>1?parts.slice(1).join("|").trim():parts[0];return {title:parts.length>1?parts[0].trim():url,url}});
  const payload={action:assign?"task_assign":t?"task_update":"task_add",...(t?{id:t.id}:{}),title:title.value.trim(),note:note.value.trim(),priority:priority.value,category:category.value,calendar_group:calendarGroup.value,all_day_date:allDay.input.checked?allDate.value:null,due_at:allDay.input.checked||mins?null:attendantISO(dueValue)||null,start_at:allDay.input.checked||!mins?null:attendantISO(dueValue),duration_minutes:allDay.input.checked?null:mins,reminder_minutes:reminderValues,checklist:items,repeat:repeat.value,repeat_until:repeat.value==="none"?null:until.value||null,links:urlLinks,...(!assign?{document_ids:linked}:{})};
  if(t?.series_id){delete payload.repeat;delete payload.repeat_until;}
  attendantCalendarCache.clear();attendantPlannerResult=null;attendantPlannerResultKey="";
  const result=await attendantTaskMutation("/api/tools/action",payload,assign?"Поручение передано Аяри.":t?"Изменения сохранены.":"Поручение сохранено.");
  const date=payload.all_day_date||attendantDateKey(payload.start_at||payload.due_at||"");
  if(!assign&&date&&currentAgent==="attendant"){
   attendantSelectedDate=date;attendantTaskPage=0;attendantShowAll=false;attendantAgendaSection="day";if(attendantCalendarMode==="year")attendantCalendarMode="month";
   renderAttendantStudio();
  }
  return result;
 },caption);
}
function attendantTaskDetail(t){
 const host=modal(t.title||"Поручение");
 append(host,append(e("div","attendant-detail-meta"),attendantBadge(t),e("span","",attendantTaskDue(t)),e("span","","Приоритет: "+(attendantPriorities[t.priority]||"Обычный"))));
 if(attendantAssignedBy(t))host.append(e("p","attendant-origin","Поручение от "+attendantFrom(attendantAssignedBy(t))));
 host.append(e("div","attendant-detail-body",t.note||"Без дополнительного описания."),attendantTaskExtras(t));
 const actual=input("number",t.actual_minutes??"","Не указано");actual.min="0";actual.max="10080";actual.step="1";actual.setAttribute("aria-label","Фактическое время, мин");
 const progress=ayariTaskProgress(t);if(progress)host.append(progress);
 const timeCard=e("div","ayari-actual-card");timeCard.append(e("h4","","Учёт времени"),e("p","fine",t.completion_verified?"План на момент завершения: "+(t.completed_planned_minutes==null?"не задан":ayariMinutes(t.completed_planned_minutes)):(t.duration_minutes==null?"Плановая длительность не задана":"План: "+ayariMinutes(t.duration_minutes))));
 if(attendantOpen(t)||t.status==="done"){timeCard.append(field("Фактическое время, мин",actual,"Необязательно. Укажи только реально затраченное время; 0 тоже допустимо."));host.append(timeCard)}
 const actions=e("div","form-actions");
 const update=async(statusValue)=>{
  try{if(actual.value!==""&&(!Number.isInteger(Number(actual.value))||Number(actual.value)<0||Number(actual.value)>10080))throw Error("Фактическое время — от 0 до 10080 целых минут.");attendantCalendarCache.clear();attendantPlannerResult=null;attendantPlannerResultKey="";await attendantTaskMutation("/api/tools/action",{action:"task_update",id:t.id,status:statusValue,...(statusValue==="done"?{actual_minutes:actual.value===""?null:Number(actual.value)}:{})},"Статус обновлён.");closeModal()}catch(err){host.append(e("p","field-hint",err.message))}
 };
 if(t.status==="open")actions.append(button("В работу",()=>update("in_progress"),"secondary"));
 if(attendantOpen(t))actions.append(button("Выполнено",()=>update("done"),"primary"));
 if(t.status==="done"){actions.append(button("Сохранить фактическое время",()=>update("done"),"secondary"));}if(t.status==="done"||t.status==="cancelled")actions.append(button("Открыть снова",()=>update("open"),"secondary"));
 host.append(actions);
 const more=e("details","attendant-task-more");
 more.append(e("summary","","Управление поручением"));
 const extras=e("div","inline");
 extras.append(button("Изменить",()=>attendantTaskDialog(t),"secondary"),button("Перенести",()=>attendantRescheduleDialog(t),"secondary"));
 if(attendantOpen(t))extras.append(button("Отменить поручение",()=>confirmAction("Отменить поручение?","Запись сохранится со статусом «Отменено».",()=>attendantTaskMutation("/api/tools/action",{action:"task_update",id:t.id,status:"cancelled"},"Поручение отменено.")),"secondary"));
 extras.append(button("В корзину",()=>confirmAction("Переместить поручение в корзину?","Запись исчезнет из календаря, но её можно восстановить из вкладки «Дела → Корзина».",()=>attendantTaskMutation("/api/tools/action",{action:"task_delete",id:t.id},"Поручение перемещено в корзину.")),"danger"));
 more.append(extras);host.append(more);
}
function attendantTaskRow(t,{supervisor=false}={}){
 const b=button("",()=>supervisor?attendantSupervisorDetail(t):attendantTaskDetail(t),"attendant-task-row");
 b.dataset.taskId=t.id;
 if(!supervisor){b.classList.add(attendantCategoryClass(t.category),"group-"+(t.calendar_group||"personal"));attendantDragSource(b,t)}
 const icon=e("span","attendant-task-indicator "+(t.overdue&&attendantOpen(t)?"late":t.status||""));
 icon.setAttribute("aria-hidden","true");icon.textContent=t.status==="done"?"✓":t.status==="cancelled"?"×":"";
 const title=e("strong","attendant-task-title",t.title||"Поручение");
 const info=append(e("span","attendant-task-inf"),e("span","",attendantTaskDue(t)),e("span","","· "+(attendantPriorities[t.priority]||"Обычный")));
 if(!supervisor){const summary=attendantTaskMeta(t);if(summary)info.append(e("span","attendant-task-extra","· "+summary));info.append(e("span","ayari-group-label group-"+(t.calendar_group||"personal"),ayariGroupLabel(t.calendar_group)));}
 if(!supervisor&&attendantAssignedBy(t))info.append(e("span","attendant-origin","· От "+attendantFrom(attendantAssignedBy(t))));
 const textBlock=append(e("span","attendant-task-text"),title,info);if(!supervisor){const progress=ayariTaskProgress(t,true);if(progress)textBlock.append(progress)}
 b.append(icon,textBlock,attendantBadge(t),e("span","attendant-row-chevron","›"));
 return b;
}
function attendantSupervisorDetail(t){
 const host=modal(t.title||"Поручение Аяри");
 host.append(append(e("div","attendant-detail-meta"),attendantBadge(t),e("span","",attendantDueText(t.due_at)),e("span","","Приоритет: "+(attendantPriorities[t.priority]||"Обычный"))),e("p","field-hint","Текущий статус поручения Аяри, сохранённый локально."),e("p","field-hint","Описание остаётся в личном кабинете Аяри."),append(e("div","form-actions"),button("Закрыть",closeModal,"secondary")));
}
function supervisorDelegationSection(){
 const wrapper=e("section","attendant-delegation"),items=rows(work().assignments||work().assigned_tasks||work().delegated_tasks);
 wrapper.append(append(e("div","attendant-delegation-head"),append(e("div"),e("span","eyebrow","ЛИЧНАЯ ГОРНИЧНАЯ"),e("h4","","Поручения Аяри"),e("p","","Только твои переданные поручения и их фактические статусы.")),button("+ Поручить Аяри",()=>attendantTaskDialog(null,true),"secondary")));
 if(!items.length)wrapper.append(e("p","attendant-empty","Поручений Аяри пока нет."));
 else{
  // Keep the supervisor's workspace compact. Older items can be expanded.
  const list=e("div","attendant-task-list");
  for(const t of items.slice(0,4))list.append(attendantTaskRow(t,{supervisor:true}));
  wrapper.append(list);
  if(items.length>4){const rest=e("details","attendant-task-more");rest.append(e("summary","","Остальные поручения · "+(items.length-4)));const moreList=e("div","attendant-task-list");for(const t of items.slice(4))moreList.append(attendantTaskRow(t,{supervisor:true}));rest.append(moreList);wrapper.append(rest)}
 }
 return wrapper;
}
// Calendar modes all read actual local records. The production overlay is
// supplied by the backend, including source/verification status.
function attendantMonthStart(key){return key.slice(0,7)+"-01"}
function attendantMonthShift(key,delta){
 const d=attendantKeyDate(attendantMonthStart(key));d.setUTCMonth(d.getUTCMonth()+delta);
 const y=d.getUTCFullYear(),m=d.getUTCMonth(),day=Math.min(attendantKeyDate(key).getUTCDate(),new Date(Date.UTC(y,m+1,0)).getUTCDate());
 return new Date(Date.UTC(y,m,day)).toISOString().slice(0,10)
}
function attendantPeriodTitle(key,mode){
 if(mode==="day")return attendantDateText(key,{weekday:"long",day:"numeric",month:"long",year:"numeric"});
 if(mode==="year")return key.slice(0,4)+" год";
 if(mode==="week"){
  const start=attendantWeekStart(key),end=attendantAddDays(start,6);
  return attendantDateText(start)+" – "+attendantDateText(end,{day:"numeric",month:"long",year:"numeric"})
 }
 return attendantDateText(attendantMonthStart(key),{month:"long",year:"numeric"})
}
function attendantSetDate(key,mode=attendantCalendarMode){
 attendantSelectedDate=key;attendantCalendarMode=mode;attendantAgendaSection="day";attendantTaskPage=0;attendantShowAll=false;renderAttendantStudio()
}
function attendantCalendarRequest(){
 const key=attendantSelectedDate;
 const date=attendantKeyDate(key);
 const base={agent:"attendant",offset_minutes:ATTENDANT_TZ_MINUTES,calendar_group:ayariCalendarGroup};
 if(attendantCalendarMode==="year")return {...base,action:"calendar_year",year:date.getUTCFullYear()};
 if(attendantCalendarMode==="week"||attendantCalendarMode==="day")return {...base,action:"calendar",start_date:attendantWeekStart(key)};
 return {...base,action:"calendar_month",year:date.getUTCFullYear(),month:date.getUTCMonth()+1}
}
function attendantCacheKey(body){return JSON.stringify(body)}
function renderAttendantStudio(){
 if(!attendantSelectedDate)attendantSelectedDate=attendantToday();
 const current=++attendantCalendarVersion;
 if(attendantWorkspaceTab==="plan"||attendantWorkspaceTab==="docs"){drawAttendantStudio(null,false);return}
 const request=attendantCalendarRequest(),cacheKey=attendantCacheKey(request);
 drawAttendantStudio(attendantCalendarCache.get(cacheKey)||null,true);
 api("/api/tools/action",request).then(calendar=>{
  if(current!==attendantCalendarVersion||currentAgent!=="attendant"||currentTab!=="tools")return;
  attendantCalendarCache.set(cacheKey,calendar);
  while(attendantCalendarCache.size>5)attendantCalendarCache.delete(attendantCalendarCache.keys().next().value);
  if(attendantDragTask){attendantPendingDragRefresh=true;return}
  if(ayariDurationEditActive()){ayariDurationRefreshPending=true;return}
  drawAttendantStudio(calendar,false);
 }).catch(err=>{
  if(current!==attendantCalendarVersion||currentAgent!=="attendant"||currentTab!=="tools")return;
  error(err);
  drawAttendantStudio(null,false);
 });
}
function attendantSwitchWorkspace(tab,focus=false){
 if(!attendantWorkspaceTabs.some(x=>x[0]===tab))return;
 if(tab!==attendantWorkspaceTab){
  attendantWorkspaceTab=tab;
  if(tab==="calendar"){attendantAgendaSection="day";attendantTaskPage=0}
  if(tab==="tasks"){attendantAgendaSection="all";attendantTaskPage=0}
  if(tab==="plan")attendantPlannerOpen=true;
  renderAttendantStudio();
 }
 if(focus)document.querySelector('[data-ayari-tab="'+tab+'"]')?.focus();
}
function attendantWorkspaceNav(){
 const nav=e("nav","ayari-workspace-tabs");nav.setAttribute("role","tablist");nav.setAttribute("aria-label","Кабинет Аяри");
 for(const [id,title] of attendantWorkspaceTabs){
  const active=attendantWorkspaceTab===id,b=button(title,()=>attendantSwitchWorkspace(id,true),"ayari-workspace-tab"+(active?" active":""));
  b.dataset.ayariTab=id;b.id="ayari-tab-"+id;b.setAttribute("role","tab");b.setAttribute("aria-selected",String(active));b.setAttribute("aria-controls","ayari-workspace-panel");b.tabIndex=active?0:-1;
  b.addEventListener("keydown",evt=>{const idx=attendantWorkspaceTabs.findIndex(x=>x[0]===id);let next;
   if(evt.key==="ArrowRight")next=(idx+1)%attendantWorkspaceTabs.length;
   else if(evt.key==="ArrowLeft")next=(idx+attendantWorkspaceTabs.length-1)%attendantWorkspaceTabs.length;
   else if(evt.key==="Home")next=0;else if(evt.key==="End")next=attendantWorkspaceTabs.length-1;else return;
   evt.preventDefault();attendantSwitchWorkspace(attendantWorkspaceTabs[next][0],true)
  });nav.append(b)
 }
 return nav
}
function attendantDayMap(data){
 const remote=new Map();
 for(const day of rows(data?.days))remote.set(day.date,day);
 for(const month of rows(data?.months))for(const day of rows(month.days))remote.set(day.date,day);
 return remote;
}
function attendantProduction(day){
 const p=day?.production;
 return p&&p.verified===true?p:null;
}
function attendantProdText(p){
 if(!p)return"";
 return p.name||p.label||({work:"Рабочий день",short:"Сокращённый день",weekend:"Выходной",holiday:"Праздничный день",transfer:"Перенос"})[p.status]||"";
}
function attendantCalendarLegend(){
 const legend=e("div","attendant-legend");
 for(const [cls,text] of [["work","Рабочий"],["weekend","Выходной"],["holiday","Праздник"],["transfer","Перенос"],["short","Сокращённый"]])legend.append(append(e("span","attendant-legend-item"),e("span","attendant-legend-dot "+cls),e("span","",text)));
 return legend
}
function attendantDayCell(key,selected,today,remote,tasks,opts={}){
 const day=remote.get(key),production=attendantProduction(day),local=tasks.filter(t=>attendantTaskDate(t)===key);
 const dayTasks=day&&Array.isArray(day.tasks)?day.tasks:local;
 const total=day?.count??dayTasks.length,active=day?.active_count??dayTasks.filter(attendantOpen).length;
 const btn=button("",()=>attendantSetDate(key),"attendant-day-cell");
 btn.dataset.date=key;btn.setAttribute("aria-label",attendantDateText(key,{weekday:"long",day:"numeric",month:"long",year:"numeric"})+" · "+total+" поручений"+(production?" · "+attendantProdText(production):""));btn.setAttribute("aria-pressed",String(key===selected));
 btn.classList.toggle("selected",key===selected);btn.classList.toggle("today",key===today);btn.classList.toggle("outside",!!opts.outside);
 if(production)btn.classList.add("production-"+production.status);
 const head=append(e("span","attendant-day-top"),e("strong","attendant-day-number",attendantKeyDate(key).getUTCDate()));
 if(key===today)head.append(e("span","attendant-today-dot"));
 if(production&&["short","holiday","transfer"].includes(production.status))head.append(e("span","attendant-production-dot "+production.status));
 btn.append(head);
 if(production&&["short","holiday","transfer"].includes(production.status))btn.append(e("span","attendant-day-production",production.status==="short"?"−1 час":production.status==="transfer"?"Перенос":"Праздник"));
 else btn.append(e("span","attendant-day-production",""));
 if(total){
  const count=e("span","attendant-day-count",active?active+" открыто":total+" дел");count.title=total+" поручений всего";btn.append(count)
 }else btn.append(e("span","attendant-day-count",""));
 if(!opts.outside&&dayTasks.length){
  if(ayariCalendarGroup==="all"){const groupDots=e("span","ayari-day-group-dots");for(const group of [...new Set(dayTasks.map(t=>t.calendar_group||"personal"))]){const dot=e("i","ayari-group-dot group-"+group);dot.title=ayariGroupLabel(group);dot.setAttribute("aria-label",ayariGroupLabel(group));groupDots.append(dot)}head.append(groupDots)}
  const colors=e("span","ayari-day-colors"),counts=new Map();
  for(const t of dayTasks){const category=t.category||"none";counts.set(category,(counts.get(category)||0)+1)}
  for(const [category,n] of [...counts].slice(0,2)){
   const label=attendantCategoryEntries().find(x=>x[0]===category)?.[1]||"Дела";
   const chip=append(e("span","ayari-day-chip "+attendantCategoryClass(category)),e("i","attendant-category-dot"),e("span","",(category==="none"?"Дела":label)+" · "+n));chip.title=label+": "+n;colors.append(chip)
  }
  if(counts.size>2)colors.append(e("span","ayari-more-categories","+"+(counts.size-2)));
  btn.append(colors)
 }
 if(!opts.outside&&dayTasks.length&&opts.week)btn.append(e("span","attendant-week-task-preview",dayTasks[0].title||"Поручение"));
 if(dayTasks.some(t=>t.overdue&&attendantOpen(t)))btn.classList.add("has-overdue");
 if(production)btn.title=attendantProdText(production);
 attendantDropTarget(btn,key);
 return btn
}
function attendantYearMonthCard(month,year,today,selected){
 const first=year+"-"+String(month.month).padStart(2,"0")+"-01";
 const card=button("",()=>attendantSetDate(first,"month"),"attendant-year-card");
 card.dataset.month=String(month.month);
 if(selected.slice(0,7)===first.slice(0,7))card.classList.add("selected");
 card.setAttribute("aria-label",attendantDateText(first,{month:"long",year:"numeric"})+" · "+(month.task_count||0)+" поручений");
 card.append(append(e("span","attendant-year-card-head"),e("strong","",attendantDateText(first,{month:"long"})),e("span","",month.task_count?month.task_count+" дел":"")));
 const mini=e("span","attendant-mini-grid");
 for(const name of ["П","В","С","Ч","П","С","В"])mini.append(e("span","attendant-mini-weekday",name));
 const blank=((attendantKeyDate(first).getUTCDay()+6)%7);
 for(let i=0;i<blank;i++)mini.append(e("span","attendant-mini-placeholder"));
 const remote=new Map(rows(month.days).map(day=>[day.date,day]));
 const next=attendantMonthShift(first,1),last=attendantAddDays(next,-1);
 for(let key=first;key<=last;key=attendantAddDays(key,1)){
  const day=remote.get(key),p=attendantProduction(day),cell=e("span","attendant-mini-day",attendantKeyDate(key).getUTCDate());
  if(p)cell.classList.add("production-"+p.status);
  if(day?.count)cell.classList.add("has-tasks");
  if(key===today)cell.classList.add("today");
  mini.append(cell)
 }
 card.append(mini);
 const prod=month.production;
 if(prod?.verified)card.append(e("span","attendant-year-card-foot",prod.working_days+" раб. · "+prod.rest_days+" вых."));
 return card
}
function attendantBuildAgenda(tasks,data,remote,selected){
 const open=tasks.filter(attendantOpen),overdue=data&&Array.isArray(data.overdue)?rows(data.overdue):open.filter(t=>t.overdue),undated=data&&Array.isArray(data.undated)?rows(data.undated):open.filter(t=>!attendantTaskDate(t));
 const overdueCount=data?.overdue_count??overdue.length,undatedCount=data?.undated_count??undated.length;
 const selectedDay=remote.get(selected),production=attendantProduction(selectedDay);
 const agenda=e("aside","attendant-agenda"+(attendantWorkspaceTab==="tasks"?" ayari-task-workspace":""));
 const agendaIntro=append(e("div","attendant-agenda-intro"),e("span","ayari-agenda-kicker",attendantWorkspaceTab==="tasks"?"ЛИЧНАЯ СЛУЖБА":attendantDateText(selected,{weekday:"long"}).toUpperCase()+" · UTC+10"),e("h4","attendant-selected-date",attendantWorkspaceTab==="tasks"?"Все поручения":attendantDateText(selected,{day:"numeric",month:"long"})),e("span","attendant-selected-weekday",attendantWorkspaceTab==="tasks"?"Дела, сроки и история":attendantDateText(selected,{year:"numeric"})));
 if(production&&(attendantWorkspaceTab==="calendar"||attendantAgendaSection==="day"))agendaIntro.append(append(e("div","attendant-production-info "+production.status),e("strong","",production.label||attendantProdText(production)),production.name&&production.name!==production.label?e("p","",production.name):null,production.hours_40!==null&&production.hours_40!==undefined?e("span","","Норма: "+production.hours_40+" ч"):null));
 agenda.append(agendaIntro);
 if(attendantWorkspaceTab==="calendar"||attendantAgendaSection==="day")agenda.append(button("+ На этот день",()=>attendantTaskDialog(null,false,selected),"primary attendant-add-day"));
 if(attendantAgendaSection!=="trash")agenda.append(attendantQuickAdd());
 const tabBar=e("div","attendant-agenda-tabs");
 const filters=[["day","День",null],["all","Все",null],["overdue","Просрочено",overdueCount],["undated","Без срока",undatedCount],["done","История",null]];
 if(attendantWorkspaceTab==="tasks")filters.push(["trash","Корзина",work().trash_count||null]);
 for(const [id,title,count] of filters){
  const active=attendantAgendaSection===id;
  const b=button(title+(count?" · "+count:""),()=>{attendantAgendaSection=id;attendantTaskPage=0;if(id==="trash")ayariTrashPage=0;renderAttendantStudio()},"attendant-agenda-tab"+(active?" active":""));b.setAttribute("aria-pressed",String(active));tabBar.append(b)
 }
 agenda.append(tabBar);
 if(attendantAgendaSection==="trash"&&attendantWorkspaceTab==="tasks"){agenda.append(ayariTrashList());return agenda}
 if(attendantWorkspaceTab==="tasks"&&attendantAgendaSection==="day"){
  const date=input("date",selected);date.setAttribute("aria-label","Дата поручений");date.min="1900-01-01";date.max="2200-12-31";date.className="ayari-task-date";
  date.addEventListener("change",()=>{if(date.value)attendantSetDate(date.value)});agenda.append(date)
 }
 const filter=select([["all","Все категории"],...attendantCategoryEntries()],attendantCategoryFilter);
 filter.setAttribute("aria-label","Категория поручений");filter.className="attendant-category-filter";filter.addEventListener("change",()=>{attendantCategoryFilter=filter.value;attendantTaskPage=0;renderAttendantStudio()});agenda.append(filter);
 let shown,count;
 if(attendantAgendaSection==="all"){shown=tasks;count=tasks.length}
 else if(attendantAgendaSection==="done"){shown=tasks.filter(t=>t.status==="done"||t.status==="cancelled").sort((a,b)=>String(b.completed_at||b.updated_at||"").localeCompare(String(a.completed_at||a.updated_at||"")));count=shown.length}
 else if(attendantAgendaSection==="undated"){shown=undated;count=undatedCount}
 else if(attendantAgendaSection==="overdue"){shown=overdue;count=overdueCount}
 else {shown=selectedDay&&Array.isArray(selectedDay.tasks)?rows(selectedDay.tasks):tasks.filter(t=>attendantTaskDate(t)===selected);count=selectedDay?.count??shown.length}
 if(attendantCategoryFilter!=="all"){shown=shown.filter(t=>(t.category||"none")===attendantCategoryFilter);count=shown.length}
 const list=e("div","attendant-task-list");
 const pages=Math.max(1,Math.ceil(shown.length/ATTENDANT_PAGE_SIZE));if(attendantAgendaSection!=="done")attendantTaskPage=Math.min(attendantTaskPage,pages-1);
 if(!shown.length)list.append(append(e("div","attendant-day-empty"),e("span","attendant-empty-symbol","◇"),e("h4","",attendantAgendaSection==="day"?"День свободен":"Нет поручений"),e("p","","Новые поручения можно добавить вручную.")));
 for(const t of shown.slice(attendantTaskPage*ATTENDANT_PAGE_SIZE,(attendantTaskPage+1)*ATTENDANT_PAGE_SIZE))list.append(attendantTaskRow(t));
 agenda.append(list);
 if(attendantAgendaSection==="done"){attendantHistory(list,agenda,attendantTaskPage);return agenda}
 if(pages>1){const p=button("‹",()=>{attendantTaskPage--;renderAttendantStudio()},"secondary"),n=button("›",()=>{attendantTaskPage++;renderAttendantStudio()},"secondary");p.disabled=attendantTaskPage===0;n.disabled=attendantTaskPage>=pages-1;agenda.append(append(e("div","attendant-pagination"),p,e("span","",attendantTaskPage+1+" / "+pages),n))}
 if(count>shown.length||attendantAgendaSection==="all"&&tasks.length===500)agenda.append(e("p","fine","Показано "+shown.length+" поручений из доступных. Используй выбранную дату для уточнения."));
 return agenda
}
function drawAttendantStudio(data,loading){
 const host=$("tools-panel"),tasks=rows(work().tasks).filter(ayariGroupMatch),today=attendantToday(),selected=attendantSelectedDate;
 const mode=attendantCalendarMode,remote=attendantDayMap(data),year=Number(selected.slice(0,4)),open=tasks.filter(attendantOpen);
 const head=append(e("div","attendant-heading ayari-workspace-heading"),e("h3","sr-only","Календарь Аяри"),attendantWorkspaceNav(),ayariThemeControl(),button("+ Поручение",()=>attendantTaskDialog(),"primary ayari-new-task"));
 const stats=e("div","attendant-stats");
 for(const [label,count,cls] of [["Открытые дела",(ayariCalendarGroup==="all"?work().open_count:work().open_counts_by_calendar?.[ayariCalendarGroup])??open.length,"open"],["Сегодня",remote.get(today)?.active_count??open.filter(t=>attendantTaskDate(t)===today).length,"today"],["Просрочено",data?.overdue_count??open.filter(t=>t.overdue).length,"late"]])stats.append(append(e("div","attendant-stat "+cls),e("i","ayari-stat-dot"),e("span","",label),e("strong","",count)));
 const calendar=e("section","attendant-calendar");
 const headerRow=e("div","attendant-calendar-head");
 const title=e("h4","attendant-calendar-range",attendantPeriodTitle(selected,mode));
 const modeBar=e("div","attendant-mode-tabs");
 for(const [id,label] of [["day","День"],["week","Неделя"],["month","Месяц"],["year","Год"]]){
  const b=button(label,()=>attendantSetDate(selected,id),"attendant-view-mode"+(id===mode?" active":""));b.setAttribute("aria-pressed",String(id===mode));modeBar.append(b)
 }
 const toolbar=e("div","attendant-toolbar");
 const nav=e("div","attendant-calendar-nav");
 const step=mode==="week"?7:mode==="year"?12:1;
 const shift=delta=>mode==="week"||mode==="day"?attendantAddDays(selected,delta*step):attendantMonthShift(selected,delta*step);
 const prev=button("‹",()=>attendantSetDate(shift(-1)),"attendant-nav-button"),next=button("›",()=>attendantSetDate(shift(1)),"attendant-nav-button");
 prev.setAttribute("aria-label",mode==="year"?"Предыдущий год":mode==="week"?"Предыдущая неделя":mode==="day"?"Предыдущий день":"Предыдущий месяц");
 next.setAttribute("aria-label",mode==="year"?"Следующий год":mode==="week"?"Следующая неделя":mode==="day"?"Следующий день":"Следующий месяц");
 nav.append(prev,button("Сегодня",()=>attendantSetDate(today,mode),"secondary"),next,button("2027",()=>attendantSetDate(year===2027?selected:"2027-01-01","year"),"attendant-jump-year"));
 toolbar.append(modeBar,nav);headerRow.append(title,toolbar);calendar.append(headerRow);
 if(mode==="year"){
  const p=data?.production;
  if(p?.verified)calendar.append(append(e("div","attendant-production-stats"),
   append(e("div"),e("strong","",p.working_days),e("span","","Рабочих дней")),
   append(e("div"),e("strong","",p.rest_days),e("span","","Выходных")),
   append(e("div"),e("strong","",p.hours_40),e("span","","Часов · 40 ч/нед")),
   append(e("div"),e("strong","",p.shortened_days),e("span","","Сокращённых"))));
  calendar.append(e("p","attendant-year-hint","Выбери месяц, чтобы открыть его календарь и поручения."));
  const grid=e("div","attendant-year-grid"),monthRows=rows(data?.months);
  for(let m=1;m<=12;m++){const row=monthRows.find(x=>x.month===m)||{month:m};grid.append(attendantYearMonthCard(row,year,today,selected))}
  calendar.append(grid)
 }else if(mode==="day"){
  calendar.append(attendantTimeline(tasks,data,remote,selected,today));
 }else if(mode==="week"){
  calendar.append(ayariWeekGrid(tasks,data,remote,selected,today));
 }else{
  const header=e("div","attendant-weekday-header");
  for(const name of ["Пн","Вт","Ср","Чт","Пт","Сб","Вс"])header.append(e("span","",name));
  calendar.append(header);
  const grid=e("div","attendant-month-grid "+(mode==="week"?"week-view":""));
  const monthStart=attendantMonthStart(selected);
  const start=mode==="week"?attendantWeekStart(selected):attendantWeekStart(monthStart);
  let length=7;
  if(mode==="month"){const last=attendantAddDays(attendantMonthShift(monthStart,1),-1);length=Math.ceil((Math.round((attendantKeyDate(last)-attendantKeyDate(start))/AT_DAY)+1)/7)*7}
  for(let i=0;i<length;i++){
   const key=attendantAddDays(start,i);grid.append(attendantDayCell(key,selected,today,remote,tasks,{outside:mode==="month"&&key.slice(0,7)!==selected.slice(0,7),week:mode==="week"}));
  }
  calendar.append(grid)
 }
 calendar.append(attendantCalendarLegend());
 const p=data?.production;
 if(mode!=="year"&&p?.verified)calendar.append(e("p","attendant-period-totals",p.working_days+" рабочих · "+p.rest_days+" выходных · "+p.hours_40+" ч при 40-часовой неделе"));
 const source=e("div","attendant-calendar-source");
 if(loading)source.append(e("span","",data?"Обновление…":"Загрузка производственного календаря…"));
 else if(p?.verified){
  source.append(e("span","","Производственный календарь РФ · пятидневная неделя"));
  const url=safeLink(p.resolution_url||p.source_url);
  if(url){const a=e("a","","Источник");a.href=url;a.target="_blank";a.rel="noopener noreferrer";source.append(a)}
 }else source.append(e("span","","Официальный график для всего выбранного периода не подтверждён. Дни вне 2027 г. не классифицируются."));
 if(p?.note)source.title=p.note;
 calendar.append(source);
 const panel=e("section","ayari-workspace-panel ayari-tab-"+attendantWorkspaceTab);panel.id="ayari-workspace-panel";panel.setAttribute("role","tabpanel");panel.setAttribute("aria-labelledby","ayari-tab-"+attendantWorkspaceTab);
 if(attendantWorkspaceTab==="calendar"){
  const layout=append(e("div","attendant-layout "+(mode==="year"?"year-layout":mode==="week"?"ayari-week-layout":"")),calendar);
  if(mode!=="year")layout.append(attendantBuildAgenda(tasks,data,remote,selected));panel.append(layout)
 }else if(attendantWorkspaceTab==="tasks")panel.append(attendantBuildAgenda(tasks,data,remote,selected));
 else if(attendantWorkspaceTab==="plan"){
  const date=input("date",selected);date.setAttribute("aria-label","Дата планирования");date.min="1900-01-01";date.max="2200-12-31";
  const bar=append(e("div","ayari-section-top"),append(e("div"),e("h4","","Планирование"),e("p","fine","Предложения на основе сохранённых дел; без автоматического изменения сроков.")),append(e("div","ayari-plan-date"),button("‹",()=>attendantSetDate(attendantAddDays(selected,-1)),"secondary"),date,button("›",()=>attendantSetDate(attendantAddDays(selected,1)),"secondary"),button("Сегодня",()=>attendantSetDate(today),"secondary")));
  date.addEventListener("change",()=>{if(date.value)attendantSetDate(date.value)});attendantPlannerOpen=true;panel.append(bar,attendantPlannerPanel(selected,loading,true));
 }else panel.append(append(e("div","ayari-section-top"),append(e("div"),e("h4","","Документы"),e("p","fine","Локальные файлы и резервные копии личной службы."))),attendantDocumentsPanel(true));
 const notes=append(e("div","attendant-local-note"),e("span","attendant-note-dot"),e("p","","Календарь и поручения хранятся локально. Статусы меняются вручную; без фоновой генерации."));
 const pending=work().recurrence_pending||data?.recurrence_pending;
 const pendingNote=pending?e("p","attendant-pending-note","Часть будущих повторений ещё не создана локально. Показаны доступные записи; счётчики и свободные окна могут быть неполными."):null;
 if(mode==="year"&&pending)calendar.append(e("p","fine","Годовой счётчик отражает только уже созданные поручения."));
 const focused=document.activeElement?.dataset?.ayariTab,focusedGroup=document.activeElement?.dataset?.calendarGroup;
 host.replaceChildren(head);if(attendantWorkspaceTab==="calendar"||attendantWorkspaceTab==="tasks"){if(attendantAgendaSection!=="trash")host.append(ayariCalendarControls(selected,attendantWorkspaceTab==="calendar"));host.append(stats)}if(pendingNote)host.append(pendingNote);host.append(attendantReminderStrip(tasks,data),panel,notes);
 ayariDecorateWorkspace(host,{calendarMode:mode,workspaceTab:attendantWorkspaceTab,selectedDate:selected});
 if(focused)document.querySelector('[data-ayari-tab="'+focused+'"]')?.focus({preventScroll:true});
 if(focusedGroup)document.querySelector('[data-calendar-group="'+focusedGroup+'"]')?.focus({preventScroll:true});
}

// Task scheduling, structured local attachments and explicit gestures.
function attendantCategoryEntries(){return [["none","Без категории"],["personal","Личное"],["work","Работа"],["home","Дом"],["shopping","Покупки"],["health","Здоровье"],["study","Учёба"],["other","Другое"]]}
function attendantCategoryClass(category){return "cat-"+(attendantCategoryEntries().some(x=>x[0]===category)?category:"none")}
function attendantTaskDate(t){return t?.all_day_date||((t?.start_at||t?.due_at)?attendantDateKey(t.start_at||t.due_at):"")}
function attendantTaskDue(t){
 if(t.all_day_date)return attendantDateText(t.all_day_date)+" · весь день";
 if(t.start_at&&t.due_at)return attendantDateText(attendantTaskDate(t))+" · "+attendantTimeText(t.start_at)+"–"+attendantTimeText(t.due_at);
 return attendantDueText(t.due_at)
}
function attendantTaskMeta(t){
 const parts=[];if(t.category&&t.category!=="none")parts.push(attendantCategoryEntries().find(x=>x[0]===t.category)?.[1]||t.category);
 if(rows(t.checklist).length)parts.push(rows(t.checklist).filter(x=>x.done).length+"/"+t.checklist.length);
 if(t.series_id&&t.series_active)parts.push("повтор");
 if(rows(t.reminder_minutes).length)parts.push("напомин.");
 return parts.join(" · ")
}
function attendantTaskExtras(t){
 const host=e("div","attendant-task-extras"),openedVersion=modalVersion;
 if(t.category&&t.category!=="none")host.append(append(e("p","attendant-extra-line"),e("span","attendant-category-dot "+attendantCategoryClass(t.category)),e("span","",attendantCategoryEntries().find(x=>x[0]===t.category)?.[1]||t.category)));
 if(t.series_id||t.repeat&&t.repeat!=="none"){
  const repeatText=({daily:"Ежедневно",weekly:"Еженедельно",monthly:"Ежемесячно"})[t.repeat]||"Серия";
  host.append(append(e("div","attendant-extra-line"),e("span","",repeatText+(t.repeat_until?" · до "+t.repeat_until:"")+(t.series_active===false?" · остановлена":""))));
  if(t.series_id&&t.series_active)host.append(button("Остановить серию",()=>confirmAction("Остановить повторения?","Будущие нетронутые открытые поручения серии отменятся. История сохранится.",()=>{attendantCalendarCache.clear();attendantPlannerResult=null;attendantPlannerResultKey="";return attendantTaskMutation("/api/tools/action",{action:"recurrence_stop",id:t.id},"Серия остановлена.")}),"secondary"))
 }
 if(rows(t.reminder_minutes).length)host.append(e("p","attendant-extra-line","Напоминания за "+t.reminder_minutes.join(", ")+" мин."));
 if(rows(t.checklist).length){
  host.append(e("h4","section-title","Подзадачи"));
  for(const [index,item] of t.checklist.entries()){
   const check=checkbox(item.text,item.done);check.node.className="attendant-check-item";check.input.addEventListener("change",async()=>{
    check.input.disabled=true;
    try{attendantCalendarCache.clear();attendantPlannerResult=null;attendantPlannerResultKey="";const updated=await attendantTaskMutation("/api/tools/action",{action:"task_checklist_toggle",id:t.id,index,done:check.input.checked},"Подзадача обновлена.");if(updated?.id===t.id)Object.assign(t,updated);if(modalVersion===openedVersion&&updated?.id===t.id){const progress=$("modal-content").querySelector(".ayari-check-progress"),next=ayariTaskProgress(updated);if(progress&&next)progress.replaceWith(next);}}
    catch(err){check.input.checked=!check.input.checked;error(err)}
    finally{check.input.disabled=false}
   });host.append(check.node)
  }
 }
 if(rows(t.linked_documents).length){
  host.append(e("h4","section-title","Документы"));
  for(const doc of t.linked_documents)host.append(doc.available?button(doc.name||"Документ",()=>showDocument(doc),"secondary"):e("p","fine",(doc.name||"Документ")+" · недоступен"))
 }
 if(rows(t.links).length){
  host.append(e("h4","section-title","Ссылки"));
  for(const link of t.links){const url=safeLink(link.url);if(!url)continue;const a=e("a","attendant-task-link",link.title||url);a.href=url;a.target="_blank";a.rel="noopener noreferrer";host.append(a)}
 }
 return host
}
function attendantQuickAdd(){
 const form=e("form","attendant-quick-add"),title=input("text","","Быстро добавить поручение"),submit=e("button","secondary","+");
 title.maxLength=200;title.required=true;title.setAttribute("aria-label","Быстро добавить поручение");submit.type="submit";submit.setAttribute("aria-label","Добавить без срока");
 form.append(title,submit);form.addEventListener("submit",async evt=>{evt.preventDefault();submit.disabled=true;
  try{const text=title.value.trim();if(!text)throw Error("Укажи название поручения.");attendantAgendaSection="undated";attendantTaskPage=0;attendantCategoryFilter="all";attendantCalendarCache.clear();attendantPlannerResult=null;attendantPlannerResultKey="";await attendantTaskMutation("/api/tools/action",{action:"task_add",title:text,calendar_group:ayariCalendarGroup==="all"?"personal":ayariCalendarGroup},"Поручение добавлено без срока.")}
  catch(err){error(err)}finally{submit.disabled=false}
 });
 return form
}
function attendantDragSource(node,t){
 // Draft-free native HTML drag. The actual object remains private in this
 // JavaScript context; a foreign drop never fabricates a task id.
 if(currentAgent!=="attendant"||!attendantOpen(t))return;
 node.draggable=true;node.title="Перетащи на дату или час; также доступно «Перенести» в деталях";
 node.addEventListener("dragstart",evt=>{attendantDragTask=t;evt.dataTransfer.effectAllowed="move";evt.dataTransfer.setData("text/plain","aureiya-task:"+t.id);node.classList.add("dragging")});
 node.addEventListener("dragend",()=>{attendantDragTask=null;node.classList.remove("dragging");document.querySelectorAll(".attendant-drop-ready").forEach(x=>x.classList.remove("attendant-drop-ready"));if(attendantPendingDragRefresh){attendantPendingDragRefresh=false;if(currentAgent==="attendant"&&currentTab==="tools")renderAttendantStudio()}})
}
function attendantDropTarget(node,key,time="",forceAllDay=false){
 node.addEventListener("dragover",evt=>{if(!attendantDragTask||currentAgent!=="attendant")return;evt.preventDefault();evt.dataTransfer.dropEffect="move";node.classList.add("attendant-drop-ready")});
 node.addEventListener("dragleave",evt=>{if(!node.contains(evt.relatedTarget))node.classList.remove("attendant-drop-ready")});
 node.addEventListener("drop",evt=>{
  const task=attendantDragTask;node.classList.remove("attendant-drop-ready");
  if(!task||currentAgent!=="attendant")return;evt.preventDefault();evt.stopPropagation();attendantDragTask=null;attendantPendingDragRefresh=false;
  if(forceAllDay){attendantMoveTask(task,key,"",true).catch(error);return}
  if(time){attendantMoveTask(task,key,time,false).catch(error);return}
  if(task.all_day_date){attendantMoveTask(task,key,"",true).catch(error);return}
  const when=task.start_at||task.due_at;
  if(when)attendantMoveTask(task,key,attendantInputDue(when).slice(11,16),false).catch(error);
  else attendantRescheduleDialog(task,key)
 })
}
async function attendantMoveTask(t,key,time,allDay){
 if(currentAgent!=="attendant")throw Error("Поручение принадлежит Аяри.");
 if(!key)throw Error("Укажи дату.");
 if(!allDay&&!time)throw Error("Укажи время или выбери весь день.");
 if(allDay&&rows(t.reminder_minutes).length)throw Error("У поручения есть напоминания по времени. Сначала открой «Изменить», убери напоминания и выбери день.");
 const stamp=allDay?null:attendantISO(key+"T"+time);
 const duration=allDay?null:t.duration_minutes||null;
 const payload={action:"task_update",id:t.id,all_day_date:allDay?key:null,due_at:allDay||duration?null:stamp,start_at:duration?stamp:null,duration_minutes:duration};
 attendantCalendarCache.clear();attendantPlannerResult=null;attendantPlannerResultKey="";attendantSelectedDate=key;attendantAgendaSection="day";attendantTaskPage=0;return await attendantTaskMutation("/api/tools/action",payload,"Поручение перенесено.")
}
function attendantRescheduleDialog(t,preset=""){
 const day=input("date",preset||attendantTaskDate(t)||attendantSelectedDate||attendantToday()),time=input("time",attendantInputDue(t.start_at||t.due_at).slice(11,16)),all=checkbox("На весь день",!!t.all_day_date);
 time.disabled=all.input.checked;all.input.addEventListener("change",()=>time.disabled=all.input.checked);
 const learn=checkbox("Учесть эту поправку в будущих предложениях времени");
 formDialog("Перенести поручение",[field("Дата · UTC+10",day),field("Время · UTC+10",time),all.node,...(t.due_at?[learn.node]:[]),e("p","field-hint","Изменится только текущее поручение, не вся серия. Обучение — только по явно подтверждённой поправке.")],async()=>{
  const learningField=t.start_at?"start":"due";
  const timeKey=learningField+"_at";
  const proof=learn.input.checked&&t[timeKey]&&!all.input.checked?await api("/api/ayari/action",{agent:"attendant",action:"correction_prepare",task_id:t.id,field:learningField,offset_minutes:600}):null;
  const result=await attendantMoveTask(t,day.value,time.value,all.input.checked);
  if(proof&&learn.input.checked&&result?.[timeKey]&&result[timeKey]!==proof.previous_at){
   try{await api("/api/ayari/action",{agent:"attendant",action:"correction",task_id:t.id,token:proof.token,["previous_"+timeKey]:proof.previous_at,["corrected_"+timeKey]:result[timeKey],expected_updated_at:result.updated_at,confirm:true,offset_minutes:600});status("Поручение перенесено. Поправка учтена в локальных предпочтениях.")}
   catch(err){status("Поручение перенесено; поправка не сохранена: "+err.message,true)}
  }
 },"Перенести")
}
function attendantTimeline(tasks,data,remote,selected,today){
 const day=remote.get(selected),items=day&&Array.isArray(day.tasks)?rows(day.tasks):tasks.filter(t=>attendantTaskDate(t)===selected);
 const host=e("div","attendant-timeline"),all=e("div","attendant-all-day");
 all.append(e("span","attendant-hour-label","Весь день"));
 const allBox=e("div","attendant-all-day-tasks");
 for(const t of items.filter(x=>x.all_day_date)){const b=button(t.title,()=>attendantTaskDetail(t),"attendant-time-task "+attendantCategoryClass(t.category));b.dataset.taskId=t.id;b.classList.add("ayari-calendar-event","group-"+(t.calendar_group||"personal"));b.title=ayariGroupLabel(t.calendar_group);attendantDragSource(b,t);allBox.append(b)}
 allBox.append(button("+",()=>{attendantTaskDialog(null,false,selected);const ck=[...$("modal-content").querySelectorAll('input[type="checkbox"]')].find(x=>x.parentElement?.textContent.includes("На весь день"));if(ck)ck.click()},"attendant-slot-add"));attendantDropTarget(all,selected,"",true);all.append(allBox);host.append(all);
 const scroll=e("div","attendant-hours");scroll.setAttribute("aria-label","Расписание по часам");
 for(let hour=0;hour<24;hour++){
  const time=String(hour).padStart(2,"0")+":00",slot=e("div","attendant-hour-slot");
  slot.dataset.hour=time;
  const label=e("span","attendant-hour-label",time),content=e("div","attendant-hour-content");
  const hourItems=items.filter(t=>!t.all_day_date&&attendantTimeText(t.start_at||t.due_at).slice(0,2)===time.slice(0,2));
  for(const t of hourItems){const b=button("",()=>attendantTaskDetail(t),"attendant-time-task "+attendantCategoryClass(t.category)+(t.status==="done"?" done":""));b.dataset.taskId=t.id;b.classList.add("ayari-calendar-event","group-"+(t.calendar_group||"personal"));b.title=ayariGroupLabel(t.calendar_group);b.append(e("small","",attendantTimeText(t.start_at||t.due_at)+(t.start_at&&t.due_at?"–"+attendantTimeText(t.due_at):"")),e("strong","",t.title));attendantDragSource(b,t);content.append(ayariAttachDayDuration(b,t,selected));}
  const add=button("+",()=>attendantTaskDialog(null,false,selected,time),"attendant-slot-add");add.setAttribute("aria-label","Добавить поручение в "+time);content.append(add);
  slot.append(label,content);attendantDropTarget(slot,selected,time);scroll.append(slot)
 }
 host.append(scroll);requestAnimationFrame(()=>{if(!scroll.isConnected)return;if(attendantTimelineScroll)scroll.scrollTop=attendantTimelineScroll;else{const row=scroll.querySelector('[data-hour="08:00"]');if(row)scroll.scrollTop=row.offsetTop-scroll.offsetTop}});scroll.addEventListener("scroll",()=>attendantTimelineScroll=scroll.scrollTop,{passive:true});
 ayariDayNowLine(scroll,selected);
 return host
}
function attendantReminderStrip(tasks,data){
 const host=e("section","attendant-reminders");host.id="attendant-reminders";
 attendantDrawReminders(host,rows(work().notifications));return host
}
function attendantDrawReminders(host,items){
 host.replaceChildren();host.hidden=!items.length;
 if(!items.length)return;
 host.append(append(e("div","attendant-reminder-heading"),e("span","attendant-bell","◷"),e("strong","","Напоминания · "+items.length),e("span","fine","Локально, пока кабинет открыт")));
 for(const item of items.slice(0,5)){
  const ack=button("Прочитано",async()=>{ack.disabled=true;try{await api("/api/tools/action",{agent:"attendant",action:"reminder_ack",notification_id:item.id});await attendantPollReminders()}catch(err){error(err);ack.disabled=false}},"secondary");
  host.append(append(e("div","attendant-reminder-row"),append(e("div"),e("strong","",item.title),e("small","",attendantDueText(item.scheduled_at))),ack))
 }
 if(items.length>5)host.append(e("p","fine","Ещё "+(items.length-5)+" напоминаний после прочтения текущих."))
}
let attendantReminderPollBusy=false;
async function attendantPollReminders(){
 if(currentAgent!=="attendant"||currentTab!=="tools"||attendantReminderPollBusy||document.hidden)return;
 const host=$("attendant-reminders");if(!host?.isConnected)return;
 attendantReminderPollBusy=true;
 try{const fresh=await api("/api/state?agent=attendant&view=tools");if(currentAgent==="attendant"&&currentTab==="tools"&&host.isConnected)attendantDrawReminders(host,rows(fresh.tools?.notifications));}
 catch{/* Local reminder retry on next interval; no network provider involved. */}
 finally{attendantReminderPollBusy=false}
}
// Poll only a visible local attendant cabinet; do not expose private
// notification titles to other personas or claim operating-system delivery.
setInterval(()=>{if(typeof currentAgent!=="undefined")attendantPollReminders()},30000);

async function attendantHistory(list,agenda,page){
 const version=attendantCalendarVersion;
 list.replaceChildren(e("p","fine","Загрузка истории…"));
 try{
  const result=await api("/api/tools/action",{agent:"attendant",action:"task_history",limit:ATTENDANT_PAGE_SIZE,offset:page*ATTENDANT_PAGE_SIZE,calendar_group:ayariCalendarGroup});
  if(version!==attendantCalendarVersion||currentAgent!=="attendant"||attendantAgendaSection!=="done"||!list.isConnected)return;
  let tasks=rows(result.tasks);if(attendantCategoryFilter!=="all")tasks=tasks.filter(t=>(t.category||"none")===attendantCategoryFilter);
  list.replaceChildren();
  if(!tasks.length)list.append(empty("В этой странице нет завершённых поручений."));
  for(const t of tasks)list.append(attendantTaskRow(t));
  const pages=Math.max(1,Math.ceil((result.total||0)/ATTENDANT_PAGE_SIZE));
  if(page>=pages){attendantTaskPage=pages-1;renderAttendantStudio();return}
  if(pages>1){const p=button("‹",()=>{attendantTaskPage--;renderAttendantStudio()},"secondary"),n=button("›",()=>{attendantTaskPage++;renderAttendantStudio()},"secondary");p.disabled=page===0;n.disabled=page>=pages-1;agenda.append(append(e("div","attendant-pagination"),p,e("span","",page+1+" / "+pages),n))}
 }catch(err){if(list.isConnected)list.replaceChildren(e("p","fine",err.message))}
}
let attendantPlannerOpen=false;
let attendantPlannerSelection="plan";
let attendantPlannerResult=null;
let attendantPlannerResultKey="";
let attendantPlannerRequestVersion=0;
const attendantPlannerInflight=new Map();
function attendantPlannerCall(action,extra={}){return api("/api/ayari/action",{agent:"attendant",action,date:attendantSelectedDate,offset_minutes:600,...extra})}
function attendantPlannerText(title,text){return append(e("div","attendant-plan-card"),e("h4","",title),e("p","",text))}
function attendantPlannerTask(t){
 const title=t.title||t.name||"Поручение";
 const row=e("div","attendant-plan-task");
 append(row,append(e("div"),e("strong","",title),e("p","fine",t.reason||attendantTaskDue(t))),t.priority?tag(attendantPriorities[t.priority]||t.priority):null);
 return row
}
function attendantPlannerSection(host,title,list,renderer,emptyText){
 host.append(e("h4","section-title",title));const items=rows(list);
 if(!items.length){host.append(e("p","fine",emptyText||"Нет записей."));return}
 for(const item of items)host.append(renderer(item))
}
function attendantConflictCard(conflict){
 const card=e("div","attendant-plan-card conflict");
 const names=rows(conflict.tasks).map(t=>t.title||"Поручение").join(" · ");
 const start=conflict.start_at||conflict.start||"",end=conflict.end_at||conflict.end||"";
 card.append(e("h4","","Пересечение расписания"),e("p","",names),e("span","fine",attendantPlannerTime(start)+" – "+attendantPlannerTime(end)));
 return card
}
function attendantPlannerTime(value){if(!value)return"—";if(typeof value==="string"&&/^\d{2}:\d{2}$/.test(value))return value;const d=new Date(value);return Number.isNaN(d.getTime())?String(value):attendantTimeText(value)}
function attendantSlotCard(slot){
 const start=slot.start_at||slot.start,end=slot.end_at||slot.end;
 const card=append(e("div","attendant-plan-task"),append(e("div"),e("strong","",attendantPlannerTime(start)+" – "+attendantPlannerTime(end)),e("p","fine","Свободный интервал по сохранённому расписанию")));
 if(slot.start_at&&slot.end_at)card.append(button("Назначить",()=>attendantApplySlot(slot),"secondary"));
 return card
}
function attendantProposalCard(proposal){
 const task=proposal.task||{};
 const card=append(e("div","attendant-plan-task"),append(e("div"),e("strong","",task.title||"Поручение"),e("p","fine",attendantPlannerTime(proposal.start_at||proposal.start)+"–"+attendantPlannerTime(proposal.end_at||proposal.end)+" · "+proposal.minutes+" мин"+(proposal.estimate_source==="default_estimate"?" (оценка)":""))));
 if(task.id&&proposal.start_at&&proposal.end_at)card.append(button("Назначить",()=>confirmAction("Назначить предложенный интервал?",(task.title||"Поручение")+" · "+attendantPlannerTime(proposal.start_at)+"–"+attendantPlannerTime(proposal.end_at)+" UTC+10. Запись изменится только после подтверждения.",async()=>{
  const fresh=await attendantPlannerCall("plan");
  if(!rows(fresh.proposed_schedule).some(x=>x.task?.id===task.id&&x.start_at===proposal.start_at&&x.end_at===proposal.end_at))throw Error("План изменился. Пересчитай предложения перед назначением.");
  const minutes=Number(proposal.minutes)||Math.round((new Date(proposal.end_at)-new Date(proposal.start_at))/60000);
  if(!Number.isInteger(minutes)||minutes<=0)throw Error("Некорректный интервал.");
  attendantCalendarCache.clear();attendantPlannerResult=null;attendantPlannerResultKey="";
  await attendantTaskMutation("/api/tools/action",{action:"task_update",id:task.id,start_at:proposal.start_at,duration_minutes:minutes,due_at:null,all_day_date:null},"Предложенный интервал назначен.");
 }),"secondary"));
 return card
}
function attendantApplySlot(slot){
 const available=rows(work().tasks).filter(t=>attendantOpen(t));
 const choice=select(available.map(t=>[String(t.id),t.title]));
 if(!available.length){const host=modal("Назначить интервал");host.append(e("p","fine","Сначала добавь поручение."));return}
 formDialog("Назначить интервал",[
  e("p","",attendantPlannerTime(slot.start_at)+"–"+attendantPlannerTime(slot.end_at)+" · "+attendantDateText(attendantDateKey(slot.start_at))),
  field("Поручение",choice),e("p","field-hint","Изменится фактическое расписание выбранного поручения только после подтверждения.")
 ],async()=>{const id=Number(choice.value),minutes=Math.round((new Date(slot.end_at)-new Date(slot.start_at))/60000);if(!Number.isFinite(minutes)||minutes<=0)throw Error("Некорректный интервал.");attendantCalendarCache.clear();attendantPlannerResult=null;attendantPlannerResultKey="";attendantSelectedDate=attendantDateKey(slot.start_at);await attendantTaskMutation("/api/tools/action",{action:"task_update",id,start_at:slot.start_at,duration_minutes:minutes,due_at:null,all_day_date:null},"Интервал назначен.");attendantPlannerResult=null;attendantPlannerResultKey="";renderAttendantStudio()},"Назначить")
}
function attendantRenderWorkload(host,result){
 const days=rows(result?.days);
 if(!days.length){host.append(e("p","fine","Нет данных нагрузки."));return}
 const max=Math.max(1,...days.map(x=>Number(x.total_minutes??((x.scheduled_minutes||0)+(x.estimated_minutes||0)))));
 const chart=e("div","attendant-workload-chart");
 for(const day of days){
  const scheduled=Number(day.scheduled_minutes||0),estimated=Number(day.estimated_minutes||0),n=scheduled+estimated,bar=e("span","attendant-workload-bar"),estimate=e("span","attendant-workload-bar estimate");bar.style.width=Math.max(0,Math.min(100,scheduled/max*100))+"%";estimate.style.width=Math.max(0,Math.min(100,estimated/max*100))+"%";
  const track=append(e("span","attendant-workload-track"),bar,estimate);track.title=scheduled+" мин в расписании · "+estimated+" мин оценочно";
  const item=append(e("div","attendant-workload-row"),e("span","",attendantDateText(day.date,{weekday:"short",day:"numeric"})),track,e("span","",String(n)+" мин"),e("span","fine",(day.active_count??0)+" откр. / "+(day.done_count??0)+" вып."));
  chart.append(item)
 }
 host.append(chart,e("p","fine","Нефритовый — заданное время; сиреневый — оценка незапланированных задач."));
 const totals=result.totals||{};host.append(e("p","fine","Неделя: "+(totals.active_count??0)+" открытых · "+(totals.done_count??0)+" выполненных"+(totals.estimated_minutes!==undefined?" · "+totals.estimated_minutes+" мин по оценкам":"")));
}
function attendantRenderPlanner(host,action,result){
 host.replaceChildren();
 if(!result)return;
 if(result.note){const details=append(e("details","ayari-plan-explanation"),e("summary","","Как рассчитан план"),e("p","fine",result.note));host.append(details)}
 if(result.truncated||result.recurrence_pending)host.append(e("p","attendant-pending-note","Расчёт неполный: проверь подробности. Свободные окна не являются гарантией."));
 if(work().recurrence_pending)host.append(e("p","attendant-pending-note","Повторения ещё не полностью созданы; расчёт учитывает только сохранённые записи."));
 if(action==="plan"){
  const priority=result.priorities||{},conflicts=result.conflicts||{},slots=result.slots||{},workload=result.workload||{};
  const grid=e("div","ayari-plan-grid"),first=e("section","ayari-plan-section proposal"),second=e("section","ayari-plan-section priority"),third=e("section","ayari-plan-section conflicts"),fourth=e("section","ayari-plan-section slots");
  attendantPlannerSection(first,"Предложенный план",rows(result.proposed_schedule),attendantProposalCard,"Нет новых интервалов для назначения.");
  if(rows(result.not_fitted).length)attendantPlannerSection(first,"Не поместились в расписание",result.not_fitted,x=>attendantPlannerTask({...x.task,reason:x.reason}));
  const priorities=rows(priority.tasks||priority||result.tasks||[]);
  attendantPlannerSection(second,"С чего начать",priorities.slice(0,4),attendantPlannerTask,"Нет активных поручений.");
  if(priorities.length>4)second.append(e("p","fine","Показаны первые 4. Полный список — «Приоритеты»."));
  attendantPlannerSection(third,"Конфликты",rows(conflicts.conflicts||conflicts),attendantConflictCard,result.truncated||work().recurrence_pending?"Нет подтверждённых конфликтов в доступной части данных; проверка неполная.":"Пересечения сохранённых интервалов не найдены.");
  const windows=rows(slots.slots||slots);
  attendantPlannerSection(fourth,"Свободные интервалы",windows.slice(0,4),attendantSlotCard,result.truncated||work().recurrence_pending?"Свободные окна не подтверждены: проверка неполная.":"Не найдено подходящих интервалов.");
  if(windows.length>4)fourth.append(e("p","fine","Первые 4 предложения. Остальные — «Свободные окна»."));
  const shownIds=new Set([...rows(result.proposed_schedule),...rows(result.not_fitted)].map(x=>x.task?.id));
  const unplaced=rows(result.unplaced||result.unscheduled).filter(t=>!shownIds.has(t.id));
  if(unplaced.length)attendantPlannerSection(first,"Задачи без интервала",unplaced,attendantPlannerTask);
  grid.append(first,second,third,fourth);host.append(grid);
  if(workload.days){const section=e("section","ayari-plan-section ayari-workload-section");section.append(e("h4","section-title","Нагрузка недели"));attendantRenderWorkload(section,workload);host.append(section)}
 }else if(action==="conflicts"){attendantPlannerSection(host,"Конфликты",result.conflicts,attendantConflictCard,result.truncated||work().recurrence_pending?"Нет подтверждённых конфликтов в доступной части данных; проверка неполная.":"Пересечения сохранённых интервалов не найдены.")}
 else if(action==="slots"){attendantPlannerSection(host,"Свободные окна",result.slots,attendantSlotCard,result.truncated||work().recurrence_pending?"Свободные окна не подтверждены: проверка неполная.":"Нет подходящего свободного окна.")}
 else if(action==="analytics")ayariRenderAnalytics(host,result);
 else if(action==="insights_report")ayariRenderInsights(host,result);
 else if(action==="queue")ayariRenderQueue(host,result);
 else if(action==="priorities"){attendantPlannerSection(host,"Приоритеты",result.tasks,attendantPlannerTask,"Нет активных поручений.")}
 else if(action==="workload")attendantRenderWorkload(host,result);
 else if(action==="morning"||action==="evening"){host.append(e("div","attendant-report-text",result.text||""))}
 else if(action==="preferences"){
  const patterns=rows(result.patterns);if(patterns.length){host.append(e("h4","section-title","Предпочитаемое время"));for(const p of patterns)host.append(attendantPlannerText(p.time||p.local_time||"Время",p.active===true?(p.count||0)+" подтверждённых поправок · предпочтение":(p.count||0)+" подтверждённых поправок · наблюдение"))}
  host.append(e("h4","section-title","История поправок"));
  if(!rows(result.events).length)host.append(e("p","fine","Пока нет подтверждённых поправок. Чтобы учесть изменение, в «Перенести» отметь соответствующий пункт."));
  for(const v of rows(result.events)){
   const card=append(e("div","attendant-plan-card"),e("h4","","Поправка времени"),e("p","",attendantPlannerTime(v.previous_due_at||v.previous_start_at||v.previous_at)+" → "+attendantPlannerTime(v.corrected_due_at||v.corrected_start_at||v.corrected_at)),e("p","fine",v.active===false?"Отозвана":v.valid===false?"Источник устарел":"Источник сохранён"));
   if(v.active!==false)card.append(button("Отозвать",async()=>{try{await attendantPlannerCall("revoke",{id:v.id});attendantPlannerResult=await attendantPlannerCall("preferences");attendantRenderPlanner(host,"preferences",attendantPlannerResult)}catch(err){error(err)}},"secondary"));
   host.append(card)
  }
 }
}
function attendantPlannerPanel(selected,loading=false,standalone=false){
 const panel=e(standalone?"section":"details","attendant-planner"+(standalone?" ayari-standalone":""));if(!standalone){panel.open=attendantPlannerOpen;
 panel.append(append(e("summary"),append(e("span"),e("strong","","Планирование"),e("small","","Порядок дел, свободные окна и оценка нагрузки")),e("span","attendant-plan-chevron","›")));
 panel.addEventListener("toggle",()=>{if(!panel.isConnected)return;attendantPlannerOpen=panel.open;if(panel.open)ensurePlan()});}
 const inner=e("div","attendant-planner-body"),controls=e("div","attendant-planner-controls"),resultHost=e("div","attendant-planner-result");
 async function run(action,extra={},automatic=false){
  if(action==="analytics")extra={days:ayariAnalyticsDays,...extra};
  if(action==="insights_report")extra={period:ayariInsightsPeriod,calendar_group:ayariInsightsGroup,...extra};
  const key=selected+"|"+action;
  if(automatic&&attendantPlannerResult&&attendantPlannerResultKey===key){attendantRenderPlanner(resultHost,action,attendantPlannerResult);return}
  const version=++attendantPlannerRequestVersion;attendantPlannerSelection=action;
  for(const b of controls.querySelectorAll("button[data-plan]"))b.classList.toggle("active",b.dataset.plan===action||(b.dataset.plan==="analytics"&&action==="insights_report"));
  analyticsPeriod.hidden=action!=="analytics"&&action!=="insights_report";insightsGroup.hidden=action!=="insights_report";
  resultHost.replaceChildren(e("p","fine","Локальный расчёт…"));
  try{
   let promise=automatic?attendantPlannerInflight.get(key):null;
   if(!promise){promise=attendantPlannerCall(action,extra);if(automatic){attendantPlannerInflight.set(key,promise);promise.finally(()=>{if(attendantPlannerInflight.get(key)===promise)attendantPlannerInflight.delete(key)}).catch(()=>{})}}
   const result=await promise;
   if(version!==attendantPlannerRequestVersion||currentAgent!=="attendant"||selected!==attendantSelectedDate)return;
   attendantPlannerResult=result;attendantPlannerResultKey=key;
   if(resultHost.isConnected)attendantRenderPlanner(resultHost,action,result)
  }catch(err){if(resultHost.isConnected)resultHost.replaceChildren(e("p","fine",err.message))}
 }
 function ensurePlan(){
  if(!panel.isConnected||(!standalone&&!panel.open)||currentAgent!=="attendant")return;
  if(attendantPlannerResult&&attendantPlannerResultKey.startsWith(selected+"|")&&attendantPlannerResultKey===selected+"|"+attendantPlannerSelection)return;
  run(attendantPlannerSelection==="slots"?"plan":attendantPlannerSelection,{},true)
 }
 function askSlots(){
  const start=input("time","09:00"),end=input("time","18:00"),mins=input("number","30");mins.min="5";mins.max="720";
  formDialog("Найти свободные окна",[field("Начало дня · UTC+10",start),field("Конец дня · UTC+10",end),field("Желаемая длительность, мин",mins)],()=>run("slots",{start:start.value,end:end.value,duration_minutes:Number(mins.value)}),"Рассчитать")
 }
 const entries=[["plan","План дня"],["queue","Очередь"],["priorities","Приоритеты"],["slots","Свободные окна"],["conflicts","Конфликты"],["workload","Неделя"],["analytics","Статистика"],["morning","Утро"],["evening","Вечер"],["preferences","Поправки"]];
 for(const [id,title] of entries){const b=button(title,id==="slots"?askSlots:id==="analytics"?()=>run(ayariStatsView):()=>run(id),"attendant-plan-tab"+(attendantPlannerSelection===id||(id==="analytics"&&attendantPlannerSelection==="insights_report")?" active":""));b.dataset.plan=id;controls.append(b)}
 const analyticsPeriod=select([["14","14 дней"],["30","30 дней"],["week","Неделя · отчёт"],["month","Месяц · отчёт"],["year","Год · отчёт"]],ayariStatsView==="insights_report"?ayariInsightsPeriod:String(ayariAnalyticsDays));analyticsPeriod.setAttribute("aria-label","Период статистики");analyticsPeriod.className="ayari-analytics-period";analyticsPeriod.hidden=!['analytics','insights_report'].includes(attendantPlannerSelection);analyticsPeriod.addEventListener("change",()=>{if(["14","30"].includes(analyticsPeriod.value)){ayariStatsView="analytics";ayariAnalyticsDays=Number(analyticsPeriod.value);run("analytics",{days:ayariAnalyticsDays})}else{ayariStatsView="insights_report";ayariInsightsPeriod=analyticsPeriod.value;run("insights_report",{period:ayariInsightsPeriod})}});controls.append(analyticsPeriod);
 const insightsGroup=select([["all","Все календари"],...ayariCalendarGroups,["unknown","Старые · не подтверждено"]],ayariInsightsGroup);insightsGroup.setAttribute("aria-label","Календарь отчёта");insightsGroup.className="ayari-analytics-period";insightsGroup.hidden=attendantPlannerSelection!=="insights_report";insightsGroup.addEventListener("change",()=>{ayariInsightsGroup=insightsGroup.value;run("insights_report",{calendar_group:ayariInsightsGroup})});controls.append(insightsGroup);
 inner.append(controls,e("p","fine","Предложения по известному расписанию. Сроки меняются только после подтверждения."),resultHost);
 if(attendantPlannerResult&&attendantPlannerResultKey===selected+"|"+attendantPlannerSelection)attendantRenderPlanner(resultHost,attendantPlannerSelection,attendantPlannerResult);else resultHost.append(e("p","fine","Выбери инструмент для расчёта."));
 panel.append(inner);
 if((standalone||panel.open)&&!loading)queueMicrotask(ensurePlan);
 return panel
}
function attendantDocumentsPanel(standalone=false){
 const panel=e(standalone?"section":"details","attendant-planner attendant-documents"+(standalone?" ayari-standalone":""));
 if(!standalone)panel.append(append(e("summary"),append(e("span"),e("strong","","Документы и резервная копия"),e("small","","Локальные файлы для поручений")),e("span","attendant-plan-chevron","›")));
 const body=e("div","attendant-planner-body");
 const backup=button("Резервная копия",()=>confirmAction("Создать резервную копию?","Копия будет содержать приватную локальную историю и останется на компьютере.",async()=>{
  const result=await api("/api/ayari/action",{agent:"attendant",action:"backup"});
  status("Копия создана: "+(result.relative_path||result.name||"Локальная копия")+(result.integrity?" · "+result.integrity:""));
 }),"secondary");
 body.append(append(e("div","inline"),button("+ Документ",addDocument,"secondary"),backup),ayariBackupStatus());
 const docs=rows(work().documents);
 if(!docs.length)body.append(e("p","fine","Документы пока не добавлены. TXT, MD и CSV сохраняются локально."));
 for(const doc of docs)body.append(append(e("article","card"),e("h4","",doc.name),e("p","fine",doc.kind+" · "+doc.chars+" символов"),append(e("div","actions"),button("Читать",()=>showDocument(doc),"chip-button"),button("Анализ",()=>showDocument(doc,true),"chip-button"),button("Удалить",()=>confirmAction("Удалить документ?","Связанные поручения сохранятся, документ станет недоступен.",()=>attendantTaskMutation("/api/tools/action",{action:"document_delete",id:doc.id},"Документ удалён.")),"danger"))));
 panel.append(body);return panel
}
