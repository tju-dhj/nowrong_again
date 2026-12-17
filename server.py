"""戴博士学情系统 - 仅监听本机的试卷诊断工作台。"""
import base64
import copy
import io
import json
import logging
import os
from pathlib import Path
import re
import secrets
import shutil
import tempfile
import threading
import time
import uuid
import zipfile
from datetime import date, datetime
from functools import wraps
from flask import Flask, request, jsonify, send_file, Response, abort
from werkzeug.exceptions import HTTPException
import ingest
import ai_engine
from period import combine
from exports import export_pdf, figure_svg

HERE = Path(__file__).resolve().parent
ROOT = Path(os.getenv("PAPERSTUDY_DATA") or Path(os.getenv('LOCALAPPDATA', Path.home())) / "PaperStudy").resolve()
PORT = int(os.getenv("PAPERSTUDY_PORT", "17736"))
BOOKS = {"report":"学情诊断报告","original":"错题重做册","variant":"举一反三练习册","key":"答案与解析"}
LABELS = {"redo":"重做","review":"复核","doubt":"题面存疑","skip":"不收录"}
LOCK = threading.RLock()
RENDER = threading.BoundedSemaphore(2)
RUNS = {}
MOBILE = {'state':'disabled'}
TOKEN = secrets.token_urlsafe(30)
app = Flask(__name__, static_folder="static")
app.config["MAX_CONTENT_LENGTH"] = ingest.MAX_TOTAL_BYTES + 1024*1024
app.config["MAX_FORM_PARTS"] = 20
app.json.ensure_ascii = False

class Invalid(Exception):
    def __init__(self, message, code=400):
        self.message, self.code = message, code

def require(value, message, code=400):
    if not value:
        raise Invalid(message,code)

def now():
    return datetime.now().isoformat(timespec='seconds')

def uid():
    return uuid.uuid4().hex

def folder(pid):
    require(re.fullmatch("[a-f0-9]{32}",pid or ""), "找不到这次诊断。",404)
    return ROOT / pid

def read(pid):
    path=folder(pid)/"paper.json"
    require(path.is_file(),"该记录已删除或不存在。",404)
    return json.loads(path.read_text(encoding='utf-8'))

def atomic(path, binary):
    temp=path.with_suffix("."+uid()+".tmp")
    try:
        temp.write_bytes(binary)
        os.replace(temp,path)
    finally:
        temp.unlink(missing_ok=True)

def save(rec, *, bump=True):
    path=folder(rec['id'])
    path.mkdir(parents=True,exist_ok=True)
    if bump:
        rec["revision"]=rec.get("revision",0)+1
        rec["updated"]=now()
    atomic(path/"paper.json",json.dumps(rec,ensure_ascii=False).encode())
    if bump:
        for p in path.glob("v*-*.pdf"):
            if not p.name.startswith(f'v{rec["revision"]}-'):
                p.unlink(missing_ok=True)

def initialize():
    ROOT.mkdir(parents=True,exist_ok=True)
    for path in ROOT.glob('*/paper.json'):
        if not re.fullmatch('[a-f0-9]{32}',path.parent.name): continue
        try:
            rec=read(path.parent.name)
            if rec['state']=='running':
                rec.update(state='failed',progress=0,message='上次诊断被中断，试卷已保存，可重新开始。')
                save(rec)
            cleanup(rec)
        except (OSError, ValueError, KeyError):
            logging.warning("一条历史记录无法读取，已保留原文件。")

def putpage(pid,raw):
    h=folder(pid)
    h.mkdir(parents=True,exist_ok=True)
    key=uid()
    small=ingest.thumbnail(raw)
    atomic(h/(key+'.jpg'),raw)
    atomic(h/(key+'.thumb.jpg'),small)
    return key

def cleanup(rec):
    ids=set(rec['pages'])
    for p in folder(rec['id']).glob('*.jpg'):
        if p.name.split('.')[0] not in ids: p.unlink(missing_ok=True)

def newpaper(fields):
    obj=dict(id=uid(),state="draft",progress=0,message="",pages=[],created=now(),
             summary="",strengths=[],suggestions=[],warnings=[],questions=[])
    metadata(obj, fields)
    return obj

def metadata(rec, data):
    for field,default,n in [('student','未署名',42),('subject','数学',20),('grade','八年级上',24),
                            ('title','试卷诊断',90),('date',date.today().isoformat(),10),('focus','',360)]:
        value=data.get(field,rec.get(field,default))
        require(isinstance(value,str) and len(value.strip())<=n,'名称或补充要求过长，请精简。')
        rec[field]=value.strip() or default
    try: date.fromisoformat(rec['date'])
    except ValueError: raise Invalid('请选择正确的日期。')

