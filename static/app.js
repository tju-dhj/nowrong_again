'use strict';
const $=(q,p=document)=>p.querySelector(q), $$=(q,p=document)=>Array.from(p.querySelectorAll(q));
const main=$('main'), modal=$('#modal'), pick=$('#pick'), camera=$('#camera');
const remote=location.protocol==='https:';
const storage=remote?'电脑':'本机';
const limits=remote?'单个文件及每次上传合计均不超过 25 MB':'单文件不超过 32 MB，总计不超过 96 MB';
const message=s=>remote?String(s||'').replaceAll('本机','电脑'):s;
if(remote){
  document.documentElement.classList.add('remote');
  $('#storage').textContent='档案保存在电脑';
}
const token=$('meta[name=token]').content;
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const ic=(name,sz=18)=>`<i data-lucide="${name}" width="${sz}" height="${sz}" stroke-width="1.85"></i>`;
const label={redo:'重做',review:'复核',doubt:'题面存疑',skip:'不收录'};
const states={running:'诊断中',ready:'已完成',failed:'待重试',draft:'草稿'};
const stages=['同法巩固','改变条件','综合迁移'];
const books={report:'学情诊断报告',original:'错题重做册',variant:'举一反三练习册',key:'答案与解析'};
const pageLink=(d,i,small=false)=>`/api/papers/${d.id}/pages/${d.pages[i]}${small?'?thumb':''}`;
const tag=s=>`<span class="pill ${s}">${label[s]||states[s]||''}</span>`;
const btn=(act,icon,txt,classes='',rest='')=>`<button class="${classes}" data-act="${act}" ${rest}>${icon?ic(icon):''}${txt}</button>`;
const ico=(act,icon,txt,rest='')=>btn(act,icon,'','icon',`title="${txt}" aria-label="${txt}" ${rest}`);
const rich=s=>`<div class="rich">${esc(s)}</div>`;
const questions=d=>d.questions.filter(q=>q.status!=='skip');
const count=(d,status)=>d.questions.filter(q=>q.status===status).length;
const dateNow=()=>{const d=new Date;return new Date(+d-d.getTimezoneOffset()*60000).toISOString().slice(0,10)};
const options=(v,arr)=>arr.map(n=>`<option ${n===v?'selected':''}>${esc(n)}</option>`).join('');
const badge=(a,b)=>`<span class="count">${a} <strong>${b}</strong></span>`;
const values=f=>Object.fromEntries(new FormData(f));
let all=[],rec=null,device={},ai={},version=0,timer=null,toastTimeout,pindex=0,redact=false,maskBox=null,busy=false;
let filter={student:'',status:'',subject:'',query:''},route='',detailTab='summary',selected=0;
let info={student:'',grade:'八年级上',subject:'数学',title:'',date:dateNow(),focus:''};
function draw(scope=document){
  lucide.createIcons({root:scope});
  for (const n of $$('.rich:not([data-done])',scope)){
    n.dataset.done='1';
    if(typeof renderMathInElement==='function')renderMathInElement(n,{delimiters:[
      {left:'$$',right:'$$',display:true},{left:'$',right:'$',display:false},
      {left:'\\(',right:'\\)',display:false},{left:'\\[',right:'\\]',display:true}
    ],trust:false,throwOnError:false,maxExpand:500,maxSize:15,strict:false,errorColor:'#a85926'});
  }
}
function toast(s,error=false){
  clearTimeout(toastTimeout);
  const t=$('#toast');t.textContent=s;t.className=error?'show error':'show';
  toastTimeout=setTimeout(()=>t.className='',error?6500:3200);
}
function popup(s,cls=''){
  modal.className=cls;modal.innerHTML=s; draw(modal);
  if(!modal.open)modal.showModal();modal.scrollTop=0;
}
function modalHead(title){return `<div class="modalhead"><h2>${esc(title)}</h2>${ico('close','x','关闭')}</div>`}
const offlineText='电脑未连接。请在电脑上启动系统并保持联网，然后刷新连接。';
const sessionText='访问验证已过期，请重新打开私有站点，完成验证后再试。';
let connectionError='',expired=false;
function renderConnection(){
  if(!remote)return;
  const box=$('#connection');
  box.hidden=!connectionError;
  box.innerHTML=connectionError?`<div class="notice">${ic('wifi-off',20)}<span>${esc(connectionError)}</span>${btn(expired?'reload':'retry','refresh-cw',expired?'重新验证':'刷新连接','outline')}</div>`:'';
  draw(box);
  const status=$('#ai');
  if(connectionError){
    status.className='status offline';status.title=connectionError;
    status.innerHTML='<i></i>'+(expired?'需要验证':device.online===false?'电脑离线':'连接中断');
  }
  const drop=$('#drop');
  if(drop){
    drop.setAttribute('aria-disabled',String(!!connectionError));
    for(const b of $$('[data-act=pick],[data-act=camera]',drop))b.disabled=!!connectionError||rec?.pages.length===12;
    $('[data-act=run]').disabled=!!connectionError||!rec;
  }
}
function disconnected(reason,auth=false){
  expired=auth;connectionError=reason;renderConnection();
}
async function api(url,method='GET',data,blob=false){
  const headers={'X-PaperStudy':token};
  let body=data;
  if(data && !(data instanceof FormData)){headers['Content-Type']='application/json';body=JSON.stringify(data)}
  const read=method==='GET';
  // A slow relay hands back a ticket. Always poll the ticket, never replay the request.
  let ticket='';
  for(let polls=0;;polls++){
    const controller=new AbortController();
    const timeout=remote?setTimeout(()=>controller.abort(),ticket?35000:url==='health'?12000:read?35000:150000):null;
    try{
      const path=ticket?'result/'+ticket:url;
      const res=await fetch('/api/'+path,{method:ticket?'GET':method,headers,body:ticket?undefined:body,signal:controller.signal,cache:'no-store'});
      const next=remote&&res.status===202&&res.headers.get('X-Study-Ticket');
      if(next){
        if(!/^[a-f0-9]{32}$/i.test(next)||polls>=45)throw new TypeError('Invalid or expired ticket');
        ticket=next;
        await new Promise(done=>setTimeout(done,400));
        continue;
      }
      if(remote&&([401,403].includes(res.status)||res.headers.get('content-type')?.includes('text/html')&&res.ok)){
        disconnected(sessionText,true);throw new Error(sessionText);
      }
      if(remote&&[502,504,524].includes(res.status))throw new TypeError('Gateway disconnected');
      if(!res.ok){
        const obj=await res.json().catch(()=>({}));
        if(remote&&res.status===503){
          device.online=false;disconnected(message(obj.error)||offlineText);
          throw new Error(connectionError);
        }
        if(remote&&res.status===413)throw new Error('每次最多 25 MB，请减少页数后分批添加。');
        throw new Error(message(obj.error)||'操作暂未完成，请重试。');
      }
      return await (blob?res.blob():res.json());
    }catch(e){
      if(!(e instanceof TypeError||e instanceof SyntaxError||e.name==='AbortError'))throw e;
      if(!remote)throw new Error('无法连接本机服务，请重新启动系统。');
      const reason=read||blob?'网络连接不稳定，请检查网络后重试。':'未收到电脑确认。请先刷新连接并检查档案，再决定是否重试。';
      disconnected(reason);throw new Error(reason);
    }finally{clearTimeout(timeout)}
  }
}
const patch=(data)=>api('papers/'+rec.id,'PATCH',{revision:rec.revision,...data});
function paint(html){
  main.innerHTML=html;draw(main);
  renderConnection();
  for(const a of $$('nav a'))a.classList.toggle('active',a.hash.slice(1)===(route==='paper'?'archive':route));
}
function back(hash){
  if(location.hash==='#'+hash)navigate();else location.hash=hash;
}
function detailsUrl(id,tab='summary',n=0){return 'paper/'+id+'/'+tab+'/'+n}
async function navigate(preserve=false){
  const current=++version;
  clearTimeout(timer);
  if(modal.open)modal.close();
  const [view,id,tab,n]=location.hash.slice(1).split('/');
  const oldRoute=route;
  route=['archive','mistakes','paper'].includes(view)?view:'home';
  if(oldRoute!==route)filter={student:'',status:'',subject:'',query:''};
  window.scrollTo(0,0);
  const wait=remote?setTimeout(()=>{
    if(current===version)main.setAttribute('aria-busy','true');
  },350):null;
  try{
    if(remote&&connectionError)throw new Error(connectionError);
    const [records,d]=await Promise.all([api('papers'),route==='paper'&&id?api('papers/'+id):null]);
    if(version!==current)return;all=records;
    if(route==='paper'&&id){
      rec=d;
      if(d.state==='running')return progress();
      if(d.state!=='ready'){route='home';if(preserve===true)Object.assign(rec,info);return home()}
      detailTab=['summary','items','pages'].includes(tab)?tab:'summary';
      selected=Math.max(0,Math.min(+n||0,Math.max(0,d.questions.length-1)));
      return detail();
    }
    rec=null;
    if(route==='archive'||route==='mistakes')return listView();
    const running=all.find(a=>a.state==='running');
    if(running&&!view)return back('paper/'+running.id);
    if(preserve!==true)info={...info,student:'',title:'',date:dateNow(),focus:''};
    home();
  }catch(e){
    if(version!==current)return;
    if(remote&&connectionError){
      if(route==='home'){rec=null;return home()}
      return paint(empty('暂时无法打开档案','连接恢复后，点上方的“刷新连接”继续。')+`<div class="actions center">${btn('home','arrow-left','返回工作台','soft')}</div>`);
    }
    paint(`<div class="empty">${esc(e.message)}<br>${btn('home','arrow-left','返回工作台','soft')}</div>`);
  }finally{clearTimeout(wait);if(current===version)main.removeAttribute('aria-busy')}
}
function empty(title,desc=''){return `<div class="empty">${ic('files',33)}<b>${esc(title)}</b>${esc(desc)}</div>`}
function fields(d,expanded=false){
  const names=[...new Set(all.map(v=>v.student).filter(s=>s!=='未署名'))];
  const grades=['学段自动判断',...['一','二','三','四','五','六','七','八','九','高一','高二','高三'].flatMap(g=>['上','下'].map(z=>g+(g.startsWith('高')?'':'年级')+z))];
  const inputs=`<label>学生姓名 <small>选填</small><input type="text" name="student" maxlength="42" list="students" placeholder="姓名或代号" autocomplete="off" value="${esc(d.student==='未署名'?'':d.student)}"><datalist id="students">${options('',names)}</datalist></label>
  <div class="pair"><label>年级<select name="grade">${options(d.grade,grades)}</select></label><label>学科<select name="subject">${options(d.subject,['数学','语文','英语','物理','化学','生物','历史','地理','道德与法治','其他'])}</select></label></div>`;
  const meta=`<label>试卷名称<input name="title" maxlength="90" placeholder="自动按日期和科目命名" value="${esc(d.title)}"></label><label>试卷日期<input name="date" type="date" max="9999-12-31" value="${esc(d.date)}"></label>`;
  return inputs+(expanded?meta:`<details class="more-opts" ${d.focus?'open':''}><summary>${ic('sliders-horizontal',15)}更多设置 ${ic('chevron-down',15)}</summary>${meta}<label>诊断重点 <small>随试卷发送，请勿填个人信息</small><textarea name="focus" rows="2" maxlength="360" placeholder="如：区分首答和蓝笔订正，关注几何证明">${esc(d.focus)}</textarea></label></details>`)
}
function readInfo(){
  const f=$('#config');if(!f)return;
  info=values(f);
}
function paperFields(){
  readInfo();
  const v={...info};
  v.date ||= dateNow(); v.title=v.title.trim()||v.date.slice(5).replace('-',' 月 ')+' 日'+v.subject+'试卷';
  return v
}
function home(){
  const d=rec;
  if(d)info={...info,...Object.fromEntries(Object.keys(info).map(k=>[k,d[k]]))};
  const formats=device.heic?'JPG、PNG、WebP、HEIC 和 PDF':'JPG、PNG、WebP 和 PDF';
  const choices=(compact=false)=>`<div class="sources ${compact?'compact':''}">${btn('camera','camera',compact?'拍一页':'拍照','primary')}${btn('pick','images',compact?'添加页面':'相册或文件','outline')}</div>`;
  const drop=`<div class="drop" id="drop" ${remote?'role="group" aria-label="上传试卷"':'data-act="pick" role="button" tabindex="0"'}>
    <img src="/static/papers.svg" class="art" alt="">
    <h2>${remote?'拍摄或选择试卷':'拖入试卷，或点击上传'}</h2><p>${formats} · 最多 12 页</p>
    ${remote?choices():`
    ${btn('pick','upload','选择试卷','primary selectfiles')}
    <div class="hint">也可按 <kbd>Ctrl</kbd> + <kbd>V</kbd> 粘贴截图</div>`}
  </div>`;
  const filled=d?`<div id="drop" class="with-pages"><div class="between"><h3>已上传 ${d.pages.length} / 12 页</h3><div>${btn('clear','trash-2','清空','link dim')} ${remote?'':btn('pick','plus','添加页面','link',d.pages.length===12?'disabled':'')}</div></div>
    <div class="thumbs">${d.pages.map((p,i)=>`<div class="thumb"><button data-act="preview" data-id="${i}"><img src="${pageLink(d,i,true)}" alt="第 ${i+1} 页"><span>第 ${i+1} 页</span></button>${ico('remove','x','移除该页',`data-id="${i}"`)}</div>`).join('')}</div>
    <p class="hint">${ic('scan',16)} 点击页面可旋转、拆分双页、调整页序或遮挡个人信息。</p>
    ${remote&&d.pages.length<12?choices(true):''}</div>`:'';
  paint(`<div class="page-title"><div><h1>试卷诊断</h1><p>上传批改后的试卷，生成学情报告、错题重做册、举一反三练习和答案解析。</p></div></div>
    ${d?.message?`<div class="notice">${ic('info')} ${esc(message(d.message))}</div>`:''}
    <section class="panel uploader"><div class="upload-left">${d?filled:drop}</div>
    <form id="config" class="config"><h3>${ic('notebook-pen',20)}诊断设置</h3>
      ${fields(info)}
      <div class="runbox">${btn('run','sparkles','开始 AI 诊断','primary launch',d?'':'disabled')}
      <div class="policy">${ic('shield-check',16)}<span>${remote?'仅在点击“开始 AI 诊断”后，才通过电脑上本人登录的 ChatGPT 提交处理后的试卷、年级、学科和诊断重点。姓名栏不发给 AI。':'点击后将试卷、年级、学科和诊断重点发送至已登录的 ChatGPT。姓名栏仅在本机使用。'}</span></div></div>
    </form></section>
    <div class="between section-head"><h2>最近诊断</h2><a href="#archive">全部档案 ${ic('arrow-right',16)}</a></div>
    <section class="panel history">${connectionError?empty('等待连接电脑','连接后可查看最近诊断。'):all.length?all.slice(0,4).map(paperRow).join(''):empty('暂无诊断记录','上传第一份试卷后，可以在这里继续查看。')}</section>`);
  if(remote){
    $('.upload-left').insertAdjacentHTML('beforeend',`<div class="transfer"><b>单个文件和每次上传合计均限 25 MB</b>。可分次添加，最多 12 页。<br>文件经私有站点中转到电脑。上传前可先遮住个人信息，上传后也能点缩略图涂白。</div>`);
  }
  $('#config').addEventListener('submit',e=>e.preventDefault());
}
function paperRow(r){
  const ready=r.state==='ready';
  return `<div class="record"><a href="#paper/${r.id}" class="row-link"><span class="bookicon">${ic(ready?'book-open-text':r.state==='running'?'loader':'file-clock',22)}</span>
    <div class="record-data"><h3>${esc(r.title)}</h3><div class="muted">${[r.student,r.grade,r.subject,r.count+' 页'].map(esc).join('<b>·</b>')}</div></div>
    <div class="record-right">${ready?`<div class="rowstats">${r.message==='部分页面待核对'?'<span>部分页待核对</span><b>·</b>':''}<span>${count(r,'redo')} 题重做</span><b>·</b>${count(r,'review')} 题复核<b>·</b>${count(r,'doubt')} 题存疑</div>`:tag(r.state)}<time>${esc(r.date)}</time></div>${ic('chevron-right',19)}</a>
    ${route==='archive'&&r.state!=='running'?ico('del','trash-2','删除记录',`data-id="${r.id}"`):''}</div>`;
}
function filters(){
  const field=(k,title,arr)=>`<select data-filter="${k}" aria-label="${title}"><option value="">${title}</option>${options(filter[k],[...new Set(arr)])}</select>`;
  return `<div class="filters"><label class="searchbox">${ic('search')}<input type="search" id="search" placeholder="${route==='archive'?'搜索学生或试卷名称':'搜索知识点、题干或学生'}" value="${esc(filter.query)}"></label>${field('student','全部学生',all.map(a=>a.student))}${field('subject','全部学科',all.map(a=>a.subject))}${field('status','全部状态',route==='archive'?Object.values(states):['重做','复核','题面存疑'])}</div>`
}
function listView(){
  const log=route==='archive';
  paint(`<div class="page-title"><div><h1>${log?'诊断档案':'错题本'}</h1><p>${log?'按学生和学科查找试卷，接着完成上次的诊断。':'集中查看历次诊断中的题目，点开任意一道查看原题、解答及三道变式。'}</p></div><div class="actions">${btn('period','files','阶段复习','outline')}${btn('home','plus','新建诊断','primary')}</div></div>
    ${filters()}<div id="found"></div>`);
  listResults();
}
function listResults(){
  const log=route==='archive', q=filter.query.trim().toLowerCase();
  const sets=all.filter(r=>(!filter.student||filter.student===r.student)&&(!filter.subject||filter.subject===r.subject));
  const found=sets.filter(r=>(!filter.status||states[r.state]===filter.status)&&(r.title+r.student+r.subject).toLowerCase().includes(q));
  const qs=sets.flatMap(r=>r.questions.map(a=>({...a,r}))).filter(a=>(!filter.status||label[a.status]===filter.status)&&(a.r.student+a.r.title+a.number+a.topic+a.stem).toLowerCase().includes(q));
  const el=$('#found');
  const tally=Object.create(null);for(const a of qs.filter(a=>a.status==='redo'))tally[a.topic]=(Number(tally[a.topic])||0)+1;
  const top=Object.entries(tally).sort((a,b)=>b[1]-a[1]).filter(x=>x[1]>1).slice(0,6);
  const titles=!log&&top.length?`<div class="freq">重复出现的重做题 ${top.map(([t,n])=>`<button data-act="topic" data-id="${esc(t)}">${esc(t)} · ${n}</button>`).join('')}</div>`:'';
  el.innerHTML=titles+`<div class="results-title">${log?'共 '+found.length+' 份记录':'共 '+qs.length+' 道原题 · '+qs.length*3+' 道变式'}</div><section class="panel history">${log?(found.map(paperRow).join('')||empty('暂无符合条件的档案')):qs.map(a=>`<a class="qrow" href="#${detailsUrl(a.r.id,'items',a.idx)}"><div><div class="rowhead">${tag(a.status)}<strong>${esc(a.topic)}</strong></div>${rich(a.stem.slice(0,180))}<p class="muted">${esc(a.r.student)}　${esc(a.r.title)}　·　${esc(a.number)}　·　${esc(a.r.date)}</p></div>${ic('chevron-right')}</a>`).join('')||empty('暂无符合条件的错题')}</section>`;
  draw(el);
}


