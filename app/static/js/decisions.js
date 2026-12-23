// app/static/js/decisions.js
/** Чистые преобразования состояния выбора. Идентификаторы принадлежат конкретной проверке. */
export const choices=()=>({accepted:[],rejected:[],deleted:[]});
/** Включает только доступные и выбранные замечания из всех файлов. */
export function payload(c){
  const files=c.files.map(({file_id,version_id,signed})=>({file_id,version_id,signed}));
  const body={revision:c.revision,actor:"Веб",card_revision:c.card_revision,files,...choices()};
  for(const f of c.files){
    for(const i of f.issues){
      if(i.decision==="deleted")body.deleted.push(i.issue_id);
      else if(i.can_apply && i.selected)body.accepted.push(i.issue_id);
      else if(i.decision==="rejected")body.rejected.push(i.issue_id);
    }
  }
  if(c.state==="partial")body.retry_file_ids=c.files.filter(f=>f.result_state==="failed").map(f=>f.file_id);
  return body;
}
/** Не даёт запоздалому рендеру перезаписать выбранный файл или вид. */
export function current(request,actual){
  return ["sequence","revision","side","index"].every(k=>request[k]===actual[k]);
}
