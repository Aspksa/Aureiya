"use strict";

// Narrowly route an explicit owner-typed imperative, not text in messages,
// model responses, quotations, questions or hypothetical discussion.
const ayariDelegationPrefix=/^(?:поручи\s+аяри(?:\s*[,：:—–-]\s*|\s+)|аяри\s*[,：:]\s*(?:(?:добавь|запиши)(?:\s+(?:дело|задачу|поручение))?|запланируй|напомни(?:\s+мне)?|поставь\s+(?:задачу|поручение))(?:\s*[:—–-]\s*|\s+)|аяри\s*[,：:]\s*(?=(?:подготовь|проверь|составь|организуй|сделай|заполни|напиши|позвони|отправь|купи|забронируй|не забудь)(?:\s|[,.;:!?]|$)))/iu;
const ayariHypothetical=/^(?:если|например|допустим|представь|что|как|можно\s+ли|может\s+ли|какое|какую|почему|зачем|когда\s+лучше)(?:\s|[,.;:!?]|$)/iu;
function ayariDelegationBody(text,agent){
 if(!["empress","elder","younger"].includes(agent)||typeof text!=="string")return null;
 const value=text.trim(),match=value.match(ayariDelegationPrefix);
 if(!match)return null;
 const body=value.slice(match[0].length).trim();
 if(!body||/[?？]$/u.test(body)||ayariHypothetical.test(body)||/^(?:```|>|assistant:|user:)/u.test(body))return null;
 return body;
}

function syncAyariDelegationHint(){
 const sender=$("send");
 if(!sender)return;
 const local=Boolean(chatReady()&&ayariDelegationBody($("message").value,currentAgent));
 const wasLocal=sender.dataset.ayariLocal==="true";
 if(local!==wasLocal){
  sender.dataset.ayariLocal=String(local);
  if(local)sender.textContent="Поручение Аяри";
  else{
   const arrow=e("span","","↑");arrow.setAttribute("aria-hidden","true");
   sender.replaceChildren(document.createTextNode("Отправить "),arrow);
  }
 }
 if(local){
  $("send-note").textContent="Локальное поручение · без Cloud.ru";
  $("send-note").classList.remove("paid-note");
  sender.disabled=busy||!chatReady();
 }
}

function tryAyariDelegation(text,agent){
 if(!ayariDelegationBody(text,agent))return false;
 // This branch is local irrespective of Cloud model, memory or council choice.
 void openAyariDelegation(text,agent);
 return true;
}

async function openAyariDelegation(original,agent){
 const host=modal("Новое поручение Аяри"),version=modalVersion;
 host.append(e("p","field-hint","Разбираю команду на этом компьютере…"));
 try{
  const proposal=await api("/api/ayari/delegation/preview",{agent,text:original,offset_minutes:600});
  if(modalVersion!==version||currentAgent!==agent)return;
  host.replaceChildren();
  if(!proposal.matched){
   host.append(e("p","field-hint","Это не однозначная команда. Измени формулировку; ничего не отправлено."),
     append(e("div","form-actions"),button("Закрыть",closeModal,"secondary")));
   return;
  }
  const title=input("text",proposal.title),note=textarea(proposal.note||"","Описание",4);
  const day=input("date",proposal.date||""),clock=input("time",proposal.time||"");
  title.required=true;title.maxLength=200;note.maxLength=2000;
  day.min="1900-01-01";day.max="2200-12-31";clock.step=60;
  const priority=select([["low","Низкий"],["normal","Обычный"],["high","Высокий"]],proposal.priority||"normal"),calendarGroup=select(ayariCalendarGroups,"personal");calendarGroup.setAttribute("aria-label","Календарь");
  const form=e("form");
  form.append(
    e("p","field-hint","От "+role(agent).name+" → Аяри. Это запись в локальном календаре, не вызов модели. Проверь и при необходимости измени поля."),
    field("Название поручения",title),field("Описание задачи",note),
    append(e("div","attendant-form-date"),field("Дата · Владивосток",day),field("Время · UTC+10",clock)),
    e("p","field-hint","Дата без времени — поручение на весь день. Пустая дата и время — без срока."),
    field("Календарь",calendarGroup),field("Приоритет",priority)
  );
  if(proposal.warning)form.append(e("p","field-hint",proposal.warning));
  const submit=formFooter(form,"Поручить Аяри"),message=e("p","field-hint");form.append(message);host.append(form);
  let committed=false;
  form.addEventListener("submit",async evt=>{
   evt.preventDefault();if(committed||submit.disabled)return;
   message.textContent="";
   if(currentAgent!==agent){message.textContent="Вернись в исходную беседу, чтобы оформить поручение.";return}
   if(clock.value&&!day.value){message.textContent="Для точного времени выбери дату.";return}
   if(!title.value.trim()){message.textContent="Укажи название поручения.";return}
   const exactTime=Boolean(day.value&&clock.value);
   const payload={agent,action:"task_assign",title:title.value.trim(),note:note.value.trim(),
      due_at:exactTime?new Date(day.value+"T"+clock.value+":00+10:00").toISOString():"",
      all_day_date:day.value&&!clock.value?day.value:null,calendar_group:calendarGroup.value,priority:priority.value,assignment_key:proposal.assignment_key};
   submit.disabled=true;
   try{
    const result=await api("/api/tools/action",payload);
    if(!result||!Number.isInteger(result.id)||result.assigned_by!==agent)
     throw Error("Сохранение не подтверждено. Проверь поручения; повтор с тем же идентификатором безопасен.");
    committed=true;
    // The local task's durable supervisor record is authoritative. Do not
    // manufacture an assistant message or mark work as completed.
    attendantCalendarCache.clear();
    attendantPlannerResult=null;attendantPlannerResultKey="";
    attendantPlannerRequestVersion++;attendantPlannerInflight.clear();
    clearSentDraft({agent,question:original});
    if(modalVersion===version)closeModal();
    if(currentAgent===agent){try{await refresh()}catch{}}
    syncComposer();
    status("Поручение передано Аяри: "+(result.title||title.value.trim())+". Сохранено локально.");
   }catch(err){
    message.textContent=(err?.message||"Не удалось подтвердить сохранение.")+" Повтор использует тот же идентификатор поручения.";
    message.style.color="#f2a4a4";
   }finally{if(!committed)submit.disabled=false}
  });
 }catch(err){
  if(modalVersion!==version)return;
  host.replaceChildren(e("p","field-hint",err?.message||"Не удалось разобрать поручение. Ничего не отправлено."),
    append(e("div","form-actions"),button("Закрыть",closeModal,"secondary")));
 }
}
