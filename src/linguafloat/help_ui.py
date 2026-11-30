"""Local first-use guide and asynchronous public-release updates."""
from __future__ import annotations

import base64
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import httpx
from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel, QMessageBox,
                              QProgressBar, QPushButton, QTabWidget, QTextBrowser, QVBoxLayout, QWidget)

from linguafloat import __version__
from linguafloat.workbench import AppDialog, MessageBox as QMessageBox
from linguafloat.update_core import (UpdateError, atomic_json, check_latest, download_release,
                                    load_channel, parse_manifest, update_directory)


def load_guide(browser: QTextBrowser):
    frozen = getattr(sys, "frozen", False)
    root = Path(sys.executable).parent if frozen else Path(__file__).resolve().parents[2]
    guide_dir = root / ("help" if frozen else "docs/public")
    base_url = QUrl.fromLocalFile(guide_dir.as_posix() + "/")
    try:
        markdown = (guide_dir / "首次使用指南.md").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        markdown = "# 开始使用 LinguaFloat\n\n无法读取本地指南。请检查安装目录中的 `help` 文件夹，或使用完整安装包修复。"

    def local_link(name):
        return bytes(QUrl.fromLocalFile(str(root / name)).toEncoded()).decode("ascii")

    browser.document().setBaseUrl(base_url)
    browser.setMarkdown(markdown + "\n\nLinguaFloat：AGPL-3.0-only，可依许可再分发，无担保。"
                        f"[许可证]({local_link('LICENSE')}) · [开源致谢与第三方声明]({local_link('THIRD_PARTY_NOTICES.md')}) · "
                        "[公开版本对应源码](https://github.com/astatineat2/linguafloat-releases/releases)")
    browser.setOpenLinks(False)
    browser.anchorClicked.connect(lambda url: QDesktopServices.openUrl(base_url.resolved(url)))


class UpdateStatusLabel(QLabel):
    def setText(self, text):
        super().setText(text)
        self.setVisible(bool(text))


class HelpDialog(AppDialog):
    header_close_visible = False
    check_requested = Signal()
    download_requested = Signal()
    cancel_download_requested = Signal()
    auto_changed = Signal(bool)
    guide_closed = Signal()
    configure_requested = Signal()

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"LinguaFloat v{__version__} · 帮助与更新")
        self.setMinimumSize(620, 460)
        self.resize(740, 600)
        self.finished.connect(lambda _: self.guide_closed.emit())
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        updates = QWidget()
        body = QVBoxLayout(updates)
        body.addWidget(QLabel(f"当前版本：v{__version__} · Windows x64"))
        self.auto_check = QCheckBox("每天首次启动检查更新")
        self.auto_check.setChecked(settings.update_auto_check)
        self.auto_check.toggled.connect(self.auto_changed)
        body.addWidget(self.auto_check)
        self.status = UpdateStatusLabel("")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.hide()
        body.addWidget(self.status)
        self.notes = QTextBrowser()
        self.notes.setOpenExternalLinks(False)
        body.addWidget(self.notes, 1)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        self.progress.hide()
        body.addWidget(self.progress)
        actions = QHBoxLayout()
        self.check_button = QPushButton("检查更新")
        self.check_button.setObjectName("primary")
        self.download_button = QPushButton("立即更新")
        self.download_button.setToolTip("从 GitHub 下载并校验，等待任务结束后自动安装并重启")
        self.download_button.setEnabled(False)
        self.cancel_button = QPushButton("暂停下载")
        self.cancel_button.setEnabled(False)
        self.check_button.clicked.connect(self.check_requested)
        self.download_button.clicked.connect(self.download_requested)
        self.cancel_button.clicked.connect(self.cancel_download_requested)
        for button in (self.check_button, self.download_button, self.cancel_button):
            actions.addWidget(button)
        body.addLayout(actions)
        self.tabs.addTab(updates, "软件更新")
        self.guide = QTextBrowser()
        load_guide(self.guide)
        configure = QPushButton("打开配置设置")
        configure.clicked.connect(self.configure_requested)
        body_guide = QWidget()
        guide_layout = QVBoxLayout(body_guide)
        guide_layout.addWidget(self.guide, 1)
        guide_layout.addWidget(configure, alignment=Qt.AlignmentFlag.AlignLeft)
        self.tabs.addTab(body_guide, "首次使用指南")
        close = QPushButton("关闭")
        close.clicked.connect(self.close)
        layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)

    def closeEvent(self, event):
        super().closeEvent(event)


class TaskSignals(QObject):
    success = Signal(object)
    failed = Signal(str)
    progress = Signal(int, int)


class UpdateTask(QRunnable):
    def __init__(self, action):
        super().__init__()
        self.action = action
        self.signals = TaskSignals()

    def run(self):
        try:
            with httpx.Client(timeout=httpx.Timeout(30, connect=10), follow_redirects=True,
                              headers={"User-Agent": f"LinguaFloat/{__version__}", "Accept-Encoding": "identity"}) as client:
                self.signals.success.emit(self.action(client, self.signals.progress.emit))
        except Exception as exc:
            if isinstance(exc, UpdateError):
                message = str(exc)
            elif isinstance(exc, (httpx.HTTPError, OSError)):
                message = "无法连接更新服务或写入下载目录，请检查网络、代理和目录权限。"
            else:
                message = "更新信息无法处理，当前程序未更改；可稍后重试。"
            self.signals.failed.emit(message)


