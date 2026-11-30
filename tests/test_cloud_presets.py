import json

import httpx
import pytest
from openai import OpenAI
from PySide6.QtWidgets import QDialog, QDialogButtonBox

from linguafloat import provider_tools
from linguafloat.config import AppSettings
from linguafloat.config_transfer_ui import ProviderPresetDialog
from test_credentials_ui import application, controller


ENDPOINTS = [
    ("zhipu", "https://open.bigmodel.cn/api/paas/v4", "glm-5.3-flash"),
    ("siliconflow", "https://api.siliconflow.cn/v1", "Qwen/Qwen3-8B"),
    ("dashscope", "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus"),
    ("ark", "https://ark.cn-beijing.volces.com/api/v3", "doubao-seed-2-0-lite-260428"),
    ("deepseek", "https://api.deepseek.com", "deepseek-flash"),
]


@pytest.mark.parametrize("vendor, base, model", ENDPOINTS)
@pytest.mark.parametrize("status, outcome", [(200, "连接成功"), (401, "鉴权失败（HTTP 401）"),
                                              (403, "403"), (404, "model_not_found"), (429, "供应商限额")])
def test_cloud_connection_uses_only_the_selected_endpoint(application, monkeypatch, vendor, base, model, status, outcome):
    dialog = ProviderPresetDialog("cloud:" + vendor)
    dialog.show()
    application.processEvents()
    assert dialog.preset_combo.isHidden() and dialog.address.isVisible() and dialog.model.isVisible()
    assert dialog.key.isVisible()
    secret = "synthetic-cloud-key"
    dialog.key.setText(secret)
    requests = []

    def respond(request):
        requests.append(request)
        assert str(request.url) == base + "/chat/completions"
        assert request.headers["Authorization"] == "Bearer " + secret
        payload = json.loads(request.content)
        assert payload["model"] == model and payload["messages"][-1]["content"] == "Hello."
        assert secret not in request.content.decode()
        if vendor == "deepseek":
            assert payload["thinking"] == {"type": "disabled"}
        if vendor == "dashscope":
            assert payload["enable_thinking"] is False
        if status == 200:
            return httpx.Response(200, json={"id": "mock", "object": "chat.completion",
                "created": 0, "model": model, "choices": [{"index": 0, "finish_reason": "stop",
                "message": {"role": "assistant", "content": "你好。"}}]})
        return httpx.Response(status, json={"error": {"message": "mock failure " + secret,
                                                     "code": "model_not_found" if status == 404 else "mock_error"}})

    monkeypatch.setattr(provider_tools, "OpenAI", lambda **kwargs: OpenAI(
        **kwargs, http_client=httpx.Client(transport=httpx.MockTransport(respond))))
    monkeypatch.setattr(dialog, "_thread_pool", type("SyncPool", (), {"start": lambda _, task: task.run()})())
    dialog.test_button.click()
    assert len(requests) == 1
    assert outcome in dialog.status.text() and secret not in dialog.status.text()
    dialog.buttons.button(QDialogButtonBox.StandardButton.Save).click()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.candidate().profile.model == model
    assert len(requests) == 1  # saving itself is offline
    dialog.clear_sensitive()


def test_editing_cloud_draft_invalidates_inflight_result(application):
    dialog = ProviderPresetDialog("cloud:deepseek")
    tasks = []
    dialog._thread_pool = type("Queue", (), {"start": lambda _, task: tasks.append(task)})()
    dialog.key.setText("synthetic-key")
    dialog.test_button.click()
    assert len(tasks) == 1
    dialog.model.setEditText("deepseek-v4-pro")
    assert dialog.key.text() == "synthetic-key" and tasks[0].cancelled
    tasks[0].signals.finished.emit(tasks[0].token, "你好", "")
    assert "连接成功" not in dialog.status.text()
    dialog._confirm()
    assert dialog.candidate().profile.model == "deepseek-v4-pro"
    dialog.clear_sensitive()
    dialog.close()


def test_cloud_save_uses_existing_credential_store(controller, monkeypatch):
    c, keys, store = controller
    active = c.settings.active_provider

    def save(dialog):
        dialog.key.setText("synthetic-vault-key")
        dialog._confirm()
        return dialog.result()

    monkeypatch.setattr(ProviderPresetDialog, "exec", save)
    c._configure_provider("cloud:deepseek")
    saved = store.load()
    profile = next(p for p in saved.providers if p.model == "deepseek-flash")
    assert profile.thinking_mode == "deepseek_off"
    assert keys[profile.id] == "synthetic-vault-key" and saved.active_provider == active


@pytest.mark.parametrize("vendor, base, _", ENDPOINTS)
def test_model_catalog_distinguishes_remote_from_recommendations(application, monkeypatch, vendor, base, _):
    dialog = ProviderPresetDialog("cloud:" + vendor)
    calls = []

    def respond(request):
        calls.append(request)
        assert request.method == "GET" and str(request.url).split("?")[0] == base + "/models"
        assert request.headers["Authorization"] == "Bearer synthetic-list-key"
        if vendor == "siliconflow":
            assert request.url.params["sub_type"] == "chat"
        return httpx.Response(200, json={"data": [{"id": "server-only-model"}]})

    monkeypatch.setattr(provider_tools, "OpenAI", lambda **kwargs: OpenAI(
        **kwargs, http_client=httpx.Client(transport=httpx.MockTransport(respond))))
    dialog._thread_pool = type("SyncPool", (), {"start": lambda _, task: task.run()})()
    dialog.key.setText("synthetic-list-key")
    dialog.fetch_models_button.click()
    if vendor in {"siliconflow", "deepseek"}:
        assert len(calls) == 1 and dialog.model.findText("server-only-model") >= 0
        assert "已获取" in dialog.status.text()
    else:
        assert not calls and dialog.model.findText("server-only-model") == -1
        assert "内置推荐" in dialog.status.text() and "已获取" not in dialog.status.text()
    dialog.reject()


def test_cloud_overrides_use_current_fields_and_validate_before_sending(application):
    dialog = ProviderPresetDialog("cloud:dashscope")
    tasks = []
    dialog._thread_pool = type("Queue", (), {"start": lambda _, task: tasks.append(task)})()
    dialog.key.setText("synthetic-key")
    dialog.address.setText("not-a-url")
    dialog.test_button.click()
    assert not tasks and "请检查" in dialog.status.text()
    dialog.address.setText("https://alternate.invalid/v1")
    dialog.model.setEditText("another-model")
    dialog.test_button.click()
    task, = tasks
    assert (task.profile.base_url, task.profile.model, task.profile.thinking_mode) == (
        "https://alternate.invalid/v1", "another-model", "")
    dialog.reject()
    assert task.cancelled and not dialog.key.text()


def test_two_beta_labels_retain_real_entry_widgets(application):
    from linguafloat.ui import MainWindow

    window = MainWindow(AppSettings(), "")
    assert window.pages.tabText(window.pages.indexOf(window.latex)) == "转为 LaTeX（测试中）"
    assert window.documents.graphics_button.text() == "图表翻译（测试中）"
    window.allow_close()
    window.close()
