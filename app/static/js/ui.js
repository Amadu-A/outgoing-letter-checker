// app/static/js/ui.js
/** Доступные элементы и подписи. Текст файлов и ответов никогда не интерпретируется как HTML. */
export const $=hook=>document.querySelector("[data-"+hook+"]");
export const coverage={full:"Проверено полностью",partial:"Проверено частично",failed:"Не удалось проверить",pending:"В очереди"};
export const states={queued:"В очереди",running:"Проверяем документы",applying:"Сохраняем правки",cancelled:"Проверка отменена",failed:"Не удалось проверить",partial:"Часть файлов не сохранена",completed:"Правки рассмотрены",reviewed:"Проверка завершена"};

/** Безопасная фабрика DOM. */
export function el(tag,cls="",...children){
  const n=document.createElement(tag);
  if(cls)n.className=cls;
  n.append(...children);
  return n;
}
/** Пояснение к действию и последовательная обработка ошибок. */
export function button(text,action,hint="",cls=""){
  const b=el("button",cls,text);
  b.type="button";
  if(hint)b.title=hint;
  b.addEventListener("click",event=>Promise.resolve().then(()=>action(event)).catch(fail));
  return b;
}
/** Навигация с заданным приложением адресом. */
export function link(text,href,cls=""){
  const a=el("a",cls,text); a.href=href;return a;
}
/** Векторные знаки действий без внешних ресурсов. */
export function icon(name){
  const paths={remove:"M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7",accept:"M3 13l6 6L21 5",reject:"M5 5l14 14M5 19L19 5",download:"M12 2v13M6 9l6 6 6-6M3 15v6h18v-6"};
  const n=document.createElementNS("http://www.w3.org/2000/svg","svg");
  const path=document.createElementNS(n.namespaceURI,"path");
  n.setAttribute("viewBox","0 0 24 24");n.setAttribute("aria-hidden","true");
  path.setAttribute("d",paths[name]);n.append(path);return n;
}
/** Имя файла и распознаваемая метка формата. */
export function file(name){
  const tag=name.split(".").pop().toLowerCase();
  const kind=tag.startsWith("doc")?"word":tag==="pdf"?"pdf":"scan";
  const n=el("span","file",el("b","file__icon file__icon--"+kind,kind==="word"?"W":tag.toUpperCase()),el("span","file__name",name));
  n.title=name;
  return n;
}
/** Краткая дата в местном времени клиента. */
export function stamp(iso){
  return new Date(iso).toLocaleString("ru-RU",{year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit"}).replace(",","");
}
/** Обозначение статуса не зависит от цвета. */
export function badge(text,state){return el("span","badge badge--"+state,text);}
/** Варианты без дублей, учебные редакции явно отмечены. */
export function options(select,versions){
  const usable=versions.filter(v=>!v.draft);
  for(const v of usable){
    const same=usable.filter(x=>x.code===v.code);
    const label=v.name+(same.length>1?" · v"+(same.indexOf(v)+1):"")+(v.training?" · учебный":"");
    select.add(new Option(label,v.id));
  }
}
let timer;
/** Показывает серверный отказ без вывода секретов. */
export function fail(error){
  clearTimeout(timer);
  $("error").hidden=false;
  $("error").textContent=error.message||"Не удалось выполнить действие";
  timer=setTimeout(()=>$("error").hidden=true,7500);
}
