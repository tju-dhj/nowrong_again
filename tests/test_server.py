"""Local Flask API tests. No profile data, model calls or browser launches."""

import base64
import copy
import io
from pathlib import Path
import threading
import time
import zipfile

from PIL import Image
import pytest

import server


def synthetic_question(number="练习·1"):
    return {
        "page": 1, "number": number, "status": "redo", "topic": "简单方程",
        "stem": "求 $2x=8$ 的解。", "student_answer": "$x=16$",
        "evidence": "卷面结果为 16。", "diagnosis": "移项时误做乘法。",
        "solution": "两边同时除以 2 得 $x=4$。", "tip": "代回原式检查。",
        "figure": "",
        "variants": [{"stem": f"求 $2x={2*n}$ 的解。", "solution": f"$x={n}$", "figure": ""}
                     for n in (5, 7, 9)],
    }


def analysis_result():
    return {
        "summary": "复习等式的性质。", "strengths": ["会写方程。"],
        "warnings": ["请人工核对。"], "suggestions": ["将解代入方程。"],
        "questions": [synthetic_question()],
    }


def synthetic_image():
    stream = io.BytesIO()
    image = Image.new("RGB", (640, 360), "navy")
    image.paste("green", (320, 0, 640, 360))
    image.save(stream, "PNG")
    stream.seek(0)
    return stream


def wait_for_worker():
    until = time.monotonic() + 5
    while time.monotonic() < until:
        with server.LOCK:
            if not server.RUNS:
                return
        time.sleep(.01)
    pytest.fail("analysis worker did not exit")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "ROOT", tmp_path / "isolated-papers")
    monkeypatch.setattr(server, "RUNS", {})
    monkeypatch.setattr(server, "TOKEN", "fake-local-test-token")
    monkeypatch.setattr(server.app, "testing", True)
    monkeypatch.setattr(server.ai_engine, "status", lambda: {"available": True, "message": "fake"})
    server.initialize()
    client = server.app.test_client()
    client.environ_base["HTTP_X_PAPERSTUDY"] = server.TOKEN
    client.ai_calls, client.pdf_calls = [], []

    def fake_ai(pages, context, progress, cancelled):
        client.ai_calls.append((list(pages), dict(context)))
        progress(55, "模拟处理")
        return analysis_result()

    def fake_pdf(data, kind):
        client.pdf_calls.append((data["revision"], kind))
        return b"%PDF-1.7\n" + kind.encode() + b"\n%%EOF"

    monkeypatch.setattr(server.ai_engine, "analyze", fake_ai)
    monkeypatch.setattr(server, "export_pdf", fake_pdf)
    try:
        yield client
    finally:
        with server.LOCK:
            for event in server.RUNS.values():
                event.set()
        wait_for_worker()


def upload(client, **kw):
    data = {"student": "合成样本", "title": "模拟练习", "grade": "七年级", "subject": "数学",
            "focus": "检验步骤", "papers": (synthetic_image(), "private-name.png")}
    response = client.post("/api/upload", data={**data, **kw})
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def endpoint(paper):
    return "/api/papers/" + paper["id"]


def revision(paper, **kw):
    return {"revision": paper["revision"], **kw}


def begin(client, paper):
    start = client.post(endpoint(paper) + "/analyze", json=revision(paper, send_to_codex=True))
    assert start.status_code == 202 and start.json["state"] == "running"
    return start.json


def ready(client):
    p = upload(client)
    begin(client, p)
    wait_for_worker()
    current = client.get(endpoint(p)).json
    assert current["state"] == "ready" and current["progress"] == 100
    return current


def test_upload_stays_local_and_requires_explicit_send(client):
    assert client.get("/api/status").json["available"]
    p = upload(client)
    assert p["state"] == "draft" and len(p["pages"]) == 1
    assert client.get("/api/papers").json[0]["count"] == 1
    ep = endpoint(p)
    assert client.post(ep + "/export/report", json=revision(p)).status_code == 400
    for value in [False, "yes", 1, None]:
        assert client.post(ep + "/analyze", json=revision(p, send_to_codex=value)).status_code == 400
    assert not client.ai_calls and not client.pdf_calls
    begin(client, p)
    wait_for_worker()
    (images, context), = client.ai_calls
    assert context == {"subject": "数学", "grade": "七年级", "focus": "检验步骤"}
    assert len(images) == 1 and Path(images[0]).is_relative_to(server.ROOT)
    assert "private-name" not in images[0]
    assert client.get(ep).json["warnings"] == ["请人工核对。"]
    assert client.get("/api/health").json["active"] is False


