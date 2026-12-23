// app/static/js/templates.js
/** Рабочий каталог и журнал редакций с явным подтверждением активации. */
import {base,api} from "./api.js";
import {$,el,link,file,badge,button,stamp,fail,icon} from "./ui.js";
const dialog=$("dialog"),form=$("version");
let data,active,editing;
const label={body:"Основной текст",executor:"Исполнитель",greeting:"Обращение",page:"Страница",signature:"Подпись",number:"Номер",note:"Примечания"};
const keys={font:"Гарнитура",size:"Кегль",align:"Выравнивание",b:"Полужирный",i:"Курсив",u:"Подчёркивание",left:"Слева",first:"Первая строка",line:"Интервал",margins:"Поля",start:"Начало абзаца"};
/** Переводит измеренные свойства в представление сотрудника. */
function fmt(k,v){
  if(v===null)return "Требует решения";
  if(k==="first"||k==="left")return (v*2.54/1440).toLocaleString("ru",{maximumFractionDigits:2})+" см";
  if(k==="start")return v.map(n=>fmt("left",n)).join(" + ");
  if(k==="line")return String(v/240);
  if(k==="margins")return v.join(" / ")+" мм";
  if(k==="size")return v+" пт";
  return ({center:"По центру",left:"Слева",both:"По ширине",true:"Да",false:"Нет"})[v]??String(v);
}
/** Перечитывает каталог с сохранением выбранного варианта. */
async function reload(id){
  data=await api("/templates");
  const first=data.versions[0];
  active=data.versions.find(v=>v.id===id)||data.versions.find(v=>v.active&&v.code===first?.code)||first;
  render();
}
/** Отображает одну строку на организацию. */
function list(){
  $("orgs").replaceChildren();
  const query=$("search").value.toLowerCase();
  const names=new Set();
  for(const v of data.versions){
    if(names.has(v.code)||![v.name,v.code].some(x=>x.toLowerCase().includes(query)))continue;
    names.add(v.code);
    const b=button(v.name+(v.training?" · учебный":""),()=>{active=data.versions.find(x=>x.active&&x.code===v.code)||v;render();});
    if(active.code===v.code)b.setAttribute("aria-current","true");
    $("orgs").append(b);
  }
  if(!names.size)$("orgs").append("Нет эталонов");
}
/** Любое изменение проверяется сервером по ревизии бланка. */
async function change(v,extra={}){
  if(!confirm("Записать решение в журнал? Завершённые проверки сохранят прежние правила."))return;
  await api("/templates/versions/"+v.id+"/activate",{revision:v.revision,...extra});
  await reload(v.id);
}
/** Показывает версию, конфликтующие правила и журнал. */
function render(){
  list();
  const box=$("detail"),v=active;
  if(!v){box.textContent="Нет эталонов";return;}
  const all=data.versions.filter(x=>x.code===v.code);
  const heading=el("div","catalog__title",el("h2","",v.name),badge(v.active?"Действующий":v.draft?"Черновик":"Вариант",v.active?"full":"partial"));
  const dl=link(file(v.filename),base+"/templates/versions/"+v.id+"/download","catalog__download");
  dl.append(icon("download"));dl.title="Скачать оригинал этой редакции";
  const rules=el("dl","rules");
  const get=(s,k)=>v.rules.find(r=>r.scope===s&&r.key===k&&r.status==="confirmed")?.expected;
  for(const s of ["body","executor"]){
    if(get(s,"font"))rules.append(el("dt","",label[s]),el("dd","",get(s,"font")+", "+(get(s,"size")?fmt("size",get(s,"size")):"кегль на сверке")));
  }
  const greet=get("greeting","align");
  if(greet)rules.append(el("dt","","Обращение"),el("dd","",fmt("align",greet)+(get("greeting","b")?", полужирное":", обычное")));
  if(get("body","left")!=null)rules.append(el("dt","","Начало абзаца"),el("dd","",fmt("left",get("body","left")+get("body","first"))));
  if(get("body","align"))rules.append(el("dt","","Выравнивание"),el("dd","",fmt("align",get("body","align"))));
  const history=el("div","versions");history.hidden=true;
  const open=button("История версий",async()=>{
    history.hidden=!history.hidden;
    if(history.hidden)return;
    history.replaceChildren();
    all.forEach((x,i)=>{
      const b=button("Версия "+(i+1)+" · "+stamp(x.created)+(x.active?" · Действующий":x.draft?" · Черновик":""),()=>{active=x;render();});
      if(x.id===v.id)b.setAttribute("aria-current","true");
      history.append(b);
    });
    const details=await api("/templates/"+v.template_id+"/versions");
    details.events.forEach(e=>history.append(el("small","",stamp(e.created)+" · "+e.action)));
  },"Открыть все варианты и журнал","link");
  const actions=el("div","actions",button("⟳   Обновить бланк",()=>upload(v),"Загрузить новую редакцию без изменения истории","button"),open);
  if(!v.active&&v.rules.length)actions.append(button("Активировать",()=>change(v),"Использовать в следующих проверках"));
  const extra=el("details","catalog__extra",el("summary","","Все правила и источники"));
  v.rules.forEach((r,index)=>{
    const p=el("p","",label[r.scope]+" · "+keys[r.key]+" · "+fmt(r.key,r.expected)+" · "+r.source);
    if(r.status==="disputed"){
      extra.open=true;
      p.append(el("br"),"Уточнить значение ");
      r.variants.forEach((x,choice)=>p.append(button(fmt(r.key,x),()=>change(v,{index,choice}),"Создать отдельную редакцию правила")));
    }
    extra.append(p);
  });
  box.replaceChildren(heading,el("p","","Версия "+(all.indexOf(v)+1)+" от "+stamp(v.created).split(" ")[0]+(v.training?" · Учебный профиль":"")),dl,el("h3","","Правила оформления"),rules,actions,history,extra);
  if(!v.rules.length)box.append(el("p","","Нет подтверждённых правил. Требуется сопоставление с профилем."));
}
/** Новые DOCX проходят проверку перед активацией. */
function upload(v){
  editing=v;
  form.reset();$("message").textContent="";
  form.elements.profile.replaceChildren(new Option("Определить автоматически",""),...data.profiles.map(p=>new Option(p,p)));
  for(const k of ["code","name"]){form.elements[k].value=v?.[k]||"";form.elements[k].readOnly=!!v;}
  dialog.showModal();
}
form.addEventListener("submit",async e=>{
  e.preventDefault();const submit=e.submitter;submit.disabled=true;
  try{
    const r=await api("/templates"+(editing?"/"+editing.template_id+"/versions":""),new FormData(form));
    dialog.close();await reload(r.id);
    if(!r.new)fail(Error("Такая версия уже была загружена"));
  }catch(e){$("message").textContent=e.message;}finally{submit.disabled=false;}
});
$("new").addEventListener("click",()=>upload(null));
$("close").addEventListener("click",()=>dialog.close());
$("search").addEventListener("input",list);
reload().catch(fail);
