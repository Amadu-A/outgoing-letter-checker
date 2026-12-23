// tests/ui.test.mjs
/** Проверка полезной нагрузки UI и отбрасывания запоздавших ответов. */
import test from "node:test";
import {webcrypto} from "node:crypto";
import assert from "node:assert/strict";
import {payload,current} from "../app/static/js/decisions.js";
import {uuid} from "../app/static/js/api.js";
if(!globalThis.crypto)globalThis.crypto=webcrypto;
test("Окончательный выбор по комплекту",()=>{
  const data=payload({revision:2,files:[{file_id:"a",issues:[
    {issue_id:"1",selected:true,can_apply:true},{issue_id:"2",selected:true,can_apply:false},
    {issue_id:"3",decision:"deleted"}]},{file_id:"b",issues:[{issue_id:"4",decision:"rejected"}]}]});
  assert.deepEqual(data.accepted,["1"]);assert.deepEqual(data.deleted,["3"]);assert.deepEqual(data.rejected,["4"]);
  assert.equal(data.files.length,2);
});
test("Предыдущий рендер не подменяет новый",()=>{
 const a={sequence:3,revision:7,side:"before",index:2};
 assert.ok(current(a,a));
 for(const k of Object.keys(a))assert.ok(!current(a,{...a,[k]:0}));
});
test("Уникальные UUID работают по HTTP",()=>{
 assert.match(uuid(),/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/);
 assert.notEqual(uuid(),uuid());
});