class HelpController(QObject):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.dialog = HelpDialog(app.settings, app.window)
        self.release = None
        self.busy = False
        self.install_pending = False
        self.cancelled = threading.Event()
        self.job = None
        self.last_manual = 0.0
        self.started = 0.0
        self.timer = QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self._try_install)
        self.window_timer = QTimer(self)
        self.window_timer.setInterval(100)
        self.window_timer.timeout.connect(self._check_update_window)
        self._window_handoff = None
        self.dialog.check_requested.connect(lambda: self.check(manual=True))
        self.dialog.download_requested.connect(self.download)
        self.dialog.cancel_download_requested.connect(self.cancel_action)
        self.dialog.auto_changed.connect(self._auto_changed)
        self.dialog.configure_requested.connect(self._configure)

    def _configure(self):
        self.dialog.close()
        self.app.window.pages.setCurrentIndex(1)
        self.app.window.bring_to_front()

    def cancel_action(self):
        if self._window_handoff is not None:
            return
        if not self.install_pending:
            self.cancelled.set()
            return
        self.timer.stop()
        self.install_pending = False
        self.app._update_waiting = False
        self.app.documents.update_pending = False
        self.app.window.documents.set_busy(self.app.window.documents.busy)
        self.dialog.cancel_button.setText("暂停下载")
        self.dialog.cancel_button.setEnabled(False)
        self.dialog.check_button.setEnabled(True)
        self.dialog.download_button.setEnabled(self.release is not None)
        self.dialog.status.setText("已取消安装等待；当前翻译任务继续运行。")

    def start(self):
        if not self.app.settings.first_run_complete:
            self.app._show_first_run()
            return
        if self.app.settings.update_auto_check:
            QTimer.singleShot(4000, self.check)

    def show(self, *, guide=False):
        self.dialog.tabs.setCurrentIndex(1 if guide else 0)
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()

    def _auto_changed(self, enabled):
        self.app.settings.update_auto_check = enabled
        self.app.config_store.save(self.app.settings)

    def check(self, *, manual=False):
        if self.busy or self.install_pending:
            return
        state_file = update_directory() / "last-check.json"
        today = dt.date.today().isoformat()
        try:
            state = json.loads(state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = {}
        if not manual and (not self.app.settings.update_auto_check or state.get("date") == today):
            return
        if manual and time.monotonic() - self.last_manual < 30:
            self.dialog.status.setText("刚刚已检查，请稍后再试。")
            return
        try:
            channel = load_channel()
            atomic_json(state_file, {"date": today})
        except (UpdateError, OSError) as exc:
            self.dialog.status.setText(str(exc))
            return
        self.last_manual = time.monotonic()
        self.release = None
        self.dialog.download_button.setEnabled(False)
        self.dialog.status.setText("正在检查公开稳定版……")
        self._task(lambda client, progress: check_latest(client, channel, __version__, update_directory() / "release-cache.json"), self._checked)

    def _task(self, action, success):
        self.busy = True
        self.dialog.check_button.setEnabled(False)
        task = UpdateTask(action)
        task.signals.success.connect(lambda value: self._finished(success, value))
        task.signals.failed.connect(self._failed)
        task.signals.progress.connect(self._progress)
        self._active_task = task
        QThreadPool.globalInstance().start(task)

    def _finished(self, callback, value):
        self.busy = False
        self.dialog.check_button.setEnabled(True)
        self.dialog.cancel_button.setEnabled(False)
        callback(value)

    def _failed(self, message):
        self.busy = False
        self.dialog.check_button.setEnabled(True)
        self.dialog.cancel_button.setEnabled(False)
        self.dialog.download_button.setEnabled(self.release is not None)
        self.dialog.status.setText(message)

    def _checked(self, release):
        self.release = release
        if release is None:
            self.dialog.status.setText("当前已是最新稳定版。")
            self.dialog.notes.clear()
            return
        self.dialog.status.setText(f"v{__version__} → v{release.version} · {release.size / 1024**2:.1f} MiB。更新后将自动重启。")
        self.dialog.notes.setPlainText(release.notes)
        self.dialog.download_button.setEnabled(True)
        self.app.window.help_button.setText("帮助 · 有更新")

    def download(self):
        if self.busy or self.release is None or self.install_pending:
            return
        if not getattr(sys, "frozen", False):
            self.dialog.status.setText("源码运行模式不能替换程序，请在 Setup 安装版中更新。")
            return
        self.cancelled.clear()
        self.started = time.monotonic()
        self.job = update_directory() / ("v" + self.release.version + "-" + self.release.sha256[:12])
        self.dialog.download_button.setEnabled(False)
        self.dialog.cancel_button.setEnabled(True)
        self.dialog.progress.show()
        self.dialog.progress.setValue(0)
        self.dialog.cancel_button.setText("暂停下载")
        self.dialog.status.setText("正在从 GitHub 下载更新；校验通过且任务结束后将自动重启。")
        release = self.release
        self._task(lambda client, progress: download_release(client, release, self.job, progress, self.cancelled), self._downloaded)

    def _progress(self, done, total):
        self.dialog.progress.setValue(round(1000 * done / total))
        self.dialog.status.setText(f"已下载 {done / 1024**2:.1f} / {total / 1024**2:.1f} MiB；下载完成后校验完整包。")

    def _downloaded(self, path):
        self.dialog.progress.setValue(1000)
        if self.cancelled.is_set():
            self._failed("已暂停更新，未启动安装。")
            return
        self.install_pending = True
        self.dialog.check_button.setEnabled(False)
        self.app._update_waiting = True
        self.app.documents.update_pending = True
        self.app.window.documents.start_button.setEnabled(False)
        self.app.window.documents.trial_button.setEnabled(False)
        self.dialog.cancel_button.setText("取消安装等待")
        self.dialog.cancel_button.setEnabled(True)
        self.dialog.status.setText("校验通过，等待任务结束后安装并重启。暂停的任务请继续或取消，持续区域翻译请先结束。")
        self.timer.start()
        self._try_install()

    def _try_install(self):
        reader = self.app.screen_reader
        if (self.app.documents.process is not None or self.app.documents.queue or self.app._inflight_requests
                or reader.state.running or reader.ocr_job is not None or reader.state.pending
                or self.app.thread_pool.activeThreadCount() or self.app.capture._pending or self.app._input_pending):
            return
        self.timer.stop()
        intent = None
        try:
            if not self.app.window.confirm_discard():
                self.cancel_action()
                return
            target = Path(sys.executable).resolve().parent
            from linguafloat.update_install import check_setup_target
            from linguafloat.setup_gate import INTENT, clear_intent
            if not self.release.setup:
                raise UpdateError('安装版只接受已签名清单中的 Windows Setup，不会用 ZIP 替换当前安装。')
            check_setup_target(target)
            helper = target / "LinguaFloatUpdater.exe"
            cache = json.loads((update_directory() / "release-cache.json").read_text(encoding="utf-8"))
            payload, signature = base64.b64decode(cache["payload"]), cache["signature"].encode("ascii")
            release = parse_manifest(payload, signature, load_channel(), __version__)
            if release != self.release:
                raise UpdateError("更新信息已变化，请重新检查。")
            (self.job / "update.json").write_bytes(payload)
            (self.job / "update.json.sig").write_bytes(signature)
            nonce = uuid.uuid4().hex
            atomic_json(self.job / "request.json", {"target": str(target), "current": __version__,
                        "parent_pid": os.getpid(), "nonce": nonce, "window_handoff": True})
            atomic_json(self.job / "state.json", {"phase": "prepared", "target": str(target)})
            outside_helper = self.job / "LinguaFloatUpdater.exe"
            shutil.copy2(helper, outside_helper)
            atomic_json(target / INTENT, {"nonce": nonce, "created": time.time(), "job": self.job.name})
            intent = (target, nonce)
            process = subprocess.Popen([str(outside_helper), "--job", str(self.job)], cwd=self.job, creationflags=0x08000000)
        except Exception as exc:
            if intent:
                clear_intent(*intent)
            self.install_pending = False
            self.app._update_waiting = False
            self.app.documents.update_pending = False
            self.app.window.documents.set_busy(self.app.window.documents.busy)
            self.dialog.check_button.setEnabled(True)
            self.dialog.download_button.setEnabled(True)
            self.dialog.status.setText(str(exc) if isinstance(exc, (UpdateError, OSError)) else "无法启动更新助手，当前程序未更改。")
            return
        self._await_update_window(process, target, nonce)

    def _await_update_window(self, process, target, nonce):
        self._window_handoff = (process, target, nonce, time.monotonic() + 30)
        self.dialog.cancel_button.setEnabled(False)
        self.dialog.status.setText("正在打开更新窗口…")
        self.window_timer.start()
        self._check_update_window()

    def _check_update_window(self):
        from linguafloat.setup_gate import UI_ACCEPTED, clear_intent, visible_update_window

        if self._window_handoff is None:
            return
        process, target, nonce, deadline = self._window_handoff
        try:
            if process.poll() is not None or time.monotonic() >= deadline:
                raise UpdateError("未能打开更新窗口，当前安装未更改。请重试。")
            if not visible_update_window(self.job, nonce):
                return
            atomic_json(self.job / UI_ACCEPTED, {"nonce": nonce})
        except (OSError, UpdateError) as exc:
            self.window_timer.stop()
            self._window_handoff = None
            clear_intent(target, nonce)
            self.cancel_action()
            self.dialog.status.setText(str(exc) if isinstance(exc, UpdateError) else "无法确认更新交接，当前安装未更改。")
            return
        self.window_timer.stop()
        self.app.quit(for_update=True)
