"""模拟 HTTP 响应，不使用本机密钥和配额。"""
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock
import json
import os

import pytest
import requests
from streamlit.testing.v1 import AppTest

from conftest import mark_supported, select_supported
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
            {"claims": [{"claim": "测试结果", "english": "Test result.", "evidence_ids": ["e"]}]})}}],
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


@pytest.mark.parametrize(("response", "code", "notice"), [
    ({"choices": [{"finish_reason": "length", "message": {"content": "secret partial text"}}]},
     "length", "输出上限"),
    ({"choices": [{"finish_reason": "stop", "message": {"reasoning_content": "secret partial text"}}]},
     "reasoning_only", "只返回了推理过程"),
    ({"choices": [{"finish_reason": "stop", "message": {"content": "   "}}]},
     "empty_content", "没有返回正文"),
    ({"choices": [{"finish_reason": "content_filter"}]},
     "filtered", "拦截"),
    ({"unexpected": "secret partial text"}, "invalid_response", "返回格式不兼容"),
    ({"choices": [{"finish_reason": "other", "message": {"content": "secret partial text"}}]},
     "unexpected_finish", "没有按预期结束"),
])
def test_incomplete_response_is_classified_without_logging_content(setup_live, caplog, response, code, notice):
    task, request, post = setup_live
    task = live_ui.manual(task, "原有内容", ("e",))
    post.return_value.json.return_value = response
    allow(request)
    with pytest.raises(RuntimeError, match=notice) as error:
        _save_generated(task, request)
    assert "已保留原草稿" in str(error.value)
    assert f"code={code}" in caplog.text
    assert "secret partial text" not in caplog.text + str(error.value)
    assert db.load_task(task.task_id).drafts == task.drafts
    assert db.load_task(task.task_id).consents[-1].outcome == "received"
    post.assert_called_once()


@pytest.mark.parametrize("case", ["none", "deny", "revoke", "changed", "redirect", "prompt", "context"])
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
        if case == "context":
            req = replace(req, include_context=False)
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
    record = db.load_task(task.task_id).consents[-1]
    assert record.status == "consumed"
    assert record.outcome == {"timeout": "unknown", "401": "failed", "invalid": "received"}[case]
    with pytest.raises(PermissionError):
        generate(req)
    post.assert_called_once()


@pytest.mark.parametrize(("body", "notice"), [
    ({"error": {"code": "model_access_denied"}}, "模型访问受限"),
    ({"error": {"type": "insufficient_quota"}}, "额度或余额不足"),
    ({"error": {"code": "content_policy_violation"}}, "安全策略限制"),
    ({"error": {"type": "invalid_request_error", "message": "当前令牌无权访问模型"}}, "模型访问受限"),
    ({"code": "InvalidApiKey", "message": "redacted"}, "认证失败"),
    ({"error": {"type": "invalid_request_error", "code": "context_length_exceeded"}}, "请求过长"),
    ({"error": {"message": "IP 不在白名单"}}, "来源 IP 受限"),
    ({"error": {"code": ["invalid_api_key"], "type": {}, "message": None}}, "原因未确认"),
    ({"error": {"message": "invalid API key or insufficient quota"}}, "原因未确认"),
    (None, "原因未确认"),
])
def test_403_uses_provider_evidence_without_replaying(setup_live, body, notice, caplog):
    task, req, post = setup_live
    task = live_ui.manual(task, "原稿", ("e",))
    allow(req)
    post.return_value.status_code = 403
    post.return_value.json.return_value = body
    post.return_value.headers = {"X-Request-Id": "req-abc123"}
    with pytest.raises(RuntimeError, match=notice) as exc:
        _save_generated(task, req)
    message = str(exc.value)
    assert "HTTP 403" in message and "JSON" in message and "未自动重试" in message
    assert "req-abc123" in message and "request_id=req-abc123" in caplog.text
    assert req.request_id[:8] in message and f"local_id={req.request_id[:8]}" in caplog.text
    assert "请检查模型权限及额度" not in message
    saved = db.load_task(task.task_id)
    assert saved.drafts == task.drafts and saved.consents[-1].outcome == "failed"
    with pytest.raises(PermissionError):
        generate(req)
    post.assert_called_once()


@pytest.mark.parametrize(("status", "raw", "mime", "notice"), [
    (403, b"<!DOCTYPE html><h1>fake-test-key</h1>", "text/plain", "网关"),
    (200, b"<h1>login</h1>", "text/html; charset=utf-8", "HTML"),
    (403, b"{fake-test-key", "application/json", "无效 JSON"),
    (403, b"", "application/json", "空响应"),
    (403, b"forbidden fake-test-key", "text/plain", "原因未确认"),
    (403, b"x" * 65537, "application/json", "响应过大"),
    (429, b"{}", "application/json", "速率"),
    (302, b"", "text/html", "重定向"),
    (503, b"{}", "application/json", "服务状态"),
    (200, b'{"error":{"code":"invalid_api_key"}}', "application/json", "认证失败"),
])
def test_connection_diagnostics_for_nonstandard_responses(setup_live, status, raw, mime, notice, caplog):
    _, _, post = setup_live
    response = requests.Response()
    response.status_code = status
    response.headers["Content-Type"] = mime
    response._content = raw
    post.return_value = response
    with pytest.raises(RuntimeError, match=notice) as exc:
        live.test_connection({"LLM_PROVIDER": "tongji", "TONGJI_API_KEY": "fake-test-key"})
    assert f"HTTP {status}" in str(exc.value)
    assert "fake-test-key" not in str(exc.value) + caplog.text
    post.assert_called_once()
    assert post.call_args.args == (live.TONGJI_ENDPOINT,)
    assert post.call_args.kwargs["timeout"] == (8, 20)
    assert post.call_args.kwargs["allow_redirects"] is False


@pytest.mark.parametrize(("failure", "notice"), [
    (requests.exceptions.SSLError, "TLS"),
    (requests.exceptions.ProxyError, "代理"),
    (requests.Timeout, "超时"),
    (requests.ConnectionError, "连接失败"),
])
def test_transport_failure_does_not_expose_exception_or_replay(setup_live, failure, notice, caplog):
    task, req, post = setup_live
    allow(req)
    post.side_effect = failure("fake-test-key")
    with pytest.raises(RuntimeError, match=notice) as exc:
        generate(req)
    assert exc.value.__context__ is None
    assert "fake-test-key" not in str(exc.value) + caplog.text
    assert "未知是否已计费" in str(exc.value)
    assert db.load_task(task.task_id).consents[-1].outcome == "unknown"
    with pytest.raises(PermissionError):
        generate(req)
    post.assert_called_once()


