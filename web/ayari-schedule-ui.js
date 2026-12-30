"use strict";

// A local-only schedule dialog. It never writes on open, date selection or
// navigation. The owner explicitly saves templates, overrides and absences.
const ayariScheduleWeekdays=["Понедельник","Вторник","Среда","Четверг","Пятница","Суббота","Воскресенье"];
const ayariScheduleLeaveNames={vacation:"Отпуск",sick:"Больничный",off:"Отгул"};
const ayariScheduleLoadNames={unknown:"График не задан",off:"Нерабочий",free:"Без нагрузки",planned:"Есть дела",overload:"Перегрузка / вне графика"};
const ayariScheduleAction=(action,body={})=>api("/api/ayari/action",{agent:"attendant",action,...body});
function ayariScheduleControl(selected){
 const control=button("График и нагрузка",()=>ayariScheduleOpen(selected),"secondary ayari-schedule-control");
 control.setAttribute("aria-haspopup","dialog");return control
}
function ayariScheduleDate(key,options={day:"numeric",month:"short"}){return attendantDateText(key,options)}
function ayariScheduleIntervalText(intervals){
 const list=rows(intervals);return list.length?list.map(x=>x.start+"–"+x.end).join(" · "):"Выходной"
}
function ayariScheduleMinutes(value){
 if(value===null||value===undefined)return"Не задано";
 const n=Number(value);if(!Number.isFinite(n))return"—";
 const remainder=Number((n%60).toFixed(2));return n===0?"0 ч":Math.floor(n/60)+" ч"+(remainder?" "+remainder+" мин":"")
}
function ayariScheduleTime(value,end=false){
 if(typeof value!=="string")throw Error("Укажи время в формате ЧЧ:ММ.");
 const v=value.trim();
 if(end&&v==="24:00")return 1440;
 if(!/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(v))throw Error("Укажи время в формате ЧЧ:ММ, например 09:00.");
 const [h,m]=v.split(":").map(Number);return h*60+m
}
function ayariScheduleNotOverlapping(intervals){
 const sorted=[...intervals].sort((a,b)=>ayariScheduleTime(a.start)-ayariScheduleTime(b.start));
 for(let i=0;i<sorted.length;i++){
  const start=ayariScheduleTime(sorted[i].start),end=ayariScheduleTime(sorted[i].end,true);
  if(start>=end)throw Error("Интервал должен содержать положительное время.");
  if(i&&start<ayariScheduleTime(sorted[i-1].end,true))throw Error("Интервалы пересекаются. Проверь график.");
 }
 return sorted
}
function ayariScheduleSplit(intervals){
 const day=[],next=[];
 for(const raw of intervals){
  const item={start:raw.start.trim(),end:raw.end.trim()},a=ayariScheduleTime(item.start),b=ayariScheduleTime(item.end,true);
  if(a===b)throw Error("Начало и конец совпадают.");
  if(b>a)day.push(item);
  else{day.push({start:item.start,end:"24:00"});if(b>0)next.push({start:"00:00",end:item.end})}
 }
 return {day:ayariScheduleNotOverlapping(day),next:ayariScheduleNotOverlapping(next)}
}
function ayariScheduleIntervalEditor(initial=[],label="Интервал"){
 const editor=e("div","ayari-interval-editor"),stack=e("div","ayari-interval-list");
 let entries=[];
 function add(value={start:"",end:""}){
  if(entries.length>=12)return;
  const row=e("div","ayari-interval-row"),start=input("text",value.start||"","09:00"),end=input("text",value.end||"","18:00");
  for(const [x,part] of [[start,"Начало"],[end,"Конец"]]){x.maxLength=5;x.inputMode="numeric";x.setAttribute("aria-label",label+" · "+part);x.autocomplete="off"}
  const item={row,start,end};
  const remove=button("×",()=>{row.remove();entries=entries.filter(x=>x!==item);updateEmpty();editor.dispatchEvent(new Event("change",{bubbles:true}))},"icon-button ayari-interval-remove");remove.setAttribute("aria-label","Удалить "+label.toLowerCase());
  row.append(start,e("span","ayari-interval-dash","–"),end,remove);entries.push(item);stack.append(row);updateEmpty();editor.dispatchEvent(new Event("change",{bubbles:true}))
 }
 const emptyText=e("p","fine","Выходной · интервалов нет");
 function updateEmpty(){emptyText.hidden=entries.length>0}
 editor.append(stack,emptyText,button("+ Интервал",()=>add(),"secondary ayari-interval-add"));
 for(const v of rows(initial))add(v);updateEmpty();
 return {node:editor,read:()=>entries.map(x=>({start:x.start.value,end:x.end.value}))}
}
function ayariScheduleConfirm(host,text,action){
 const current=host.querySelector(":scope > .ayari-schedule-confirm");
 if(current)current.remove();
 const box=e("div","ayari-schedule-confirm");
 const submit=button("Подтвердить",async()=>{submit.disabled=true;cancel.disabled=true;try{await action();box.remove()}catch(err){msg.textContent=err.message;submit.disabled=false;cancel.disabled=false}},"primary");
 const cancel=button("Отмена",()=>box.remove(),"secondary"),msg=e("p","ayari-schedule-error");
 box.append(e("p","",text),append(e("div","form-actions"),cancel,submit),msg);host.append(box);submit.focus()
}
function ayariScheduleOpen(selected){
 if(currentAgent!=="attendant")return;
 const host=modal("График и нагрузка"),modalId=modalVersion,dialog=$("modal");
 dialog.classList.add("ayari-schedule-dialog");
 dialog.addEventListener("close",()=>dialog.classList.remove("ayari-schedule-dialog"),{once:true});
 const shell=e("div","ayari-schedule-shell");
 const tabs=e("div","ayari-schedule-tabs"),main=e("section","ayari-schedule-main"),notice=e("div","ayari-schedule-notice");
 tabs.setAttribute("role","tablist");tabs.setAttribute("aria-label","График и нагрузка");
 notice.setAttribute("role","status");notice.setAttribute("aria-live","polite");notice.hidden=true;
 main.id="ayari-schedule-content";main.setAttribute("role","tabpanel");
 shell.append(e("p","ayari-schedule-intro","Твой личный график, не производственный календарь. Настраивается вручную и хранится здесь."),tabs,notice,main);host.append(shell);
 const state={tab:"schedule",date:selected||attendantToday(),year:Number((selected||attendantToday()).slice(0,4)),upcomingDate:attendantToday(),length:7,offset:0,version:0,schedule:null,heatmap:null,loadGroup:typeof ayariCalendarGroup!=="undefined"?ayariCalendarGroup:"all",upcomingGroup:typeof ayariCalendarGroup!=="undefined"?ayariCalendarGroup:"all"};
 function live(version=state.version){return modalVersion===modalId&&dialog.open&&main.isConnected&&currentAgent==="attendant"&&version===state.version}
 function setNotice(text,err=false){if(!live())return;notice.textContent=text;notice.hidden=!text;notice.classList.toggle("error",err)}
 const nav=[["schedule","Личный график"],["load","Нагрузка"],["upcoming","Ближайшие дела"]];
 const navButtons=[];
 for(const [id,title] of nav){
  const b=button(title,()=>selectTab(id),"ayari-schedule-tab");b.id="ayari-schedule-tab-"+id;b.dataset.scheduleTab=id;b.setAttribute("role","tab");b.setAttribute("aria-controls",main.id);
  b.addEventListener("keydown",evt=>{if(!["ArrowLeft","ArrowRight","Home","End"].includes(evt.key))return;evt.preventDefault();const index=navButtons.indexOf(b);const to=evt.key==="Home"?0:evt.key==="End"?navButtons.length-1:(index+(evt.key==="ArrowRight"?1:-1)+navButtons.length)%navButtons.length;navButtons[to].focus();selectTab(navButtons[to].dataset.scheduleTab)});
  navButtons.push(b);tabs.append(b);
 }
 function selectTab(tab){
  state.tab=tab;state.version++;setNotice("");
  for(const b of navButtons){const active=b.dataset.scheduleTab===tab;b.classList.toggle("active",active);b.setAttribute("aria-selected",String(active));b.tabIndex=active?0:-1}
  main.setAttribute("aria-labelledby","ayari-schedule-tab-"+tab);
  if(tab==="schedule")loadSchedule();
  else if(tab==="load")loadHeatmap();
  else loadUpcoming()
 }
 async function request(action,body,render){
  const version=++state.version;main.setAttribute("aria-busy","true");main.replaceChildren(e("p","ayari-schedule-loading","Загрузка…"));
  try{const data=await ayariScheduleAction(action,body);if(!live(version))return;render(data)}
  catch(err){if(live(version)){main.replaceChildren(e("p","ayari-schedule-error",err.message),button("Повторить",()=>request(action,body,render),"secondary"))}}
  finally{if(live(version))main.setAttribute("aria-busy","false")}
 }
 async function mutation(action,payload,message){
  const version=state.version,result=await ayariScheduleAction(action,payload);
  if(!live(version)||state.tab!=="schedule")return result;
  // Refresh from authoritative state, including precedence and effective day.
  state.heatmap=null;
  setNotice(message);
  await loadSchedule();
  return result
 }
 function localForm(fields,submitTitle,handler){
  const form=e("form","ayari-schedule-form"),submit=e("button","primary",submitTitle);submit.type="submit";
  const msg=e("p","ayari-schedule-error");msg.setAttribute("role","alert");msg.hidden=true;
  form.append(...fields,append(e("div","form-actions"),submit),msg);
  form.addEventListener("submit",async evt=>{evt.preventDefault();submit.disabled=true;msg.hidden=true;try{await handler()}catch(err){msg.textContent=err.message;msg.hidden=false}finally{submit.disabled=false}});
  return form
 }
 function weekEditor(data){
  const details=e("details","ayari-schedule-editor");details.append(e("summary","","Изменить недельный график"));
  const editors=ayariScheduleWeekdays.map((name,i)=>({name,i,editor:ayariScheduleIntervalEditor(data.weekly?.[String(i)]||[],name)}));
  const grid=e("div","ayari-week-editor");
  for(const row of editors)grid.append(append(e("div","ayari-week-edit-row"),e("strong","",row.name),row.editor.node));
  const form=localForm([e("p","field-hint","Пустой день — явно выходной. Ночная смена, например 22:00–06:00, будет разделена на два соседних дня. 24:00 допустимо только в конце интервала."),grid],"Сохранить неделю",async()=>{
   const weekly={};for(let i=0;i<7;i++)weekly[String(i)]=[];
   for(const {i,editor} of editors){const split=ayariScheduleSplit(editor.read());weekly[String(i)].push(...split.day);weekly[String((i+1)%7)].push(...split.next)}
   for(let i=0;i<7;i++)weekly[String(i)]=ayariScheduleNotOverlapping(weekly[String(i)]);
   await mutation("schedule_weekly",{weekly},"Недельный график сохранён.")
  });
  details.append(form);return details
 }
 function overrideEditor(data){
  const card=e("section","ayari-schedule-card");
  card.append(append(e("div","ayari-schedule-card-head"),append(e("div"),e("h4","","Конкретная дата"),e("p","fine","Исключение для разовой смены или выходного."))));
  const date=input("date",state.date);date.setAttribute("aria-label","Дата исключения");date.min="1900-01-01";date.max="2200-12-31";
  date.addEventListener("change",()=>{if(date.value){state.date=date.value;state.year=Number(date.value.slice(0,4));loadSchedule()}});
  card.append(field("Дата",date));
  const effective=data.day;
  if(effective){
   const intervals=effective.intervals;
   const source=effective.leave_kind?ayariScheduleLeaveNames[effective.leave_kind]:({override:"Исключение",weekly:"Недельный график",leave:"Отсутствие",unknown:"Не задан"})[effective.source]||"Текущий график";
   card.append(append(e("div","ayari-schedule-effective"),e("strong","",source||"График"),e("p","",effective.capacity_minutes===null||effective.capacity_minutes===undefined?"Рабочее время не задано":ayariScheduleIntervalText(intervals)+" · "+ayariScheduleMinutes(effective.capacity_minutes))));
  }
  const override=rows(data.overrides).find(x=>x.date===state.date);
  const editor=ayariScheduleIntervalEditor(override?.intervals||[],"Исключение");
  const nextDate=attendantAddDays(state.date,1),nextOverride=rows(data.overrides).find(x=>x.date===nextDate);
  const allowNext=checkbox("При ночной смене явно изменить и "+ayariScheduleDate(nextDate),false);
  const desc=e("p","field-hint","Пустой список — выходной на выбранную дату. Ночная смена затрагивает следующий день; требуется отдельное явное разрешение.");
  const nightPreview=e("p","ayari-schedule-night-preview");nightPreview.hidden=true;
  const nextExisting=nextOverride?.intervals??(data.weekly?.[String((attendantKeyDate(nextDate).getUTCDay()+6)%7)]||[]);
  function updateNight(){
   try{
    const split=ayariScheduleSplit(editor.read());nightPreview.hidden=!split.next.length;allowNext.node.hidden=!split.next.length;
    if(split.next.length){const nextIntervals=ayariScheduleNotOverlapping([...rows(nextExisting),...split.next]);nightPreview.textContent="На "+ayariScheduleDate(nextDate)+": было "+(nextOverride||data.configured?ayariScheduleIntervalText(nextExisting):"не задано")+", станет "+ayariScheduleIntervalText(nextIntervals)+".";nightPreview.classList.remove("error")}
   }catch(err){nightPreview.hidden=false;nightPreview.classList.add("error");nightPreview.textContent=err.message;allowNext.node.hidden=true}
  }
  editor.node.addEventListener("input",updateNight);editor.node.addEventListener("change",updateNight);updateNight();
  const form=localForm([desc,editor.node,nightPreview,allowNext.node],"Сохранить исключение",async()=>{
   const split=ayariScheduleSplit(editor.read());
   if(split.next.length){
    if(!allowNext.input.checked)throw Error("Ночная смена затрагивает следующий день. Подтверди изменение.");
    const nextIntervals=ayariScheduleNotOverlapping([...rows(nextExisting),...split.next]);
    await mutation("schedule_override",{date:state.date,intervals:split.day,next_intervals:nextIntervals},"Ночная смена сохранена для обеих дат.")
   }else await mutation("schedule_override",{date:state.date,intervals:split.day},"Исключение сохранено.")
  });
  card.append(form);
  if(override)card.append(button("Убрать исключение",()=>ayariScheduleConfirm(card,"Убрать исключение на "+ayariScheduleDate(state.date)+"? Будет использоваться обычный график или отсутствие.",()=>mutation("schedule_override",{date:state.date,intervals:null},"Исключение снято.")),"secondary"));
  return card
 }
 function leaveEditor(data){
  const card=e("section","ayari-schedule-card");
  card.append(append(e("div","ayari-schedule-card-head"),append(e("div"),e("h4","","Отсутствия"),e("p","fine","Отпуск, больничный или отгул. Эти даты имеют приоритет над рабочим графиком."))));
  const start=input("date",state.date),end=input("date",state.date),kind=select(Object.entries(ayariScheduleLeaveNames),"vacation");
  start.required=true;end.required=true;start.setAttribute("aria-label","Первый день отсутствия");end.setAttribute("aria-label","Последний день отсутствия");kind.setAttribute("aria-label","Вид отсутствия");
  const form=localForm([append(e("div","ayari-schedule-date-pair"),field("С",start),field("По",end)),field("Вид",kind)],"Добавить отсутствие",async()=>{if(start.value>end.value)throw Error("Последний день раньше первого.");await mutation("schedule_leave_add",{start_date:start.value,end_date:end.value,kind:kind.value},"Отсутствие сохранено.")});
  card.append(form);
  const entries=rows(data.leaves);
  if(!entries.length)card.append(e("p","fine","Отсутствий пока нет."));
  for(const item of entries){
   const row=append(e("article","ayari-schedule-leave"),append(e("div"),e("strong","",ayariScheduleLeaveNames[item.kind]||item.kind),e("p","fine",ayariScheduleDate(item.start_date)+" – "+ayariScheduleDate(item.end_date,{day:"numeric",month:"short",year:"numeric"}))),button("Удалить",()=>ayariScheduleConfirm(card,"Удалить запись об отсутствии? Рабочий график остальных дат не изменится.",()=>mutation("schedule_leave_remove",{id:item.id},"Запись об отсутствии удалена.")),"secondary"));
   card.append(row)
  }
  return card
 }
 function drawSchedule(data){
  state.schedule=data;main.replaceChildren();
  const top=append(e("section","ayari-schedule-card ayari-schedule-weekly"),append(e("div","ayari-schedule-card-head"),append(e("div"),e("h4","","Обычная неделя"),e("p","fine",data.configured?"Заданный личный график · UTC+10":"Личный график пока не задан. Норма нагрузки неизвестна."))));
  if(data.configured){
   const overview=e("div","ayari-week-overview");
   for(const [i,name] of ayariScheduleWeekdays.entries()){
    const intervals=rows(data.weekly?.[String(i)]),row=append(e("div","ayari-week-overview-row "+(intervals.length?"working":"off")),e("span","",name),e("strong","",ayariScheduleIntervalText(intervals)));
    overview.append(row)
   }
   top.append(overview)
  }
  top.append(weekEditor(data));
  if(data.configured)top.append(button("Снять недельный график",()=>ayariScheduleConfirm(top,"Снять обычный недельный график? Исключения и отсутствия сохранятся; остальные даты станут неизвестными.",()=>mutation("schedule_weekly",{weekly:null},"Обычный график снят.")),"secondary"));
  main.append(top,append(e("div","ayari-schedule-columns"),overrideEditor(data),leaveEditor(data)));
  if(data.note)main.append(e("p","fine",data.note))
 }
 function loadSchedule(){return request("schedule_get",{date:state.date},drawSchedule)}
 function loadHeatmap(){return request("schedule_year",{year:state.year,calendar_group:state.loadGroup},drawHeatmap)}
 function drawHeatmap(data){
  state.heatmap=data;main.replaceChildren();
  const title=e("h4","",state.year+" · График и нагрузка");
  const prev=button("‹",()=>{if(state.year>1900){state.year--;loadHeatmap()}},"secondary"),next=button("›",()=>{if(state.year<2200){state.year++;loadHeatmap()}},"secondary");
  prev.setAttribute("aria-label","Предыдущий год нагрузки");next.setAttribute("aria-label","Следующий год нагрузки");prev.disabled=state.year<=1900;next.disabled=state.year>=2200;
  const group=select([["all","Все календари"],["personal","Личный"],["work","Работа"],["family","Семья"]],state.loadGroup);group.setAttribute("aria-label","Календарь нагрузки");group.addEventListener("change",()=>{state.loadGroup=group.value;loadHeatmap()});
  main.append(append(e("div","ayari-schedule-heat-head"),title,append(e("div","inline"),group,prev,button("Текущий год",()=>{state.year=Number(attendantToday().slice(0,4));loadHeatmap()},"secondary"),next)));
  if(state.loadGroup!=="all")main.append(e("p","fine","Нагрузка только выбранного календаря; личная дневная ёмкость остаётся общей."));
  const days=rows(data.days),map=new Map(days.map(x=>[x.date,x]));
  const known=days.filter(x=>x.capacity_minutes!==null&&x.capacity_minutes!==undefined),overloaded=days.filter(x=>Number(x.overload_minutes||0)>0),outside=days.filter(x=>Number(x.outside_minutes||0)>0),unknown=days.filter(x=>x.capacity_minutes===null||x.capacity_minutes===undefined);
  const metrics=e("div","ayari-schedule-metrics");
  for(const [label,value,cls] of [["С известным графиком",known.length,"jade"],["Не задано",unknown.length,"unknown"],["Сверх ёмкости",overloaded.length,"ruby"],["Вне графика",outside.length,"gold"]])metrics.append(append(e("div","ayari-schedule-metric "+cls),e("strong","",value),e("span","",label)));
  main.append(metrics);
  if(data.recurrence_pending||data.truncated||days.some(x=>x.incomplete))main.append(e("p","ayari-schedule-warning","Расчёт неполный: часть сохранённых интервалов или повторений ещё не учтена. Не считай свободное время гарантированным."));
  const legend=e("div","ayari-schedule-legend");
  for(const [key,text] of Object.entries(ayariScheduleLoadNames))legend.append(append(e("span"),e("i","ayari-heat-dot "+key),e("span","",text)));
  legend.append(append(e("span"),e("i","ayari-heat-dot incomplete"),e("span","","Неполные данные")));main.append(legend);
  const year=e("div","ayari-heat-year"),detail=e("section","ayari-schedule-card ayari-heat-detail");
  function selectHeat(day,cell){
   for(const old of year.querySelectorAll(".ayari-heat-cell.selected")){old.classList.remove("selected");old.setAttribute("aria-pressed","false")}
   if(cell){cell.classList.add("selected");cell.setAttribute("aria-pressed","true")}
   detail.replaceChildren();
   if(!day){detail.append(e("p","fine","Выбери дату для подробностей."));return}
   const statusText=ayariScheduleLoadNames[day.status]||"Неизвестно";
   detail.append(append(e("div","ayari-schedule-card-head"),append(e("div"),e("h4","",ayariScheduleDate(day.date,{day:"numeric",month:"long",year:"numeric"})),e("p","fine",statusText+(day.leave_kind?" · "+(ayariScheduleLeaveNames[day.leave_kind]||day.leave_kind):""))),button("Открыть дату",()=>{closeModal();attendantSetDate(day.date,"day")},"primary")));
   const figures=e("div","ayari-schedule-metrics detail");
   for(const [label,value,cls] of [["Рабочее время",ayariScheduleMinutes(day.capacity_minutes),"jade"],["Интервалы",ayariScheduleMinutes(day.planned_minutes),"blue"],["Перегрузка",ayariScheduleMinutes(day.overload_minutes),"ruby"],["Вне графика",ayariScheduleMinutes(day.outside_minutes),"gold"]])figures.append(append(e("div","ayari-schedule-metric "+cls),e("strong","",value),e("span","",label)));
   detail.append(figures,e("p","fine",(day.scheduled_count||0)+" интервалов · "+(day.deadline_count||0)+" сроков · "+(day.all_day_count||0)+" дел на весь день. Только интервалы занимают рабочее время."));
   if(day.incomplete)detail.append(e("p","ayari-schedule-warning","Неполные данные для этой даты."))
  }
  for(let m=1;m<=12;m++){
   const first=String(state.year).padStart(4,"0")+"-"+String(m).padStart(2,"0")+"-01",month=e("section","ayari-heat-month");
   month.append(e("h4","",ayariScheduleDate(first,{month:"long"})));
   const grid=e("div","ayari-heat-grid");for(const name of ["П","В","С","Ч","П","С","В"])grid.append(e("span","ayari-heat-weekday",name));
   const blanks=(attendantKeyDate(first).getUTCDay()+6)%7;for(let i=0;i<blanks;i++)grid.append(e("span","ayari-heat-blank"));
   const last=attendantAddDays(attendantMonthShift(first,1),-1);
   for(let key=first;key<=last;key=attendantAddDays(key,1)){
    const day=map.get(key),cell=button(String(attendantKeyDate(key).getUTCDate()),()=>selectHeat(day,cell),"ayari-heat-cell "+(day?.status||"unknown")+(day?.incomplete?" incomplete":""));
    cell.dataset.heatDate=key;cell.setAttribute("aria-pressed","false");cell.setAttribute("aria-label",ayariScheduleDate(key,{day:"numeric",month:"long",year:"numeric"})+" · "+(day?ayariScheduleLoadNames[day.status]||"Неизвестно":"Нет данных")+(day?" · рабочее время "+ayariScheduleMinutes(day.capacity_minutes)+" · интервалы "+ayariScheduleMinutes(day.planned_minutes):""));
    cell.title=cell.getAttribute("aria-label");grid.append(cell)
   }
   month.append(grid);year.append(month)
  }
  main.append(append(e("div","ayari-heat-content"),year,detail));
  const selected=map.get(state.date)||map.get(attendantToday())||days[0];selectHeat(selected,selected?year.querySelector('[data-heat-date="'+selected.date+'"]'):null);
  if(data.note)main.append(e("p","fine",data.note))
 }
 function loadUpcoming(){return request("schedule_upcoming",{date:state.upcomingDate,days:state.length,limit:30,offset:state.offset,calendar_group:state.upcomingGroup},drawUpcoming)}
 function drawUpcoming(data){
  main.replaceChildren();
  const date=input("date",state.upcomingDate);date.min="1900-01-01";date.max="2200-12-31";date.setAttribute("aria-label","Начало списка ближайших дел");date.addEventListener("change",()=>{if(date.value){state.upcomingDate=date.value;state.offset=0;loadUpcoming()}});
  const periods=e("div","ayari-schedule-periods");for(const n of [7,14,30]){const b=button(n+" дней",()=>{state.length=n;state.offset=0;loadUpcoming()},"secondary");b.classList.toggle("active",state.length===n);b.setAttribute("aria-pressed",String(state.length===n));periods.append(b)}
  const group=select([["all","Все календари"],["personal","Личный"],["work","Работа"],["family","Семья"]],state.upcomingGroup);group.setAttribute("aria-label","Календарь ближайших дел");group.addEventListener("change",()=>{state.upcomingGroup=group.value;state.offset=0;loadUpcoming()});
  main.append(append(e("div","ayari-schedule-heat-head"),e("h4","","Ближайшие дела"),append(e("div","ayari-schedule-upcoming-controls"),date,group,periods)));
  if(data.recurrence_pending||data.truncated)main.append(e("p","ayari-schedule-warning","Список может быть неполным. Показаны доступные сохранённые поручения."));
  const items=rows(data.tasks||data.items);
  if(!items.length)main.append(empty("Нет поручений на выбранный период."));
  let last="";
  for(const task of items){
   const day=task.date||task.all_day_date||attendantDateKey(task.start_at||task.due_at||"");
   if(day&&day!==last){main.append(e("h4","ayari-upcoming-date",ayariScheduleDate(day,{weekday:"long",day:"numeric",month:"long"})));last=day}
   const row=button("",()=>{
    const full=rows(work().tasks).find(x=>Number(x.id)===Number(task.id));
    dialog.classList.remove("ayari-schedule-dialog");
    if(full){attendantTaskDetail(full)}else if(day){closeModal();attendantSetDate(day,"day")}
   },"ayari-upcoming-row "+attendantCategoryClass(task.category));
   row.dataset.upcomingId=task.id;
   const type=({scheduled:"Интервал",deadline:"Срок",all_day:"Весь день"})[task.kind]||"Поручение";
   row.append(e("span","ayari-upcoming-category-dot"),append(e("span","ayari-upcoming-copy"),e("strong","",task.title),e("small","",type+" · "+attendantTaskDue(task))),attendantBadge(task),e("span","ayari-upcoming-arrow","›"));
   main.append(row)
  }
  const total=Number(data.total??data.count??items.length);
  if(total>30||state.offset>0){
   const p=button("‹ Назад",()=>{state.offset=Math.max(0,state.offset-30);loadUpcoming()},"secondary"),n=button("Далее ›",()=>{state.offset+=30;loadUpcoming()},"secondary");p.disabled=state.offset===0;n.disabled=state.offset+items.length>=total;
   main.append(append(e("div","attendant-pagination"),p,e("span","",(state.offset+1)+"–"+Math.min(state.offset+items.length,total)+" из "+total),n))
  }
  if(data.note)main.append(e("p","fine",data.note))
 }
 selectTab("schedule")
}
