"use strict";

// Week planner: geometry comes from actual saved instants, not guessed
// durations or decorative tasks. Only the local UTC+10 clock moves.
const AYARI_WEEK_ROW_HEIGHT=54;
const AYARI_WEEK_LABEL_MINUTES=26; // label clearance only, never interval extent
let ayariWeekScrollTop=null,ayariWeekScrollLeft=0,ayariNowTimer=null;

function ayariWeekKnownTasks(tasks,data,remote,keys){
 const byId=new Map();
 // State is capped; preserve useful known rows then prefer exact calendar data.
 for(const task of rows(tasks))if(task&&Number.isInteger(task.id))byId.set(task.id,task);
 for(const key of keys)for(const task of rows(remote.get(key)?.tasks))if(task&&Number.isInteger(task.id))byId.set(task.id,task);
 for(const task of rows(data?.spanning_tasks))if(task&&Number.isInteger(task.id))byId.set(task.id,task);
 return [...byId.values()];
}
function ayariWeekDateStart(key){
 return Date.parse(key+"T00:00:00+10:00");
}
function ayariWeekMinuteLabel(value){
 if(value===1440)return "24:00";
 return String(Math.floor(value/60)).padStart(2,"0")+":"+String(Math.floor(value%60)).padStart(2,"0");
}
function ayariWeekEvents(known,key){
 const startOfDay=ayariWeekDateStart(key),endOfDay=startOfDay+86400000;
 const events=[],allDay=[];
 for(const task of known){
  if(task.all_day_date){
   if(task.all_day_date===key)allDay.push(task);
   continue;
  }
  const start=Date.parse(task.start_at||""),due=Date.parse(task.due_at||"");
  if(Number.isFinite(start)&&Number.isFinite(due)&&due>start){
   if(start>=endOfDay||due<=startOfDay)continue;
   const a=Math.max(0,(start-startOfDay)/60000),b=Math.min(1440,(due-startOfDay)/60000);
   events.push({task,start:a,end:b,point:false,
     startsBefore:start<startOfDay,endsAfter:due>endOfDay,
     text:(start<startOfDay?"↤ ":"")+ayariWeekMinuteLabel(a)+"–"+ayariWeekMinuteLabel(b)+(due>endOfDay?" ↦":"")});
  }else if(Number.isFinite(due)&&due>=startOfDay&&due<endOfDay){
   const minute=(due-startOfDay)/60000;
   events.push({task,start:minute,end:minute,point:true,text:"Срок "+ayariWeekMinuteLabel(minute)});
  }else if(Number.isFinite(start)&&start>=startOfDay&&start<endOfDay){
   // A historical task may have only a start; show an instant, not a duration.
   const minute=(start-startOfDay)/60000;
   events.push({task,start:minute,end:minute,point:true,text:"Начало "+ayariWeekMinuteLabel(minute)});
  }
 }
 allDay.sort((a,b)=>a.id-b.id);
 events.sort((a,b)=>a.start-b.start||b.end-a.end||a.task.id-b.task.id);
 // Interval partitioning per connected collision cluster. A point label and
 // very short event need visual clearance, but that does not change their
 // actual extent: the event itself still ends at its saved time.
 let cluster=[],laneEnds=[],clusterEnd=-Infinity,maxLanes=1;
 const flush=()=>{if(!cluster.length)return;const count=Math.max(1,laneEnds.length);maxLanes=Math.max(maxLanes,count);
  for(const item of cluster)item.lanes=count;
  cluster=[];laneEnds=[];clusterEnd=-Infinity;
 };
 for(const item of events){
  if(item.start>=clusterEnd)flush();
  const visualEnd=Math.max(item.end,item.start+AYARI_WEEK_LABEL_MINUTES);
  let lane=laneEnds.findIndex(end=>end<=item.start);
  if(lane===-1)lane=laneEnds.length;
  laneEnds[lane]=visualEnd;item.lane=lane;cluster.push(item);clusterEnd=Math.max(clusterEnd,visualEnd);
 }
 flush();
 return {events,allDay,maxLanes};
}
const AYARI_DURATION_MIN=1,AYARI_DURATION_MAX=10080,AYARI_DURATION_SNAP=15;
let ayariDurationEditing=null;
let ayariDurationRefreshPending=false;
function ayariDurationEditActive(){return !!ayariDurationEditing?.isConnected}
function ayariReleaseDurationDraft(grip,flush=true){
 if(ayariDurationEditing===grip)ayariDurationEditing=null;
 if(ayariDurationRefreshPending&&flush&&!ayariDurationEditActive()){ayariDurationRefreshPending=false;queueMicrotask(()=>{if(currentAgent==="attendant"&&currentTab==="tools"&&!ayariDurationEditActive())renderAttendantStudio()})}
}
function ayariCanResizeDuration(t){
 const start=Date.parse(t?.start_at||""),end=Date.parse(t?.due_at||"");
 return currentAgent==="attendant"&&attendantOpen(t)&&!t.all_day_date&&
   Number.isInteger(t.duration_minutes)&&t.duration_minutes>=AYARI_DURATION_MIN&&
   t.duration_minutes<=AYARI_DURATION_MAX&&Number.isFinite(start)&&Number.isFinite(end)&&
   end-start===t.duration_minutes*60000;
}
function ayariDurationClamp(value){return Math.max(AYARI_DURATION_MIN,Math.min(AYARI_DURATION_MAX,value))}
function ayariDurationSnap(value){return ayariDurationClamp(Math.round(value/AYARI_DURATION_SNAP)*AYARI_DURATION_SNAP)}
function ayariDurationEnd(task,minutes){
 const end=new Date(Date.parse(task.start_at)+minutes*60000),day=attendantDateKey(end);
 return attendantDateText(day)+" · "+attendantTimeText(end.toISOString());
}
function ayariDurationHandle(task,context){
 if(!ayariCanResizeDuration(task))return null;
 const parent=context.container,original=task.duration_minutes;
 const grip=e("div","ayari-duration-handle","↕");
 grip.dataset.taskId=String(task.id);grip.draggable=false;grip.tabIndex=0;
 grip.setAttribute("role","slider");grip.setAttribute("aria-orientation","vertical");
 grip.setAttribute("aria-label","Изменить длительность: "+(task.title||"Поручение"));
 grip.setAttribute("aria-valuemin",String(AYARI_DURATION_MIN));
 grip.setAttribute("aria-valuemax",String(AYARI_DURATION_MAX));
 grip.setAttribute("aria-description","Перетащи вверх или вниз. Стрелки вверх и влево — короче, вниз и вправо — длиннее на 15 минут; Enter сохранить, Escape отменить.");
 grip.title="Длительность: перетащи вверх/вниз • шаг 15 мин • стрелки, Enter, Esc";
 const preview=e("span","ayari-duration-preview");
 preview.hidden=true;preview.setAttribute("aria-live","polite");preview.dataset.taskId=String(task.id);
 parent.append(grip,preview);
 let value=original,drag=null,saving=false,keyboard=false;
 function aria(){
  grip.setAttribute("aria-valuenow",String(value));
  grip.setAttribute("aria-valuetext",value+" мин, до "+ayariDurationEnd(task,value)+(value!==original?", не сохранено":""));
 }
 function show(next){
  value=ayariDurationClamp(next);
  const changed=value!==original;
  parent.classList.toggle("ayari-duration-resizing",changed);
  preview.hidden=!changed;
  parent.dataset.previewDuration=changed?String(value):"";
  preview.textContent=changed?"До "+ayariDurationEnd(task,value)+" · "+value+" мин · не сохранено":"";
  if(context.kind==="week"){
   // Only the visible end segment is editable. Clip the provisional geometry
   // at midnight, while the textual preview shows the true prospective end.
   const endMinute=(Date.parse(task.start_at)+value*60000-ayariWeekDateStart(context.key))/60000;
   const clipped=Math.max(context.item.start,Math.min(1440,endMinute));
   parent.style.height=((clipped-context.item.start)/1440*100)+"%";
   parent.classList.toggle("ayari-duration-continues",changed&&endMinute>1440);
  }
  aria();
 }
 function releaseCapture(pointerId){
  try{if(grip.hasPointerCapture(pointerId))grip.releasePointerCapture(pointerId)}catch{}
 }
 function cancel(flush=true){
  const pointer=drag?.pointerId;drag=null;keyboard=false;
  if(pointer!==undefined)releaseCapture(pointer);
  show(original);ayariReleaseDurationDraft(grip,flush);
 }
 async function save(){
  if(saving||value===original){cancel();return}
  if(currentAgent!=="attendant"||!parent.isConnected){cancel();return}
  const minutes=value;keyboard=false;saving=true;ayariReleaseDurationDraft(grip,false);ayariDurationRefreshPending=false;grip.setAttribute("aria-disabled","true");
  preview.textContent="Сохраняю длительность…";
  try{
   // Omit start_at deliberately: duration-only edit keeps the saved start
   // unchanged. Clear due_at so the backend computes the real new end.
   const result=await attendantTaskMutation("/api/tools/action",{
    action:"task_update",id:task.id,duration_minutes:minutes,due_at:null,
    expected_start_at:task.start_at,expected_duration_minutes:original,expected_status:task.status,
    ...(typeof task.updated_at==="string"?{expected_updated_at:task.updated_at}:{})
   },"Длительность изменена.");
   if(!result||result.id!==task.id||result.duration_minutes!==minutes||
      Date.parse(result.start_at)!==Date.parse(task.start_at)||
      Date.parse(result.due_at)!==Date.parse(result.start_at)+minutes*60000)
    throw Error("Полученное расписание изменилось. Проверь начало и длительность поручения.");
   // attendantTaskMutation refreshes actual saved state before returning.
   if(parent.isConnected)show(original);
  }catch(err){
   if(parent.isConnected)show(original);
   try{if(currentAgent==="attendant")await refresh()}catch{}
   if(currentAgent==="attendant")status((err?.message||"Не удалось сохранить длительность.")+" Проверь актуальное расписание; повтор не выполнялся.",true);
  }finally{
   saving=false;if(parent.isConnected)grip.removeAttribute("aria-disabled")
  }
 }
 grip.addEventListener("dragstart",evt=>{evt.preventDefault();evt.stopPropagation()});
 grip.addEventListener("click",evt=>{evt.preventDefault();evt.stopPropagation()});
 grip.addEventListener("pointerdown",evt=>{
  if(saving||drag||evt.button!==0||evt.isPrimary===false)return;
  evt.preventDefault();evt.stopPropagation();
  if(keyboard)cancel(false);
  ayariDurationEditing=grip;
  grip.focus({preventScroll:true});
  const scroll=parent.closest(context.kind==="week"?".ayari-week-scroll":".attendant-hours");
  drag={pointerId:evt.pointerId,y:evt.clientY,scroll,scrollTop:scroll?.scrollTop||0};
  try{grip.setPointerCapture(evt.pointerId)}catch{drag=null;cancel()}
 });
 function move(evt){
  if(!drag||drag.pointerId!==evt.pointerId)return;
  const delta=evt.clientY-drag.y+(drag.scroll?.scrollTop||0)-drag.scrollTop;
  show(Math.abs(delta)<3?original:ayariDurationSnap(original+delta*60/AYARI_WEEK_ROW_HEIGHT));
 }
 grip.addEventListener("pointermove",evt=>{if(drag&&drag.pointerId===evt.pointerId){evt.preventDefault();evt.stopPropagation();move(evt)}});
 grip.addEventListener("pointerup",evt=>{
  if(!drag||drag.pointerId!==evt.pointerId)return;
  evt.preventDefault();evt.stopPropagation();move(evt);
  const pointer=drag.pointerId;drag=null;releaseCapture(pointer);
  if(value!==original)void save();else cancel();
 });
 grip.addEventListener("pointercancel",evt=>{if(drag?.pointerId===evt.pointerId)cancel()});
 grip.addEventListener("lostpointercapture",evt=>{if(drag?.pointerId===evt.pointerId)cancel()});
 grip.addEventListener("blur",()=>{if(!saving&&(keyboard||drag))cancel()});
 grip.addEventListener("keydown",evt=>{
  if(saving)return;
  if(evt.key==="Escape"){evt.preventDefault();evt.stopPropagation();cancel();return}
  if(drag)return;
  if(evt.key==="Enter"||evt.key===" "){
   evt.preventDefault();evt.stopPropagation();if(keyboard)void save();return;
  }
  let next;
  if(evt.key==="ArrowDown"||evt.key==="ArrowRight")next=ayariDurationClamp((Math.floor(value/15)+1)*15);
  else if(evt.key==="ArrowUp"||evt.key==="ArrowLeft")next=ayariDurationClamp((Math.ceil(value/15)-1)*15);
  else if(evt.key==="Home")next=AYARI_DURATION_MIN;
  else if(evt.key==="End")next=AYARI_DURATION_MAX;
  else return;
  evt.preventDefault();evt.stopPropagation();keyboard=true;ayariDurationEditing=grip;show(next);
 });
 aria();return grip;
}
function ayariAttachDayDuration(card,task,selected){
 if(!ayariCanResizeDuration(task))return card;
 const dayEnd=ayariWeekDateStart(selected)+86400000;
 if(Date.parse(task.due_at)>dayEnd){
  // The day list only contains the beginning, not the actual end segment.
  card.title=(card.title?card.title+" · ":"")+"Продолжается до "+ayariDurationEnd(task,task.duration_minutes)+". Измени длительность в деталях или на конечном отрезке недели.";
  card.append(e("span","ayari-day-continuation","↦"));
  return card;
 }
 const wrapper=e("div","ayari-day-duration-row");
 wrapper.dataset.taskId=String(task.id);
 wrapper.append(card);ayariDurationHandle(task,{kind:"day",container:wrapper,key:selected});
 return wrapper;
}