def test_provider_echo_is_not_a_diagnostic(setup_live, caplog):
    _, req, post = setup_live
    allow(req)
    post.return_value.status_code = 403
    post.return_value.headers = {"X-Request-ID": "req-fake-test-key", "X-Trace-ID": "req-x\nInjected"}
    post.return_value.json.return_value = {
        "error": {"message": req.prompt, "type": "private_label", "code": "sk-custom-key",
                  "request_id": "Test sentence"},
        "request_id": "req-9248"}
    with pytest.raises(RuntimeError) as exc:
        generate(req)
    visible = caplog.text + str(exc.value)
    assert "req-9248" in visible
    for private in ("fake-test-key", "Test sentence", "Injected", "sk-custom-key", "private_label"):
        assert private not in visible


def _writing_app():
    app = AppTest.from_file(ROOT / "app.py", default_timeout=15).run()
    app.button(key="workspace-nav:writing").click().run()
    assert not app.exception and not app.error
    return app


def _click(app, label):
    next(b for b in app.button if b.label == label).click().run()
    assert not app.exception and not app.error


def _search(app, mode):
    method = next((w for w in app.segmented_control if w.label == "搜索方式"), None)
    if method and method.value != mode:
        method.set_value(mode).run()
    _click(app, "搜索")


def _ai_search(app):
    _search(app, "AI")
    assert not any(b.label == "仅同意本次发送" for b in app.button)


def _authorize(app, label):
    _click(app, label)
    if label in ("生成草稿", "修改这段", "补生成英文"):
        assert not any(b.label == "仅同意本次发送" for b in app.button)
    else:
        assert any(b.label == "拒绝发送" for b in app.button)
        _click(app, "仅同意本次发送")


def _prepare(app, task, ids=("e",)):
    app.text_area(key=f"writing:{task.task_id}:intent").set_value("写一段英文方法分析").run()
    for ref in ids:
        app.button(key=f"writing:{task.task_id}:add:{ref}").click().run()


@pytest.mark.parametrize(("returned", "notice"), [
    (["E1"], ""),
    (["E2"], "不在本段所选证据"),
    (["E1", "E1"], "重复引用"),
    ([], "没有为其中一条观点提供引用"),
    ([1], "编号格式不正确"),
])
def test_interactive_writing_resolves_only_selected_short_citations(setup_live, returned, notice):
    task, _, _ = setup_live
    long_id = "2fb2ec21459d440f914e878b0dfaec74"
    first = replace(task.evidence[0], evidence_id=long_id)
    other = replace(first, evidence_id="not-selected", text="Other sentence")
    task = db.save_task(replace(task, evidence=[first, other]))
    model, endpoint = live.configuration()
    req = build_request(task, "synthesis", (long_id,), model=model, endpoint=endpoint, intent="写个简短段落")
    assert '"evidence_id": "E1"' in req.prompt
    assert long_id not in req.prompt and "not-selected" not in req.prompt
    from core.models import GenerationResult
    from generation.synthesis import parse_synthesis
    result = GenerationResult(req.request_id, json.dumps({"claims": [
        {"claim": "观点", "english": "Claim.", "evidence_ids": returned}
    ]}), elapsed_ms=0)
    if notice:
        with pytest.raises(ValueError, match=notice):
            parse_synthesis(task, req, result)
    else:
        assert parse_synthesis(task, req, result)[0].evidence_ids == (long_id,)


def test_clicks(setup_live):
    task, req, post = setup_live
    app = _writing_app()
    assert next(b for b in app.button if b.label == "生成草稿").disabled
    _prepare(app, task)
    post.assert_not_called()
    post.return_value.json.return_value["choices"][0]["message"]["content"] = json.dumps(
        {"claims": [{"claim": "测试结果", "english": "Test result.", "evidence_ids": ["E1"]}]})
    _authorize(app, "生成草稿")
    post.assert_called_once()
    assert "max_tokens" not in post.call_args.kwargs["json"]
    app.run()
    post.assert_called_once()
    prompt = post.call_args.kwargs["json"]["messages"][0]["content"]
    assert "写一段英文方法分析" in prompt and "Test sentence" in prompt
    assert [c.status for c in db.load_task(task.task_id).consents] == ["consumed"]
    assert any(t.value == "测试结果" for t in app.text_area)
    assert any(t.value == "Test result." for t in app.text_area)


@pytest.mark.parametrize("has_cited_claim", [True, False])
def test_new_draft_keeps_only_cited_claims_and_reports_omission(setup_live, has_cited_claim):
    task, _, post = setup_live
    app = _writing_app()
    _prepare(app, task)
    claims = [{"claim": "无引用观点", "english": "No source.", "evidence_ids": []}]
    if has_cited_claim:
        claims.append({"claim": "有引用观点", "english": "With source.", "evidence_ids": ["E1"]})
    post.return_value.json.return_value["choices"][0]["message"]["content"] = json.dumps({"claims": claims})
    _authorize(app, "生成草稿")
    saved = db.load_task(task.task_id)
    if has_cited_claim:
        draft, = saved.drafts
        assert draft.claim == "有引用观点" and draft.evidence_ids == ("e",)
        assert any("1 条无引用观点未写入" in notice.value for notice in app.success)
    else:
        assert not saved.drafts
        assert any("没有为任何观点提供引用" in notice.value for notice in app.warning)
    post.assert_called_once()


