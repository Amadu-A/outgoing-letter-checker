// app/static/js/history.js
/** Фильтры и переход к исходной попытке. Устаревший ответ поиска отбрасывается. */
import {api} from "./api.js";
import {$,el,link,file,badge,coverage,states,button,stamp,fail} from "./ui.js";
const form=$("filters");
let version=0,timer;
api("/templates").then(data=>{
  for(const [code,name] of new Map(data.versions.map(v=>[v.code,v.name])))form.elements.org.add(new Option(name,code));
}).catch(fail);
form.addEventListener("submit",e=>{e.preventDefault();load(1);});
form.addEventListener("input",()=>{clearTimeout(timer);version++;timer=setTimeout(()=>load(1),200);});
/** Сводный статус учитывает каждый файл, включая нераспознанные. */
function row(c){
  const fs=c.files,org=fs[0].org||"—";
  const state=fs.every(f=>f.coverage==="full")?"full":fs.every(f=>f.coverage==="failed")?"failed":"partial";
  const label=["reviewed","completed"].includes(c.state)?coverage[state]:states[c.state];
  const a=link(file(fs[0].name),"/checks/"+c.check_id);
  const count=fs.reduce((n,f)=>n+f.count,0);
  const values=[stamp(c.created_at),a,org,badge(label,state),String(count),"›"];
  const tr=el("tr","",...values.map(v=>el("td","",v)));
  if(c.expired)tr.children[1].append(el("small","","Срок хранения файла истёк"));
  tr.addEventListener("click",e=>{if(!e.target.closest("a"))location.assign(a.href);});
  return tr;
}
/** Пагинация не запускает обработку заново. */
async function load(page){
  const seq=++version;
  const p=new URLSearchParams({page,code:form.elements.org.value,query:form.elements.query.value,days:form.elements.days.value});
  try{
    const data=await api("/checks?"+p);
    if(seq!==version)return;
    $("rows").replaceChildren(...data.map(row));$("empty").hidden=!!data.length;
    const max=Math.ceil((data[0]?.total||0)/10);
    $("pages").replaceChildren();
    if(max<2)return;
    for(const n of ["‹",...Array.from({length:Math.min(5,max)},(_,i)=>Math.min(Math.max(1,page-2),Math.max(1,max-4))+i),"›"]){
      const target=n==="‹"?page-1:n==="›"?page+1:n;
      const b=button(String(n),()=>load(target),"Страница "+target);
      if(n===page)b.setAttribute("aria-current","page");
      b.disabled=target<1||target>max;
      $("pages").append(b);
    }
  }catch(e){fail(e);}
}
load(1);