def test_edit_draft_append_pages_and_reject_stale_updates(client):
    p = upload(client)
    ep = endpoint(p)
    changed = client.patch(ep, json=revision(p, title="新标题", grade="八年级", date="2026-06-30"))
    assert changed.status_code == 200
    assert client.patch(ep, json=revision(p, title="过期")).status_code == 409
    assert client.patch(ep, json=revision(changed.json, date="2026-02-30")).status_code == 400
    p = upload(client, id=p["id"], revision=changed.json["revision"])
    assert p["title"] == "新标题" and p["grade"] == "八年级" and len(p["pages"]) == 2
    assert client.post(ep + "/pages", json=revision(p, key=p["pages"][0], action="prev")).status_code == 400
    moved = client.post(ep + "/pages", json=revision(p, key=p["pages"][0], action="next")).json
    assert moved["pages"] == p["pages"][::-1]
    assert client.post(ep + "/pages", json=revision(p, key=p["pages"][1], action="remove")).status_code == 409
    assert client.get(ep).json["pages"] == moved["pages"] and not client.ai_calls


def test_rotate_split_redact_and_remove_delete_obsolete_jpegs(client):
    p = upload(client)
    ep = endpoint(p)
    old_page = p["pages"][0]
    base = ep + "/pages/"

    def convert(rec, action, **kw):
        payload = revision(rec, action=action, key=rec["pages"][0], **kw)
        result = client.post(ep + "/pages", json=payload)
        assert result.status_code == 200, result.json
        return result.json

    def get_image(key, suffix=""):
        resp = client.get(base + key + suffix)
        assert resp.mimetype == "image/jpeg"
        return Image.open(io.BytesIO(resp.data))

    assert get_image(old_page, "?thumb").width == 520
    p = convert(p, "right")
    assert get_image(p["pages"][0]).size == (360, 640)
    assert client.get(base + old_page).status_code == 404
    p = convert(p, "left")
    p = convert(p, "split")
    assert len(p["pages"]) == 2 and get_image(p["pages"][0]).size == (320, 360)
    key = p["pages"][0]
    bad = revision(p, action="redact", key=key, box=[.2, .1, 1.1, .4])
    assert client.post(ep + "/pages", json=bad).status_code == 400
    p = convert(p, "redact", box=[0, 0, .4, .5])
    assert min(get_image(p["pages"][0]).getpixel((20, 20))) > 245
    assert client.get(base + key + "?thumb").status_code == 404
    assert not list((server.ROOT / p["id"]).glob(key + "*.jpg"))
    p = convert(p, "remove")
    assert len(list((server.ROOT / p["id"]).glob("*.jpg"))) == 2
    payload = revision(p, key=p["pages"][0], action="remove")
    assert client.post(ep + "/pages", json=payload).status_code == 400


def test_invalid_files_do_not_leave_a_draft(client):
    bad = [(synthetic_image(), "a.png"), (io.BytesIO(b"not an image"), "b.jpg")]
    assert client.post("/api/upload", data={"papers": bad}).status_code == 400
    assert client.post("/api/upload", data={}).status_code == 400
    assert not list(server.ROOT.iterdir())
    assert not client.ai_calls


def test_cancel_blocks_overlapping_launch_writes_and_deletion(client, monkeypatch):
    started = threading.Event()

    def fake_blocking(pages, context, progress, cancelled):
        progress(45, "模拟处理中")
        started.set()
        deadline = time.monotonic() + 4
        while not cancelled() and time.monotonic() < deadline:
            time.sleep(.01)
        return analysis_result()  # Simulate provider returning data despite cancellation.

    monkeypatch.setattr(server.ai_engine, "analyze", fake_blocking)
    p, other = upload(client), upload(client)
    active = begin(client, p)
    assert started.wait(1)
    ep = endpoint(p)
    assert client.get(ep).json["progress"] == 45
    assert client.delete(ep).status_code == 400
    assert client.patch(ep, json=revision(active, title="并发修改")).status_code == 400
    assert client.post(endpoint(other) + "/analyze", json=revision(other, send_to_codex=True)).status_code == 409
    assert client.post(ep + "/cancel").json["ok"]
    wait_for_worker()
    stopped = client.get(ep).json
    assert stopped["state"] == "draft" and stopped["questions"] == []
    assert stopped["pages"] == p["pages"]


