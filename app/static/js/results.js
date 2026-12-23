// app/static/js/results.js
/** Комплект и действия сотрудника. Пересчёт и сохранение всегда подтверждает сервер. */
import {api,base,uuid} from "./api.js";
import {$,el,link,file,badge,coverage,states,button,stamp,fail,icon,options} from "./ui.js";
import {choices,payload} from "./decisions.js";
import {focusIssue,show} from "./preview.js";

const path="/checks/"+$("cid").dataset.cid;
const state={check:null,side:"after",index:0};
let versions=[],timer,seq=0,busy=false;
const actions={accepted:"Принять",rejected:"Отклонить",deleted:"Удалить",undecided:"Без решения"};
const effects={accepted:"Включить исправление в копию",rejected:"Вернуть исходный фрагмент и оставить карточку",deleted:"Вернуть исходный фрагмент и убрать замечание из списка. Запись останется в журнале"};

/** Блокирует повторное сохранение и не допускает сохранение при пересчёте. */
function controls(){
  const c=state.check;
  const frozen=!!(busy||c.successor||c.expired||c.state!=="reviewed");
  const count=payload(c).accepted.length;
  $("save").textContent=c.state==="partial"?"Повторить сохранение":c.state==="completed"?"Проверка завершена":"Сохранить правки ("+count+")";
  $("save").disabled=!!(busy||c.preview_pending||c.preview_error||c.successor||c.expired||!["reviewed","partial"].includes(c.state));
  $("save").title=count?"Сформировать отдельные проверенные копии":"Завершить проверку без создания файлов";
  $("template").disabled=frozen||!!c.files[state.index].external_form;
  $("wait").hidden=!(c.preview_pending||c.preview_error||c.successor||c.expired);
  $("wait").textContent=c.expired?"Срок хранения файла истёк":c.successor?"Предыдущая итерация":c.preview_error||"Обновляем предпросмотр…";
  for(const b of document.querySelectorAll("[data-action]"))b.disabled=frozen;
}
/** Диспетчер изменений исключает гонку со старым GET, конфликт обновляет экран. */
async function change(action){
  if(busy)return;
  busy=true;seq++;clearTimeout(timer);controls();
  try{await action();}
  catch(e){fail(e);}
  finally{busy=false;await refresh();}
}
/** Сервер фиксирует решение до перерисовки карточки, даже если изменён другой файл. */
function decide(item,action){
  const diff=choices();diff[action].push(item.issue_id);
  return change(()=>api(path+"/decisions",{revision:state.check.revision,...diff},"PATCH"));
}
/** Собирает карточку так, чтобы ручное замечание нельзя было автоматически принять. */
function issueCard(item){
  const n=el("article","panel issue issue--"+(item.can_apply?item.kind:"manual"),el("h3","",item.title));
  n.dataset.issue=item.issue_id;n.tabIndex=0;
  if(item.kind==="text"){
    n.append(el("p","",el("del","",item.fragment),"  →  ",el("ins","",item.suggestion||"Убрать")));
  }else{
    if(item.fragment.trim())n.append(el("p","","«"+item.fragment.trim()+"»"));
    n.append(el("p",item.kind==="formatting"?"issue__detail":"",item.suggestion));
  }
  if(item.reason&&item.reason!==item.suggestion)n.append(el("small","",item.reason));
  const row=el("div","actions");
  if(!item.can_apply)row.append(badge("Проверить вручную","manual"));
  for(const action of item.can_apply?["accepted","rejected","deleted"]:["deleted"]){
    const active=action==="accepted"?item.selected:item.decision===action;
    const b=button(active?(action==="accepted"?"Принято":"Отклонено"):actions[action],()=>decide(item,action),effects[action],active?"is-"+action:"");
    b.prepend(icon({accepted:"accept",rejected:"reject",deleted:"remove"}[action]));
    b.dataset.action=action;
    if(action!=="deleted")b.setAttribute("aria-pressed",active);
    row.append(b);
  }
  if(state.check.state==="reviewed"&&!state.check.successor&&!state.check.expired)n.append(row);
  else n.append(el("small","",item.applied?"Применено":actions[item.decision]));
  n.addEventListener("mouseenter",()=>focusIssue(item.issue_id,false,false));
  n.addEventListener("focus",()=>focusIssue(item.issue_id,false,false));
  n.addEventListener("click",e=>{if(!e.target.closest("button"))focusIssue(item.issue_id);});
  n.addEventListener("keydown",e=>{if(e.key==="Enter"&&e.target===n)focusIssue(item.issue_id);});
  return n;
}
/** Показывает сводку без повторного анализа, включая удалённые замечания. */
async function summary(){
  if(!$("summary").open)return;
  const {check:c,iterations,log}=await api(path+"/summary");
  const box=$("log");
  box.replaceChildren(el("p","","Документ "+c.document_id+" · Итерация "+c.iteration+" · "+c.initiator));
  for(const f of c.files){
    const v=versions.find(v=>v.id===f.template_version_id);
    const active=versions.find(v=>v.code===f.template_code&&v.active);
    box.append(el("h3","",f.name+" · "+f.version_id),el("p","",coverage[f.coverage]+" · "+(f.basis||"")));
    if(f.reason)box.append(el("p","",f.reason));
    if(v)box.append(el("p","","Использован "+v.name+" · "+v.id.slice(0,8)+" · Правила "+f.rule_id.slice(0,8)+" · Действующий "+(active?.id.slice(0,8)||"не выбран")));
    if(f.operations)box.append(el("p","",[f.operations.proof,"Текст "+(coverage[f.operations.text]||"—"),"Оформление "+(f.operations.formatting||"—"),f.operations.ocr?"OCR":"",...(f.matched||[])].filter(Boolean).join(" · ")));
    for(const i of f.issues)box.append(el("p","",i.title+" · "+actions[i.decision]+" · "+i.suggestion));
  }
  box.append(el("h3","","Итерации"));
  for(const it of iterations)box.append(link("№ "+it.iteration+" · "+stamp(it.created_at),"/checks/"+it.check_id));
  box.append(el("h3","","Журнал"));
  for(const event of log){
    const d=event.detail;
    box.append(el("p","",stamp(event.created)+" · "+d.action+" · "+(d.detail.actor||"Сервис")+" · "+Object.values(d.detail.changes||{}).map(x=>actions[x]).join(", ")));
  }
}
/** Сохраняет независимый выбор и позицию внутри комплекта. */
function render(reset=false){
  const c=state.check,f=c.files[state.index];
  $("file").replaceChildren(file(f.name));$("file").title=coverage[f.coverage]+" · "+(f.reason||"");
  $("menu").replaceChildren();
  c.files.forEach((v,index)=>{
    const b=button(file(v.name),()=>{state.index=index;toggle(false);render(true);},v.reason);
    if(index===state.index)b.setAttribute("aria-current","true");
    b.append(badge(coverage[v.coverage]+" · "+v.issues.filter(i=>i.decision!=="deleted").length,v.coverage));
    if(v.reason)b.append(el("small","",v.reason));
    $("menu").append(b);
  });
  const selector=$("template");
  selector.replaceChildren(new Option("Определить автоматически",""));
  options(selector,versions);
  selector.value=f.template_version_id||"";
  selector.title=[f.org,f.basis].filter(Boolean).join(" · ")||"Выбор бланка";
  $("auto").textContent=f.explicit?"Шаблон":f.basis?.startsWith("Привязка")?"Шаблон · 1С":"Шаблон · авто";
  const visible=f.issues.filter(i=>i.decision!=="deleted");
  const priority=i=>!i.can_apply?2:i.kind==="text"?0:1;
  visible.sort((a,b)=>priority(a)-priority(b));
  $("count").textContent="Замечания · "+visible.length;
  $("issues").replaceChildren(...visible.map(issueCard));
  if(!visible.length)$("issues").append(el("p","",f.coverage==="failed"?f.reason:"Нет замечаний"));
  if(f.reason)$("issues").append(el("p","summary",coverage[f.coverage]+" · "+f.reason));
  $("downloads").replaceChildren();
  for(const result of c.files){
    if(result.result_state==="ready")$("downloads").append(link("Скачать · "+result.name,base+path+"/files/"+result.file_id+"/result","download"));
    if(result.result_error)$("downloads").append(el("p","",result.name+" · "+result.result_error));
  }
  controls();
  show(state,reset).catch(fail);
  summary().catch(fail);
}
/** Опрос останавливается в терминальных состояниях и возобновляется при возвращении во вкладку. */
async function refresh(){
  const order=++seq;clearTimeout(timer);
  try{
    const c=await api(path);
    if(order!==seq)return;
    const prior=state.check;state.check=c;
    const waiting=["queued","running","applying"].includes(c.state);
    const progress=waiting||["cancelled","failed"].includes(c.state);
    $("progress").hidden=!progress;$("review").hidden=progress;
    $("save").hidden=progress;
    $("cancel").hidden=!["queued","running"].includes(c.state);
    if(progress){
      $("state").textContent=c.reason||states[c.state];
      document.querySelector("progress").value=c.progress;
      $("steps").replaceChildren(...c.files.map(f=>el("li","",file(f.name),badge(coverage[f.coverage],f.coverage),f.reason||"")));
    }else if(!prior||prior.revision!==c.revision||prior.preview_pending!==c.preview_pending||prior.state!==c.state||prior.expired!==c.expired||!busy&&!waiting&&!c.preview_pending)render();
    else controls();
    if(waiting||c.preview_pending)timer=setTimeout(refresh,1000);
  }catch(e){fail(e);if(e.status!==404)timer=setTimeout(refresh,3000);}
}
/** Управление доступным меню файлов. */
function toggle(open){
  $("menu").hidden=!open;$("file").setAttribute("aria-expanded",String(open));
}
$("file").addEventListener("click",()=>toggle($("menu").hidden));
document.addEventListener("click",e=>{if(!e.target.closest("[data-file],[data-menu]"))toggle(false);});
document.addEventListener("keydown",e=>{if(e.key==="Escape")toggle(false);});
$("summary").addEventListener("toggle",()=>summary().catch(fail));
$("cancel").addEventListener("click",()=>change(()=>api(path+"/cancel",{})));
$("save").addEventListener("click",()=>{
  const body=payload(state.check);
  if(confirm(body.accepted.length?"Сохранить выбранные правки в отдельных копиях?":"Завершить без создания исправленных файлов?"))change(()=>api(path+"/apply",body,"POST",uuid()));
});
$("template").addEventListener("change",e=>{
  const c=state.check,f=c.files[state.index],vid=e.target.value;
  const manual=c.files.some(x=>x.issues.some(i=>i.decision!=="undecided"));
  e.target.value=f.template_version_id||"";
  if(confirm("Пересчитать комплект от исходников? "+(manual?"Ручные решения останутся в прежней итерации. ":"")+"Данные карточки сохранятся.")){
    change(async()=>{const r=await api(path+"/template",{file_id:f.file_id,template_version_id:vid,revision:c.revision});location.assign("/checks/"+r.check_id);});
  }
});
for(const b of document.querySelectorAll("[data-side]")){
  b.addEventListener("click",()=>{
    if(state.side===b.dataset.side)return;
    state.side=b.dataset.side;
    for(const n of document.querySelectorAll("[data-side]"))n.setAttribute("aria-pressed",String(n===b));
    render();
  });
}
document.addEventListener("visibilitychange",()=>{if(!document.hidden&&!busy)refresh();});
api("/templates").then(data=>{versions=data.versions;return refresh();}).catch(fail);