function ayariWeekEventNode(item,key){
 const t=item.task,position=e("div","ayari-week-event-position "+attendantCategoryClass(t.category)+(item.point?" deadline":" interval"));
 position.dataset.taskId=String(t.id);position.dataset.date=key;position.classList.add("group-"+(t.calendar_group||"personal"));
 position.dataset.startMinute=String(item.start);position.dataset.endMinute=String(item.end);
 position.dataset.lane=String(item.lane);position.dataset.lanes=String(item.lanes);
 position.style.top=(item.start/1440*100)+"%";
 position.style.height=((item.end-item.start)/1440*100)+"%";
 position.style.left=(item.lane/item.lanes*100)+"%";
 position.style.width=(100/item.lanes)+"%";
 if(!item.point)position.append(e("span","ayari-week-extent"));
 else position.append(e("span","ayari-week-deadline-marker"));
 const b=button("",()=>attendantTaskDetail(t),"ayari-week-event-button "+(item.point?"deadline-label":item.end-item.start<35?"short-label":"interval-label"));
 b.dataset.taskId=String(t.id);b.classList.add("ayari-calendar-event","group-"+(t.calendar_group||"personal"));
 if(t.status==="done")b.classList.add("done");
 if(t.status==="cancelled")b.classList.add("cancelled");
 const time=e("small","ayari-week-event-time",item.text),label=e("strong","ayari-week-event-title",t.title||"Поручение");
 b.append(time,label);
 const actual=(t.title||"Поручение")+" · "+attendantDateText(key)+" · "+item.text+(item.point?" · без длительности":"");
 b.setAttribute("aria-label",actual);
 attendantDragSource(b,t);
 b.title=actual+(b.draggable?" · Перетащи на дату или час":"");
 position.append(b);
 if(!item.point&&!item.endsAfter)ayariDurationHandle(t,{kind:"week",container:position,item,key});
 else if(!item.point&&item.endsAfter)b.title+=" · Изменение длительности на конечном отрезке";
 return position;
}
function ayariWeekAllDay(items,key){
 const cell=e("div","ayari-week-all-day-cell");cell.dataset.date=key;cell.setAttribute("aria-label","Весь день, "+attendantDateText(key));
 for(const t of items){
  const b=button(t.title||"Поручение",()=>attendantTaskDetail(t),"ayari-week-all-day-task "+attendantCategoryClass(t.category)+(t.status==="done"?" done":""));
  b.dataset.taskId=String(t.id);b.classList.add("ayari-calendar-event","group-"+(t.calendar_group||"personal"));b.setAttribute("aria-label",(t.title||"Поручение")+" · весь день, "+attendantDateText(key));
  attendantDragSource(b,t);cell.append(b);
 }
 const add=button("+",()=>{attendantTaskDialog(null,false,key);const label=[...$("modal-content").querySelectorAll('input[type="checkbox"]')].find(x=>x.parentElement?.textContent.includes("На весь день"));if(label&&!label.checked)label.click()},"ayari-week-all-day-add");
 add.setAttribute("aria-label","Добавить дело на весь день, "+attendantDateText(key));cell.append(add);
 attendantDropTarget(cell,key,"",true);
 return cell;
}
function ayariWeekHeaderButton(key,selected,today,remote){
 const d=remote.get(key),production=attendantProduction(d);
 const b=button("",()=>attendantSetDate(key),"attendant-day-cell ayari-week-day");
 b.dataset.date=key;b.setAttribute("aria-pressed",String(key===selected));
 b.classList.toggle("selected",key===selected);b.classList.toggle("today",key===today);
 if(production)b.classList.add("production-"+production.status);
 const label=attendantDateText(key,{weekday:"short"});
 b.append(e("span","ayari-week-weekday",label),
    append(e("span","ayari-week-date-row"),e("strong","attendant-day-number",attendantKeyDate(key).getUTCDate()),key===today?e("i","attendant-today-dot"):null),
    e("span","ayari-week-header-count",d&&d.count?String(d.count)+" дел":d?"":""));
 const count=d?.count;
 b.setAttribute("aria-label",attendantDateText(key,{weekday:"long",day:"numeric",month:"long",year:"numeric"})+
   (Number.isInteger(count)?" · "+count+" поручений":"")+(production?" · "+attendantProdText(production):""));
 if(production)b.title=attendantProdText(production);
 attendantDropTarget(b,key);return b;
}
function ayariWeekHourCell(key,hour,selected){
 const time=String(hour).padStart(2,"0")+":00";
 const cell=e("div","ayari-week-hour");cell.dataset.date=key;cell.dataset.hour=time;
 const add=button("+",()=>attendantTaskDialog(null,false,key,time),"ayari-week-hour-add");
 add.dataset.date=key;add.dataset.hour=String(hour);
 add.setAttribute("aria-label","Добавить поручение, "+attendantDateText(key)+", "+time);
 add.tabIndex=key===selected&&hour===8?0:-1;
 add.addEventListener("keydown",evt=>{
  let day=key,h=hour;
  if(evt.key==="ArrowUp")h--;
  else if(evt.key==="ArrowDown")h++;
  else if(evt.key==="ArrowLeft")day=attendantAddDays(day,-1);
  else if(evt.key==="ArrowRight")day=attendantAddDays(day,1);
  else if(evt.key==="Home")h=0;
  else if(evt.key==="End")h=23;
  else return;
  if(h<0||h>23)return;
  const board=add.closest(".ayari-week-board");
  const next=board?.querySelector('.ayari-week-hour-add[data-date="'+day+'"][data-hour="'+h+'"]');
  if(!next)return;
  evt.preventDefault();board.querySelectorAll(".ayari-week-hour-add[tabindex='0']").forEach(x=>x.tabIndex=-1);
  next.tabIndex=0;next.focus();
 });
 cell.append(add);attendantDropTarget(cell,key,time);return cell;
}