def test_writing_dialogue_retains_evidence_and_new_chat_clears(setup_live):
    task, _, post = setup_live
    task.papers.append(Paper("Other", "Zhao", paper_id="p2"))
    task.evidence.append(Evidence("e2", "p2", 1, None, "Other text", "abstract"))
    db.save_task(task)
    app = _writing_app()
    _prepare(app, task)
    _authorize(app, "生成草稿")
    initial = db.load_task(task.task_id).drafts[0]
    assert any(t.label == "修改要求" for t in app.text_area)
    assert not any(b.label == "生成草稿" for b in app.button)
    assert not any(t.label == "这次想写什么？" for t in app.text_area)
    app.button(key=f"writing:{task.task_id}:add:e2").click().run()
    assert any(h.value == "本段引用" for h in app.subheader)
    assert not any(t.label == "调整本段引用" for t in app.multiselect)
    assert any("未保存" in warning.value for warning in app.warning)
    assert next(b for b in app.button if b.label == "确认这段").disabled
    assert db.load_task(task.task_id).drafts[0].evidence_ids == ("e",)
    post.assert_called_once()
    post.return_value.json.return_value["choices"][0]["message"]["content"] = json.dumps(
        {"claims": [{"claim": "修改后的中文", "english": "Revised English.", "evidence_ids": ["e", "e2"]}]})
    next(t for t in app.text_area if t.label == "修改要求").set_value("结合新增证据扩写")
    _authorize(app, "修改这段")
    assert not app.exception and not app.error
    changed = db.load_task(task.task_id).drafts[0]
    assert changed.draft_id == initial.draft_id and changed.version == 2
    assert changed.evidence_ids == ("e", "e2")
    assert "结合新增证据扩写" in post.call_args.kwargs["json"]["messages"][0]["content"]
    assert "Other text" in post.call_args.kwargs["json"]["messages"][0]["content"]
    assert "Test result." in post.call_args.kwargs["json"]["messages"][0]["content"]
    assert any(t.value == "Revised English." for t in app.text_area)
    assert next(t.value for t in app.text_area if t.label == "修改要求") == ""
    assert next(w for w in app.selectbox if w.label == "历史草稿").value == initial.draft_id
    assert not any(panel.label.startswith("已选但未引用") for panel in app.expander)
    _click(app, "新建对话")
    assert app.text_area(key=f"writing:{task.task_id}:intent").value == ""
    assert not any(b.key and ":remove:" in b.key for b in app.button)
    assert not any(t.label == "修改要求" for t in app.text_area)
    assert db.load_task(task.task_id).drafts == [changed]
    assert post.call_count == 2


def test_legacy_draft_completes_english_only_on_click(setup_live):
    task, _, post = setup_live
    task.evidence.append(Evidence("pending", "p", 1, None, "Not used in this paragraph", "abstract"))
    task = db.save_task(task)
    task = live_ui.manual(task, "原有中文段落", ("e",))
    original = task.drafts[0]
    app = _writing_app()
    next(w for w in app.selectbox if w.label == "历史草稿").set_value(original.draft_id).run()
    app.button(key=f"writing:{task.task_id}:add:pending").click().run()
    assert next(t for t in app.text_area if t.label == "English").value == ""
    post.assert_not_called()
    assert next(b for b in app.button if b.label == "补生成英文").disabled
    app.button(key=f"writing:{task.task_id}:remove:pending").click().run()

    post.return_value.json.return_value["choices"][0]["message"]["content"] = json.dumps(
        {"claims": [{"claim": "不能覆盖原中文", "english": "Existing Chinese paragraph.", "evidence_ids": ["e"]}]})
    _authorize(app, "补生成英文")
    changed = db.load_task(task.task_id).drafts[0]
    assert changed == replace(original, english="Existing Chinese paragraph.", version=2)
    assert next(t for t in app.text_area if t.label == "English").value == "Existing Chinese paragraph."
    assert not any(button.label == "补生成英文" for button in app.button)
    assert not any(panel.label.startswith("已选") for panel in app.expander)
    prompt = post.call_args.kwargs["json"]["messages"][0]["content"]
    assert "原有中文段落" in prompt and "Not used in this paragraph" not in prompt
    post.assert_called_once()


def test_missing_english_leaves_existing_draft_intact(setup_live):
    task, _, post = setup_live
    task = live_ui.manual(task, "原有中文段落", ("e",))
    app = _writing_app()
    next(w for w in app.selectbox if w.label == "历史草稿").set_value(task.drafts[0].draft_id).run()
    post.return_value.json.return_value["choices"][0]["message"]["content"] = json.dumps(
        {"claims": [{"claim": "没有英文的响应", "evidence_ids": ["e"]}]})
    _authorize(app, "补生成英文")
    assert any("未返回完整的中英文" in warning.value for warning in app.warning)
    assert db.load_task(task.task_id).drafts == task.drafts
    post.assert_called_once()


def test_manual_mode_keeps_evidence_and_unsaved_text_without_network(setup_live):
    task, _, post = setup_live
    app = _writing_app()
    _prepare(app, task)
    method = f"writing:{task.task_id}:method"
    outer = app.main.get("column")
    right = next(c for c in outer if any(r.key == method for r in c.radio))
    assert any(b.label == "生成草稿" for b in right.button)
    assert not any(t.label == "段落正文" for t in app.text_area)
    app.radio(key=method).set_value("自己写").run()
    assert app.button(key=f"writing:{task.task_id}:remove:e")
    assert not any(b.label == "生成草稿" for b in app.button)
    right = next(c for c in app.main.get("column") if any(r.key == method for r in c.radio))
    assert any(t.label == "段落正文" for t in right.text_area)
    assert not any(t.label == "修改要求" for t in app.text_area)
    manual = lambda: next(t for t in app.text_area if t.label == "段落正文")
    manual().set_value("尚未保存的观点").run()
    _search(app, "本地")
    post.assert_not_called()
    app.radio(key=method).set_value("AI 写").run()
    assert app.text_area(key=f"writing:{task.task_id}:intent").value == "写一段英文方法分析"
    app.radio(key=method).set_value("自己写").run()
    assert manual().value == "尚未保存的观点"
    _click(app, "保存为待审核段落")
    assert not any(t.label == "段落正文" for t in app.text_area)
    assert next(t.value for t in app.text_area if t.label == "中文") == "尚未保存的观点"
    assert db.load_task(task.task_id).drafts[0].claim == "尚未保存的观点"
    post.assert_not_called()


@pytest.mark.parametrize("bad_data", [b"{", b"[]", b'{"request_id":"other"}', b"\xff"])
def test_call_records_remain_off_the_writing_screen(setup_live, bad_data):
    task, req, post = setup_live
    allow(req)
    saved = _save_generated(task, req)
    second = replace(req, request_id="a" * 32)
    allow(second)
    consent.consume_consent(second)
    path = db.DATA_DIR / "exports" / f"usage-{second.request_id}.json"
    path.write_bytes(bad_data)
    app = _writing_app()
    assert not app.dataframe
    assert not any("调用记录" in panel.label for panel in app.expander)
    assert not any("同济大学" in caption.value or "阿里云" in caption.value for caption in app.caption)
    assert not any(t.value == saved.drafts[0].claim for t in app.text_area)
    next(w for w in app.selectbox if w.label == "历史草稿").set_value(saved.drafts[0].draft_id).run()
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
    _prepare(app, task)
    app.radio(key=f"writing:{task.task_id}:method").set_value("自己写").run()
    manual = lambda: next(t for t in app.text_area if t.label == "段落正文")
    manual().set_value("第一条").run()
    app.button(key=f"writing:{task.task_id}:add:e2").click().run()
    app.button(key=f"writing:{task.task_id}:remove:e").click().run()
    assert manual().value == ""
    manual().set_value("第二条").run()
    app.button(key=f"writing:{task.task_id}:add:e").click().run()
    app.button(key=f"writing:{task.task_id}:remove:e2").click().run()
    assert manual().value == "第一条"
    post.assert_not_called()


