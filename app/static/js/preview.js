// app/static/js/preview.js
/** Печатные листы с отдельным доступным слоем привязок. В DOCX подсветка не попадает. */
import {api,base} from "./api.js";
import {$,el,button} from "./ui.js";
import {current} from "./decisions.js";

let sequence=0,zoom=100,restoreTop=0;
const view=$("doc");
/** Сохраняет доли листа при изменении масштаба. */
function changeZoom(delta){
  const next=Math.min(220,Math.max(50,zoom+delta));
  const top=view.scrollTop;
  view.style.setProperty("--zoom",next+"%");
  $("zoom").value=next+"%";
  $("less").disabled=next===50;$("more").disabled=next===220;
  view.scrollTop=top*next/zoom;zoom=next;
}
$("less").addEventListener("click",()=>changeZoom(-10));
$("more").addEventListener("click",()=>changeZoom(10));
/** Выбор с клавиатуры или мышью прокручивает вторую панель к соответствующему фрагменту. */
export function focusIssue(id,fromMarker=false,scroll=true){
  for(const n of document.querySelectorAll("[data-issue]"))n.classList.toggle("is-current",n.dataset.issue===id);
  if(!scroll)return;
  const target=document.querySelector((fromMarker?"article":"button")+'[data-issue="'+CSS.escape(id)+'"]');
  target?.scrollIntoView({block:"center",inline:"nearest",behavior:"smooth"});
}
/** Размещает изменения оформления на полях. Для текста берёт только точный диапазон. */
function mark(sheet,item,location,side,lanes){
  const format=item.kind==="formatting";
  const color=format?"line":!item.can_apply?"manual":side==="before"||!item.selected?"before":"after";
  const boxes=location.rectangles;
  const places=format?[[0,boxes[0][1],0,Math.max(...boxes.map(r=>r[1]+r[3]))-boxes[0][1]]]:boxes;
  for(const [x,y,w,h] of places){
    const b=button("",()=>focusIssue(item.issue_id,true),item.title+" · "+item.suggestion,"mark mark--"+color);
    b.setAttribute("aria-label",b.title);
    b.dataset.issue=item.issue_id;
    b.style.top=100*y+"%";b.style.height=100*h+"%";
    if(!format){b.style.left=100*x+"%";b.style.width=100*w+"%";}
    else {
      const key=location.page+":"+Math.round(y*1000);
      const lane=lanes.get(key)||0;
      lanes.set(key,lane+1);
      b.style.left="calc(3.8% + "+lane*8+"px)";
      b.style.setProperty("--block-width",Math.round(sheet.offsetWidth*.88)+"px");
    }
    b.addEventListener("mouseenter",()=>focusIssue(item.issue_id,true,false));
    b.addEventListener("focus",()=>focusIssue(item.issue_id,true,false));
    sheet.append(b);
  }
}
/** Отображает только актуальный снимок. Исходная карта никогда не используется вместо пересчитанной. */
export async function show(state,reset=false){
  const {check:c,index,side}=state;
  const f=c.files[index];
  const request={sequence:++sequence,revision:c.revision,side,index};
  if(reset){view.replaceChildren();view.scrollTop=0;restoreTop=0;}
  if(c.expired||f.coverage==="failed"&&!f.pages){
    view.replaceChildren(el("p","panel progress",c.expired?"Срок хранения файла истёк":f.reason));return;
  }
  if(side==="after"&&(c.preview_pending||c.preview_error)){
    if(view.querySelector(".sheet"))restoreTop=view.scrollTop;
    view.replaceChildren(el("p","panel progress",c.preview_error||"Обновляем предпросмотр…"));
    return;
  }
  const path="/checks/"+c.check_id+"/files/"+f.file_id+"/preview?side="+side+"&revision="+c.revision;
  let info;
  try{info=await api(path);}
  catch(e){if(request.sequence===sequence&&e.status!==409)view.replaceChildren(el("p","panel progress",e.message));return;}
  if(!current(request,{sequence,revision:state.check.revision,side:state.side,index:state.index}))return;
  const old=view.querySelector(".sheet")?view.scrollTop:restoreTop;
  restoreTop=0;
  const pages=info.pages.map((p,i)=>{
    const image=el("img");
    image.alt="Страница "+(i+1)+" из "+info.pages.length;
    image.width=p.width;image.height=p.height;image.loading=i?"lazy":"eager";
    image.src=base+path+"&page="+(i+1);
    return el("div","sheet",image);
  });
  view.replaceChildren(...pages);view.scrollTop=old;
  const lanes=new Map();
  for(const item of f.issues){
    if(item.decision==="deleted")continue;
    const loc=info.locations[item.issue_id];
    if(loc?.rectangles?.length)mark(pages[loc.page-1],item,loc,side,lanes);
    else{
      const card=document.querySelector('article[data-issue="'+CSS.escape(item.issue_id)+'"]');
      if(card&&!card.querySelector("[data-no-map]")){
        const note=el("small","",item.location.description+" · без точной привязки");
        note.dataset.noMap="";card.append(note);
      }
    }
  }
}