def valid_question(item, page_count):
    require(isinstance(item,dict),'题目格式有误。')
    q={}
    require(type(item.get('page')) is int and 1<=item['page']<=page_count,'请检查来源页码。')
    q['page']=item['page']
    require(isinstance(item.get('status'),str) and item['status'] in LABELS,'题目分类无效。')
    q['status']=item['status']
    def line(src,dest,key,n,needed=False):
        v=src.get(key,"")
        require(isinstance(v,str) and len(v)<=n, '文字格式错误或超出长度限制。')
        require(not needed or v.strip(),'题号、主题、题干和解答请填写完整。')
        dest[key]=v.strip()
    for k,n in [('number',160),('topic',240),('stem',9000),('solution',12000),('tip',3500),('figure',5000),('student_answer',5000),('evidence',5000),('diagnosis',5000)]:
        line(item,q,k,n,k in ['number','topic','stem','solution'])
    variants=item.get('variants')
    require(isinstance(variants,list) and len(variants)==3,'每题需要 3 道变式。')
    q['variants']=[]
    for v in variants:
        require(isinstance(v,dict),'变式格式有误。')
        child={}
        for k,n in [('stem',9000),('solution',12000),('figure',5000)]:
            line(v,child,k,n,k!='figure')
        q['variants'].append(child)
    return q

def with_svg(rec):
    rec=copy.deepcopy(rec)
    for q in rec.get('questions',[]):
        for item in [q,*q.get('variants',[])]:
            if item.get('figure'):
                try:
                    svg=figure_svg(item['figure'])
                    if svg: item['drawing']="data:image/svg+xml;base64,"+base64.b64encode(svg.encode()).decode()
                except (TypeError,ValueError,OverflowError):
                    pass
    return rec

def summary(rec):
    obj={key:rec[key] for key in ['id','title','date','student','subject','grade','state','progress','message','revision','created','updated']}
    obj['first']=next(iter(rec['pages']),None)
    obj['count']=len(rec['pages'])
    obj['questions']=[dict(idx=i,**{k:q.get(k,'') for k in ('number','status','stem','topic','page')})
                      for i,q in enumerate(rec.get('questions',[])) if q['status']!='skip']
    return obj

def body():
    require(request.content_length is None or request.content_length<=5_000_000,'编辑内容过长。')
    data=request.get_json()
    require(isinstance(data,dict),'请求格式错误。')
    return data

def match_version(data,rec):
    require(str(data.get('revision'))==str(rec['revision']),'该记录已在其他窗口更新，请刷新后再试。',409)

@app.errorhandler(Exception)
def error(e):
    if isinstance(e,Invalid):return jsonify(error=e.message),e.code
    if isinstance(e,HTTPException):
        return jsonify(error={413:'文件超过 96 MB，请分批上传。',404:'内容未找到。'}.get(e.code,'请求格式错误。')),e.code
    logging.exception("操作未完成")
    return jsonify(error="操作未完成，请检查可用磁盘空间或重新打开戴博士学情系统。"),500

@app.before_request
def check_origin():
    hosts=[f"127.0.0.1:{PORT}",f"localhost:{PORT}"]
    if app.testing:hosts.append('localhost')
    require(request.host in hosts,'请从本机启动戴博士学情系统。',403)
    direct_entry = request.path == '/' and request.method == 'GET' and request.headers.get('Sec-Fetch-Mode') == 'navigate' and request.headers.get('Sec-Fetch-Dest') == 'document'
    require(direct_entry or request.headers.get("Sec-Fetch-Site") not in ('cross-site','same-site'),'当前页面无访问权限。',403)
    if request.method not in ('HEAD','GET'):
        require(request.headers.get('X-PaperStudy')==TOKEN,'窗口已过期，请刷新页面。',403)
        origin=request.headers.get("Origin")
        require(not origin or origin=="http://"+request.host,'来源不匹配。',403)

@app.after_request
def safety_headers(res):
    res.headers["Content-Security-Policy"]="default-src 'self'; script-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; font-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'; connect-src 'self'"
    res.headers["X-Content-Type-Options"]="nosniff"
    res.headers["Referrer-Policy"]="no-referrer"
    res.headers["Cross-Origin-Resource-Policy"]="same-origin"
    if not request.path.startswith('/static/vendor/'):res.headers['Cache-Control']='no-store'
    return res