def test_writing_search_preserves_selection_and_only_sends_checked_evidence(setup_live):
    task, _, post = setup_live
    task.papers.append(Paper("Other", "Zhao", paper_id="p2"))
    task.evidence.append(Evidence("e2", "p2", 1, None, "Another passage", "abstract"))
    db.save_task(task)
    app = _writing_app()
    _prepare(app, task)
    original = post.return_value.json.return_value
    post.return_value.json.return_value = {"choices": [{"finish_reason": "stop", "message": {
        "content": '{"terms":["another"]}'}}]}
    app.text_input(key=f"writing:{task.task_id}:search:q").set_value("另一篇")
    _ai_search(app)
    assert "Test sentence" not in post.call_args.kwargs["json"]["messages"][0]["content"]
    assert app.button(key=f"writing:{task.task_id}:remove:e")
    post.return_value.json.return_value = original
    _authorize(app, "生成草稿")
    prompt = post.call_args.kwargs["json"]["messages"][0]["content"]
    assert "Test sentence" in prompt and "Another passage" not in prompt
    assert db.load_task(task.task_id).drafts[-1].evidence_ids == ("e",)



def test_writing_sends_selected_evidence_and_bounded_related_context(setup_live):
    from literature.pdf_parser import import_pdf_bytes
    from core.models import Metadata
    from literature.evidence import create_evidence
    import pymupdf

    task, _, post = setup_live
    with pymupdf.open() as pdf:
        first = pdf.new_page()
        first.insert_text((72, 72), "Compiler feedback guides training.")
        first.insert_text((72, 95), "Unselected prose on the same page.")
        pdf.new_page().insert_text((72, 72), "Compiler feedback is derived from execution outcomes.")
        pdf.new_page().insert_text((72, 72), "This unrelated appendix describes ocean currents.")
        paper = import_pdf_bytes(task, Metadata("Full paper", "Chen"), pdf.tobytes())
    task.papers.append(paper)
    with pymupdf.open() as other:
        other.new_page().insert_text((72, 72), "Compiler feedback from an unselected paper must never be read.")
        alternate = import_pdf_bytes(task, Metadata("Unselected source", "Jiang"), other.tobytes())
    task.papers.append(alternate)
    item = create_evidence(task, paper.paper_id, 1, "Compiler feedback guides training.")
    task.evidence.append(item)
    task = db.save_task(task)
    model, endpoint = live.configuration()
    req = build_request(task, "synthesis", (item.evidence_id,), model=model, endpoint=endpoint,
                        intent="分析实验方法")
    assert "Compiler feedback is derived from execution outcomes." in req.prompt
    assert "Unselected prose on the same page." not in req.prompt
    assert "Compiler feedback guides training." in req.prompt
    assert "Test sentence" not in req.prompt
    assert "少量相关背景（不可引用）" in req.prompt
    assert "ocean currents" not in req.prompt and "unselected paper" not in req.prompt
    assert req.evidence_ids == (item.evidence_id,)
    proof_only = build_request(task, "synthesis", (item.evidence_id,), model=model, endpoint=endpoint,
                               intent="翻译已有草稿", include_context=False)
    assert "Compiler feedback is derived from execution outcomes." not in proof_only.prompt
    allow(req)
    post.return_value.json.return_value["choices"][0]["message"]["content"] = json.dumps(
        {"claims": [{"claim": "根据证据的分析", "english": "Evidence-based analysis.", "evidence_ids": [item.evidence_id]}]})
    updated = _save_generated(task, req)
    assert updated.drafts[-1].evidence_ids == (item.evidence_id,)
    post.assert_called_once()
    content = post.call_args.kwargs["json"]["messages"][0]["content"]
    assert "Compiler feedback guides training." in content
    assert "Compiler feedback is derived from execution outcomes." in content
    assert "Unselected prose on the same page." not in content
    assert "Test sentence" not in content and "ocean currents" not in content and "unselected paper" not in content


def test_context_is_bounded_per_paper(setup_live):
    import pymupdf
    from core.models import Metadata
    from generation.prompts import _writing_context
    from literature.pdf_parser import import_pdf_bytes

    task, _, post = setup_live
    with pymupdf.open() as pdf:
        for n in range(12):
            pdf.new_page().insert_text((72, 72), f"Training feedback evaluation report number {n} describes relevant results.")
        paper = import_pdf_bytes(task, Metadata("Training feedback", "Li"), pdf.tobytes())
    rows = [{"paper_id": paper.paper_id, "text": "Training feedback uses compiler signals.", "page": 1}]
    contexts = _writing_context({paper.paper_id: paper}, rows, "Explain the training evaluation.")
    assert 1 <= len(contexts) <= 2
    assert sum(len(row["text"]) for row in contexts) <= 720
    assert all("evidence_id" not in row for row in contexts)
    post.assert_not_called()


@pytest.fixture
def pdf_writing(setup_live):
    import pymupdf
    from core.models import Metadata
    from literature.evidence import create_evidence
    from literature.pdf_parser import import_pdf_bytes

    task, _, post = setup_live
    quote = "Compiler feedback guides training."
    background = "Compiler feedback is derived from execution outcomes."
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), quote)
        pdf.new_page().insert_text((72, 72), background)
        paper = import_pdf_bytes(task, Metadata("Compiler", "Li"), pdf.tobytes())
    task.papers.append(paper)
    item = create_evidence(task, paper.paper_id, 1, quote)
    task.evidence.append(item)
    post.return_value.json.return_value["choices"][0]["message"]["content"] = json.dumps(
        {"claims": [{"claim": "不能覆盖原中文", "english": quote, "evidence_ids": [item.evidence_id]}]})
    return db.save_task(task), item, background, post


