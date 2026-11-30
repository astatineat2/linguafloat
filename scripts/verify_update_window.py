"""Exercise the real native update UI without touching an installed copy."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from PIL import ImageGrab
from linguafloat.setup_gate import INTENT, UI_ACCEPTED, handle_blocked_start, ui_accepted, visible_update_window
from linguafloat.update_core import atomic_json, update_directory
from updater_window import run_window


def wait_for(check, seconds=15):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if result := check():
            return result
        time.sleep(.06)
    raise RuntimeError(f'Timed out: {check}')


def fixture(job):
    request = json.loads((job / 'request.json').read_text(encoding='utf-8'))

    def install(progress):
        wait_for(lambda: ui_accepted(job, request['nonce']))
        progress('installing')
        (job / 'installing').touch()
        wait_for(lambda: (job / 'finish').exists())
        if job.name == 'restart-failure':
            raise RuntimeError('Expected test failure')
        progress('verifying')
        progress('reopening')
        time.sleep(.35)

    def failure(exc):
        assert str(exc) == 'Expected test failure'
        return ('LinguaFloat 已安装，未自动打开', '安装已完成，但未能确认自动打开。请从开始菜单打开 LinguaFloat，无需重装。',
                {'phase': 'restart_failed', 'target': request['target']})

    return run_window(job, request, install, failure)


def verify(output):
    os.environ['LOCALAPPDATA'] = str(output / 'Local')
    ctypes.windll.user32.SetProcessDPIAware()
    user32 = ctypes.windll.user32
    target = output / 'isolated-target'
    target.mkdir(parents=True, exist_ok=True)
    user32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    def title(hwnd):
        buffer = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(wintypes.HWND(hwnd), buffer, len(buffer))
        return buffer.value

    def screenshot(hwnd, filename):
        time.sleep(.25)
        window = ImageGrab.grab(window=hwnd)
        assert window.width >= 480 and window.height >= 230
        assert len(window.getcolors(64) or range(65)) > 40
        window.save(output / filename)

    for scenario in ('normal', 'restart-failure', 'bundled-error'):
        job = update_directory() / scenario
        job.mkdir(parents=True, exist_ok=False)
        nonce = 'isolated-test-' + scenario
        packaged = scenario == 'bundled-error'
        atomic_json(job / 'request.json', {'target': str(target), 'nonce': nonce, 'parent_pid': os.getpid(),
                                          'current': '0.28.3', 'window_handoff': not packaged})
        atomic_json(target / INTENT, {'nonce': nonce, 'job': job.name, 'created': time.time()})
        executable = output / 'bin' / 'LinguaFloatUpdater.exe'
        command = [str(executable), '--job', str(job)] if packaged else [sys.executable, __file__, '--fixture', str(job)]
        process = subprocess.Popen(command)
        try:
            hwnd = wait_for(lambda: visible_update_window(job, nonce), 25)
            assert not visible_update_window(job, 'stale-nonce')
            if packaged:
                wait_for(lambda: '未完成' in title(hwnd))
                assert (job / 'error.json').is_file()
                user32.PostMessageW(hwnd, 0x10, 0, 0)
                assert process.wait(10) == 1
                continue
            assert not (job / 'installing').exists()
            for _ in range(3):
                assert handle_blocked_start(target)
                assert visible_update_window(job, nonce) == hwnd
            assert not handle_blocked_start(target.parent / 'another-installation')
            atomic_json(job / UI_ACCEPTED, {'nonce': nonce})
            wait_for(lambda: (job / 'installing').is_file())
            user32.PostMessageW(hwnd, 0x10, 0, 0)
            time.sleep(.25)
            assert visible_update_window(job, nonce) == hwnd and process.poll() is None
            if scenario == 'normal':
                screenshot(hwnd, '更新中.png')
            (job / 'finish').touch()
            if scenario == 'restart-failure':
                wait_for(lambda: '未自动打开' in title(hwnd))
                screenshot(hwnd, '已安装但未自动打开.png')
                user32.PostMessageW(hwnd, 0x10, 0, 0)
            assert process.wait(10) == int(scenario != 'normal')
        finally:
            if process.poll() is None:
                (job / 'finish').touch()
                process.terminate()  # This is only the disposable fixture process.
                process.wait(10)
    print('Native window: shown before handoff, repeated activation, close guard, completion, restart failure; '
          'bundled helper opened its own failure UI. No Setup executed.')


if __name__ == '__main__':
    if sys.argv[1] == '--fixture':
        raise SystemExit(fixture(Path(sys.argv[2])))
    verify(Path(sys.argv[1]).resolve())
