// app/static/js/api.js
/** Общий клиент. В браузере используется только CSRF, идентификаторы работают и в LAN по HTTP. */
export const base = "/ui-api/v1";

/** UUID операции без зависимости от HTTPS-only randomUUID. */
export function uuid() {
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 15) | 64;
  b[8] = (b[8] & 63) | 128;
  return Array.from(b, (n, i) => ([4,6,8,10].includes(i) ? "-" : "") + n.toString(16).padStart(2,"0")).join("");
}

/** Повторяет сетевой сбой с тем же телом и ключом, если операция идемпотентна. */
export async function api(path, body=null, method="POST", key=null) {
  const headers = {};
  const init = {headers, cache:"no-store"};
  if (body !== null) {
    headers["X-CSRF-Token"] = document.cookie.split("; ").find(x => x.startsWith("letter_csrf="))?.split("=")[1] || "";
    if (key) headers["Idempotency-Key"]=key;
    init.method=method;
    if (body instanceof FormData) init.body=body;
    else {
      headers["Content-Type"]="application/json";
      init.body=JSON.stringify(body);
    }
  }
  let response;
  for(let n=0;n<2;n++) {
    try { response=await fetch(base+path,init); break; }
    catch (e) { if(n || !key) throw e; }
  }
  const value=await response.json().catch(()=>({}));
  if (!response.ok) {
    const error=new Error(value.message || ({403:"Изменение бланков запрещено для этой сети",413:"Превышен размер комплекта"}[response.status]) || "Сервис недоступен");
    error.status=response.status;
    throw error;
  }
  return value;
}