def test_complete_english_from_pdf_with_related_background(pdf_writing):
    from review import approval

    task, item, background, post = pdf_writing
    task = live_ui.manual(task, "编译器反馈指导训练。", (item.evidence_id,))
    task = db.save_task(approval.review_draft(mark_supported(task, task.drafts[0].draft_id), task.drafts[0].draft_id, approve=True))
    task = db.save_task(approval.approve_export(task))
    original = task.drafts[0]
    app = _writing_app()
    next(w for w in app.selectbox if w.label == "历史草稿").set_value(original.draft_id).run()
    _authorize(app, "补生成英文")
    post.assert_called_once()
    prompt = post.call_args.kwargs["json"]["messages"][0]["content"]
    assert item.text in prompt and original.claim in prompt and background not in prompt
    updated = db.load_task(task.task_id)
    reset = tuple(replace(c, english=item.text, support="pending") for c in original.checks)
    assert updated.drafts == [replace(original, version=2, status="pending", english=item.text, checks=reset)]
    assert not updated.approvals and not approval.can_export(updated)
    assert [c.status for c in updated.consents] == ["consumed"]


def test_optional_context_changes_only_apply_to_next_clicked_request(pdf_writing):
    task, item, background, post = pdf_writing
    app = _writing_app()
    _prepare(app, task, (item.evidence_id,))
    response = post.return_value.json.return_value
    post.return_value.json.return_value = {"choices": [{"finish_reason": "length", "message": {}}]}
    _authorize(app, "生成草稿")
    assert background not in post.call_args.kwargs["json"]["messages"][0]["content"]
    assert "max_tokens" not in post.call_args.kwargs["json"]
    assert any("服务端输出上限" in w.value for w in app.warning)
    assert app.text_area(key=f"writing:{task.task_id}:intent").value == "写一段英文方法分析"
    next(w for w in app.checkbox if w.label == "附加相关背景").check().run()
    post.assert_called_once()
    post.return_value.json.return_value = response
    _authorize(app, "生成草稿")
    assert background in post.call_args.kwargs["json"]["messages"][0]["content"]
    app.button(key="workspace-nav:tasks").click().run()
    assert post.call_count == 2
    saved = db.load_task(task.task_id)
    assert [c.status for c in saved.consents] == ["consumed", "consumed"]
    assert saved.drafts and all(c.purpose == "生成草稿" for c in saved.consents)
    assert background not in repr(saved.consents)


def test_search_mode_switch_does_not_send_and_ai_click_sends_only_once(setup_live):
    task, _, post = setup_live
    app = _writing_app()
    app.text_input(key=f"writing:{task.task_id}:search:q").set_value("sentence")
    _search(app, "本地")
    assert app.button(key=f"writing:{task.task_id}:add:e")
    assert not db.load_task(task.task_id).consents
    ai_mode = next(w for w in app.segmented_control if w.label == "搜索方式")
    ai_mode.set_value("AI").run()
    post.assert_not_called()
    post.return_value.json.return_value = {"choices": [{"finish_reason": "stop", "message": {
        "content": '{"terms":["sentence"]}'}}]}
    _ai_search(app)
    post.assert_called_once()
    assert "Test sentence" not in post.call_args.kwargs["json"]["messages"][0]["content"]
    assert app.button(key=f"writing:{task.task_id}:add:e")
    assert [c.status for c in db.load_task(task.task_id).consents] == ["consumed"]
    app.run()
    _search(app, "本地")
    post.assert_called_once()


def test_saved_draft_changed_after_preview_blocks_sending(setup_live):
    from review.approval import edit_draft

    task, req, post = setup_live
    task = live_ui.manual(task, "中文初稿", ("e",))
    draft = task.drafts[0]
    req = replace(req, draft_id=draft.draft_id, draft_version=draft.version)
    allow(req)
    db.save_task(edit_draft(db.load_task(task.task_id), draft.draft_id, "已修改", ("e",)))
    with pytest.raises(PermissionError, match="草稿已更新"):
        generate(req)
    post.assert_not_called()


def test_pdf_read_budget_and_fresh_consent_check(pdf_writing, monkeypatch):
    task, item, background, post = pdf_writing
    path = db.source_path(task.papers[-1].pdf_path)
    content = path.read_bytes()
    reads = []
    original_read = Path.read_bytes

    def counted_read(source):
        if source == path:
            reads.append(source)
        return original_read(source)

    monkeypatch.setattr(Path, "read_bytes", counted_read)
    model, endpoint = live.configuration()
    req = build_request(task, "synthesis", (item.evidence_id,), model=model,
                        endpoint=endpoint, intent="分析编译器反馈")
    assert background in req.prompt
    allow(req)
    _save_generated(task, req)
    post.assert_called_once()
    assert len(reads) <= 2  # 首次读取与发送前重新核验，提取结果在各阶段复用

    req = build_request(task, "synthesis", (item.evidence_id,), model=model,
                        endpoint=endpoint, intent="再次分析")
    allow(req)
    previous = path.stat()
    path.write_bytes(content[:-1] + bytes([content[-1] ^ 1]))
    os.utime(path, ns=(previous.st_atime_ns, previous.st_mtime_ns))
    with pytest.raises(PermissionError):
        generate(req)
    post.assert_called_once()


def test_pdf_text_cache_rejects_missing_or_replaced_file(pdf_writing):
    from literature.pdf_parser import paper_texts

    task, item, _, post = pdf_writing
    paper = task.papers[-1]
    path = db.source_path(paper.pdf_path)
    assert item.text in paper_texts(paper)[0]
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="已变更"):
        paper_texts(paper)
    path.unlink()
    with pytest.raises(ValueError, match="无法读取"):
        paper_texts(paper)
    post.assert_not_called()


def test_generation_ui_distinguishes_html_from_quota(setup_live):
    task, _, post = setup_live
    post.return_value.status_code = 403
    post.return_value.content = b"<html>private gateway response</html>"
    post.return_value.headers = {"X-Request-Id": "req-403-test"}
    app = _writing_app()
    _prepare(app, task)
    _click(app, "生成草稿")
    saved = db.load_task(task.task_id)
    message = next(w.value for w in app.warning if "HTTP 403" in w.value)
    assert "HTML" in message and "网关" in message and "原因未确认" in message
    assert "req-403-test" in message and saved.consents[-1].request_id[:8] in message
    assert "额度" not in message and "private gateway" not in message
    assert not saved.drafts and saved.consents[-1].outcome == "failed"
    app.run()
    post.assert_called_once()


