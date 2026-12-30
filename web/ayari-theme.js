"use strict";

// View-only preferences for Ayari. No task, chat, identity, or schedule data
// is written to browser storage. The splitter width is session-only.
const AYARI_THEME_STORAGE="aureiya-ayari-theme";
let ayariThemePreference;
let ayariAgendaWidth=330;
let ayariCurrentLayout=null;
let ayariResizeObserver=null;
let ayariSplitterState=null;
let ayariLastViewKey="";
let ayariTaskChangeSequence=0;
const ayariRecentTaskChanges=new Map();

function ayariReadTheme(){
 if(ayariThemePreference)return ayariThemePreference;
 try{const saved=localStorage.getItem(AYARI_THEME_STORAGE);ayariThemePreference=saved==="light"?"light":"dark"}catch{ayariThemePreference="dark"}
 return ayariThemePreference
}
function ayariThemeApply(){
 const active=document.body?.classList.contains("attendant-mode");
 if(!active){
  if(document.body){delete document.body.dataset.ayariTheme;document.body.classList.remove("ayari-resizing")}
  if(ayariResizeObserver)ayariResizeObserver.disconnect();
  ayariResizeObserver=null;ayariCurrentLayout=null;ayariSplitterState=null;ayariLastViewKey="";
  return
 }
 const mode=ayariReadTheme();document.body.dataset.ayariTheme=mode;
 for(const control of document.querySelectorAll(".ayari-theme-switch"))ayariUpdateThemeControl(control)
}
function ayariUpdateThemeControl(control){
 const light=ayariReadTheme()==="light";
 control.setAttribute("aria-pressed",String(light));
 control.dataset.currentTheme=light?"light":"dark";
 control.title=light?"Переключить на тёмную тему":"Переключить на светлую тему";
 const icon=control.querySelector(".ayari-theme-icon"),label=control.querySelector(".ayari-theme-label");
 if(icon)icon.textContent=light?"☾":"☀︎";
 if(label)label.textContent=light?"Тёмная":"Светлая";
}
function ayariThemeControl(){
 const control=document.createElement("button");control.type="button";control.className="ayari-theme-switch";
 control.setAttribute("aria-label","Светлая тема");
 const icon=document.createElement("span");icon.className="ayari-theme-icon";icon.setAttribute("aria-hidden","true");
 const label=document.createElement("span");label.className="ayari-theme-label";label.setAttribute("aria-hidden","true");control.append(icon,label);
 ayariUpdateThemeControl(control);
 control.addEventListener("click",()=>{
  ayariThemePreference=ayariReadTheme()==="light"?"dark":"light";
  try{localStorage.setItem(AYARI_THEME_STORAGE,ayariThemePreference)}catch{/* local preference still applies for this session */}
  ayariThemeApply()
 });
 return control
}
// Use actual layout width, not viewport width. When the main calendar and
// right agenda cannot both remain legible, stack them and hide the grip.
function ayariResizeBounds(layout){
 const width=Math.floor(layout.getBoundingClientRect().width);
 const minCalendar=445,minAgenda=260,spacing=24;
 if(width<minCalendar+minAgenda+spacing)return {stacked:true,min:0,max:0,width};
 const max=Math.min(490,Math.floor(width*.46),width-minCalendar-spacing);
 return {stacked:false,min:minAgenda,max:Math.max(minAgenda,max),width}
}
function ayariSetAgendaWidth(layout,handle,requested,remember=false){
 if(!layout.isConnected)return;
 const bounds=ayariResizeBounds(layout);
 layout.classList.toggle("ayari-resize-stacked",bounds.stacked);
 handle.hidden=bounds.stacked;
 if(bounds.stacked){layout.style.removeProperty("--ayari-agenda-width");layout.classList.remove("ayari-resize-enabled");return}
 const actual=Math.round(Math.max(bounds.min,Math.min(bounds.max,requested)));
 // Keep the user's requested width only on their explicit resize, not when
 // a narrow screen temporarily clamps the rendered width.
 if(remember)ayariAgendaWidth=actual;
 layout.classList.add("ayari-resize-enabled");
 layout.style.setProperty("--ayari-agenda-width",actual+"px");
 handle.setAttribute("aria-valuemin",String(bounds.min));handle.setAttribute("aria-valuemax",String(bounds.max));handle.setAttribute("aria-valuenow",String(actual));
 handle.setAttribute("aria-valuetext",actual+" пикселей");
 return actual
}
function ayariEndResize(handle,pointerId){
 if(ayariSplitterState?.handle===handle){ayariSplitterState=null;document.body.classList.remove("ayari-resizing")}
 if(pointerId!==undefined&&handle.hasPointerCapture?.(pointerId)){try{handle.releasePointerCapture(pointerId)}catch{}}
}
function ayariResizeHandle(layout){
 const calendar=layout.querySelector(":scope > .attendant-calendar"),agenda=layout.querySelector(":scope > .attendant-agenda");
 if(!calendar||!agenda)return null;
 let grip=layout.querySelector(":scope > .ayari-resize-handle");
 if(grip)return grip;
 if(ayariResizeObserver)ayariResizeObserver.disconnect();
 ayariCurrentLayout=layout;
 grip=document.createElement("div");grip.className="ayari-resize-handle";grip.tabIndex=0;
 grip.setAttribute("role","separator");grip.setAttribute("aria-orientation","vertical");
 grip.setAttribute("aria-label","Ширина панели поручений");
 if(!agenda.id)agenda.id="ayari-resize-agenda";
 grip.setAttribute("aria-controls",agenda.id);
 grip.title="Перетащи разделитель или используй ← / →; Home / End — минимальная / максимальная ширина";
 const visual=document.createElement("span");visual.className="ayari-grip";visual.setAttribute("aria-hidden","true");grip.append(visual);
 layout.insertBefore(grip,agenda);
 grip.addEventListener("pointerdown",evt=>{
  if(evt.button!==0||grip.hidden||!layout.isConnected)return;
  evt.preventDefault();grip.focus({preventScroll:true});
  ayariSplitterState={handle:grip,pointerId:evt.pointerId,x:evt.clientX,start:agenda.getBoundingClientRect().width};
  document.body.classList.add("ayari-resizing");
  try{grip.setPointerCapture(evt.pointerId)}catch{}
 });
 grip.addEventListener("pointermove",evt=>{
  const state=ayariSplitterState;if(!state||state.handle!==grip||state.pointerId!==evt.pointerId)return;
  ayariSetAgendaWidth(layout,grip,state.start-(evt.clientX-state.x),true);
 });
 const stop=evt=>ayariEndResize(grip,evt.pointerId);
 grip.addEventListener("pointerup",stop);grip.addEventListener("pointercancel",stop);grip.addEventListener("lostpointercapture",stop);
 grip.addEventListener("keydown",evt=>{
  const current=Number(grip.getAttribute("aria-valuenow"))||ayariAgendaWidth,bounds=ayariResizeBounds(layout);
  if(bounds.stacked)return;let next=current;
  if(evt.key==="ArrowLeft")next+=evt.shiftKey?48:16;
  else if(evt.key==="ArrowRight")next-=evt.shiftKey?48:16;
  else if(evt.key==="Home")next=bounds.min;
  else if(evt.key==="End")next=bounds.max;
  else return;
  evt.preventDefault();ayariSetAgendaWidth(layout,grip,next,true)
 });
 grip.addEventListener("dblclick",()=>ayariSetAgendaWidth(layout,grip,330,true));
 ayariSetAgendaWidth(layout,grip,ayariAgendaWidth);
 if(typeof ResizeObserver==="function"){
  ayariResizeObserver=new ResizeObserver(()=>{if(ayariCurrentLayout===layout&&layout.isConnected)ayariSetAgendaWidth(layout,grip,ayariAgendaWidth)});
  ayariResizeObserver.observe(layout)
 }
 return grip
}
window.addEventListener("resize",()=>{
 if(!ayariCurrentLayout?.isConnected)return;
 const grip=ayariCurrentLayout.querySelector(".ayari-resize-handle");
 if(grip)ayariSetAgendaWidth(ayariCurrentLayout,grip,ayariAgendaWidth)
},{passive:true});
function ayariViewKey({calendarMode,workspaceTab,selectedDate}){
 const day=String(selectedDate||"");
 if(workspaceTab!=="calendar")return workspaceTab||"";
 let date=day;
 if(calendarMode==="year")date=day.slice(0,4);
 else if(calendarMode==="month")date=day.slice(0,7);
 else if(calendarMode==="week"){
  const start=new Date(day+"T00:00:00Z");
  if(!Number.isNaN(start.getTime())){start.setUTCDate(start.getUTCDate()-((start.getUTCDay()+6)%7));date=start.toISOString().slice(0,10)}
 }
 return [workspaceTab,calendarMode,date].join("|")
}
function ayariAnimateTaskChanges(host){
 const now=Date.now();
 for(const [id,event] of ayariRecentTaskChanges){
  if(now>event.expires){ayariRecentTaskChanges.delete(id);continue}
  for(const node of host.querySelectorAll("[data-task-id]")){
   if(String(node.dataset.taskId)!==id||node.dataset.ayariChange===event.sequence)continue;
   node.dataset.ayariChange=event.sequence;
   node.classList.remove("ayari-task-added","ayari-task-completed");
   node.classList.add(event.kind==="new"?"ayari-task-added":"ayari-task-completed");
   node.addEventListener("animationend",()=>node.classList.remove("ayari-task-added","ayari-task-completed"),{once:true});
   window.setTimeout(()=>node.classList.remove("ayari-task-added","ayari-task-completed"),900)
  }
 }
}
function ayariMarkTaskChange(taskId,kind){
 if(taskId===undefined||taskId===null||!["new","done"].includes(kind))return;
 const id=String(taskId);if(!/^[1-9][0-9]*$/.test(id))return;
 ayariRecentTaskChanges.set(id,{kind,sequence:String(++ayariTaskChangeSequence),expires:Date.now()+1400});
 const host=document.getElementById("tools-panel");if(document.body.classList.contains("attendant-mode")&&host)ayariAnimateTaskChanges(host)
}
function ayariDecorateWorkspace(host,view={}){
 if(!host||!document.body.classList.contains("attendant-mode"))return;
 ayariThemeApply();
 if(ayariResizeObserver)ayariResizeObserver.disconnect();
 ayariResizeObserver=null;
 if(ayariSplitterState){ayariSplitterState=null;document.body.classList.remove("ayari-resizing")}
 ayariCurrentLayout=null;
 const layout=host.querySelector(".attendant-layout");
 if(layout&&!layout.classList.contains("ayari-week-layout"))ayariResizeHandle(layout);
 const key=ayariViewKey(view);
 // Only a real navigation to another tab/period triggers a transition,
 // never a periodic refresh or cached vs. fresh data draw.
 const panel=host.querySelector(".ayari-workspace-panel");
 if(panel&&key!==ayariLastViewKey){ayariLastViewKey=key;panel.classList.add("ayari-view-enter");panel.addEventListener("animationend",()=>panel.classList.remove("ayari-view-enter"),{once:true})}
 ayariAnimateTaskChanges(host)
}