def test_failed_and_interrupted_runs_are_retryable(client, monkeypatch):
    p = upload(client)
    ep = endpoint(p)
    with monkeypatch.context() as mp:
        def fail(*_args):
            raise server.ai_engine.AnalysisError("模拟失败")

        mp.setattr(server.ai_engine, "analyze", fail)
        begin(client, p)
        wait_for_worker()
        assert client.get(ep).json["state"] == "failed"
        assert "模拟失败" in client.get(ep).json["message"]
    raw = server.read(p["id"])
    raw["state"] = "running"
    server.save(raw)
    server.initialize()
    interrupted = client.get(ep).json
    assert interrupted["state"] == "failed" and interrupted["pages"] == p["pages"]
    begin(client, interrupted)
    wait_for_worker()
    assert client.get(ep).json["state"] == "ready"


def test_review_validation_manual_add_and_skip(client):
    rec = ready(client)
    ep = endpoint(rec)
    q = rec["questions"][0]
    for invalid in [{"status": "unknown"}, {"page": 9}, {"page": True},
                    {"variants": q["variants"][:2]}, {"stem": ""}]:
        payload = revision(rec, idx=0, question={**q, **invalid})
        assert client.patch(ep, json=payload).status_code == 400
    payload = revision(rec, idx=0, question={**q, "status": "skip"})
    skipped = client.patch(ep, json=payload).json
    assert skipped["questions"][0]["checked"] is True
    assert not client.get("/api/papers").json[0]["questions"]
    payload = revision(skipped, idx=1, question=synthetic_question("补题·2"))
    rec = client.patch(ep, json=payload).json
    assert len(rec["questions"]) == 2
    assert client.get("/api/papers").json[0]["questions"][0]["idx"] == 1
    assert client.post(ep + "/pages", json=revision(rec, action="split", key=rec["pages"][0])).status_code == 400


def test_export_cache_zip_revision_and_deletion(client):
    rec = ready(client)
    ep = endpoint(rec)
    pdf = client.post(ep + "/export/original", json=revision(rec))
    assert pdf.mimetype == "application/pdf" and pdf.data.startswith(b"%PDF")
    assert pdf.headers["Content-Disposition"].startswith("attachment")
    archive = client.post(ep + "/export/all", json=revision(rec))
    assert archive.mimetype == "application/zip"
    with zipfile.ZipFile(io.BytesIO(archive.data)) as z:
        assert z.testzip() is None and len(z.namelist()) == 4
        assert all(name.endswith(".pdf") and "/" not in name for name in z.namelist())
    assert len(client.pdf_calls) == 4
    current = client.patch(ep, json=revision(rec, summary="复核后", suggestions=["再做一次"])).json
    assert not list((server.ROOT / rec["id"]).glob("*.pdf"))
    assert client.post(ep + "/export/original", json=revision(rec)).status_code == 409
    assert client.post(ep + "/export/report", json=revision(current)).status_code == 200
    assert len(client.pdf_calls) == 5
    assert client.post(ep + "/export/unknown", json=revision(current)).status_code == 400
    duplicate = client.post(ep + "/copy").json
    assert duplicate["state"] == "draft" and not duplicate["questions"]
    assert duplicate["pages"] != rec["pages"] and duplicate["id"] != rec["id"]
    assert client.delete(ep).json["ok"]
    assert client.get(ep).status_code == 404 and not (server.ROOT / rec["id"]).exists()
    assert client.get(endpoint(duplicate)).status_code == 200
    assert client.get(ep + "/pages/" + rec["pages"][0]).status_code == 404


def test_pdf_never_cached_if_revision_changes_during_render(client, monkeypatch):
    rec = ready(client)
    ep = endpoint(rec)

    def fake_change(data, kind):
        with server.LOCK:
            updated = copy.deepcopy(data)
            updated["title"] = "新标题"
            server.save(updated)
        return b"%PDF-stale"

    monkeypatch.setattr(server, "export_pdf", fake_change)
    assert client.post(ep + "/export/key", json=revision(rec)).status_code == 409
    assert not list((server.ROOT / rec["id"]).glob("*.pdf"))