@app.get('/')
def home():
    return Response((HERE/'static/index.html').read_text(encoding='utf8').replace('@@TOKEN@@',TOKEN),mimetype='text/html')

@app.get('/api/health')
def health():
    return jsonify(app='PaperStudy',version=2,heic=ingest.HEIC_AVAILABLE,active=bool(RUNS),mobile=MOBILE['state'])

@app.get('/api/status')
def engine():
    return jsonify(ai_engine.status())

@app.get('/api/papers')
def listing():
    with LOCK:
        allitems=[]
        for p in ROOT.glob("*/paper.json"):
            try: allitems.append(summary(read(p.parent.name)))
            except (ValueError,KeyError,OSError,Invalid):continue
    return jsonify(sorted(allitems,key=lambda a:a['updated'],reverse=True))

@app.get('/api/papers/<pid>')
def detail(pid):
    with LOCK: obj=read(pid)
    return jsonify(with_svg(obj))

@app.get('/api/papers/<pid>/pages/<key>')
def page(pid,key):
    with LOCK:
        rec=read(pid)
        require(key in rec['pages'],'页面不存在。',404)
        path=folder(pid)/(key+('.thumb.jpg' if 'thumb' in request.args else '.jpg'))
        raw=path.read_bytes()
    return Response(raw,mimetype='image/jpeg')

@app.post('/api/upload')
def upload():
    filelist=request.files.getlist("papers")
    require(1<=len(filelist)<=12,'请选择 1 至 12 页试卷。')
    try: imgs=ingest.ingest([(f.filename,f.read(ingest.MAX_FILE_BYTES+1)) for f in filelist])
    except ValueError as exc: raise Invalid(str(exc))
    with LOCK:
        pid=request.form.get('id')
        rec=read(pid) if pid else newpaper(request.form)
        if pid:
            match_version(request.form,rec)
            require(rec['state'] in ('draft','failed'),'只可向未诊断的试卷追加页面。')
        require(len(rec['pages'])+len(imgs)<=12,'每份最多 12 页，请分批上传。')
        try:
            rec['pages']+=[putpage(rec['id'],img) for img in imgs]
            rec.update(state="draft",message='')
            save(rec)
        except OSError:
            if (folder(rec['id'])/'paper.json').exists():cleanup(read(rec['id']))
            else:cleanup(dict(id=rec['id'],pages=[]))
            raise
    return jsonify(rec)

@app.post('/api/papers/<pid>/pages')
def change_page(pid):
    data=body()
    with LOCK:
        rec=read(pid);match_version(data,rec)
        require(rec['state'] in ('draft','failed'),'仅能编辑尚未诊断的页面。')
        op,key=data.get('action'),data.get('key')
        pages=rec['pages']
        require(key in pages,'页面已变动，请刷新。',409)
        idx=pages.index(key)
        if op=='remove':
            require(len(pages)>1,'仅剩一页，可使用“清空”删除这份草稿。')
            pages.pop(idx)
        elif op in ['prev','next']:
            dest=idx+(-1 if op=='prev' else 1)
            require(0<=dest<len(pages),'已到边界。')
            pages[idx],pages[dest]=pages[dest],pages[idx]
        else:
            binary=(folder(pid)/(key+'.jpg')).read_bytes()
            try:
                if op=='split':
                    require(len(pages)<12,'拆分后不能超过 12 页。')
                    parts=ingest.split(binary)
                elif op in ('left','right'):parts=[ingest.rotate(binary,op=='right')]
                elif op=='redact':
                    box=data.get('box')
                    require(isinstance(box,list) and len(box)==4 and all(type(x) in [int,float] and 0<=x<=1 for x in box),'遮挡范围无效。')
                    parts=[ingest.redact(binary,tuple(box))]
                else:raise Invalid('不支持的操作。')
            except ValueError as exc:raise Invalid(str(exc))
            pages[idx:idx+1]=[putpage(pid,p) for p in parts]
        rec.update(state='draft',message='')
        save(rec);cleanup(rec)
    return jsonify(rec)