def test_settings_shows_connection_error_and_does_not_resend(setup_live, caplog):
    _, _, post = setup_live
    post.return_value.status_code = 403
    post.return_value.json.return_value = {
        "error": {"type": "invalid_request_error", "code": "content_policy_violation",
                  "message": "fake-test-key and private prompt"},
        "request_id": "req-check-123"}
    app = AppTest.from_file(ROOT / "app.py", default_timeout=15).run()
    app.button(key="workspace-nav:settings").click().run()
    _click(app, "测试连接")
    post.assert_not_called()
    next(b for b in app.button if b.label == "仅同意本次发送").click().run()
    assert not app.exception and len(app.error) == 1
    message = app.error[0].value
    for field in ("HTTP 403", "content_policy_violation", "invalid_request_error", "req-check-123"):
        assert field in message
    assert "安全策略" in message
    assert "fake-test-key" not in message + caplog.text and "private prompt" not in message + caplog.text
    app.run()
    post.assert_called_once()


def test_model_settings_user_key_and_custom_endpoint(setup_live):
    from core import config, model_settings

    task, _, post = setup_live
    app = AppTest.from_file(ROOT / "app.py", default_timeout=15).run()
    app.button(key="workspace-nav:settings").click().run()
    next(s for s in app.selectbox if s.label == "模型服务商").select("custom").run()
    app.text_input(key="model-id:custom").set_value("example-model")
    app.text_input(key="custom-api-url").set_value("https://example.org/v1")
    app.text_input(key="model-key:custom").set_value("user-test-key")
    _click(app, "测试连接")
    post.assert_not_called()
    assert "user-test-key" not in app.json[0].value
    _click(app, "拒绝发送")
    post.assert_not_called()
    _authorize(app, "测试连接")
    assert post.call_args.args[0] == "https://example.org/v1/chat/completions"
    assert post.call_args.kwargs["headers"]["Authorization"] == "Bearer user-test-key"
    assert not post.call_args.kwargs["allow_redirects"]
    assert not model_settings.path().exists()
    _click(app, "保存设置")
    assert config.load_settings()["CUSTOM_API_KEY"] == "user-test-key"
    assert app.text_input(key="model-key:custom").value == ""
    if os.name == "nt":
        import win32crypt
        from base64 import b64decode
        stored = model_settings.path().read_bytes()
        assert b"user-test-key" not in stored
        blob = b64decode(json.loads(stored)["dpapi_v1"], validate=True)
        _, clear = win32crypt.CryptUnprotectData(blob, None, None, None, 1)
        assert json.loads(clear)["CUSTOM_API_KEY"] == "user-test-key"
    else:
        assert model_settings.path().stat().st_mode & 0o777 == 0o600
    model, endpoint = live.configuration()
    req = build_request(task, "summary", ("e",), model=model, endpoint=endpoint)
    allow(req)
    _save_generated(task, req)
    assert post.call_args.kwargs["headers"]["Authorization"] == "Bearer user-test-key"
    assert "user-test-key" not in json.dumps(db.load_task(task.task_id), default=lambda o: o.__dict__)
    _click(app, "清除密钥")
    assert config.load_settings()["CUSTOM_API_KEY"] == ""
    assert app.text_input(key="model-key:custom").value == ""


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI")
def test_protect_existing_settings_and_preserve_on_failure(local_store, monkeypatch):
    from core import model_settings, windows_settings

    path = model_settings.path()
    keys = {"QWEN_API_KEY": "test-qwen", "TONGJI_API_KEY": "test-tongji", "LLM_PROVIDER": "qwen"}
    path.write_text(json.dumps(keys), encoding="utf-8")
    assert model_settings.read() == keys
    model_settings.save(keys)
    protected = path.read_bytes()
    assert b"test-qwen" not in protected and b"test-tongji" not in protected
    assert model_settings.read() == keys
    before = set(path.parent.iterdir())
    monkeypatch.setattr(windows_settings, "restrict_access", Mock(side_effect=ValueError("denied")))
    with pytest.raises(ValueError, match="denied"):
        model_settings.save({"QWEN_API_KEY": "replacement"})
    assert path.read_bytes() == protected
    assert set(path.parent.iterdir()) == before
    path.write_text('{"dpapi_v1": "broken"}', encoding="utf-8")
    with pytest.raises(ValueError, match="无法解密"):
        model_settings.read()


def test_evidence_note_is_editable_and_searches_locally_without_model_disclosure(setup_live):
    task, _, post = setup_live
    task.papers.append(Paper("Other", "Zhao", paper_id="p2"))
    task.evidence.append(Evidence("e2", "p2", 1, None, "Other text", "abstract"))
    task = db.save_task(task)
    app = _writing_app()
    field = f"evidence-note:writing:{task.task_id}:e:text"
    app.button(key=field.removesuffix(":text") + ":edit").click().run()
    app.text_area(key=field).set_value("过滤词 cedar 私密备注不可外发")
    _click(app, "保存备注")
    assert db.evidence_notes(task.task_id)[(task.task_id, "e")] == "过滤词 cedar 私密备注不可外发"
    assert not any(t.key == field for t in app.text_area)
    assert app.button(key=field.removesuffix(":text") + ":edit").label == "编辑备注"
    app.button(key=field.removesuffix(":text") + ":edit").click().run()
    app.text_area(key=field).set_value("这次没有保存")
    _click(app, "取消")
    assert not any(t.key == field for t in app.text_area)
    assert db.evidence_notes(task.task_id)[(task.task_id, "e")] == "过滤词 cedar 私密备注不可外发"
    assert db.load_task(task.task_id) == task
    post.return_value.json.return_value["choices"][0]["message"]["content"] = '{"terms":["unrelated"]}'
    app.text_input(key=f"writing:{task.task_id}:search:q").set_value("cedar")
    _ai_search(app)
    assert app.button(key=f"writing:{task.task_id}:add:e")
    assert not any(b.key == f"writing:{task.task_id}:add:e2" for b in app.button)
    payload = post.call_args.kwargs["json"]["messages"][0]["content"]
    assert "cedar" in payload and "私密备注不可外发" not in payload and "Test sentence" not in payload
    db.delete_task(task.task_id)
    assert db.evidence_notes(task.task_id) == {}


