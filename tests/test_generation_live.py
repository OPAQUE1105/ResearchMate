"""模拟 HTTP 响应，不使用本机密钥和配额。"""
from dataclasses import replace
from unittest.mock import Mock
import json

import pytest
import requests
from streamlit.testing.v1 import AppTest

from core import database as db, task_manager
from core.config import ROOT
from core.models import Evidence, Paper
from generation import consent, live, live_ui
from generation.page import _save_generated
from generation.prompts import build_request
from generation.qwen_client import generate


@pytest.fixture
def setup_live(local_store, monkeypatch):
    monkeypatch.setenv("QWEN_API_KEY", "fake-test-key")
    monkeypatch.setenv("QWEN_MODEL", "qwen-plus")
    monkeypatch.setenv("QWEN_WORKSPACE_ID", "")
    task = task_manager.create_task("live", mode="live")
    task.papers = [Paper("Paper", "Li", paper_id="p")]
    task.evidence = [Evidence("e", "p", 1, None, "Test sentence", "abstract")]
    task = db.save_task(task)
    model, endpoint = live.configuration()
    req = build_request(task, "summary", ("e",), model=model, endpoint=endpoint)
    response = Mock(status_code=200)
    response.json.return_value = {
        "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
            {"claims": [{"claim": "测试结果", "evidence_ids": ["e"]}]})}}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 10}}
    post = Mock(return_value=response)
    monkeypatch.setattr(requests, "post", post)
    return task, req, post


def allow(req):
    consent.preview_request(req)
    consent.decide_consent(req, allow=True)


def test_one_call_and_replay(setup_live):
    task, req, post = setup_live
    allow(req)
    updated = _save_generated(task, req)
    assert updated.consents[0].status == "consumed"
    assert updated.drafts[0].origin == "live"
    assert updated.drafts[0].status == "pending"
    with pytest.raises(PermissionError):
        generate(req)
    post.assert_called_once()
    assert not post.call_args.kwargs["allow_redirects"]
    assert post.call_args.kwargs["json"] == live.payload(req)
    metrics = next((db.DATA_DIR / "exports").glob("usage-*.json")).read_text()
    assert json.loads(metrics)["estimated_cny"] == 0.0001
    assert "fake-test-key" not in metrics and "Test sentence" not in metrics


@pytest.mark.parametrize("case", ["none", "deny", "revoke", "changed", "redirect", "prompt"])
def test_no_send(setup_live, case):
    task, req, post = setup_live
    if case == "deny":
        consent.preview_request(req)
        consent.decide_consent(req, allow=False)
    elif case != "none":
        allow(req)
        if case == "revoke":
            consent.revoke_consent(task.task_id, req.request_id)
        if case == "changed":
            req = replace(req, max_tokens=32)
        if case == "redirect":
            req = replace(req, endpoint="https://example.org")
        if case == "prompt":
            req = replace(req, prompt=req.prompt + " extra")
    with pytest.raises(PermissionError):
        generate(req)
    post.assert_not_called()


@pytest.mark.parametrize("case", ["timeout", "invalid", "401"])
def test_failure_no_auto_retry(setup_live, case):
    task, req, post = setup_live
    task = live_ui.manual(task, "原有内容", ("e",))
    allow(req)
    if case == "timeout":
        post.side_effect = requests.Timeout("fake-test-key")
    elif case == "invalid":
        post.return_value.json.return_value["choices"][0]["message"]["content"] = (
            '{"claims":[{"claim":"x","evidence_ids":["bad"]}]}')
    else:
        post.return_value.status_code = 401
    with pytest.raises((ValueError, RuntimeError)) as err:
        _save_generated(task, req)
    assert "fake-test-key" not in str(err.value)
    assert db.load_task(task.task_id).drafts == task.drafts
    with pytest.raises(PermissionError):
        generate(req)
    post.assert_called_once()


def test_clicks(setup_live):
    task, req, post = setup_live
    app = AppTest.from_file(ROOT / "app.py", default_timeout=15).run()
    app.sidebar.radio[0].set_value("AI 写作").run()

    def click(label):
        next(b for b in app.button if b.label == label).click().run()
        assert not app.exception and not app.error

    click("预览真实请求")
    click("拒绝发送")
    click("预览真实请求")
    click("允许本次请求")
    click("撤销授权")
    click("预览真实请求")
    click("允许本次请求")
    post.assert_not_called()
    click("发送一次并生成")
    post.assert_called_once()
    assert [c.status for c in db.load_task(task.task_id).consents] == ["denied", "revoked", "consumed"]
    assert any(t.value == "测试结果" for t in app.text_area)


