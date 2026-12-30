"use strict";

// All calendar math uses the owner's fixed local offset, not the computer's
// browser timezone. Dates are stored by the backend as ISO timestamps.
const ATTENDANT_TZ_MINUTES=600;
const AT_DAY=86400000;
let attendantSelectedDate="";
let attendantShowAll=false;
let attendantTaskPage=0;
let attendantCalendarVersion=0;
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
function attendantTaskDialog(t=null,assign=false){
 const title=input("text",t?.title||""),note=textarea(t?.note||""),due=input("datetime-local",attendantInputDue(t?.due_at)),priority=select([["low","Низкий"],["normal","Обычный"],["high","Высокий"]],t?.priority||"normal");
 title.required=true;title.maxLength=200;note.maxLength=2000;
 // Do not impose a deadline by default. The owner selects date and time.
 const fields=[field("Название поручения",title),field("Описание задачи",note),field("Срок · UTC+10 (Владивосток)",due,"Без срока — оставить пустым."),field("Приоритет",priority)];
 const caption=assign?"Поручить Аяри":t?"Сохранить":"Добавить";
 if(assign)fields.unshift(e("p","field-hint","Поручение появится в списке Аяри. Это локальная запись, а не автоматическое выполнение или вызов модели."));
 formDialog(assign?"Новое поручение для Аяри":t?"Изменить поручение":"Новое поручение",fields,async()=>{
  const payload={action:assign?"task_assign":t?"task_update":"task_add",...(t?{id:t.id}:{}),title:title.value.trim(),note:note.value.trim(),due_at:attendantISO(due.value),priority:priority.value};
  const result=await mutate("/api/tools/action",payload,assign?"Поручение передано Аяри.":t?"Изменения сохранены.":"Поручение сохранено.");
  if(!assign&&payload.due_at&&currentAgent==="attendant"){
   attendantSelectedDate=attendantDateKey(payload.due_at);attendantTaskPage=0;attendantShowAll=false;
   renderAttendantStudio();
  }
  return result;
 },caption);
}
function attendantTaskDetail(t){
 const host=modal(t.title||"Поручение");
 append(host,append(e("div","attendant-detail-meta"),attendantBadge(t),e("span","",attendantDueText(t.due_at)),e("span","","Приоритет: "+(attendantPriorities[t.priority]||"Обычный"))));
 if(attendantAssignedBy(t))host.append(e("p","attendant-origin","Поручение от "+attendantFrom(attendantAssignedBy(t))));
 host.append(e("div","attendant-detail-body",t.note||"Без дополнительного описания."));
 const actions=e("div","form-actions");
 const update=async(statusValue)=>{
  try{await mutate("/api/tools/action",{action:"task_update",id:t.id,status:statusValue},"Статус обновлён.");closeModal()}catch(err){host.append(e("p","field-hint",err.message))}
 };
 if(t.status==="open")actions.append(button("В работу",()=>update("in_progress"),"secondary"));
 if(attendantOpen(t))actions.append(button("Выполнено",()=>update("done"),"primary"));
 if(t.status==="done"||t.status==="cancelled")actions.append(button("Открыть снова",()=>update("open"),"secondary"));
 host.append(actions);
 const more=e("details","attendant-task-more");
 more.append(e("summary","","Управление поручением"));
 const extras=e("div","inline");
 extras.append(button("Изменить",()=>attendantTaskDialog(t),"secondary"));
 if(attendantOpen(t))extras.append(button("Отменить поручение",()=>confirmAction("Отменить поручение?","Запись сохранится со статусом «Отменено».",()=>mutate("/api/tools/action",{action:"task_update",id:t.id,status:"cancelled"},"Поручение отменено.")),"secondary"));
 extras.append(button("Удалить",()=>confirmAction("Удалить поручение?","Запись будет удалена из календаря.",()=>mutate("/api/tools/action",{action:"task_delete",id:t.id},"Поручение удалено.")),"danger"));
 more.append(extras);host.append(more);
}
function attendantTaskRow(t,{supervisor=false}={}){
 const b=button("",()=>supervisor?attendantSupervisorDetail(t):attendantTaskDetail(t),"attendant-task-row");
 b.dataset.taskId=t.id;
 const icon=e("span","attendant-task-indicator "+(t.overdue&&attendantOpen(t)?"late":t.status||""));
 icon.setAttribute("aria-hidden","true");icon.textContent=t.status==="done"?"✓":t.status==="cancelled"?"×":"";
 const title=e("strong","attendant-task-title",t.title||"Поручение");
 const info=append(e("span","attendant-task-inf"),e("span","",attendantDueText(t.due_at)),e("span","","· "+(attendantPriorities[t.priority]||"Обычный")));
 if(!supervisor&&attendantAssignedBy(t))info.append(e("span","attendant-origin","· От "+attendantFrom(attendantAssignedBy(t))));
 b.append(icon,append(e("span","attendant-task-text"),title,info),attendantBadge(t),e("span","attendant-row-chevron","›"));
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
function renderAttendantStudio(){
 if(!attendantSelectedDate)attendantSelectedDate=attendantToday();
 const current=++attendantCalendarVersion;
 drawAttendantStudio(null);
 const week=attendantWeekStart(attendantSelectedDate);
 api("/api/tools/action",{agent:"attendant",action:"calendar",start_date:week,offset_minutes:ATTENDANT_TZ_MINUTES}).then(calendar=>{
  if(current!==attendantCalendarVersion||currentAgent!=="attendant"||currentTab!=="tools")return;
  drawAttendantStudio(calendar);
 }).catch(err=>{
  if(current!==attendantCalendarVersion||currentAgent!=="attendant"||currentTab!=="tools")return;
  error(err);
 });
}
function drawAttendantStudio(calendarData){
 const host=$("tools-panel"),tasks=rows(work().tasks),today=attendantToday();
 if(!attendantSelectedDate)attendantSelectedDate=today;
 const selected=attendantSelectedDate,start=attendantWeekStart(selected),end=attendantAddDays(start,6);
 const head=append(e("div","attendant-heading"),append(e("div"),e("span","eyebrow","ЛИЧНАЯ ГОРНИЧНАЯ · UTC+10"),e("h3","","Календарь Аяри"),e("p","","Твои дела, сроки и поручения двора.")),button("+ Поручение",()=>attendantTaskDialog(),"primary"));
 const stats=e("div","attendant-stats");
 const open=tasks.filter(attendantOpen),overdue=calendarData?rows(calendarData.overdue):open.filter(t=>t.overdue),undated=calendarData?rows(calendarData.undated):open.filter(t=>!t.due_at),todayTasks=open.filter(t=>t.due_at&&attendantDateKey(t.due_at)===today);
 const overdueCount=calendarData?.overdue_count??overdue.length,undatedCount=calendarData?.undated_count??undated.length;
 for(const [label,count,cls] of [["Открытые дела",open.length,""],["Сегодня",todayTasks.length,""],["Просрочено",overdueCount,overdueCount?"late":""]])stats.append(append(e("div","attendant-stat "+cls),e("span","",label),e("strong","",count)));
 const calendar=e("section","attendant-calendar");
 const headerRow=e("div","attendant-calendar-head");
 const monthTitle=e("h4","attendant-calendar-range",attendantDateText(start)+" – "+attendantDateText(end,{day:"numeric",month:"long",year:"numeric"}));
 const nav=e("div","attendant-calendar-nav");
 function go(key){attendantSelectedDate=key;attendantTaskPage=0;attendantShowAll=false;renderAttendantStudio()}
 const prev=button("‹",()=>go(attendantAddDays(selected,-7)),"attendant-nav-button"),next=button("›",()=>go(attendantAddDays(selected,7)),"attendant-nav-button");
 prev.setAttribute("aria-label","Предыдущая неделя");next.setAttribute("aria-label","Следующая неделя");
 nav.append(prev,button("Сегодня",()=>go(today),"secondary"),next);headerRow.append(monthTitle,nav);calendar.append(headerRow);
 const week=e("div","attendant-week");
 for(let i=0;i<7;i++){
  const key=attendantAddDays(start,i),remoteDay=rows(calendarData?.days).find(d=>d.date===key),dayTasks=remoteDay?rows(remoteDay.tasks):tasks.filter(t=>t.due_at&&attendantDateKey(t.due_at)===key),dayOpen=dayTasks.filter(attendantOpen),dayCount=remoteDay?.count??dayTasks.length;
  const day=button("",()=>go(key),"attendant-day");
  day.dataset.date=key;day.setAttribute("aria-label",attendantDateText(key,{weekday:"long",day:"numeric",month:"long",year:"numeric"})+" · "+dayCount+" поручений");day.setAttribute("aria-pressed",String(key===selected));
  day.classList.toggle("selected",key===selected);day.classList.toggle("today",key===today);
  const dayName=e("span","attendant-day-name",attendantDateText(key,{weekday:"short"}).replace(".",""));
  day.append(dayName,e("strong","attendant-day-number",attendantKeyDate(key).getUTCDate()),e("span","attendant-day-count",dayCount?dayCount+" дел":"—"));
  if(dayOpen.some(t=>t.overdue))day.classList.add("late");week.append(day)
 }
 calendar.append(week);
 const schedule=e("section","attendant-schedule");
 const controls=e("div","attendant-schedule-heading");
 const title=e("h4","",attendantShowAll?"Все поручения":attendantDateText(selected,{weekday:"long",day:"numeric",month:"long"}));
 const switcher=button(attendantShowAll?"Выбранный день":"Все поручения",()=>{attendantShowAll=!attendantShowAll;attendantTaskPage=0;renderAttendantStudio()},"secondary");
 controls.append(title,switcher);schedule.append(controls);
 const selectedRemote=rows(calendarData?.days).find(d=>d.date===selected);
 const shown=attendantShowAll?tasks:selectedRemote?rows(selectedRemote.tasks):tasks.filter(t=>t.due_at&&attendantDateKey(t.due_at)===selected);
 const list=e("div","attendant-task-list");
 const pages=Math.max(1,Math.ceil(shown.length/ATTENDANT_PAGE_SIZE));attendantTaskPage=Math.min(attendantTaskPage,pages-1);
 if(!shown.length)list.append(append(e("div","attendant-day-empty"),e("span","attendant-empty-symbol","◇"),e("h4","",attendantShowAll?"Пока нет поручений":"День свободен"),e("p","","Новые поручения можно добавить вручную.")));
 for(const t of shown.slice(attendantTaskPage*ATTENDANT_PAGE_SIZE,(attendantTaskPage+1)*ATTENDANT_PAGE_SIZE))list.append(attendantTaskRow(t));
 schedule.append(list);
 if(pages>1){const p=button("‹ Назад",()=>{attendantTaskPage--;renderAttendantStudio()},"secondary"),n=button("Далее ›",()=>{attendantTaskPage++;renderAttendantStudio()},"secondary");p.disabled=attendantTaskPage===0;n.disabled=attendantTaskPage>=pages-1;schedule.append(append(e("div","attendant-pagination"),p,e("span","",attendantTaskPage+1+" / "+pages),n))}
 const backlog=e("div","attendant-backlog");
 function group(label,items,total=items.length){
  const panel=e("details","attendant-backlog-group");
  panel.append(append(e("summary"),e("span","",label),e("span","attendant-group-count",total)));
  if(items.length){const body=e("div","attendant-task-list");for(const t of items)body.append(attendantTaskRow(t));panel.append(body)}else panel.append(e("p","attendant-empty","Нет поручений."));
  if(total>items.length)panel.append(e("p","fine","Показано "+items.length+" из "+total+" поручений."));
  return panel;
 }
 if(!attendantShowAll){backlog.append(group("Просроченные поручения",overdue,overdueCount),group("Без срока",undated,undatedCount))}
 if(selectedRemote&&selectedRemote.count>shown.length&&!attendantShowAll)schedule.append(e("p","fine","Показано "+shown.length+" из "+selectedRemote.count+" поручений на день."));
 if(attendantShowAll&&tasks.length===500)schedule.append(e("p","fine","Показано до 500 поручений. Для просмотра по дате используй календарь."));
 const notes=append(e("div","attendant-local-note"),e("span","attendant-note-dot"),e("p","","Поручения и календарь хранятся на компьютере. Статусы меняются вручную; без фоновой генерации и платных вызовов."));
 host.replaceChildren(head,stats,calendar,schedule,backlog,notes);
}
