from pathlib import Path
from types import SimpleNamespace
import pytest

from test_credentials_ui import application, controller
from linguafloat import help_ui


def test_guide_can_be_reopened_and_does_not_call_translation(controller, application, monkeypatch):
    app, _, _ = controller
    app.settings.update_auto_check = False
    app.settings.first_run_complete = False
    app.help.start()
    assert app.first_run_dialog.isVisible()
    assert not app.help.dialog.isVisible()
    app.first_run_dialog.skip_button.click()
    assert app.settings.first_run_complete
    app.help.show(guide=True)
    application.processEvents()
    assert app.help.dialog.guide.isVisibleTo(app.help.dialog)
    guide = app.help.dialog.guide
    text = guide.toPlainText()
    for section in ("开始使用 LinguaFloat", "官方 API 预设", "查看推荐模型", "图表翻译（测试中）",
                    "模板导入", "预览所选", "译后校对", "常见问题"):
        assert section in text
    base = Path(guide.document().baseUrl().toLocalFile())
    assert (base / "CC-Switch导入.md").is_file()
    assert guide.find("配置交换指南")
    href = guide.textCursor().charFormat().anchorHref()
    assert href
    opened = []
    monkeypatch.setattr(help_ui.QDesktopServices, "openUrl", opened.append)
    guide.anchorClicked.emit(help_ui.QUrl(href))
    assert [Path(url.toLocalFile()) for url in opened] == [base / "CC-Switch导入.md"]
    assert app.help.dialog.guide.viewport().height() > 100
    app.help.dialog.close()
    assert app.settings.first_run_complete
    app.help.show(guide=True)
    assert app.help.dialog.isVisible()
    app.help.dialog.close()


def test_failed_check_has_explicit_reason_and_no_install_action(controller):
    app, _, _ = controller
    app.help._failed("GitHub 暂时限制访问频率")
    assert "限制" in app.help.dialog.status.text()
    assert not app.help.dialog.download_button.isEnabled()


def test_one_click_waits_for_running_job_after_verified_download(controller, monkeypatch, tmp_path):
    app, _, _ = controller
    h = app.help
    assert h.dialog.download_button.text() == '立即更新'
    monkeypatch.setattr(help_ui, 'update_directory', lambda: tmp_path)
    monkeypatch.setattr(help_ui.sys, 'frozen', True, raising=False)
    callbacks = []
    monkeypatch.setattr(h, '_task', lambda action, success: callbacks.append(success))
    process = object()
    app.documents.process = process
    h._checked(SimpleNamespace(version='1.0.0', size=1024, notes='notes', sha256='a'*64))
    try:
        h.dialog.download_button.click()
        assert len(callbacks) == 1 and not h.install_pending
        callbacks[0](h.job / 'package.zip')
        assert h.install_pending and app.documents.process is process
        h.cancel_action()
        assert h.dialog.download_button.isEnabled() and not h.install_pending
        h.dialog.download_button.click()
        h.cancel_action()
        callbacks[-1](h.job / 'package.zip')
        assert not h.install_pending and h.dialog.download_button.isEnabled()
    finally:
        app.documents.process = None
        h.timer.stop()


def test_cancel_update_wait_preserves_active_document_batch(controller):
    app, _, _ = controller
    page = app.window.documents
    page.set_busy(True)
    app.help.install_pending = True
    app._update_waiting = True
    app.documents.update_pending = True
    app.help.cancel_action()
    assert page.busy
    assert not page.start_button.isEnabled()
    assert not app._update_waiting and not app.documents.update_pending
    assert "继续运行" in app.help.dialog.status.text()


def test_install_wait_never_cancels_running_document_process(controller, monkeypatch):
    app, _, _ = controller
    process = object()
    app.documents.process = process
    app.help.install_pending = True
    calls = []
    monkeypatch.setattr(app, "quit", lambda **kw: calls.append(kw))
    app.help._try_install()
    assert not calls and app.documents.process is process
    app.documents.process = None


def test_update_exits_only_after_visible_window_ready(controller, monkeypatch, tmp_path):
    app, _, _ = controller
    h = app.help
    from linguafloat import setup_gate

    exited = []
    nonce = 'handoff'
    h.job = tmp_path
    process = SimpleNamespace(poll=lambda: None)
    monkeypatch.setattr(app, 'quit', lambda **kw: exited.append(kw))
    monkeypatch.setattr(setup_gate, 'visible_update_window', lambda *args: None)
    h._await_update_window(process, tmp_path, nonce)
    assert not exited and h.window_timer.isActive()
    assert not (h.job / setup_gate.UI_ACCEPTED).exists()
    monkeypatch.setattr(setup_gate, 'visible_update_window', lambda *args: 123)
    h._check_update_window()
    assert exited == [{'for_update': True}] and not h.window_timer.isActive()
    assert setup_gate.ui_accepted(h.job, nonce)
    assert not setup_gate.ui_accepted(h.job, 'wrong-job')


def test_update_window_start_failure_keeps_main_app_open(controller, monkeypatch, tmp_path):
    app, _, _ = controller
    h = app.help
    from linguafloat import setup_gate

    monkeypatch.setattr(app, 'quit', lambda **kw: pytest.fail('main app must remain open'))
    help_ui.atomic_json(tmp_path / setup_gate.INTENT, {'nonce': 'handoff'})
    h.job = tmp_path
    h._await_update_window(SimpleNamespace(poll=lambda: 1), tmp_path, 'handoff')
    assert not h.window_timer.isActive() and not h.install_pending
    assert not (tmp_path / setup_gate.INTENT).exists()
    assert '未更改' in h.dialog.status.text()


def test_update_wait_blocks_new_document_jobs_without_changing_existing_queue(controller):
    app, _, _ = controller
    app.documents.update_pending = True
    queued = object()
    app.documents.queue = [queued]
    app.documents.start()
    assert app.documents.queue == [queued]
    assert "未创建新任务" in app.window.documents.status.text()
    app.documents.queue = []


def test_update_wait_delivers_existing_translation_but_blocks_new_requests():
    from test_app_controller import make_controller
    app, profile = make_controller()
    app._translate("Hello")
    app._update_waiting = True
    app._translation_succeeded(profile.cache_scope, "Hello", "你好")
    assert app.overlay.translations[-1] == ("Hello", "你好")
    app._translate("Do not start another request")
    assert len(app.thread_pool.tasks) == 1


def test_update_preference_survives_save_and_reopen(controller):
    app, _, store = controller
    app.help.dialog.auto_check.setChecked(False)
    assert not store.load().update_auto_check


def test_compact_help_layout_fits_supported_window_sizes(controller, application):
    app, _, _ = controller
    for width, height in [(860, 620), (1060, 840)]:
        app.window.resize(width, height)
        app.window.show()
        application.processEvents()
        assert app.window.width() == width
        assert app.window.rect().contains(app.window.help_button.mapTo(app.window, app.window.help_button.rect().bottomRight()))
    app.window.hide()
