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
let attendantAgendaSection="day";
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
function attendantTaskDialog(t=null,assign=false,presetDate=""){
 const title=input("text",t?.title||""),note=textarea(t?.note||""),due=input("datetime-local",attendantInputDue(t?.due_at)),priority=select([["low","Низкий"],["normal","Обычный"],["high","Высокий"]],t?.priority||"normal");
 title.required=true;title.maxLength=200;note.maxLength=2000;
 // Do not impose a deadline by default. The owner selects date and time.
 const dateField=presetDate?input("date",presetDate):null,timeField=presetDate?input("time"):null;
 const fields=[field("Название поручения",title),field("Описание задачи",note)];
 if(presetDate){
  fields.push(append(e("div","attendant-form-date"),field("Дата · UTC+10",dateField),field("Время · UTC+10",timeField)),e("p","field-hint","Время не назначается автоматически. Укажи его или очисти дату для поручения без срока."));
 }else fields.push(field("Срок · UTC+10 (Владивосток)",due,"Без срока — оставить пустым."));
 fields.push(field("Приоритет",priority));
 const caption=assign?"Поручить Аяри":t?"Сохранить":"Добавить";
 if(assign)fields.unshift(e("p","field-hint","Поручение появится в списке Аяри. Это локальная запись, а не автоматическое выполнение или вызов модели."));
 formDialog(assign?"Новое поручение для Аяри":t?"Изменить поручение":"Новое поручение",fields,async()=>{
  let dueValue=due.value;
  if(dateField){if(Boolean(dateField.value)!==Boolean(timeField.value))throw Error("Укажи дату и время либо оставь оба поля пустыми.");dueValue=dateField.value?dateField.value+"T"+timeField.value:"";}
  const payload={action:assign?"task_assign":t?"task_update":"task_add",...(t?{id:t.id}:{}),title:title.value.trim(),note:note.value.trim(),due_at:attendantISO(dueValue),priority:priority.value};
  const result=await mutate("/api/tools/action",payload,assign?"Поручение передано Аяри.":t?"Изменения сохранены.":"Поручение сохранено.");
  if(!assign&&payload.due_at&&currentAgent==="attendant"){
   attendantSelectedDate=attendantDateKey(payload.due_at);attendantTaskPage=0;attendantShowAll=false;attendantAgendaSection="day";if(attendantCalendarMode==="year")attendantCalendarMode="month";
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
// Calendar modes all read actual local records. The production overlay is
// supplied by the backend, including source/verification status.
function attendantMonthStart(key){return key.slice(0,7)+"-01"}
function attendantMonthShift(key,delta){
 const d=attendantKeyDate(attendantMonthStart(key));d.setUTCMonth(d.getUTCMonth()+delta);
 const y=d.getUTCFullYear(),m=d.getUTCMonth(),day=Math.min(attendantKeyDate(key).getUTCDate(),new Date(Date.UTC(y,m+1,0)).getUTCDate());
 return new Date(Date.UTC(y,m,day)).toISOString().slice(0,10)
}
function attendantPeriodTitle(key,mode){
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
 const base={agent:"attendant",offset_minutes:ATTENDANT_TZ_MINUTES};
 if(attendantCalendarMode==="year")return {...base,action:"calendar_year",year:date.getUTCFullYear()};
 if(attendantCalendarMode==="week")return {...base,action:"calendar",start_date:attendantWeekStart(key)};
 return {...base,action:"calendar_month",year:date.getUTCFullYear(),month:date.getUTCMonth()+1}
}
function attendantCacheKey(body){return JSON.stringify(body)}
function renderAttendantStudio(){
 if(!attendantSelectedDate)attendantSelectedDate=attendantToday();
 const current=++attendantCalendarVersion;
 const request=attendantCalendarRequest(),cacheKey=attendantCacheKey(request);
 drawAttendantStudio(attendantCalendarCache.get(cacheKey)||null,true);
 api("/api/tools/action",request).then(calendar=>{
  if(current!==attendantCalendarVersion||currentAgent!=="attendant"||currentTab!=="tools")return;
  attendantCalendarCache.set(cacheKey,calendar);
  while(attendantCalendarCache.size>5)attendantCalendarCache.delete(attendantCalendarCache.keys().next().value);
  drawAttendantStudio(calendar,false);
 }).catch(err=>{
  if(current!==attendantCalendarVersion||currentAgent!=="attendant"||currentTab!=="tools")return;
  error(err);
  drawAttendantStudio(null,false);
 });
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
 const day=remote.get(key),production=attendantProduction(day),local=tasks.filter(t=>t.due_at&&attendantDateKey(t.due_at)===key);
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
 if(!opts.outside&&dayTasks.length&&opts.week)btn.append(e("span","attendant-week-task-preview",dayTasks[0].title||"Поручение"));
 if(dayTasks.some(t=>t.overdue&&attendantOpen(t)))btn.classList.add("has-overdue");
 if(production)btn.title=attendantProdText(production);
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
 const open=tasks.filter(attendantOpen),overdue=data&&Array.isArray(data.overdue)?rows(data.overdue):open.filter(t=>t.overdue),undated=data&&Array.isArray(data.undated)?rows(data.undated):open.filter(t=>!t.due_at);
 const overdueCount=data?.overdue_count??overdue.length,undatedCount=data?.undated_count??undated.length;
 const selectedDay=remote.get(selected),production=attendantProduction(selectedDay);
 const agenda=e("aside","attendant-agenda");
 const agendaIntro=append(e("div","attendant-agenda-intro"),e("span","eyebrow","ПОРУЧЕНИЯ"),e("h4","attendant-selected-date",attendantDateText(selected,{day:"numeric",month:"long"})),e("span","attendant-selected-weekday",attendantDateText(selected,{weekday:"long",year:"numeric"})));
 if(production)agendaIntro.append(append(e("div","attendant-production-info "+production.status),e("strong","",production.label||attendantProdText(production)),production.name&&production.name!==production.label?e("p","",production.name):null,production.hours_40!==null&&production.hours_40!==undefined?e("span","","Норма: "+production.hours_40+" ч"):null));
 agenda.append(agendaIntro,button("+ На этот день",()=>attendantTaskDialog(null,false,selected),"primary attendant-add-day"));
 const tabBar=e("div","attendant-agenda-tabs");
 for(const [id,title,count] of [["day","День",null],["all","Все",null],["overdue","Просрочено",overdueCount],["undated","Без срока",undatedCount]]){
  const active=attendantAgendaSection===id;
  const b=button(title+(count?" · "+count:""),()=>{attendantAgendaSection=id;attendantTaskPage=0;renderAttendantStudio()},"attendant-agenda-tab"+(active?" active":""));b.setAttribute("aria-pressed",String(active));tabBar.append(b)
 }
 agenda.append(tabBar);
 let shown,count;
 if(attendantAgendaSection==="all"){shown=tasks;count=tasks.length}
 else if(attendantAgendaSection==="undated"){shown=undated;count=undatedCount}
 else if(attendantAgendaSection==="overdue"){shown=overdue;count=overdueCount}
 else {shown=selectedDay&&Array.isArray(selectedDay.tasks)?rows(selectedDay.tasks):tasks.filter(t=>t.due_at&&attendantDateKey(t.due_at)===selected);count=selectedDay?.count??shown.length}
 const list=e("div","attendant-task-list");
 const pages=Math.max(1,Math.ceil(shown.length/ATTENDANT_PAGE_SIZE));attendantTaskPage=Math.min(attendantTaskPage,pages-1);
 if(!shown.length)list.append(append(e("div","attendant-day-empty"),e("span","attendant-empty-symbol","◇"),e("h4","",attendantAgendaSection==="day"?"День свободен":"Нет поручений"),e("p","","Новые поручения можно добавить вручную.")));
 for(const t of shown.slice(attendantTaskPage*ATTENDANT_PAGE_SIZE,(attendantTaskPage+1)*ATTENDANT_PAGE_SIZE))list.append(attendantTaskRow(t));
 agenda.append(list);
 if(pages>1){const p=button("‹",()=>{attendantTaskPage--;renderAttendantStudio()},"secondary"),n=button("›",()=>{attendantTaskPage++;renderAttendantStudio()},"secondary");p.disabled=attendantTaskPage===0;n.disabled=attendantTaskPage>=pages-1;agenda.append(append(e("div","attendant-pagination"),p,e("span","",attendantTaskPage+1+" / "+pages),n))}
 if(count>shown.length||attendantAgendaSection==="all"&&tasks.length===500)agenda.append(e("p","fine","Показано "+shown.length+" поручений из доступных. Используй выбранную дату для уточнения."));
 return agenda
}
function drawAttendantStudio(data,loading){
 const host=$("tools-panel"),tasks=rows(work().tasks),today=attendantToday(),selected=attendantSelectedDate;
 const mode=attendantCalendarMode,remote=attendantDayMap(data),year=Number(selected.slice(0,4)),open=tasks.filter(attendantOpen);
 const head=append(e("div","attendant-heading"),append(e("div"),e("span","eyebrow","ЛИЧНАЯ ГОРНИЧНАЯ · UTC+10"),e("h3","","Календарь Аяри"),e("p","","Планирование и поручения двора.")),button("+ Поручение",()=>attendantTaskDialog(),"primary"));
 const stats=e("div","attendant-stats");
 for(const [label,count,cls] of [["Открытые дела",open.length,""],["Сегодня",open.filter(t=>t.due_at&&attendantDateKey(t.due_at)===today).length,""],["Просрочено",data?.overdue_count??open.filter(t=>t.overdue).length,"late"]])stats.append(append(e("div","attendant-stat "+cls),e("span","",label),e("strong","",count)));
 const calendar=e("section","attendant-calendar");
 const headerRow=e("div","attendant-calendar-head");
 const title=e("h4","attendant-calendar-range",attendantPeriodTitle(selected,mode));
 const modeBar=e("div","attendant-mode-tabs");
 for(const [id,label] of [["week","Неделя"],["month","Месяц"],["year","Год"]]){
  const b=button(label,()=>attendantSetDate(selected,id),"attendant-view-mode"+(id===mode?" active":""));b.setAttribute("aria-pressed",String(id===mode));modeBar.append(b)
 }
 const toolbar=e("div","attendant-toolbar");
 const nav=e("div","attendant-calendar-nav");
 const step=mode==="week"?7:mode==="year"?12:1;
 const shift=delta=>mode==="week"?attendantAddDays(selected,delta*step):attendantMonthShift(selected,delta*step);
 const prev=button("‹",()=>attendantSetDate(shift(-1)),"attendant-nav-button"),next=button("›",()=>attendantSetDate(shift(1)),"attendant-nav-button");
 prev.setAttribute("aria-label",mode==="year"?"Предыдущий год":mode==="week"?"Предыдущая неделя":"Предыдущий месяц");
 next.setAttribute("aria-label",mode==="year"?"Следующий год":mode==="week"?"Следующая неделя":"Следующий месяц");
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
 const layout=append(e("div","attendant-layout "+(mode==="year"?"year-layout":"")),calendar,attendantBuildAgenda(tasks,data,remote,selected));
 const notes=append(e("div","attendant-local-note"),e("span","attendant-note-dot"),e("p","","Календарь и поручения хранятся локально. Статусы меняются вручную; без фоновой генерации."));
 host.replaceChildren(head,stats,layout,notes);
}