def do_analysis(pid, event):
    def notify(progress, message):
        with LOCK:
            rec=read(pid)
            if event.is_set():return
            rec.update(progress=progress,message=message)
            save(rec,bump=False)
    try:
        with LOCK:
            rec=read(pid)
            inputs=[str(folder(pid)/(p+'.jpg')) for p in rec['pages']]
            context={k:rec[k] for k in ['subject','grade','focus']}
        result=ai_engine.analyze(inputs,context,notify,event.is_set)
        with LOCK:
            if event.is_set():raise ai_engine.AnalysisCancelled()
            questions=[valid_question(q,len(inputs)) for q in result['questions']]
            rec.update({k:result[k] for k in ('strengths','suggestions','summary','warnings')})
            scans=result.get('coverage',[])
            rec['coverage']=scans
            incomplete=len({r['page'] for r in scans if r['status']=='checked'}) < len(inputs)
            rec.update(questions=questions,state='ready',progress=100,
                       message="部分页面待核对" if incomplete else "诊断完成",completed=now())
            save(rec)
    except Exception as exc:
        if isinstance(exc,ai_engine.AnalysisError):msg=str(exc)
        else:
            msg='本次识别不完整，请检查页面方向，尝试减少页数后重新诊断。'
            logging.exception('批次处理出错')
        with LOCK:
            rec=read(pid)
            rec.update(state="draft" if event.is_set() else "failed",progress=0,
                       message='诊断已停止，试卷保留在本机。' if event.is_set() else msg)
            save(rec)
    finally:
        with LOCK:RUNS.pop(pid,None)

@app.post('/api/papers/<pid>/analyze')
def start(pid):
    data=body()
    require(data.get('send_to_codex') is True,'开始前请确认在线分析。')
    with LOCK:
        rec=read(pid);match_version(data,rec)
        require(rec['state'] in ('draft','failed') and rec['pages'],'请选择待诊断的试卷。')
        require(not RUNS,'另有试卷在诊断中，请稍后再试。',409)
        metadata(rec,data)
        event=threading.Event()
        rec.update(state='running',progress=1,message="正在准备试卷",started=now())
        save(rec)
        RUNS[pid]=event
        try:
            threading.Thread(target=do_analysis,args=(pid,event),daemon=True).start()
        except RuntimeError:
            RUNS.pop(pid,None)
            rec.update(state='failed',progress=0,message='本机任务未能启动，请稍后重试。')
            save(rec)
            raise Invalid(rec['message'],503)
    return jsonify(rec),202

@app.post('/api/papers/<pid>/cancel')
def stop(pid):
    with LOCK:
        if pid in RUNS: RUNS[pid].set()
    return jsonify(ok=True)

@app.post('/api/papers/<pid>/copy')
def duplicate(pid):
    with LOCK:
        src=read(pid)
        new=newpaper(src)
        new['title']=new['title'][:82]+" · 复查"
        for key in src['pages']:
            new['pages'].append(putpage(new['id'],(folder(pid)/(key+'.jpg')).read_bytes()))
        save(new)
    return jsonify(new)

@app.patch('/api/papers/<pid>')
def update(pid):
    data=body()
    with LOCK:
        rec=read(pid);match_version(data,rec)
        require(rec['state']!='running','请等待本次诊断结束。')
        metadata(rec,data)
        if 'question' in data:
            require(rec['state']=='ready','只能复核已完成的记录。')
            idx=data.get('idx')
            require(type(idx) is int and 0<=idx<=len(rec['questions']),'题目不存在。')
            q=valid_question(data['question'],len(rec['pages']))
            q['checked']=True
            if idx==len(rec['questions']):rec['questions'].append(q)
            else:rec['questions'][idx]=q
        if 'summary' in data:
            require(isinstance(data['summary'],str) and len(data['summary'])<=40000,'摘要过长。')
            rec['summary']=data['summary'].strip()
            for k in ['suggestions','strengths']:
                if k in data:
                    require(isinstance(data[k],list) and len(data[k])<=60 and all(isinstance(s,str) and len(s)<=4000 for s in data[k]),'文本过长。')
                    rec[k]=[s.strip() for s in data[k] if s.strip()]
        save(rec)
    return jsonify(with_svg(rec))

@app.delete('/api/papers/<pid>')
def delete(pid):
    with LOCK:
        rec=read(pid)
        require(pid not in RUNS,'请先取消正在运行的诊断。')
        p=folder(pid)
        require(p.resolve().parent==ROOT and not p.is_symlink(),'记录目录异常。',403)
        shutil.rmtree(p)
    return jsonify(ok=True)

