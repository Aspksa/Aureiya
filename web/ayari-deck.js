"use strict";
// Aureiya 1.0: all charts and trash rows reflect actual local records.
let ayariAnalyticsDays=14;
function ayariMinutes(n){const v=Math.round((Number(n)||0)*60),h=Math.floor(v/3600),m=Math.floor(v/60)%60,sec=v%60;return [h?h+" ч":"",m||!h&&!sec?m+" мин":"",sec?sec+" с":""].filter(Boolean).join(" ")}
function ayariMetric(label,value,cls){return append(e("div","ayari-metric "+cls),e("span","",label),e("strong","",value))}
function ayariChart(title,days,series,unit){
 const frame=e("section","ayari-chart-card"),max=Math.max(1,...days.flatMap(d=>series.map(s=>Number(d[s.key])||0)));
 frame.append(e("h4","",title));const legend=e("div","ayari-chart-legend");
 for(const s of series)legend.append(append(e("span"),e("i","ayari-chart-swatch "+s.cls),e("span","",s.label)));
 frame.append(legend);const scroller=e("div","ayari-chart-scroll"),grid=e("div","ayari-chart-grid");grid.style.setProperty("--chart-days",days.length||1);
 for(const [index,d] of days.entries()){
  const col=e("div","ayari-chart-day"),b=e("div","ayari-chart-bars");
  const label=attendantDateText(d.date,{day:"2-digit",month:"2-digit"});
  const full=label+" — "+series.map(s=>s.label+": "+(Number(d[s.key])||0)+" "+unit).join("; ");col.title=full;col.setAttribute("role","group");col.setAttribute("aria-label",full);
  for(const s of series){const value=Number(d[s.key])||0,bar=e("span","ayari-chart-bar "+s.cls);bar.style.setProperty("--bar-height",Math.min(100,Math.max(0,value/max*100))+"%");bar.dataset.value=String(value);if(value===0)bar.classList.add("zero");b.append(bar)}
  col.append(b,e("span","ayari-chart-label",days.length<=14||index%3===0||index===days.length-1?label:""));grid.append(col)
 }
 scroller.append(grid);frame.append(scroller);return frame
}
function ayariRenderAnalytics(host,result){
 const days=rows(result.days),totals=result.totals||{};
 host.append(e("h4","section-title","Сводка · "+attendantDateText(result.start_date)+" — "+attendantDateText(result.end_date)));
 const stats=append(e("div","ayari-analytics-metrics"),ayariMetric("Выполнено дел",totals.completed_count??0,"emerald"),ayariMetric("В расписании",ayariMinutes(totals.occupied_minutes),"sapphire"),ayariMetric("Оценка дел без интервала",ayariMinutes(totals.estimated_minutes),"violet"),ayariMetric("Перекрытия интервалов",ayariMinutes(totals.overlap_minutes),"ruby"));host.append(stats);
 if(!days.length){host.append(e("p","fine","Нет данных за выбранный период."));return}
 host.append(ayariChart("Выполненные поручения",days,[{key:"completed_count",label:"Выполнено",cls:"emerald"}],"дел"),ayariChart("Загрузка расписания",days,[{key:"occupied_minutes",label:"Занято по интервалам",cls:"sapphire"},{key:"estimated_minutes",label:"Оценки без времени",cls:"violet"},{key:"overlap_minutes",label:"Перекрытия",cls:"ruby"}],"мин"));
 const details=append(e("details","ayari-chart-details"),e("summary","","Точные значения по дням"));const wrap=e("div","ayari-chart-scroll"),table=e("table","ayari-chart-table"),head=e("tr");for(const h of ["Дата","Выполнено","Занято","Оценка","Перекрытия"])head.append(e("th","",h));table.append(append(e("thead"),head));const body=e("tbody");
 for(const d of days){const row=e("tr");for(const data of [attendantDateText(d.date,{day:"numeric",month:"short"}),d.completed_count??0,ayariMinutes(d.occupied_minutes),ayariMinutes(d.estimated_minutes),ayariMinutes(d.overlap_minutes)])row.append(e("td","",data));body.append(row)}table.append(body);wrap.append(table);details.append(wrap);host.append(details,e("p","fine","Запланированные интервалы — не фактически отработанное время. Выполнение учитывает только сохранённый статус и дату завершения."))
}
function ayariRenderQueue(host,result){
 const groups=result.groups||{},counts=result.counts||{};const order=[["overdue","Просрочено","ruby"],["imminent","Скоро срок","gold"],["next","Следующие действия","emerald"],["blocked","Требуют решения","violet"],["unplaced","Без времени","sapphire"],["future","Позже","muted"]];
 const board=e("div","ayari-queue-board");
 for(const [id,title,cls] of order){const items=rows(groups[id]),count=counts[id]??items.length;if(!count&&!items.length)continue;
  const area=append(e("section","ayari-queue-group "+cls),append(e("h4","" ,title),e("span","ayari-queue-count",count)));
  for(const t of items){const row=e("article","ayari-queue-row"),full=rows(work().tasks).find(x=>x.id===t.id);
   const titleNode=full?button(t.title||"Поручение",()=>attendantTaskDetail(full),"ayari-queue-open"):e("strong","",t.title||"Поручение");row.append(titleNode,e("p","fine",t.reason||attendantTaskDue(t)),append(e("div","ayari-queue-meta"),tag(attendantPriorities[t.priority]||"Обычный"),e("span","fine",attendantTaskDue(t))));area.append(row)}
  if(count>items.length)area.append(e("p","fine","Показано "+items.length+" из "+count+" поручений."));board.append(area)
 }
 if(!board.children.length)board.append(e("p","fine","Активных поручений нет."));host.append(board)
}
let ayariTrashPage=0;
function ayariTrashList(){
 const root=e("section","ayari-trash");const list=e("div","ayari-trash-list");const nav=e("div","ayari-trash-nav");
 root.append(append(e("div","ayari-trash-head"),append(e("div"),e("h4","","Корзина"),e("p","fine","Удалённые дела из всех календарей сохранены локально и не участвуют в расписании. Автоматического удаления нет."))),list,nav);
 const pageSize=20;
 async function load(){
  list.replaceChildren(e("p","fine","Загрузка корзины…"));nav.replaceChildren();let page=ayariTrashPage;
  try{const response=await api("/api/tools/action",{agent:"attendant",action:"task_trash_list",limit:pageSize,offset:page*pageSize});if(!root.isConnected||currentAgent!=="attendant"||attendantAgendaSection!=="trash"||page!==ayariTrashPage)return;
   list.replaceChildren();const tasks=rows(response.tasks),pages=Math.max(1,Math.ceil((response.total||0)/pageSize));if(page>=pages){ayariTrashPage=pages-1;load();return}
   for(const t of tasks){const item=e("article","ayari-trash-row"),title=append(e("div"),e("strong","",t.title),e("p","fine","Удалено: "+attendantDueText(t.deleted_at)),e("p","fine",attendantTaskDue(t)+" · "+ayariGroupLabel(t.calendar_group)));if(t.restore_note)title.append(e("p","fine",t.restore_note));const actions=e("div","inline");
    const restore=button("Восстановить",async()=>{restore.disabled=true;try{const result=await attendantTaskMutation("/api/tools/action",{action:"task_trash_restore",id:t.id},"Поручение восстановлено.");if(result?.restore_note)status(result.restore_note)}catch(err){error(err);restore.disabled=false}},"secondary");restore.disabled=t.restore_available===false;
    const purge=button("Удалить навсегда",()=>confirmAction("Удалить окончательно?","Запись «"+t.title+"» будет удалена из корзины без возможности восстановления из приложения.",()=>attendantTaskMutation("/api/tools/action",{action:"task_trash_purge",id:t.id,confirm:true},"Поручение окончательно удалено.")),"danger");actions.append(restore,purge);item.append(title,actions);list.append(item)
   }
   if(!tasks.length)list.append(append(e("div","attendant-day-empty"),e("span","attendant-empty-symbol","◇"),e("h4","","Корзина пуста"),e("p","","Удалённые поручения появятся здесь.")));
   const prev=button("‹",()=>{ayariTrashPage--;load()},"secondary"),next=button("›",()=>{ayariTrashPage++;load()},"secondary");prev.disabled=page===0;next.disabled=page+1>=pages;
   nav.append(e("span","fine","Удалено: "+(response.total||0)));if(pages>1)nav.append(prev,e("span","fine",(page+1)+" / "+pages),next)
  }catch(err){if(root.isConnected)list.replaceChildren(e("p","fine",err.message))}
 }
 queueMicrotask(()=>{if(root.isConnected)load()});return root
}
function ayariBackupStatus(){
 const host=append(e("div","ayari-backup-status"),e("strong","","Автоматические резервные копии"),e("p","fine","Проверка локального статуса…"));
 async function load(){try{const result=await api("/api/ayari/action",{agent:"attendant",action:"backup_status"});if(!host.isConnected||currentAgent!=="attendant")return;
  const labels={complete:"Копия за сегодня создана",running:"Создаётся резервная копия",waiting:"Ожидание следующей локальной проверки",error:"Последняя попытка не удалась",disabled:"Автоматическое резервирование не запущено"};
  host.replaceChildren(e("strong","",labels[result.status]||"Автоматические резервные копии"));
  if(result.last_success)host.append(e("p","fine","Последняя проверенная копия: "+attendantDueText(result.last_success.created_at)+" · "+Math.round((result.last_success.size_bytes||0)/1024)+" КБ"));
  if(result.error)host.append(e("p","fine",result.error));
  host.append(e("p","fine","Раз в день, пока запущен локальный сервер, после появления данных; UTC+10. Включает всю базу, без загрузки в облако. Старые копии не удаляются."));
  if(result.next_check_at)host.append(e("p","fine","Следующая проверка: "+attendantDueText(result.next_check_at)));
  if(result.note)host.title=result.note;
  if(result.enabled&&["running","waiting"].includes(result.status))setTimeout(()=>{if(host.isConnected&&currentAgent==="attendant")load()},10000);
 }catch(err){if(host.isConnected)host.replaceChildren(e("strong","","Автоматические резервные копии"),e("p","fine",err.message))}}
 queueMicrotask(()=>{if(host.isConnected)load()});return host
}