def test_from_uploaded_pdf_to_word_without_confirming_by_download(setup_live):
    from io import BytesIO
    from docx import Document
    from review.exporter import export_draft_bib, export_draft_docx, export_docx
    import pymupdf

    task, _, post = setup_live
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), "Unrelated page contains no selected evidence.")
        pdf.new_page().insert_text((72, 72), "Compiler feedback improved test pass rates.")
        pdf.new_page().insert_text((72, 72), "Compiler feedback is evaluated on multiple benchmarks.")
        content = pdf.tobytes()

    app = AppTest.from_file(ROOT / "app.py", default_timeout=15).run()
    app.button(key="workspace-nav:sources").click().run()
    app.file_uploader[0].set_value(("compiler-study.pdf", content, "application/pdf")).run()
    _click(app, "导入 PDF")
    _click(app, "打开")
    app.number_input[0].set_value(2).run()
    next(t for t in app.text_area if t.label == "选取的原文").set_value(
        "Compiler feedback improved test pass rates.")
    _click(app, "保存证据")
    ref = db.load_task(task.task_id).evidence[-1].evidence_id
    app.button(key=f"evidence-note:reader:{task.task_id}:{ref}:edit").click().run()
    app.text_area(key=f"evidence-note:reader:{task.task_id}:{ref}:text").set_value(
        "课程验收标签 cedar 私人备注")
    _click(app, "保存备注")
    assert db.evidence_notes(task.task_id)[(task.task_id, ref)] == "课程验收标签 cedar 私人备注"

    app.button(key="workspace-nav:writing").click().run()
    app.text_area(key=f"writing:{task.task_id}:intent").set_value("写实验结果，不写综述").run()
    post.return_value.json.return_value["choices"][0]["message"]["content"] = '{"terms":["compiler"]}'
    app.text_input(key=f"writing:{task.task_id}:search:q").set_value("cedar")
    _ai_search(app)
    assert "私人备注" not in post.call_args.kwargs["json"]["messages"][0]["content"]
    app.button(key=f"writing:{task.task_id}:add:{ref}").click().run()
    post.return_value.json.return_value["choices"][0]["message"]["content"] = json.dumps(
        {"claims": [{"claim": "编译器反馈提高了测试通过率。", "english": "Compiler feedback improved the test pass rate.",
                     "evidence_ids": [ref]}]}
    )
    _authorize(app, "生成草稿")
    original = db.load_task(task.task_id).drafts[-1]
    assert original.status == "pending" and original.evidence_ids == (ref,)
    sent = post.call_args.kwargs["json"]["messages"][0]["content"]
    assert "Compiler feedback improved test pass rates." in sent
    assert "Unrelated page" not in sent and "私人备注" not in sent

    app.button(key=f"writing:{task.task_id}:locate:cited:{ref}").click().run()
    assert any("第 2 页" in caption.value for caption in app.caption)
    assert app.session_state["workspace_page"] == "写作" and app.segmented_control[0].value == "write"
    assert any('data-rm-pdf-target=' in item.value for item in app.html)
    version_one = export_draft_docx(task.task_id, original.draft_id, original.version)
    assert db.load_task(task.task_id).drafts[-1].status == "pending"
    bib = export_draft_bib(task.task_id, original.draft_id, original.version).decode().strip()
    assert bib in [p.text for p in Document(BytesIO(version_one)).paragraphs]
    assert any(code.value.strip() == bib for code in app.code)

    next(t for t in app.text_area if t.label == "中文").set_value("实验中，编译器反馈提高了测试通过率。").run()
    assert next(b for b in app.get("download_button") if b.label == "下载本段 Word").proto.disabled
    _click(app, "保存修改")
    changed = db.load_task(task.task_id).drafts[-1]
    assert changed.draft_id == original.draft_id and changed.version == original.version + 1
    assert changed.english == original.english and changed.status == "pending"
    select_supported(app)
    _click(app, "确认这段")
    assert db.load_task(task.task_id).drafts[-1].status == "approved"

    app.segmented_control[0].set_value("export").run()
    from review.citation import format_citation, format_reference
    cited = db.load_task(task.task_id).papers[-1]
    assert any(t.value == original.english + " " + format_citation(cited) for t in app.text)
    assert any(t.value == format_reference(cited) for t in app.text)
    assert any("Compiler feedback improved test pass rates." == t.value for t in app.text)
    assert any("P01.01 → E01" in c.value for c in app.caption)
    _click(app, "确认本次正文")
    assert any(b.label == "下载 Word" for b in app.get("download_button"))
    document = Document(export_docx(task.task_id, db.DATA_DIR / "exports" / "test-flow.docx"))
    words = "\n".join(p.text for p in document.paragraphs)
    assert changed.claim in words and original.english in words
    assert "证据附录" in words and "P01.01 → E01" in words and "来源 v1" in words
    assert "PDF 第 2 页（物理页码）" in words and "Compiler feedback improved test pass rates." in words
    assert bib in words and "BibTeX 键：" not in words and "私人备注" not in words
    assert post.call_count == 2

def test_switch_saved_draft_handles_stale_display_labels_and_common_prefix(setup_live):
    from review.approval import create_manual_draft

    task, _, post = setup_live
    old = create_manual_draft(task, "第一段的历史显示文本", ("e",))
    common = "相同的段落开头" * 12
    first = create_manual_draft(task, common + "第一段", ("e",))
    second = create_manual_draft(task, common + "第二段", ("e",))
    task = db.save_task(replace(task, drafts=[old, first, second]))
    app = _writing_app()
    def pick(value, *, wire=False):
        widget = next(s for s in app.selectbox if s.label == "历史草稿")
        if wire:
            states = app._tree.get_widget_states()
            next(state for state in states.widgets if state.id == widget.id).string_value = value
            app._run(states)
        else:
            widget.set_value(value).run()
        assert not app.exception and not app.error
        return next(t.value for t in app.text_area if t.label == "中文")

    assert not any(t.label == "中文" for t in app.text_area)
    app.button(key=f"writing:{task.task_id}:add:e").click().run()
    assert not any(t.label == "中文" for t in app.text_area)
    assert db.load_task(task.task_id).drafts == task.drafts
    post.assert_not_called()
    assert pick(second.draft_id) == second.claim
    assert pick("已经过期的显示文字", wire=True) == second.claim
    assert pick(old.claim[:65], wire=True) == old.claim
    assert pick(common[:65], wire=True) == old.claim
    assert pick(first.draft_id) == first.claim
    assert pick(second.draft_id) == second.claim
    assert db.load_task(task.task_id).drafts == task.drafts
    post.assert_not_called()

