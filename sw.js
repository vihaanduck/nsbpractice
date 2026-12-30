const cacheName='nsb-joint-v1';
const root=new URL('./',self.location.href);
const files=['index.html','icon-192.png','icon-512.png','manifest.webmanifest'].map(k=>new URL(k,root).href);
self.addEventListener('install',e=>e.waitUntil((async()=>{
 const cache=await caches.open(cacheName);
 await cache.addAll(files.map(url=>new Request(url,{cache:'reload'})));
 await self.skipWaiting();
})()));
self.addEventListener('activate',e=>e.waitUntil((async()=>{
 for(const key of await caches.keys())if(key.startsWith('nsb-practice-')&&key!==cacheName)await caches.delete(key);
 await self.clients.claim();
})()));
self.addEventListener('fetch',e=>{
 if(e.request.method!=='GET')return;
 const u=new URL(e.request.url);
 u.search='';u.hash='';
 if(u.href===root.href)u.pathname+='index.html';
 if(!files.includes(u.href))return;
 e.respondWith((async()=>{
  const cache=await caches.open(cacheName);
  try{
   const response=await fetch(e.request);
   if(response.ok){const copy=response.clone();cache.put(u.href,copy).catch(()=>{});return response}
   return await cache.match(u.href)||response;
  }catch{return await cache.match(u.href)||Response.error()}
 })());
});