function ayariWeekGrid(tasks,data,remote,selected,today){
 const host=e("section","ayari-week");
 host.setAttribute("aria-label","Недельное расписание, понедельник — воскресенье");
 const start=attendantWeekStart(selected),keys=Array.from({length:7},(_,i)=>attendantAddDays(start,i));
 const known=ayariWeekKnownTasks(tasks,data,remote,keys);
 const days=keys.map(key=>ayariWeekEvents(known,key));
 const complete=keys.every(key=>remote.has(key)&&Array.isArray(remote.get(key)?.tasks)&&!remote.get(key).truncated)
    && Array.isArray(data?.spanning_tasks)&&!data.spanning_truncated;
 host.append(append(e("div","ayari-week-info"),e("span","fine","UTC+10 · Время Владивостока"),
    e("span","fine","Блок — интервал · точка — срок без длительности")));
 if(!complete||data?.recurrence_pending){
  host.append(e("p","ayari-week-limitation",complete&&data?.recurrence_pending?
    "Часть будущих повторений ещё не развёрнута. Показаны сохранённые события.":
    "Показаны только загруженные события; часть подробностей может отсутствовать. Количество в заголовках — из календаря."));
 }
 const scroll=e("div","ayari-week-scroll");scroll.setAttribute("aria-label","Прокручиваемая сетка 24 часов");
 const board=e("div","ayari-week-board");board.dataset.ayariWeekClock="true";
 // Each collision lane keeps a readable label, even if an unusually dense
 // day expands beyond the viewport. Horizontal scroll remains available.
 const widths=days.map(day=>Math.max(124,day.maxLanes*122));
 board.style.setProperty("--ayari-week-columns","58px "+widths.map(w=>"minmax("+w+"px,1fr)").join(" "));
 board.style.minWidth=(58+widths.reduce((sum,w)=>sum+w,0))+"px";
 board.style.setProperty("--ayari-week-hour-height",AYARI_WEEK_ROW_HEIGHT+"px");
 const stack=e("div","ayari-week-head-stack"),head=e("div","ayari-week-header-row"),all=e("div","ayari-week-all-day-row");
 head.append(e("span","ayari-week-axis-head","UTC+10"));all.append(e("span","ayari-week-axis-all","Весь день"));
 for(let i=0;i<keys.length;i++){
  head.append(ayariWeekHeaderButton(keys[i],selected,today,remote));
  all.append(ayariWeekAllDay(days[i].allDay,keys[i]));
 }
 stack.append(head,all);board.append(stack);
 const body=e("div","ayari-week-time-body"),axis=e("div","ayari-week-axis");
 for(let hour=0;hour<24;hour++)axis.append(e("span","ayari-week-hour-label",String(hour).padStart(2,"0")+":00"));
 body.append(axis);
 for(let i=0;i<keys.length;i++){
  const key=keys[i],column=e("div","ayari-week-column");column.dataset.date=key;
  column.classList.toggle("selected",key===selected);column.classList.toggle("today",key===today);
  column.setAttribute("aria-label","Расписание, "+attendantDateText(key,{weekday:"long",day:"numeric",month:"long"}));
  for(let hour=0;hour<24;hour++)column.append(ayariWeekHourCell(key,hour,selected));
  const layer=e("div","ayari-week-events");
  for(const item of days[i].events)layer.append(ayariWeekEventNode(item,key));
  column.append(layer);body.append(column);
 }
 board.append(body);scroll.append(board);host.append(scroll);
 // Sticky headers must never hide keyboard-focused event/resize controls.
 scroll.addEventListener("focusin",evt=>{if(!evt.target.closest(".ayari-week-time-body"))return;const el=evt.target.getBoundingClientRect(),top=stack.getBoundingClientRect().bottom+8,bottom=scroll.getBoundingClientRect().bottom-8;if(el.top<top)scroll.scrollTop-=top-el.top;else if(el.bottom>bottom)scroll.scrollTop+=el.bottom-bottom});
 requestAnimationFrame(()=>{
  if(!scroll.isConnected)return;
  scroll.style.setProperty("--ayari-sticky-head",Math.ceil(stack.getBoundingClientRect().height)+"px");
  if(ayariWeekScrollTop!==null)scroll.scrollTop=ayariWeekScrollTop;
  else{
   const shifted=attendantLocalShift();
   const hour=keys.includes(attendantToday())?Math.max(0,shifted.getUTCHours()-1):8;
   scroll.scrollTop=hour*AYARI_WEEK_ROW_HEIGHT;
  }
  scroll.scrollLeft=ayariWeekScrollLeft;
  ayariRefreshClock();
 });
 scroll.addEventListener("scroll",()=>{ayariWeekScrollTop=scroll.scrollTop;ayariWeekScrollLeft=scroll.scrollLeft},{passive:true});
 return host;
}

