"""Offline contract tests using synthetic material. These never invoke Codex."""
import json
import subprocess
import threading
from pathlib import Path

import pytest

import ai_engine as ai


def item(page=1, number="周练·第1题"):
    return dict(
        number=number, page=page, status="redo", topic="解方程", stem="解 $2x=4$。",
        student_answer="$x=8$", evidence="可见答案 8", diagnosis="把除法写为乘法。",
        solution="两边除以 2，得 $x=2$。", tip="代回后等式成立吗？", figure="",
        variants=[{"stem": f"解 $2x={n * 2}$。", "solution": f"$x={n}$", "figure": ""}
                  for n in (3, 4, 5)],
    )


def report(*qs):
    pages = list(dict.fromkeys(q["page"] for q in qs)) or [1]
    coverage = [dict(page=n, status="checked", numbers="周练 1") for n in pages]
    return dict(summary="针对等式复习。", strengths=[], suggestions=["验算。"], warnings=[],
                coverage=coverage, questions=list(qs))


def run(monkeypatch, fake, n=1, cancelled=lambda: False):
    monkeypatch.setattr(ai, "status", lambda: dict(available=True, message="ok"))
    monkeypatch.setattr(ai, "_infer", fake)
    progress = []
    result = ai.analyze(["imaginary.jpg"] * n, {}, lambda x, _: progress.append(x), cancelled)
    assert progress == sorted(progress)
    assert progress[-1] < 100
    return result


def test_real_adapter_isolated_without_network(monkeypatch, tmp_path):
    p = tmp_path / "student-private-name.jpg"
    p.write_bytes(b"synthetic")
    monkeypatch.setenv("TEST_PASSWORD", "do-not-forward")
    monkeypatch.setenv("OPENAI_API_KEY", "do-not-forward")
    monkeypatch.setattr(ai, "_executable", lambda: "codex.exe")
    directories = []

    class Process:
        returncode = 0

        def __init__(self, args, cwd, stdin, env, **kw):
            directories.append(Path(cwd))
            assert args[:4] == ["codex.exe", "-a", "never", "exec"]
            assert args[-4:] == ["-i", "page-3.jpg", "--", "-"]
            assert set(["read-only", "--ephemeral", "--ignore-user-config", "--output-schema",
                        "shell_tool", "apps", "plugins", "hooks", "mcp_servers={}",
                        'web_search="disabled"']).issubset(args)
            assert not kw["shell"]
            assert "TEST_PASSWORD" not in env and "OPENAI_API_KEY" not in env
            prompt = stdin.read().decode()
            assert "测试年级" in prompt and "学生全名" not in prompt
            assert "student-private-name" not in repr(args)
            assert (cwd / "page-3.jpg").read_bytes() == b"synthetic"
            assert (cwd / "schema.json").is_file()
            (cwd / "result.json").write_text(json.dumps(report(item(3))), encoding="utf8")

        def poll(self):
            return self.returncode

    monkeypatch.setattr(ai.subprocess, "Popen", Process)
    result = ai._infer([(3, str(p))], {"grade": "测试年级", "name": "学生全名"}, threading.Event())
    assert result["questions"][0]["page"] == 3
    assert not directories[0].exists()
    assert p.exists()


def test_multi_image_cli_and_inventory_contract():
    cmd = ai._command("codex.exe", [3, 4])
    assert cmd[-6:] == ["-i", "page-3.jpg", "-i", "page-4.jpg", "--", "-"]
    assert "coverage" in ai._SCHEMA["required"]
    schema = ai._SCHEMA["properties"]["coverage"]["items"]
    assert set(schema["required"]) == {"page", "status", "numbers"}
    assert set(schema["properties"]["status"]["enum"]) == {"checked", "partial", "unreadable"}


def test_duplicate_numbers_and_batches_stay_ordered(monkeypatch):
    release = threading.Event()

    def fake(batch, context, stop):
        if batch[0][0] == 1:
            assert release.wait(2)
        else:
            release.set()
        assert len(batch) <= 2
        return report(*(item(page) for page, path in reversed(batch)))

    result = run(monkeypatch, fake, 5)
    assert [q["page"] for q in result["questions"]] == [1, 2, 3, 4, 5]
    assert [r["page"] for r in result["coverage"]] == [1, 2, 3, 4, 5]
    assert len({q["number"] for q in result["questions"]}) == 5
    assert len(result["suggestions"]) == 1
    assert not result["warnings"]