def test_cross_origin_token_host_and_bad_record_ids(client):
    fresh = server.app.test_client()
    assert fresh.post("/api/upload").status_code == 403
    assert fresh.post("/api/upload", headers={"X-PaperStudy": "expired"}).status_code == 403
    assert client.post("/api/upload", headers={"Origin": "https://untrusted.invalid"}).status_code == 403
    assert client.get("/api/papers", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.get("/api/papers", headers={"Host": "untrusted.invalid"}).status_code == 403
    assert client.get("/api/papers/bad-id").status_code == 404
    assert not client.ai_calls


def test_untrusted_text_kept_as_json_and_not_executable_svg(client):
    rec = ready(client)
    ep = endpoint(rec)
    script = "<script>example</script>"
    q = dict(rec["questions"][0], stem=script, figure="P A 40 20\nT 70 50 " + script)
    response = client.patch(ep, json=revision(rec, idx=0, question=q, student=script))
    assert response.mimetype == "application/json"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert "script-src 'self'" in response.headers["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json["student"] == script and response.json["questions"][0]["stem"] == script
    drawing = response.json["questions"][0]["drawing"].split(",")[1]
    assert "<script" not in base64.b64decode(drawing).decode()


def test_entry_from_link_does_not_allow_cross_origin_api(client):
    headers={"Sec-Fetch-Site":"cross-site","Sec-Fetch-Mode":"navigate","Sec-Fetch-Dest":"document"}
    assert client.get('/',headers=headers).status_code == 200
    assert client.get('/api/papers',headers=headers).status_code == 403
    assert client.get('/',headers={**headers,'Sec-Fetch-Dest':'iframe'}).status_code == 403


def test_paper_coverage(client, monkeypatch):
    rows=[dict(page=1,status='checked',numbers='第 1 题')]
    monkeypatch.setattr(server.ai_engine,'analyze',lambda *a:dict(analysis_result(),coverage=rows))
    p=ready(client)
    assert p['coverage']==rows and p['message']=='诊断完成'
    rows[0]['status']='partial'
    p=ready(client)
    assert p['coverage']==rows and p['message']=='部分页面待核对'


def test_period_is_scoped_versioned_and_local(client,monkeypatch):
    a,b=ready(client),ready(client)
    request=dict(redo_only=True,papers=[dict(id=p['id'],revision=p['revision']) for p in (a,b)])
    captured=[]
    def render(report,k):
        captured.append(copy.deepcopy(report))
        return b'%PDF-1.7'
    monkeypatch.setattr(server,'export_pdf',render)
    response=client.post('/api/period',json=request)
    assert response.status_code==200 and len(zipfile.ZipFile(io.BytesIO(response.data)).namelist())==4
    assert len(captured)==4 and len(client.ai_calls)==2
    report=captured[0]
    assert [q['paper_ref'] for q in report['questions']]==['卷1','卷2']
    assert '简单方程' in report['summary'] and len(report['sources'])==2
    assert client.get(endpoint(a)).json==a
    assert client.post('/api/period',json=dict(request,papers=request['papers'][:1]*2)).status_code==400
    b=client.patch(endpoint(b),json=revision(b,student='另一名学生')).json
    assert client.post('/api/period',json=request).status_code==409
    request['papers'][1]['revision']=b['revision']
    assert client.post('/api/period',json=request).status_code==400
    b=client.patch(endpoint(b),json=revision(b,student=a['student'],subject='英语')).json
    request['papers'][1]['revision']=b['revision']
    assert client.post('/api/period',json=request).status_code==400
    assert len(captured)==4 and len(client.ai_calls)==2


def test_period_filters():
    a,b=({'id':i,'student':'A','subject':'数学','grade':'初二','date':'2026-01-01','created':'2026-01-01',
          'title':i,'strengths':[],'suggestions':[],'warnings':[],'state':'ready',
          'questions':[dict(synthetic_question(),status=status) for status in ('redo','review','skip','doubt')]}
         for i in ('a','b'))
    assert len(server.combine([a,b],True)['questions'])==2
    assert len(server.combine([a,b],False)['questions'])==6
    a['student']=b['student']='未署名'
    with pytest.raises(ValueError): server.combine([a,b],True)