def _writing_app():
    app = AppTest.from_file(ROOT / "app.py", default_timeout=15).run()
    app.sidebar.radio[0].set_value("AI 写作").run()
    assert not app.exception and not app.error
    return app


def _click(app, label):
    next(b for b in app.button if b.label == label).click().run()
    assert not app.exception and not app.error


@pytest.mark.parametrize("remaining", [[], ["e"]])
@pytest.mark.parametrize("allowed", [False, True])
def test_invalid_selection_revokes_preview_and_requires_new_id(setup_live, remaining, allowed):
    task, _, post = setup_live
    task.papers.append(Paper("Other", "Zhao", paper_id="p2"))
    task.evidence.append(Evidence("e2", "p2", 1, None, "Other text", "abstract"))
    db.save_task(task)
    app = _writing_app()
    _click(app, "预览真实请求")
    if allowed:
        _click(app, "允许本次请求")
    app.multiselect[0].set_value(remaining).run()
    first = db.load_task(task.task_id).consents[0]
    assert first.status == "revoked"
    app.multiselect[0].set_value(["e", "e2"]).run()
    assert all(b.label != "发送一次并生成" for b in app.button)
    _click(app, "预览真实请求")
    second = db.load_task(task.task_id).consents[-1]
    assert second.status == "pending" and first.request_id != second.request_id
    post.assert_not_called()


def test_manual_text_survives_authorization_until_saved(setup_live):
    task, _, post = setup_live
    app = _writing_app()
    app.text_area[0].set_value("尚未保存的观点").run()
    for label in ("预览真实请求", "拒绝发送", "预览真实请求", "允许本次请求", "撤销授权"):
        _click(app, label)
        assert app.text_area[0].value == "尚未保存的观点"
    _click(app, "保存为待审核观点")
    assert app.text_area[0].value == ""
    assert db.load_task(task.task_id).drafts[0].claim == "尚未保存的观点"
    post.assert_not_called()


@pytest.mark.parametrize("bad_data", [b"{", b"[]", b'{"request_id":"other"}', b"\xff"])
def test_bad_metric_does_not_hide_other_records_or_drafts(setup_live, bad_data):
    task, req, post = setup_live
    allow(req)
    saved = _save_generated(task, req)
    second = replace(req, request_id="a" * 32)
    allow(second)
    consent.consume_consent(second)
    path = db.DATA_DIR / "exports" / f"usage-{second.request_id}.json"
    path.write_bytes(bad_data)
    app = _writing_app()
    assert len(app.dataframe) == 1
    assert app.dataframe[0].value["request_id"].tolist() == [req.request_id]
    assert any("用量" in w.value for w in app.warning)
    assert any(t.value == saved.drafts[0].claim for t in app.text_area)
    assert path.read_bytes() == bad_data
    post.assert_called_once()


def test_failed_metric_replace_keeps_existing_record(setup_live, monkeypatch):
    from pathlib import Path
    from core.models import GenerationResult

    _, req, post = setup_live
    result = GenerationResult(req.request_id, "{}", 10, 20, 30)
    live_ui.record(req, result)
    path = db.DATA_DIR / "exports" / f"usage-{req.request_id}.json"
    original = path.read_bytes()

    def interrupt(self, target):
        raise OSError("simulated write failure")

    monkeypatch.setattr(Path, "replace", interrupt)
    with pytest.raises(OSError):
        live_ui.record(req, replace(result, elapsed_ms=999))
    assert path.read_bytes() == original
    assert list(path.parent.iterdir()) == [path]
    post.assert_not_called()


def test_switch_evidence_isolates_unsaved_manual_text(setup_live):
    task, _, post = setup_live
    task.evidence.append(Evidence("e2", "p", 1, None, "Another passage", "abstract"))
    db.save_task(task)
    app = _writing_app()
    app.text_area[0].set_value("第一条").run()
    app.main.selectbox[0].select("e2").run()
    assert app.text_area[0].value == ""
    app.text_area[0].set_value("第二条").run()
    app.main.selectbox[0].select("e").run()
    assert app.text_area[0].value == "第一条"
    post.assert_not_called()