def pdf(rec, kind):
    pid=rec['id'];rev=rec['revision']
    path=folder(pid)/f'v{rev}-dai2-{kind}.pdf'
    with RENDER:
        with LOCK:
            require(read(pid)['revision']==rev,'内容已更新，请重新下载。',409)
            if path.exists():return path.read_bytes()
        try: raw=export_pdf(rec,kind)
        except Exception as exc:
            logging.exception('PDF output')
            raise Invalid('PDF 生成失败，请检查本机 Chrome 或 Edge 是否可用，并重试。',500) from exc
        with LOCK:
            require(read(pid)['revision']==rev,'内容已更新，请重新下载。',409)
            atomic(path,raw)
    return raw

@app.post('/api/papers/<pid>/export/<kind>')
def download(pid,kind):
    data=body()
    with LOCK:
        rec=read(pid);match_version(data,rec)
        require(rec['state']=='ready','诊断完成后可导出。')
    require(kind in BOOKS or kind=='all','未知导出格式。')
    label=re.sub(r'[\\/:*?"<>|\x00-\x1f]', '_',rec['student']+'_'+rec['title'])[:65]
    if kind=='all':
        out=io.BytesIO()
        with zipfile.ZipFile(out,'w',compression=zipfile.ZIP_DEFLATED) as z:
            for idx,(k,caption) in enumerate(BOOKS.items(),1):
                z.writestr(f'{idx:02d}_{caption}.pdf',pdf(rec,k))
        out.seek(0)
        return send_file(out,mimetype="application/zip",as_attachment=True,download_name=label+"_四册资料.zip")
    return send_file(io.BytesIO(pdf(rec,kind)),mimetype="application/pdf",as_attachment=True,
                     download_name=label+"_"+BOOKS[kind]+".pdf")

@app.post('/api/period')
def period_export():
    data=body()
    selection=data.get('papers')
    require(isinstance(selection,list) and 2<=len(selection)<=8,'请选 2 至 8 份试卷。')
    require(type(data.get('redo_only')) is bool,'请核对题目筛选条件。')
    with LOCK:
        sources=[]
        for ref in selection:
            require(isinstance(ref,dict) and isinstance(ref.get('id'),str),'请核对勾选的试卷。')
            rec=read(ref['id'])
            match_version(ref,rec)
            sources.append(rec)
        try: report=combine(sources,data['redo_only'])
        except ValueError as exc: raise Invalid(str(exc))
    out=io.BytesIO()
    with RENDER, zipfile.ZipFile(out,'w',compression=zipfile.ZIP_DEFLATED) as z:
        for idx,(k,caption) in enumerate(BOOKS.items(),1):
            try: raw=export_pdf(report,k)
            except Exception as exc:
                logging.exception('period output')
                raise Invalid('合并排版未完成，请确认 Chrome 或 Edge 可用，或减少本次试卷数。',500) from exc
            z.writestr(f'{idx:02d}_{caption}.pdf',raw)
    with LOCK:
        for ref in selection: match_version(ref,read(ref['id']))
    out.seek(0)
    return send_file(out,mimetype="application/zip",as_attachment=True,download_name='阶段复习_四册资料.zip')

@app.post('/api/quit')
def quit_service():
    require(not RUNS,'有任务还在运行，请先取消诊断。',409)
    if not app.testing: threading.Timer(1.0,lambda: os._exit(0)).start()
    return jsonify(ok=True)

def start_mobile_link():
    """Only run on the paired desktop. Never make the local server a public listener."""
    if os.name!='nt' or os.getenv('PAPERSTUDY_DATA') or PORT!=17736:
        return
    marker=ROOT/'mobile-install.txt'
    if not marker.exists() or marker.read_text(encoding='utf-8').strip()!=str(HERE):
        return
    try:
        import mobile_credentials, mobile_bridge
        creds=mobile_credentials.load()
        if not creds:return
        MOBILE['state']='connecting'
        for attempt in range(40):
            if mobile_bridge._alive(PORT):break
            time.sleep(.25)
        mobile_bridge.run(*creds,port=PORT,event_callback=lambda state:MOBILE.update(state=state))
    except Exception:
        MOBILE['state']='offline'
        logging.warning('个人手机连接未能启动，本机功能不受影响。')

def run():
    import waitress
    initialize()
    threading.Thread(target=start_mobile_link,name='paired-phone',daemon=True).start()
    waitress.serve(app,host='127.0.0.1',port=PORT,threads=6,
                   max_request_body_size=100*1024*1024,channel_timeout=450,expose_tracebacks=False)

if __name__=='__main__':run()

