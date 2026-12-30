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
function ayariWeekEventNode(item,key){
 const t=item.task,position=e("div","ayari-week-event-position "+attendantCategoryClass(t.category)+(item.point?" deadline":" interval"));
 position.dataset.taskId=String(t.id);position.dataset.date=key;
 position.dataset.startMinute=String(item.start);position.dataset.endMinute=String(item.end);
 position.dataset.lane=String(item.lane);position.dataset.lanes=String(item.lanes);
 position.style.top=(item.start/1440*100)+"%";
 position.style.height=((item.end-item.start)/1440*100)+"%";
 position.style.left=(item.lane/item.lanes*100)+"%";
 position.style.width=(100/item.lanes)+"%";
 if(!item.point)position.append(e("span","ayari-week-extent"));
 else position.append(e("span","ayari-week-deadline-marker"));
 const b=button("",()=>attendantTaskDetail(t),"ayari-week-event-button "+(item.point?"deadline-label":item.end-item.start<35?"short-label":"interval-label"));
 b.dataset.taskId=String(t.id);
 if(t.status==="done")b.classList.add("done");
 if(t.status==="cancelled")b.classList.add("cancelled");
 const time=e("small","ayari-week-event-time",item.text),label=e("strong","ayari-week-event-title",t.title||"Поручение");
 b.append(time,label);
 const actual=(t.title||"Поручение")+" · "+attendantDateText(key)+" · "+item.text+(item.point?" · без длительности":"");
 b.setAttribute("aria-label",actual);
 attendantDragSource(b,t);
 b.title=actual+(b.draggable?" · Перетащи на дату или час":"");
 position.append(b);return position;
}
function ayariWeekAllDay(items,key){
 const cell=e("div","ayari-week-all-day-cell");cell.dataset.date=key;cell.setAttribute("aria-label","Весь день, "+attendantDateText(key));
 for(const t of items){
  const b=button(t.title||"Поручение",()=>attendantTaskDetail(t),"ayari-week-all-day-task "+attendantCategoryClass(t.category)+(t.status==="done"?" done":""));
  b.dataset.taskId=String(t.id);b.setAttribute("aria-label",(t.title||"Поручение")+" · весь день, "+attendantDateText(key));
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
 requestAnimationFrame(()=>{
  if(!scroll.isConnected)return;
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
