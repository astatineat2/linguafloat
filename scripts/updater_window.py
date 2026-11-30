"""Standalone UI for the update assistant, independent of the installed app."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import sys
from threading import Thread
import tkinter as tk
from tkinter import ttk

from linguafloat.setup_gate import UI_READY, launch_repair, ui_accepted
from linguafloat.update_core import UpdateError, atomic_json
from linguafloat.update_install import launch_application


PHASES = {
    'preparing': '正在准备安装…',
    'checking_package': '正在校验更新包…',
    'installing': '正在安装新版…',
    'verifying': '正在校验安装…',
    'reopening': '正在打开 LinguaFloat…',
}
BACKGROUND, TEXT, MUTED, BLUE = '#f7f9fc', '#1c2635', '#536478', '#315fc2'


class UpdateWindow:
    def __init__(self):
        ctypes.windll.user32.SetProcessDPIAware()
        self.root = root = tk.Tk()
        root.withdraw()
        root.title('LinguaFloat 更新')
        root.configure(background=BACKGROUND)
        root.protocol('WM_DELETE_WINDOW', lambda: None)
        dpi_scale = root.winfo_fpixels('1i') / 96
        self.px = lambda length: round(length * dpi_scale)
        px = self.px
        root.minsize(px(500), px(240))
        root.resizable(False, False)
        icon_root = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1]))
        try:
            root.iconbitmap(str(icon_root / 'photo/app.ico'))
        except tk.TclError:
            pass
        style = ttk.Style(root)
        style.theme_use('clam')
        style.configure('Updater.Horizontal.TProgressbar', background=BLUE, troughcolor='#dde5f2',
                        bordercolor='#dde5f2', lightcolor=BLUE, darkcolor=BLUE, thickness=px(6))
        style.configure('Updater.TButton', padding=(px(12), px(6)), font=('Microsoft YaHei UI', 9))
        self.body = tk.Frame(root, background=BACKGROUND, padx=px(25), pady=px(22))
        self.body.pack(fill='both', expand=True)
        self.heading = self.label('正在更新 LinguaFloat', 16, weight='bold')
        self.heading.pack(fill='x', pady=(0, px(15)))
        self.stage = self.label(PHASES['preparing'], 11, weight='bold')
        self.stage.pack(fill='x', pady=(0, px(11)))
        self.progress = ttk.Progressbar(self.body, mode='indeterminate', style='Updater.Horizontal.TProgressbar')
        self.progress.pack(fill='x', pady=(0, px(16)))
        self.progress.start(18)
        self.detail = self.label('请勿关闭此窗口，也无需重复打开 LinguaFloat。\n更新完成后，软件会自动打开。',
                                 10, color=MUTED)
        self.detail.pack(fill='x')
        root.update_idletasks()
        width = max(root.winfo_reqwidth(), px(500))
        height = max(root.winfo_reqheight(), px(240))
        root.geometry(f'{width}x{height}+{max(0, (root.winfo_screenwidth() - width) // 2)}'
                      f'+{max(0, (root.winfo_screenheight() - height) // 2)}')

    def label(self, text, size, color=TEXT, weight='normal'):
        return tk.Label(self.body, text=text, font=('Microsoft YaHei UI', size, weight),
                        background=BACKGROUND, foreground=color, padx=0, pady=0,
                        anchor='w', justify='left', wraplength=self.px(450))

    def show(self) -> int:
        self.root.deiconify()
        self.root.wait_visibility()
        self.root.update_idletasks()
        ancestor = ctypes.windll.user32.GetAncestor
        ancestor.restype = wintypes.HWND
        return ancestor(wintypes.HWND(self.root.winfo_id()), 2)  # GA_ROOT

    def fail(self, job, title, message, state):
        self.root.title(title)
        self.root.protocol('WM_DELETE_WINDOW', self.root.destroy)
        self.heading.configure(text=title)
        self.stage.pack_forget()
        self.progress.stop()
        self.progress.pack_forget()
        self.detail.configure(text=message.split('\n记录位置：', 1)[0])
        action_error = self.label('', 9, color='#a3303e')
        action_error.pack(fill='x', pady=(self.px(6), 0))
        actions = tk.Frame(self.body, background=BACKGROUND)
        actions.pack(fill='x', pady=(self.px(13), 0))

        def fit():
            self.root.update_idletasks()
            self.root.geometry(f'{self.root.winfo_width()}x{max(self.root.winfo_reqheight(), self.px(240))}')

        def run(action, close=False):
            try:
                action()
            except (OSError, UpdateError) as exc:
                action_error.configure(text=str(exc))
                fit()
            else:
                if close:
                    self.root.destroy()

        def button(label, command):
            ttk.Button(actions, text=label, command=command, style='Updater.TButton').pack(side='right', padx=(self.px(7), 0))

        button('关闭', self.root.destroy)
        if state.get('phase') == 'restart_failed':
            button('打开 LinguaFloat', lambda: run(lambda: launch_application(Path(state['target'])), True))
        elif state.get('phase') == 'setup_failed':
            button('原地修复', lambda: run(lambda: launch_repair(Path(state['target']), state['version']), True))

        def view_log():
            log = job / 'setup.log'
            os.startfile(log if log.is_file() else job / 'error.json')

        button('查看日志', lambda: run(view_log))
        fit()


def run_window(job, request, install, record_failure):
    window = UpdateWindow()
    events = SimpleQueue()
    result = 1

    def progress(phase):
        events.put((phase, None))

    def worker():
        try:
            install(progress)
        except Exception as exc:
            events.put(('failed', record_failure(exc)))
        else:
            events.put(('committed', None))

    def pump():
        nonlocal result
        try:
            while True:
                phase, payload = events.get_nowait()
                if phase == 'failed':
                    if request.get('window_handoff') and not ui_accepted(job, request['nonce']):
                        window.root.destroy()  # The main app is still responsible for this error.
                    else:
                        window.fail(job, *payload)
                    return
                if phase == 'committed':
                    result = 0
                    window.root.destroy()
                    return
                if phase in PHASES:
                    window.stage.configure(text=PHASES[phase])
        except Empty:
            window.root.after(60, pump)

    hwnd = window.show()
    if not hwnd:
        raise UpdateError('未能显示更新窗口，当前安装未更改。')
    atomic_json(job / UI_READY, {'nonce': request['nonce'], 'pid': os.getpid(), 'hwnd': hwnd})
    thread = Thread(target=worker, name='LinguaFloat Setup')
    thread.start()
    window.root.after(0, pump)
    window.root.mainloop()
    thread.join()
    return result
