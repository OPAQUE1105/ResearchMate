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