function ayariClockMarker(label,percent){
 const marker=e("div","ayari-now-line");
 marker.setAttribute("aria-label","Текущее время Владивостока: "+label);
 marker.style.top=percent+"%";
 marker.append(e("i","ayari-now-dot"),e("time","ayari-now-clock",label));
 return marker;
}
function ayariRefreshClock(){
 // One lazy timer for connected day/week views; it never redraws the app or
 // polls network. It stops automatically after navigating away.
 if(ayariNowTimer!==null){clearTimeout(ayariNowTimer);ayariNowTimer=null}
 const weeks=[...document.querySelectorAll("[data-ayari-week-clock]")];
 const timelines=[...document.querySelectorAll("[data-ayari-day-clock]")];
 if(!weeks.length&&!timelines.length)return;
 const now=attendantLocalShift(),date=now.toISOString().slice(0,10),hour=now.getUTCHours();
 const minute=now.getUTCMinutes()+now.getUTCSeconds()/60;
 const text=ayariWeekMinuteLabel(hour*60+minute);
 for(const board of weeks){
  board.querySelectorAll(".ayari-now-line").forEach(x=>x.remove());
  const col=board.querySelector('.ayari-week-column[data-date="'+date+'"]');
  if(col)col.append(ayariClockMarker(text,(hour*60+minute)/1440*100));
 }
 for(const timeline of timelines){
  timeline.querySelectorAll(".ayari-now-line").forEach(x=>x.remove());
  timeline.querySelectorAll(".ayari-now-hour").forEach(x=>x.classList.remove("ayari-now-hour"));
  if(timeline.dataset.ayariDayClock!==date)continue;
  const slot=timeline.querySelector('.attendant-hour-slot[data-hour="'+String(hour).padStart(2,"0")+':00"]');
  if(slot){slot.classList.add("ayari-now-hour");slot.append(ayariClockMarker(text,minute/60*100))}
 }
 ayariNowTimer=setTimeout(ayariRefreshClock,15000);
}
function ayariDayNowLine(scroll,selected){
 scroll.dataset.ayariDayClock=selected;
 requestAnimationFrame(()=>{if(scroll.isConnected)ayariRefreshClock()});
}
