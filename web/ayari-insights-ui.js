"use strict";
let ayariInsightsPeriod="month";
let ayariInsightsGroup="all";
let ayariStatsView="analytics";
function ayariTaskProgress(t,compact=false){
 const items=rows(t.checklist),count=Number.isInteger(t.checklist_count)?t.checklist_count:items.length,done=Number.isInteger(t.checklist_done)?t.checklist_done:items.filter(x=>x.done).length;
 if(count<=0)return null;
 const n=Math.max(0,Math.min(count,done)),percent=Math.round(n/count*100),host=e("div","ayari-check-progress"+(compact?" compact":""));
 const meter=e("progress","ayari-check-meter");meter.max=count;meter.value=n;meter.setAttribute("aria-label","Прогресс подзадач: "+n+" из "+count);
 host.append(e("span","",(compact?"":"Подзадачи · ")+n+" / "+count),meter,e("strong","",percent+"%"));return host
}
function ayariInsightValue(v,unit){if(v===null||v===undefined)return"Нет данных";if(unit==="minutes")return ayariMinutes(v);if(unit==="percent")return Number(v).toLocaleString("ru-RU",{maximumFractionDigits:1})+"%";return Number(v).toLocaleString("ru-RU",{maximumFractionDigits:2})}
function ayariInsightMetric(label,value,cls,detail=""){const box=ayariMetric(label,value,cls);if(detail)box.append(e("p","fine",detail));return box}
function ayariInsightChart(title,buckets,series,unit,period){
 const frame=e("section","ayari-chart-card ayari-insight-chart"),legend=e("div","ayari-chart-legend");frame.append(e("h4","",title));for(const s of series)legend.append(append(e("span"),e("i","ayari-chart-swatch "+s.cls),e("span","",s.label)));
 const known=buckets.filter(b=>!b.future).flatMap(b=>series.map(s=>b[s.key])).filter(x=>x!==null&&x!==undefined&&Number.isFinite(Number(x))).map(Number);const max=Math.max(1,...known);legend.append(e("span","fine",known.length?"Шкала: 0 — "+ayariInsightValue(Math.max(...known),unit):"Нет измерений"));frame.append(legend);
 const scroller=e("div","ayari-chart-scroll"),grid=e("div","ayari-chart-grid");grid.style.setProperty("--chart-days",Math.max(1,buckets.length));for(const [i,b] of buckets.entries()){
  const date=b.start_date||b.date||"",label=b.label||(date?attendantDateText(date,period==="year"?{month:"short"}:{day:"numeric",month:"numeric"}):b.key||""),col=e("div","ayari-chart-day"),bars=e("div","ayari-chart-bars");
  const full=label+" — "+(b.future?"Будущий период":series.map(s=>s.label+": "+ayariInsightValue(b[s.key],unit)).join("; "));col.setAttribute("role","group");col.setAttribute("aria-label",full);col.title=full;
  for(const s of series){const value=b.future?null:b[s.key],bar=e("span","ayari-chart-bar "+s.cls);if(value==null){bar.classList.add("ayari-missing-bar");bar.title=b.future?"Будущий период":"Нет подтверждённых данных";bar.style.setProperty("--bar-height","100%")}else{bar.style.setProperty("--bar-height",Math.min(100,Math.max(0,Number(value)/max*100))+"%");if(Number(value)===0)bar.classList.add("zero");bar.title=ayariInsightValue(value,unit)}bars.append(bar)}
  col.append(bars,e("span","ayari-chart-label",buckets.length<=14||i%3===0||i===buckets.length-1?label:""));grid.append(col)
 }scroller.append(grid);frame.append(scroller);return frame
}
function ayariInsightTable(title,headers,records,options={}){
 const frame=e("section","ayari-chart-card"),wrap=e("div","ayari-chart-scroll"),table=e("table","ayari-chart-table"),head=e("tr"),body=e("tbody");frame.append(e("h4","",title));for(const h of headers){const th=e("th","",h);th.scope="col";head.append(th)}table.append(append(e("thead"),head));for(const record of records){const row=e("tr");for(const value of record)row.append(e("td","",value??"—"));body.append(row)}table.append(body);wrap.append(table);frame.append(wrap);if(!records.length)frame.append(e("p","fine",options.empty||"Нет сохранённых данных."));return frame
}
function ayariReportOverdue(result){
 const observed=rows(result.overdue),known=observed.filter(x=>x.overdue_count!=null&&x.observed_at),complete=known.filter(x=>x.complete===true);
 let points=observed.map(x=>({date:x.date,start_date:x.date,overdue_count:x.complete===true?x.overdue_count:null,open_count:x.complete===true?x.open_count:null}));
 if(result.period==="year"){
  const months=new Map();for(const x of observed){const key=x.date.slice(0,7);if(!months.has(key))months.set(key,{start_date:key+"-01",overdue_count:null});if(x.overdue_count!=null&&x.observed_at&&x.complete===true)months.set(key,{start_date:key+"-01",overdue_count:x.overdue_count,observed_at:x.observed_at})}points=[...months.values()];
 }
 const section=ayariInsightChart("Динамика просроченных дел",points,[{key:"overdue_count",label:result.period==="year"?"Последнее наблюдение месяца":"Наблюдаемое число просроченных",cls:"ruby"}],"count",result.period);section.append(e("p","fine","Наблюдений: "+known.length+" из "+observed.length+" дней; полных — "+complete.length+". Пропущенные или неполные дни не выдаются за точные значения."));return section
}
function ayariRenderInsights(host,result){
 const t=result.totals||{},buckets=rows(result.buckets),title=result.period==="year"?"Годовой отчёт":result.period==="week"?"Отчёт за неделю":"Отчёт за месяц";
 host.append(append(e("div","ayari-insight-heading"),e("h4","section-title",title),e("span","fine",attendantDateText(result.start_date,{day:"numeric",month:"long",year:"numeric"})+" — "+attendantDateText(result.end_date,{day:"numeric",month:"long",year:"numeric"}))));
 const count=t.completed_count??0,actualKnown=t.actual_known_count??0,paired=t.paired_count??0,verified=(t.on_time_count??0)+(t.late_count??0),pct=t.on_time_pct;
 const metrics=append(e("div","ayari-analytics-metrics"),ayariInsightMetric("Выполнено",String(count),"emerald"),ayariInsightMetric("В срок",ayariInsightValue(pct,"percent"),"sapphire","Проверенные сроки: "+verified+" из "+count),ayariInsightMetric("Фактическое время",ayariInsightValue(t.actual_minutes,"minutes"),"violet","Время указано: "+actualKnown+" из "+count),ayariInsightMetric("Известный план",ayariInsightValue(t.planned_minutes,"minutes"),"ruby","Подтверждённый план: "+(t.planned_known_count??0)+" дел"));host.append(metrics);
 const comparison=e("section","ayari-chart-card ayari-paired-compare");comparison.append(e("h4","","План и факт по одним и тем же делам"));
 const pairPlan=paired?t.paired_planned_minutes:null,pairActual=paired?t.paired_actual_minutes:null,scale=Math.max(1,pairPlan||0,pairActual||0);
 for(const [label,value,cls] of [["План",pairPlan,"sapphire"],["Факт",pairActual,"emerald"]]){const track=e("div","ayari-paired-track"),fill=e("span","ayari-paired-fill "+cls);fill.style.setProperty("--paired-width",value==null?"0%":Math.min(100,Math.max(0,value/scale*100))+"%");track.append(fill);comparison.append(append(e("div","ayari-paired-row"),e("span","",label),track,e("strong","",ayariInsightValue(value,"minutes"))))}
 comparison.append(e("p","fine","Сопоставимых дел: "+paired+" из "+count+". Если факт или исходный план неизвестны, дело не участвует в сравнении."));host.append(comparison);
 host.append(ayariInsightChart("Выполнение по периоду",buckets,[{key:"completed_count",label:"Выполнено",cls:"emerald"},{key:"late_count",label:"Позже подтверждённого срока",cls:"ruby"}],"count",result.period));
 host.append(ayariInsightChart("План и факт · сопоставимые дела",buckets.map(b=>({...b,paired_planned_minutes:b.paired_count?b.paired_planned_minutes:null,paired_actual_minutes:b.paired_count?b.paired_actual_minutes:null})),[{key:"paired_planned_minutes",label:"План",cls:"sapphire"},{key:"paired_actual_minutes",label:"Факт",cls:"emerald"}],"minutes",result.period));
 const categories=rows(result.categories).map(c=>[c.category==="unknown"?"Категория не подтверждена":attendantCategoryEntries().find(x=>x[0]===c.category)?.[1]||c.category,c.completed_count??0,ayariInsightValue(c.planned_minutes,"minutes"),ayariInsightValue(c.actual_minutes,"minutes"),(c.actual_known_count??0)+" / "+(c.completed_count??0)]);
 const categoryChart=e("section","ayari-chart-card ayari-category-chart");categoryChart.append(e("h4","","Распределение фактического времени"));const categoryRows=rows(result.categories),categoryMax=Math.max(1,...categoryRows.map(c=>Number(c.actual_minutes)||0));
 for(const c of categoryRows){const label=c.label||attendantCategoryEntries().find(x=>x[0]===c.category)?.[1]||"Не подтверждено",track=e("div","ayari-paired-track"),fill=e("span","ayari-paired-fill ayari-category-fill "+attendantCategoryClass(c.category));fill.style.setProperty("--paired-width",c.actual_minutes==null?"0%":Math.min(100,Number(c.actual_minutes)/categoryMax*100)+"%");track.append(fill);categoryChart.append(append(e("div","ayari-paired-row ayari-category-row"),e("span","",label),track,e("strong","",ayariInsightValue(c.actual_minutes,"minutes"))))}
 if(!categoryRows.length)categoryChart.append(e("p","fine","Нет завершённых дел за этот период."));categoryChart.append(e("p","fine","Только вручную указанное время. Неизвестные значения не учитываются в полосах и видны отдельно."));host.append(categoryChart);
 const supervisors=rows(result.supervisors).map(s=>[s.agent==="empress"?"Аурэйя":s.agent==="elder"?"Сэйра":s.agent==="younger"?"Мию":s.agent==="personal"?"Личные дела":s.agent,s.assigned_count??0,s.completed_count??0]);
 host.append(ayariInsightTable("Время по категориям",["Категория","Выполнено","План","Факт","Факт известен"],categories),ayariInsightTable("Поручения двора",["Отправитель","Поставлено","Выполнено за период"],supervisors,{empty:"Нет поручений от королевы и сестёр."}),ayariReportOverdue(result));
 const rowsTable=buckets.map(b=>[b.label||attendantDateText(b.start_date||b.date,result.period==="year"?{month:"long"}:{day:"numeric",month:"short"}),...(b.future?["Будущий период","—","—","—","—","—"]:[b.completed_count??0,ayariInsightValue(b.on_time_pct,"percent"),(b.on_time_unknown_count??0),ayariInsightValue(b.planned_minutes,"minutes"),ayariInsightValue(b.actual_minutes,"minutes"),(b.actual_known_count??0)])]);
 host.append(ayariInsightTable(result.period==="year"?"Месяцы года":"Подробные значения",["Период","Сделано","В срок","Срок неизвестен","План","Факт","Факт известен"],rowsTable));
 const tips=append(e("section","ayari-chart-card ayari-insight-tips"),e("h4","","Рекомендации Аяри"));for(const rec of rows(result.recommendations)){const item=e("article","ayari-queue-row");item.append(e("p","",rec.text||""));tips.append(item)}if(!rows(result.recommendations).length)tips.append(e("p","fine","Пока мало подтверждённых данных для полезных рекомендаций."));host.append(tips)
}