function progress(){
  const id=rec.id,current=version;
  paint(`<section class="panel processing"><div class="pulse">${ic('scan-text',39)}</div><h1>正在诊断试卷</h1><p>${esc(rec.title)}　·　${rec.pages.length} 页</p>
    <div class="track"><i style="width:${rec.progress}%"></i></div>
    <h3 id="msg">${esc(message(rec.message))}</h3>
    <div class="hint">正在核对作答并为每道题编写 3 道变式。多页试卷可能需要几分钟。<br>${remote?'请保持电脑开机、联网并运行诊断服务。':''}可以先离开此页，稍后在诊断档案继续查看。</div>
    <div class="actions">${btn('cancel','','取消诊断','outline')}<a class="button primary" href="#archive">查看档案</a></div></section>`);
  const poll=async()=>{
    if(rec?.id!==id||route!=='paper'||current!==version||connectionError)return;
    try{
      const d=await api('papers/'+id);
      if(rec?.id!==id||route!=='paper'||current!==version)return;
      if(d.state!=='running')return navigate();
      rec=d;$('.track i').style.width=d.progress+'%';$('#msg').textContent=message(d.message);
    }catch(e){toast(e.message,true)}
    if(current===version&&!connectionError)timer=setTimeout(poll,remote?4500:2500)
  };timer=setTimeout(poll,2200);
}
function detail(){
  const d=rec,active=questions(d);
  paint(`<a href="#archive" class="back">${ic('arrow-left',16)} 诊断档案</a>
    <div class="page-title record-title"><div><h1>${esc(d.title)}</h1><p>${esc([d.student,d.grade,d.subject,d.date].join('　·　'))}　·　${d.pages.length} 页</p></div>
    <div class="actions">${btn('editinfo','pencil','编辑报告','outline')}${btn('export','download','导出资料','primary')}</div></div>
    <div class="tabs">${[['summary','学情概览'],['items','错题与变式 · '+active.length],['pages','原卷对照']].map(([k,t])=>`<a class="${detailTab===k?'chosen':''}" href="#${detailsUrl(d.id,k,selected)}">${t}</a>`).join('')}</div><div id="details"></div>`);
  setDetail();
}
function setDetail(){
  const d=rec,qs=questions(d);
  let s='';
  if(detailTab==='summary'){
    const list=(arr)=>arr.length?arr.map(item=>`<li>${rich(item)}</li>`).join(''):'<li>本次可见信息有限，请结合原卷判断。</li>';
    const audit=Object.values(d.questions).some(a=>a.checked);
    s=`<div class="statgrid">${[['redo','重做题','circle-x'],['review','复核题','scan-search'],['doubt','题面存疑','circle-help'],['num','配套变式','layers']].map(([k,t,i])=>
      `<button class="panel metric ${k}" data-act="metric" data-id="${k}"><span>${ic(i,20)} ${t}</span><strong>${k==='num'?qs.length*3:count(d,k)}<small> 道</small></strong></button>`).join('')}</div>
      <div class="insights"><section class="panel plan"><div class="between"><h2>${ic('scan-line',21)} 本次诊断</h2>${audit?'<small>已复核部分题目，可同步编辑报告</small>':''}</div>
      ${rich(d.summary)}${pageCheck(d)}
      <div class="line"></div><h3>已经掌握的步骤</h3><ul class="good">${list(d.strengths)}</ul>
      <h3>下一步怎么练</h3><ol>${list(d.suggestions)}</ol>
      ${d.warnings.length?`<div class="warnings"><h3>${ic('info',17)} 需要核对</h3><ul>${list(d.warnings)}</ul></div>`:''}
      </section><aside class="panel outline-list"><div class="between"><h3>题目索引</h3><small>共 ${qs.length} 道</small></div>
      ${d.questions.map((q,i)=>q.status==='skip'?'':qLink(q,i)).join('')||empty('暂无收录题目','请结合原卷查看，必要时可手动补录。')}
      </aside></div>`;
  }else if(detailTab==='pages'){
    s=`<section class="panel originals"><div class="between"><h3>原卷照片</h3>${btn('copy','copy-plus','复制为新草稿','soft')}</div><p>点击页面查看原图。复制后可遮挡或调整页面，再重新诊断。</p><div class="thumbs">${d.pages.map((p,i)=>`<div class="thumb"><button data-act="preview" data-id="${i}"><img src="${pageLink(d,i,true)}" alt="第 ${i+1} 页"><span>第 ${i+1} 页</span></button></div>`).join('')}</div></section>`
  }else{
    const q=d.questions[selected];
    const drawing=o=>o.drawing?`<img class="diagram" alt="题目示意图" src="${esc(o.drawing)}">`:'';
    s=`<div class="split"><aside class="panel outline-list"><div class="between"><h3>全部题目</h3>${btn('addq','plus','补录','link')}</div>
        ${d.questions.map(qLink).join('')}</aside>${q?`<section class="panel work">
      <div class="between qtitle"><div>${tag(q.status)}<h2>${esc(q.number)}　${esc(q.topic)}</h2>${q.checked?'<small>已人工复核</small>':''}</div>
      <div class="actions">${btn('preview','image','原卷 '+q.page,'outline',`data-id="${q.page-1}"`)}${btn('editq','square-pen','复核编辑','soft')}</div></div>
      <div class="qbody">${rich(q.stem)}${drawing(q)}</div>
      <div class="analysis"><h3>作答与证据</h3>${rich(q.student_answer)}${rich(q.evidence)}<h3>分析与提醒</h3>${rich(q.diagnosis)}${rich(q.tip)}</div>
      <details class="answer"><summary>${ic('lightbulb',18)}查看原题解析 ${ic('chevron-down',16)}</summary>${rich(q.solution)}</details>
      <h2 class="three">举一反三</h2>
      ${q.variants.map((v,j)=>`<div class="variant"><h3>0${j+1}　${stages[j]}</h3><div class="qbody">${rich(v.stem)}${drawing(v)}</div>
      <details class="answer"><summary>查看答案与解析 ${ic('chevron-down',16)}</summary>${rich(v.solution)}</details></div>`).join('')}
      <div class="between pager">${btn('previous','arrow-left','上一题','outline',selected?'':'disabled')}<span>${selected+1} / ${d.questions.length}</span>${btn('next','','下一题 '+ic('arrow-right'),'outline',selected+1>=d.questions.length?'disabled':'')}</div></section>`:empty('暂无题目','点击补录可手动录入题目和变式。')}</div>`;
  }
  $('#details').innerHTML=s;draw($('#details'));
  const list=$('.split .outline-list'),current=$('.qlink.current');
  if(list&&current){if(innerWidth>800)list.scrollTop=Math.max(0,current.offsetTop-120);else list.scrollLeft=current.offsetLeft-12}
}
function qLink(q,i){
  return `<a class="qlink ${detailTab==='items'&&selected===i?'current':''}" href="#${detailsUrl(rec.id,'items',i)}"><div><small>${esc(q.number)}　·　第 ${q.page} 页</small><strong>${esc(q.topic)}</strong></div>${tag(q.status)}</a>`
}
function editor(idx){
  const q=rec.questions[idx]||{number:'补录'+(idx+1),topic:'',page:1,status:'review',variants:[{},{},{}]};
  const tx=(k,t,v,rows=2)=>`<label>${t}<textarea name="${k}" rows="${rows}">${esc(v)}</textarea></label>`;
  const fig=(k,v)=>`<details class="figdata"><summary>示意图坐标（选填）</summary><p>画布 300 × 190。每行一条，如 P A 25 60 定义点，L A B 连接两点。清空表示移除图形。</p>${tx(k,'绘图数据',v,3)}</details>`;
  popup(`${modalHead(idx===rec.questions.length?'补录题目':'复核与编辑')}<form id="edit" class="editform">
     <div class="pair"><label>题号<input name="number" maxlength="160" value="${esc(q.number)}"></label>
     <label>知识点<input name="topic" maxlength="240" value="${esc(q.topic)}"></label>
     <label>来源页<select name="page">${rec.pages.map((_,i)=>`<option value="${i+1}" ${i+1===q.page?'selected':''}>第 ${i+1} 页</option>`).join('')}</select></label>
     <label>分类<select name="status">${Object.entries(label).map(([k,t])=>`<option value="${k}" ${k===q.status?'selected':''}>${t}</option>`).join('')}</select></label></div>
     <p class="hint">不收录的题目保留在此处，四册导出时自动排除。数学公式用 $...$ 包裹。</p>
     ${tx('stem','原题',q.stem,4)}${fig('figure',q.figure)}${tx('student_answer','学生作答',q.student_answer)}
     ${tx('evidence','卷面证据',q.evidence)}${tx('diagnosis','诊断',q.diagnosis)}${tx('solution','解答',q.solution,4)}${tx('tip','自查提示',q.tip)}
     ${q.variants.map((v,i)=>`<h3>变式 ${i+1} · ${stages[i]}</h3>${tx('s'+i,'题干',v.stem,3)}${fig('f'+i,v.figure)}${tx('a'+i,'解答',v.solution,3)}`).join('')}
     <div class="dialog-actions">${btn('close','','取消','outline')}${btn('saveq','check','保存复核','primary',`data-id="${idx}"`)}</div></form>`,'editor');
}
function editInfo(){
  popup(`${modalHead('编辑报告')}<form id="editmeta" class="editform">${fields(rec,true)}
    <label>本次诊断<textarea name="summary" rows="5">${esc(rec.summary)}</textarea></label>
    <label>已掌握的步骤（每行一条）<textarea name="strengths" rows="4">${esc(rec.strengths.join('\n'))}</textarea></label>
    <label>练习建议（每行一条）<textarea name="suggestions" rows="5">${esc(rec.suggestions.join('\n'))}</textarea></label>
    <div class="dialog-actions">${btn('close','','取消','outline')}${btn('saveinfo','check','保存修改','primary')}</div></form>`,'editor');
}
function exportList(){
  const n=questions(rec).length;
  popup(`${modalHead('导出复习资料')}<div class="inside"><p>${esc(rec.student)}　·　${n} 组原题　·　${3*n} 道变式</p>
    <div class="booklist">${Object.entries(books).map(([k,name],i)=>`<button data-act="download" data-id="${k}"><span>${ic(['chart-no-axes-column','notebook-pen','layers','book-open-check'][i],21)}</span><div>${name}<small>${['家长与教师 · 学情分析与两周练习计划','学生用 · 仅题干与作答空间','学生用 · 每题三道，不含答案','讲评用 · 原题与变式的解题过程'][i]}</small></div>${ic('download')}</button>`).join('')}</div>
    <p class="hint">学生册与答案分开。请在打印前核对试卷条件和答案，尤其是几何图及标注存疑的题目。</p>
    ${btn('download','folder-down','全部下载 · ZIP','primary wide','data-id="all"')}</div>`,'');
}
async function download(k){
  const id=rec.id;
  const file=await api('papers/'+id+'/export/'+k,'POST',{revision:rec.revision},true);
  deliver(file,[rec.student,rec.title,k==='all'?'四册资料':books[k]].join('_')+(k==='all'?'.zip':'.pdf'));
}
function help(){
  popup(`${modalHead('使用指南')}<div class="inside guide">
  ${remote?`<h3>私有站点与电脑连接</h3><p>${esc(connectionError||message(ai.message)||'正在检查连接。')} 请保持电脑端服务运行，并用本人的 ChatGPT 账号登录 Codex。无需在此填写账号或密码。请勿转发私有站点的访问凭据。</p>
    <div class="recheck">${btn(expired?'reload':'check','refresh-cw',expired?'重新验证':'刷新连接','soft')}</div>`:''}
  <h3>上传一名学生的试卷</h3><p>相片或 PDF 可混合上传，${limits}。每份最多 12 页，多份试卷可以分批诊断。使用相同的学生代号，方便日后检索。</p>
  <h3>先检查，再开始</h3><p>${remote?'文件会经私有站点中转到电脑，建议拍摄前遮住姓名、学校等个人信息。':''}建议每面一张，尽量拍全题干和批注。点击缩略图可旋转、左右拆页、调序和涂白姓名。点击“开始 AI 诊断”后，处理过的图片、年级、学科和诊断重点通过${storage}上的 Codex 发往 ChatGPT，使用当前账户额度。页面内仍可见的文字也会发送。</p>
  <h3>复核并打印</h3><p>打开“错题与变式”，对照原卷修改内容。确认正确的题目可改为“不收录”，再根据实际情况编辑总评。模型可能误读笔迹、漏题或算错。导出时先打印两份学生练习册，解答留给家长。</p>
  <h3>阶段复习</h3><p>同一学生同一学科有两份或更多诊断后，在“诊断档案”点击“阶段复习”，勾选试卷，合并输出四册。知识点按相同名称统计，可在复核时统一名称。</p>
  ${remote?`<h3>档案与下载</h3><p>档案保存在电脑。删除档案会同步移除电脑中的工作副本和导出缓存。原始照片和已下载资料保留。下载后可在浏览器的下载列表或“文件”中查看。</p>`:`
  <h3>本机数据与连接</h3><p>${esc(ai.message||'正在检查登录状态。')} 本机数据位于 %LOCALAPPDATA%&#92;PaperStudy。删除档案会移除这份本机工作副本和导出缓存，原始上传文件及已下载的资料保留。关闭网页后服务仍在本机运行。</p><div class="between">${btn('check','rotate-cw','检查连接','soft')}${btn('quit','power','停止本机服务','outline')}</div>`}</div>`)
}


function preview(i,mask=false){
  const zoomed=remote&&modal.open&&pindex===i&&!!$('.viewport.big',modal);
  const scroll=zoomed?$('.viewport',modal):null;
  pindex=Math.min(Math.max(i,0),rec.pages.length-1);redact=mask;maskBox=null;
  const edit=rec.state!=='ready';
  const prev=pindex===0?'disabled':'',next=pindex+1===rec.pages.length?'disabled':'';
  popup(`${modalHead('第 '+(pindex+1)+' / '+rec.pages.length+' 页')}<div class="viewer">
    <div class="tools">${ico('pgprev','chevron-left','上一页',prev)}${ico('pgnext','chevron-right','下一页',next)}<span></span>
    ${edit?mask?`${btn('unmask','','取消遮挡','outline')}${btn('applymask','check','涂白区域','primary','disabled')}`:
     `${ico('left','rotate-ccw','向左旋转')}${ico('right','rotate-cw','向右旋转')}${btn('split','columns-2','左右拆页','outline',rec.pages.length>=12?'disabled':'')}${btn('mask','scan','遮挡隐私','soft')}<span></span>${ico('prev','arrow-left-to-line','前移一页',prev)}${ico('nextpg','arrow-right-to-line','后移一页',next)}`:''}
    ${ico('zoom','zoom-in','放大或缩小原卷')}</div>
    ${mask?`<p class="masknote">${remote?'用一根手指拖出矩形，可重新框选。放大时可切换到“移动图片”。':'在图上拖出矩形。'}确认后会涂白${storage}工作副本，无法撤回，原始文件不变。</p>`:''}
    ${remote&&mask?btn('pan','move','移动图片','link pan','aria-pressed="false"'):''}
    <div class="viewport ${zoomed?'big':''}"><div class="surface ${mask?'mask':''}"><img id="full" draggable="false" src="${pageLink(rec,pindex)}" alt="试卷页面"><div id="mark"></div></div></div>
  </div>`,'preview');
  if(remote){
    const image=$('#full'),viewport=$('.viewport');
    viewport.setAttribute('aria-busy','true');
    image.onload=()=>{
      viewport.removeAttribute('aria-busy');
      if(scroll)viewport.scrollTo(scroll.scrollLeft,scroll.scrollTop);
    };
    image.onerror=()=>{
      viewport.removeAttribute('aria-busy');
      viewport.innerHTML=`<div class="empty">原卷加载失败，请检查连接后再试。${btn('retryImage','refresh-cw','重新加载','outline')}</div>`;
    };
  }
  if(mask){
    const surface=$('.surface'),mark=$('#mark');
    let origin=null;
    const xy=e=>{const box=surface.getBoundingClientRect();return [(e.clientX-box.left)/box.width,(e.clientY-box.top)/box.height].map(x=>Math.max(0,Math.min(1,x)))};
    surface.onpointerdown=e=>{
      if(!e.isPrimary||!surface.classList.contains('mask')||!$('#full')?.naturalWidth)return;
      e.preventDefault();surface.setPointerCapture(e.pointerId);origin=xy(e);
      mark.style.display='none';maskBox=null;$('[data-act=applymask]').disabled=true;
    };
    surface.onpointermove=e=>{
      if(!origin||!e.isPrimary)return;
      const [x,y]=xy(e),x1=Math.min(x,origin[0]),y1=Math.min(y,origin[1]),x2=Math.max(x,origin[0]),y2=Math.max(y,origin[1]);
      maskBox=[x1,y1,x2,y2];
      mark.style.cssText=`display:block;left:${x1*100}%;top:${y1*100}%;width:${(x2-x1)*100}%;height:${(y2-y1)*100}%`;
      $('[data-act=applymask]').disabled=x2-x1<.005||y2-y1<.005;
    };
    surface.onpointercancel=surface.onpointerup=e=>{if(e.isPrimary)origin=null};
  }
}
async function transform(action,i){
  readInfo();
  rec=await api('papers/'+rec.id+'/pages','POST',{key:rec.pages[i],action,revision:rec.revision,box:maskBox});
  Object.assign(rec,info);home();
  if(action!=='remove')preview(i+(action==='prev'?-1:action==='next'?1:0));
}
async function ingestFiles(files){
  if(!files.length||route!=='home'||busy||modal.open)return;
  pick.value='';camera.value='';
  if(connectionError)return toast(connectionError,true);
  if(files.length+(rec?.pages.length||0)>12)return toast('每份最多 12 页，请分批上传。',true);
  if(remote&&files.reduce((n,f)=>n+f.size,0)>25*1024*1024)return toast('单个文件和每次上传合计均不能超过 25 MB，请分批添加。',true);
  if(files.some(f=>f.size>32*1024*1024)||files.reduce((n,f)=>n+f.size,0)>96*1024*1024)return toast('单个文件限 32 MB，本次合计限 96 MB。',true);
  readInfo();
  const form=new FormData(),v=paperFields();
  if(rec){form.append('id',rec.id);form.append('revision',rec.revision)}
  Object.entries(v).forEach(([k,n])=>form.append(k,n));
  files.forEach(f=>form.append('papers',f));
  const locked=version;
  busy=true;
  const el=$('#drop');el.classList.add('waiting');
  if(remote){
    el.setAttribute('aria-busy','true');
    el.insertAdjacentHTML('afterbegin','<div class="upload-wait" role="status">正在传到电脑，请保持页面打开…</div>');
  }
  try{
    const d=await api('upload','POST',form);
    if(version!==locked)return;
    if(remote)readInfo();
    rec=d;
    Object.assign(rec,info);
    history.replaceState(null,'','#paper/'+d.id);
    if(remote)all=[{...d,count:d.pages.length},...all.filter(item=>item.id!==d.id)];
    else all=await api('papers');
    if(version===locked){home();toast('已保存到'+storage+'，点击页面可调整方向和遮挡姓名。')}
  }catch(e){toast(e.message,true)}
  finally{busy=false;el.classList.remove('waiting');el.removeAttribute('aria-busy');$('.upload-wait',el)?.remove()}
}
async function aiCheck(){
  ai=await api('status');
  if(remote&&connectionError)return renderConnection();
  const status=$('#ai');status.innerHTML=`<i></i>${ai.available?'AI 已连接':'检查登录'}`;
  status.className='status '+(ai.available?'online':'offline');
  status.title=message(ai.message);
}
async function connect(refresh=false){
  const preserve=refresh&&!!$('#config');
  if(preserve)readInfo();
  const current=version;
  expired=false;connectionError='';
  const status=$('#ai');
  status.className='status';status.innerHTML='<i></i>检查连接';
  const check=aiCheck().catch(e=>{ai={available:false,message:e.message}});
  try{
    device=await api('health');
    if(device.online===false)disconnected(offlineText);
  }catch(e){
    if(!connectionError)disconnected(e.message);
  }
  renderConnection();
  if(current===version)await navigate(preserve);
  await check;
  if(connectionError)renderConnection();
  else if(refresh)toast(ai.available?'电脑与 AI 已连接':message(ai.message)||'请在电脑上检查登录。');
}
async function action(key,id){
  if(key==='close')return modal.close();
  if(key==='home')return back('home');
  if(key==='help')return help();
  if(remote&&key==='reload')return location.reload();
  if(remote&&(key==='check'||key==='retry')){
    if(modal.open)modal.close();
    return connect(true);
  }
  if(key==='check'){await aiCheck();help();return toast(ai.message)}
  if(key==='pick'||key==='camera'){
    if(connectionError)return toast(connectionError,true);
    return (key==='camera'?camera:pick).click();
  }
  if(key==='preview')return preview(+id);
  if(key==='retryImage')return preview(pindex,redact);
  if(key==='mask')return preview(pindex,true);
  if(key==='pan'){
    const surface=$('.surface',modal);
    if(!surface)return;
    const masking=surface.classList.toggle('mask');
    const pan=$('.pan',modal);
    pan.setAttribute('aria-pressed',String(!masking));
    pan.innerHTML=masking?ic('move')+'移动图片':ic('scan')+'返回框选';
    draw(pan);return;
  }
  if(key==='unmask')return preview(pindex);
  if(key==='applymask'&&maskBox)return transform('redact',pindex);
  if(key==='zoom'){$('.viewport').classList.toggle('big');return}
  if(['pgnext','pgprev'].includes(key))return preview(pindex+(key==='pgnext'?1:-1));
  if(['prev','nextpg','split','left','right'].includes(key))return transform(key==='nextpg'?'next':key,pindex);
  if(key==='remove'&&rec.pages.length>1){
    if(confirm('从这份草稿中移除第 '+(+id+1)+' 页？'))return transform('remove',+id);
    return;
  }
  if(key==='del'||key==='clear'||key==='remove'){
    const current=key==='del'?id:rec.id;
    if(!confirm('删除'+storage+'上的这份档案及页面和导出缓存？原始文件和已下载的资料不受影响。此操作无法撤销。'))return;
    await api('papers/'+current,'DELETE');
    if(key==='del')await navigate();else back('home');return;
  }
  if(key==='run'){
    await aiCheck();
    if(!ai.available)return help();
    const v=paperFields();
    await api('papers/'+rec.id+'/analyze','POST',{...v,revision:rec.revision,send_to_codex:true});
    return back('paper/'+rec.id);
  }
  if(key==='cancel'){
    if(confirm('停止尚未完成的诊断？试卷仍会保存在'+storage+'，已发送的页面无法撤回。')){await api('papers/'+rec.id+'/cancel','POST',{});toast('正在停止诊断…')}
    return;
  }
  if(key==='copy'){
    const d=await api('papers/'+rec.id+'/copy','POST',{});
    return back('paper/'+d.id);
  }
  if(key==='topic'){filter.query=id;$('#search').value=id;listResults();return}
  if(key==='metric'){
    const i=rec.questions.findIndex(q=>id==='num'?q.status!=='skip':q.status===id);
    if(i<0)return toast('暂无这类题目。');
    return back(detailsUrl(rec.id,'items',i));
  }
  if(['previous','next'].includes(key))return back(detailsUrl(rec.id,'items',selected+(key==='next'?1:-1)));
  if(key==='editinfo')return editInfo();
  if(key==='editq'||key==='addq')return editor(key==='editq'?selected:rec.questions.length);
  if(key==='saveq'){
    const a=values($('#edit')),variants=[0,1,2].map(i=>({stem:a['s'+i],solution:a['a'+i],figure:a['f'+i]}));
    const d=await patch({idx:+id,question:{...a,page:+a.page,variants}});
    rec=d;modal.close();back(detailsUrl(d.id,'items',+id));toast('复核已保存。下次导出将使用新内容，请按需修改总评。'); return;
  }
  if(key==='saveinfo'){
    const v=values($('#editmeta'));
    v.strengths=v.strengths.split('\n');v.suggestions=v.suggestions.split('\n');
    rec=await patch(v);modal.close();detail();toast('报告已更新。');return;
  }
  if(key==='period')return periodModal();
  if(key==='periodzip')return exportPeriod();
  if(key==='export')return exportList();
  if(key==='download')return download(id);
  if(!remote&&key==='quit'){
    if(!confirm('停止本机服务？下次可双击启动脚本重新打开。'))return;
    await api('quit','POST',{});clearTimeout(timer);modal.close();document.body.innerHTML='<div class="empty">已停止本机服务。您可以关闭本页。</div>';
  }
}
document.addEventListener('click',async e=>{
  const b=e.target.closest('[data-act]');if(!b)return;e.preventDefault();
  if(b.disabled||busy)return;
  busy=true;const key=b.dataset.act,original=b.innerHTML;
  try{
    if(['download','periodzip','run','split','applymask','saveq','copy','saveinfo','retry','check'].includes(key)){
      b.disabled=true;b.textContent=['download','periodzip'].includes(key)?'正在排版，请稍候…':['retry','check'].includes(key)?'正在连接…':'处理中…';
    }
    await action(key,b.dataset.id)
  }catch(err){toast(err.message,true);if(modal.open){let issue=$('.dialog-error',modal);if(!issue){issue=document.createElement('div');issue.className='dialog-error';modal.prepend(issue)}issue.textContent=err.message;modal.scrollTop=0}}
  finally{busy=false;if(b.disabled){b.disabled=false;b.innerHTML=original}if(connectionError)renderConnection()}
});
modal.addEventListener('click',e=>{if(e.target===modal){const b=modal.getBoundingClientRect();if(e.clientX<b.left||e.clientX>b.right||e.clientY<b.top||e.clientY>b.bottom)modal.close()}});
document.addEventListener('submit',e=>e.preventDefault());
document.addEventListener('change',e=>{if(e.target.dataset.filter){filter[e.target.dataset.filter]=e.target.value;listResults()}});
document.addEventListener('input',e=>{if(e.target.id==='search'){filter.query=e.target.value;listResults()}});
document.addEventListener('keydown',e=>{if(e.target.id==='drop'&&['Enter',' '].includes(e.key)&&!busy&&!connectionError){e.preventDefault();pick.click()}});
pick.onchange=()=>ingestFiles(Array.from(pick.files));
camera.onchange=()=>ingestFiles(Array.from(camera.files));
document.addEventListener('paste',e=>{if(e.clipboardData.files.length)ingestFiles(Array.from(e.clipboardData.files))});
for(const name of ['dragover','dragenter','dragleave','drop'])document.addEventListener(name,e=>{
  if(!e.dataTransfer?.types.includes('Files'))return;
  e.preventDefault();const drop=$('#drop');if(!drop)return;
  drop.classList.toggle('hover',name==='dragover'||name==='dragenter');
  if(name==='drop')ingestFiles(Array.from(e.dataTransfer.files))
});
window.addEventListener('hashchange',navigate);
draw();
if(remote){
  connect().catch(e=>toast(e.message,true));
  window.addEventListener('offline',()=>disconnected('手机网络已断开，请联网后刷新连接。'));
}else{
  api('health').then(x=>{device=x;return navigate()}).catch(e=>toast(e.message,true));
  aiCheck().catch(e=>toast(e.message,true));
}


function pageCheck(d){
  if(!Array.isArray(d.coverage))return '';
  const good=d.coverage.filter(x=>x.status==='checked').length;
  const lookup={checked:'已识别',partial:'部分可读',unreadable:'看不清'};
  return `<details class="pagecheck" ${good===d.pages.length?'':'open'}><summary>逐页核对　${good} / ${d.pages.length} 页已识别</summary>
    <p>以下是 AI 读到的题号，包含答对的题。点击对应行查看原卷，确认是否漏题。</p>
    ${d.pages.map((_,i)=>{
      const x=d.coverage.find(c=>c.page===i+1);
      return `<button data-act="preview" data-id="${i}"><span>第 ${i+1} 页</span><span>${esc(x?.numbers||'请对照原页')}</span><small class="${x?.status==='checked'?'ok':''}">${lookup[x?.status]||'未核实'}</small>${ic('chevron-right',15)}</button>`
    }).join('')}</details>`;
}
function periodModal(){
  const sets=[];
  for(const r of all){
    if(r.state!=='ready'||r.student==='未署名')continue;
    let set=sets.find(g=>g.student===r.student&&g.subject===r.subject);
    if(!set){set={student:r.student,subject:r.subject,papers:[]};sets.push(set)}
    set.papers.push(r);
  }
  const usable=sets.filter(s=>s.papers.length>1);
  if(!usable.length)return popup(`${modalHead('阶段复习')}<div class="inside guide"><h3>将多份试卷合成一套练习</h3>
    <p>同一学生、同一学科完成两份诊断后，可以选择近期的试卷，在${storage}上统计重复出错的知识点，生成一套新的四册资料。</p>
    <p>请为同一学生填写固定的姓名或代号。未署名的档案可在“编辑报告”中补填。</p>${btn('home','plus','新建诊断','primary wide')}</div>`);
  popup(`${modalHead('阶段复习')}<div class="inside period">
    <label>学生与学科<select id="period-group">${usable.map((g,i)=>`<option value="${i}" ${filter.student===g.student&&(!filter.subject||filter.subject===g.subject)?'selected':''}>${esc(g.student)} · ${esc(g.subject)}（${g.papers.length} 份）</option>`).join('')}</select></label>
    <p>选择 2 至 8 份不同的试卷。请避开同一试卷的重复诊断。</p>
    <div id="period-list"></div>
    <label class="pickmode"><input type="checkbox" id="onlyredo" checked>只合并重做题，排除复核题和题面存疑的题</label>
    <div id="period-count"></div>
    <p class="hint">${storage}合并已有资料，统计同名知识点，按试卷日期重新编号。无需再发送试卷，不消耗 AI 额度。</p>
    ${btn('periodzip','folder-down','生成阶段四册 · ZIP','primary wide')}</div>`);
  function populate(){
    const records=usable[+$('#period-group').value].papers;
    records.sort((a,b)=>b.date.localeCompare(a.date));
    $('#period-list').innerHTML=records.map((d,i)=>`<label><input type="checkbox" value="${d.id}" ${i<3?'checked':''}><span>${esc(d.title)}<small>${esc(d.date)} · ${d.count} 页</small></span><em>${count(d,'redo')} 道重做</em></label>`).join('');
    updatePeriod()
  }
  $('#period-group').onchange=populate;
  $('#onlyredo').onchange=$('#period-list').onchange=updatePeriod;
  populate();
}
function selectedPeriod(){
  return $$('#period-list input:checked').map(el=>all.find(x=>x.id===el.value))
}
function updatePeriod(){
  const papers=selectedPeriod(), redo=$('#onlyredo').checked;
  const n=papers.reduce((n,d)=>n+(redo?count(d,'redo'):d.questions.length),0);
  const warning=papers.length<2||papers.length>8?'请选择 2 至 8 份试卷':n>100?'一次最多 100 组，请减少试卷数':!n?'没有符合条件的题目':'';
  $('#period-count').textContent=warning||`已选 ${papers.length} 份　·　${n} 组原题　·　${n*3} 道变式`;
  $('[data-act=periodzip]').disabled=!!warning
}
async function exportPeriod(){
  const list=selectedPeriod();
  const file=await api('period','POST',{papers:list.map(r=>({id:r.id,revision:r.revision})),redo_only:$('#onlyredo').checked},true);
  deliver(file,[list[0].student,list[0].subject,'阶段复习'].join('_')+'.zip')
}
function deliver(file,filename){
  const link=document.createElement('a');link.href=URL.createObjectURL(file);
  link.download=filename.replace(/[\\/:*?"<>|]/g,'_');
  document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(link.href),60000);toast('文件已生成，请查看浏览器下载。')
}
