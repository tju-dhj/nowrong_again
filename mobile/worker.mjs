// The host must enforce owner-only access before dispatch. Worker secrets stay server-side.
const enc=new TextEncoder(), idRe=/^[a-f0-9]{32}$/;
const pause=ms=>new Promise(r=>setTimeout(r,ms));
const id=()=>crypto.randomUUID().replaceAll('-','');
const common={'Cache-Control':'no-store','Referrer-Policy':'no-referrer','X-Content-Type-Options':'nosniff',
  'Cross-Origin-Resource-Policy':'same-origin','X-Frame-Options':'DENY',
  'Content-Security-Policy':"default-src 'self'; script-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; font-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'; connect-src 'self'"};
function reply(data,code=200,headers={}){
  return new Response(data,{status:code,headers:{...common,...headers}})
}
const json=(o,code=200,extra={})=>reply(JSON.stringify(o),code,{'Content-Type':'application/json; charset=utf-8',...extra});
const error=(msg,code=400)=>json({error:msg},code);
const offline='电脑暂未连接。请在配对电脑上打开学情诊断系统，确保电脑联网后刷新。';
const authorized=async (r,env)=>{
  const token=r.headers.get('X-Study-Client')||'';
  if(!/^[a-f0-9]{64}$/.test(token)||!env.CLIENT_DIGEST)return false;
  const hash=[...new Uint8Array(await crypto.subtle.digest('SHA-256',enc.encode(token)))].map(x=>x.toString(16).padStart(2,'0')).join('');
  return hash===env.CLIENT_DIGEST
};
function allowed(method,path){
  if(method==='GET')return /^\/api\/(?:status|papers(?:\/[a-f0-9]{32}(?:\/pages\/[a-f0-9]{32}(?:\?thumb)?)?)?)$/.test(path);
  if(method==='DELETE'||method==='PATCH')return /^\/api\/papers\/[a-f0-9]{32}$/.test(path);
  return method==='POST'&&/^\/api\/(?:upload|period|papers\/[a-f0-9]{32}\/(?:pages|analyze|cancel|copy|export\/(?:report|original|variant|key|all)))$/.test(path)
}
const time=()=>Date.now();
const age=obj=>obj?time()-new Date(obj.uploaded).getTime():1e12;
async function sweep(b){
  for(const [prefix,ttl] of [['q/',70000],['lock/',550000],['ret/',100000]]){
    const list=await b.list({prefix,limit:150});
    const stale=list.objects.filter(o=>age(o)>ttl).map(x=>x.key);
    if(stale.length)await b.delete(stale)
  }
}
async function take(b,ctx){
  const since=time();
  const prev=await b.head('heartbeat');
  if(age(prev)>12000)await b.put('heartbeat','1');
  if(!prev||age(prev)>50000||Math.random()<.12)ctx.waitUntil(sweep(b));
  const fast=age(await b.head('active'))<50000;
  for(let k=0;k<15&&time()-since<14300;k++){
    const work=await b.list({prefix:'q/',limit:12});
    for(const item of work.objects){
      const ticket=item.key.slice(2);
      if(!idRe.test(ticket)||age(item)>60000){await b.delete(item.key);continue}
      const claim=await b.put('lock/'+ticket,'1',{onlyIf:{etagDoesNotMatch:'*'}});
      if(!claim)continue;
      const job=await b.get(item.key);
      if(!job){await b.delete('lock/'+ticket);continue}
      const {method,path,type}=job.customMetadata;
      const body=await job.arrayBuffer();
      await b.delete(item.key);
      return reply(body,200,{'Content-Type':'application/octet-stream','X-Task-Path':path,
        'X-Task-Id':ticket,'X-Task-Method':method,'X-Task-Type':type||'application/octet-stream'})
    }
    await pause(fast?720:2200);
  }
  return reply(null,204)
}
async function finish(req,b,key){
  if(!idRe.test(key))return error('任务标识无效。');
  const code=parseInt(req.headers.get('X-Task-Status'),10);
  const type=(req.headers.get('Content-Type')||'').split(';')[0].trim();
  if(!['application/json','application/pdf','application/zip','image/jpeg'].includes(type)||
    !(code>=200&&code<=599)||code>=300&&code<400)return error('不支持的返回类型。');
  if(!await b.head('lock/'+key))return error('本次请求已过期。',410);
  await b.put('ret/'+key,req.body||new Uint8Array(),{customMetadata:{code:String(code),type}});
  await b.delete('lock/'+key);
  return reply(null,204)
}
async function collect(b,key,img=false){
  const start=time();
  for(let n=0;n<39&&time()-start<(img?24000:9800);n++){
    const result=await b.get('ret/'+key);
    if(result){
      const {code,type}=result.customMetadata;
      const bytes=await result.arrayBuffer();
      await b.delete('ret/'+key);
      return reply([204,205,304].includes(+code)?null:bytes,+code,{'Content-Type':type})
    }
    await pause(n<6?320:850)
  }
  if(img)return error('图片读取超时，请刷新。',504);
  if(!await b.head('lock/'+key)&&!await b.head('q/'+key)&&!await b.head('ret/'+key))return error('这次请求已过期，请刷新查看。',410);
  return json({pending:true},202,{'X-Study-Ticket':key})
}
async function route(req,env,ctx){
  const u=new URL(req.url),p=u.pathname,b=env.BUCKET,m=req.method,h=req.headers;
  if(h.get('Sec-Fetch-Site')==='cross-site'&&!(p==='/'&&m==='GET'&&h.get('Sec-Fetch-Mode')==='navigate'))return error('请直接打开个人工作台。',403);
  const service=await authorized(req,env);
  if(p.startsWith('/relay/')){
    if(!service)return error('此接口只允许已配对的电脑。',403);
    if(p==='/relay/take'&&m==='GET')return take(b,ctx);
    const match=p.match(/^\/relay\/result\/([a-f0-9]{32})$/);
    if(match&&m==='POST')return finish(req,b,match[1]);
    return error('请求无效。',404);
  }
  // A service bearer by itself has no visitor identity. Never grant anonymous access.
  if(!h.get('oai-authenticated-user-id')&&!service)return error('请先用本人的 ChatGPT 账号登录。',401);
  const cookie=(h.get('Cookie')||'').match(/(?:^|;\s*)__Host-study=([a-f0-9]{32})(?:;|$)/)?.[1];
  if(p==='/'&&m==='GET'){
    const token=cookie||id();
    return reply(INDEX.replace('@@TOKEN@@',token),200,{'Content-Type':'text/html; charset=utf-8',
      'Set-Cookie':'__Host-study='+token+'; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=86400'})
  }
  if(m==='GET'&&Object.hasOwn(ASSETS,p)){
    const [type,value]=ASSETS[p];
    return reply(Uint8Array.from(atob(value),x=>x.charCodeAt(0)),200,{'Content-Type':type,'Cache-Control':p.includes('/vendor/')?'private,max-age=86400':'private,no-cache'})
  }
  if(!p.startsWith('/api/'))return error('未找到页面。',404);
  if(!service&&m!=='GET'&&(!cookie||cookie!==h.get('X-PaperStudy')||h.get('Origin')!==u.origin))
    return error('会话已过期，请重新打开工作台。',403);
  const result=p.match(/^\/api\/result\/([a-f0-9]{32})$/);
  if(result&&m==='GET')return collect(b,result[1]);
  const path=p+u.search;
  if(m==='GET'&&path==='/api/health'){
    const online=age(await b.head('heartbeat'))<48000;
    return json({app:'PaperStudy',version:2,online,heic:true})
  }
  if(!allowed(m,path))return error('此功能仅可在电脑上使用。',403);
  if(age(await b.head('heartbeat'))>48000){
    if(path==='/api/status')return json({available:false,online:false,message:offline});
    return error(offline,503)
  }
  const size=Number(h.get('Content-Length')||'0'), type=h.get('Content-Type')||'';
  const max=path==='/api/upload'?26*1024**2:5000000;
  if(size>max)return error('上传过大，请将文件分批处理。',413);
  if(type.length>180||/[^\x20-\x7e]/.test(type))return error('文件格式不支持。');
  const key=id(),img=/\/pages\//.test(path);
  const body=await req.arrayBuffer();
  if(body.byteLength>max)return error('上传过大，请分批处理。',413);
  await b.put('q/'+key,body,{customMetadata:{type:type||'application/octet-stream',method:m,path}});
  ctx.waitUntil(b.put('active','1'));
  return collect(b,key,img);
}
export default {async fetch(request,env,ctx){
  try{return await route(request,env,ctx)}
  catch {return error('手机与电脑之间的连接暂时异常，请稍后刷新档案。',502)}
}};