def test_writing_search_finds_both_annotation_states_using_the_same_note(setup_live):
    import pymupdf
    from core.models import Metadata
    from literature import annotations, pdf_parser

    task, _, post = setup_live
    with pymupdf.open() as doc:
        doc.new_page().insert_text((72, 72), "A captured original sentence.", fontsize=12)
        paper = pdf_parser.import_pdf_bytes(task, Metadata("Marked Paper", "Lin"), doc.tobytes())
    task = db.save_task(replace(task, papers=[*task.papers, paper]))
    mark = annotations.add(task.task_id, paper.paper_id, paper.version, 1,
                           "A captured original sentence.", "pine 私密备注其余内容")
    post.return_value.json.return_value["choices"][0]["message"]["content"] = '{"terms":["unrelated"]}'
    app = _writing_app()
    app.text_input(key=f"writing:{task.task_id}:search:q").set_value("pine")
    _ai_search(app)
    assert any(b.label == "查看批注" for b in app.button)
    assert not any(b.label == "加入本段引用" for b in app.button)
    assert [item.evidence_id for item in db.load_task(task.task_id).evidence] == ["e"]
    assert "私密备注其余内容" not in post.call_args.kwargs["json"]["messages"][0]["content"]
    _click(app, "查看批注")
    assert any(mark.note in t.value for t in app.text)
    _click(app, "加入证据库")
    promoted, = [e for e in db.load_task(task.task_id).evidence if e.paper_id == paper.paper_id]
    app.button(key="workspace-nav:writing").click().run()
    app.text_input(key=f"writing:{task.task_id}:search:q").set_value("pine")
    _ai_search(app)
    assert app.button(key=f"writing:{task.task_id}:add:{promoted.evidence_id}")
    assert any(mark.note in t.value for t in app.text)
    assert not any(b.label == "查看批注" for b in app.button)
    assert "私密备注其余内容" not in post.call_args.kwargs["json"]["messages"][0]["content"]


def test_single_reference_list_saves_manual_changes_and_reflects_actual_ai_citations(setup_live):
    task, _, post = setup_live
    task.evidence.append(Evidence("e2", "p", 1, None, "Another passage", "abstract"))
    task = db.save_task(task)
    app = _writing_app()
    _prepare(app, task, ("e", "e2"))
    _authorize(app, "生成草稿")
    # The answer cited only e, so e2 is no longer checked in the single list.
    original = db.load_task(task.task_id).drafts[0]
    key = f"writing:{task.task_id}"
    assert app.button(key=key + ":remove:e")
    assert app.button(key=key + ":add:e2")
    assert original.evidence_ids == ("e",)
    app.button(key=key + ":add:e2").click().run()
    post.assert_called_once()
    assert db.load_task(task.task_id).drafts[0].evidence_ids == ("e",)
    _click(app, "保存修改")
    updated = db.load_task(task.task_id).drafts[0]
    assert updated.draft_id == original.draft_id and updated.claim == original.claim
    assert updated.evidence_ids == ("e", "e2")
    assert updated.status == "pending"
    assert app.button(key=key + ":remove:e2")
    assert not any(w.label == "调整本段引用" for w in app.multiselect)

def test_failed_revision_keeps_original_and_prompt_without_resending(setup_live):
    task, _, post = setup_live
    task = live_ui.manual(task, "原有段落保留", ("e",))
    original = task.drafts[0]
    app = _writing_app()
    next(w for w in app.selectbox if w.label == "历史草稿").set_value(original.draft_id).run()
    post.side_effect = requests.Timeout("synthetic timeout")
    next(t for t in app.text_area if t.label == "修改要求").set_value("补一句对比")
    _authorize(app, "修改这段")
    assert any("没有保存" in w.value and "未自动重发" in w.value for w in app.warning)
    assert next(t.value for t in app.text_area if t.label == "修改要求") == "补一句对比"
    assert db.load_task(task.task_id).drafts == [original]
    app.run()
    post.assert_called_once()
    assert next(t.value for t in app.text_area if t.label == "修改要求") == "补一句对比"

def test_revision_after_refresh_continues_saved_paragraph_and_context(setup_live):
    task, _, post = setup_live
    app = _writing_app()
    _prepare(app, task)
    _authorize(app, "生成草稿")
    first = db.load_task(task.task_id).drafts[-1]
    original, history = db.writing_context(task.task_id, first.draft_id)
    assert original == "写一段英文方法分析" and not history

    next(t for t in app.text_area if t.label == "修改要求").set_value("加一个限制条件")
    _authorize(app, "修改这段")
    app = _writing_app()
    next(w for w in app.selectbox if w.label == "历史草稿").set_value(first.draft_id).run()
    assert any(m.value == "加一个限制条件" for m in app.markdown)
    next(w for w in app.checkbox if w.label == "附加之前的修改要求").check().run()
    next(t for t in app.text_area if t.label == "修改要求").set_value("把最后一句缩短")
    _authorize(app, "修改这段")
    sent = post.call_args.kwargs["json"]["messages"][0]["content"]
    assert all(text in sent for text in (original, "加一个限制条件", "把最后一句缩短",
                                           first.claim, first.english, "Test sentence"))
    only, = db.load_task(task.task_id).drafts
    assert only.draft_id == first.draft_id and only.version == first.version + 2
    assert db.writing_context(task.task_id, only.draft_id) == (original, ["加一个限制条件", "把最后一句缩短"])


def test_new_paragraph_from_history_accepts_first_generate_click_and_continues(setup_live):
    task, _, post = setup_live
    task = live_ui.manual(task, "之前已保存的段落", ("e",))
    old, = task.drafts
    app = _writing_app()
    history = lambda: next(w for w in app.selectbox if w.label == "历史草稿")
    history().set_value(old.draft_id).run()
    assert any(t.label == "修改要求" for t in app.text_area)

    # Send the literal display label, as the browser does.
    states = app._tree.get_widget_states()
    next(w for w in states.widgets if w.id == history().id).string_value = "新段落（空白）"
    app._run(states)
    assert not app.exception and not app.error
    intent = lambda: app.text_area(key=f"writing:{task.task_id}:intent")
    assert intent().value == ""
    assert not any(t.label == "修改要求" for t in app.text_area)
    app.button(key=f"writing:{task.task_id}:add:e").click().run()

    _click(app, "生成草稿")
    post.assert_not_called()
    assert any("先填一句" in message.value for message in app.info)
    intent().set_value("新的方法介绍")
    _authorize(app, "生成草稿")
    old_after, new = db.load_task(task.task_id).drafts
    assert old_after == old and new.draft_id != old.draft_id
    assert history().value == new.draft_id
    assert not any(b.label == "生成草稿" for b in app.button)
    next(t for t in app.text_area if t.label == "修改要求").set_value("补一句局限")
    _authorize(app, "修改这段")
    prior, revised = db.load_task(task.task_id).drafts
    assert prior == old
    assert revised.draft_id == new.draft_id and revised.version == new.version + 1
    assert db.writing_context(task.task_id, new.draft_id) == ("新的方法介绍", ["补一句局限"])
    assert post.call_count == 2