def test_partial_failure_is_not_mislabeled_as_correct(monkeypatch):
    def fake(batch, context, stop):
        if batch[0][0] == 3:
            raise OSError("do-not-echo-secret")
        return report(item())

    result = run(monkeypatch, fake, 4)
    assert len(result["questions"]) == 1
    assert "部分" in result["summary"]
    assert "第3至4页" in result["warnings"][0]
    assert [r["page"] for r in result["coverage"]] == [1]
    assert any("第2页" in w for w in result["warnings"])
    assert "do-not-echo" not in repr(result)


def test_cancel_running_batches(monkeypatch):
    started = threading.Event()
    exited = threading.Event()

    def fake(batch, context, stop):
        started.set()
        if stop.wait(2):
            exited.set()
        return report()

    with pytest.raises(ai.AnalysisCancelled):
        run(monkeypatch, fake, 5, cancelled=started.is_set)
    assert exited.is_set()


@pytest.mark.parametrize("n", [0, 13])
def test_page_count_guard(monkeypatch, n):
    with pytest.raises(ai.AnalysisError, match="12"):
        run(monkeypatch, lambda *_: pytest.fail("unreachable"), n)


def test_all_correct_needs_no_manufactured_variants(monkeypatch):
    result = run(monkeypatch, lambda *_: report())
    assert result["questions"] == []
    assert result["coverage"] == [{"page": 1, "status": "checked", "numbers": "周练 1"}]
    assert not result["warnings"]


def test_missing_inventory_keeps_questions_and_warns_for_each_input(monkeypatch):
    raw = report(item())
    del raw["coverage"]
    result = run(monkeypatch, lambda *_: raw, 2)
    assert result["coverage"] == []
    assert len(result["questions"]) == 1
    for page in [1, 2]:
        assert any(f"第{page}页" in w for w in result["warnings"])


def test_inventory_marks_incomplete_pages_even_without_questions():
    raw = report()
    raw["coverage"] = [
        dict(page=6, status="unreadable", numbers="题号不清"),
        dict(page=5, status="partial", numbers=" 周练 3—5 "),
    ]
    result = ai._validate(raw, [5, 6])
    assert result["questions"] == []
    assert result["coverage"] == [dict(page=5, status="partial", numbers="周练 3—5"),
                                  dict(page=6, status="unreadable", numbers="题号不清")]
    assert any("第5页" in w and "部分" in w for w in result["warnings"])
    assert any("第6页" in w and "无法核对" in w for w in result["warnings"])


@pytest.mark.parametrize("updates", [{"page": True}, {"page": 3}, {"numbers": ""}, {"numbers": "题" * 301},
                                      {"status": "invalid"}])
def test_invalid_inventory_is_never_claimed_as_checked(updates):
    raw = report(item())
    raw["coverage"][0].update(updates)
    result = ai._validate(raw, [1])
    assert len(result["questions"]) == 1 and result["coverage"] == []
    assert any("第1页" in w and "缺少" in w for w in result["warnings"])


@pytest.mark.parametrize("damage", ["page", "repeated", "solution", "length", "status"])
def test_bad_question_is_never_silently_accepted(damage):
    bad = item()
    if damage == "page":
        bad["page"] = 2
    elif damage == "repeated":
        bad["variants"][2]["stem"] = bad["variants"][1]["stem"]
    elif damage == "solution":
        bad["solution"] = ""
    elif damage == "length":
        bad["variants"].pop()
    else:
        bad["status"] = "correct"
    result = ai._validate(report(item(), bad), [1])
    assert len(result["questions"]) == 1 and result["warnings"]
    with pytest.raises(ai.AnalysisError):
        ai._validate(report(bad), [1])


def test_dsl_only_keeps_complete_figures():
    q = item()
    q["figure"] = "G 10 7\nP A 40 18\nP B 62 40\nL A B"
    q["variants"][0]["figure"] = "P A 40 18\nL A U"
    q["variants"][1]["figure"] = "<script>hi</script>"
    q["variants"][2]["figure"] = "P A NaN 30"
    result = ai._validate(report(q), [1])
    assert result["questions"][0]["figure"] == q["figure"]
    assert len(result["warnings"]) == 3
    assert not any(v["figure"] for v in result["questions"][0]["variants"])


def test_login_without_credentials_is_safe(monkeypatch):
    monkeypatch.setattr(ai, "_executable", lambda: "codex.exe")
    monkeypatch.setattr(ai, "_cached_status", None)
    completed = subprocess.CompletedProcess([], 0, b"", b"Logged in using an API key, secret-value")
    monkeypatch.setattr(ai.subprocess, "run", lambda *_a, **_kw: completed)
    state = ai.status()
    assert not state["available"]
    assert "secret-value" not in repr(state)
