// app/static/js/upload.js
/** Сборка комплекта в исходном порядке. Идентификатор не зависит от имени файла. */
import {api,uuid} from "./api.js";
import {$,el,file,button,fail,options} from "./ui.js";

const form=$("upload"), files=[];
let sending=false;
api("/templates").then(data=>options(form.elements.organization,data.versions)).catch(fail);
$("pick").addEventListener("click",()=>$("input").click());
$("input").addEventListener("change",e=>{add(e.target.files);e.target.value="";});
for(const event of ["dragover","dragleave","drop"]){
  $("drop").addEventListener(event,e=>{
    e.preventDefault();
    $("drop").classList.toggle("is-over",event==="dragover");
    if(event==="drop")add(e.dataTransfer.files);
  });
}
/** Валидирует весь добавляемый набор до изменения формы. */
function add(batch){
  if(sending)return;
  const list=[...batch];
  if(files.length+list.length>Number(form.dataset.count))return fail(Error("Слишком много файлов"));
  if(list.some(f=>!/\.(docx?|pdf|jpe?g|tiff?|png)$/i.test(f.name)||f.size>form.dataset.size*1048576||!f.size||f.name.length>128))return fail(Error("Проверьте размер, имя и формат файла"));
  if([...files.map(f=>f.raw),...list].reduce((n,f)=>n+f.size,0)>form.dataset.total*1048576)return fail(Error("Комплект превышает лимит"));
  files.push(...list.map(raw=>({raw,file_id:uuid(),signed:false,external_form:false})));
  render();
}
/** Переключатель ограничивает применение правил конкретного вложения. */
function flag(item,field,label){
  const input=el("input");input.type="checkbox";input.checked=item[field];
  input.addEventListener("change",()=>{item[field]=input.checked;});
  return el("label","check",input,label);
}
/** Перерисовывает имена и подписи, не очищая карточку. */
function render(){
  $("list").replaceChildren();$("flags").replaceChildren();
  files.forEach((item,i)=>{
    const remove=button("×",()=>{if(!sending){files.splice(i,1);render();}},"Убрать из комплекта");
    remove.setAttribute("aria-label","Убрать "+item.raw.name);
    const n=file(item.raw.name);
    $("list").append(el("li","file",...n.childNodes,el("span","",Math.ceil(item.raw.size/1024)+" КБ"),remove));
    $("flags").append(el("div","card__flags",item.raw.name,flag(item,"signed","Подписан"),flag(item,"external_form","Внешняя форма")));
  });
  const n=files.length;
  const plural=new Intl.PluralRules("ru").select(n);
  $("start").disabled=!n||sending;
  $("start").textContent=n?"Проверить "+n+" "+({one:"файл",few:"файла",many:"файлов"}[plural]):"Проверить файлы";
}
form.addEventListener("submit",async e=>{
  e.preventDefault();if(!files.length||sending)return;
  sending=true;$("start").disabled=true;$("start").textContent="Загружаем…";
  const card={is_court:form.elements.court.checked};
  for(const n of form.querySelectorAll("details input[name]")){
    if(n.value.trim())card[n.name]=n.name==="attachments"?n.value.split(",").map(s=>s.trim()).filter(Boolean):n.value.trim();
  }
  const body=new FormData();
  body.set("metadata",JSON.stringify({document_id:uuid(),card_revision:"1",iteration:1,initiator:"Веб",card,
    files:files.map(({raw,...f})=>({...f,name:raw.name,version_id:"1"}))}));
  for(const f of files)body.append("files",f.raw);
  body.append("template_version_id",form.elements.organization.value);
  try{
    const result=await api("/checks",body,"POST",uuid());
    location.assign("/checks/"+result.check_id);
  }catch(error){sending=false;render();fail(error);}
});
