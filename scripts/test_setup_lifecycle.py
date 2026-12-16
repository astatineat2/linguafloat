"""Exercise the production Inno template with a small fixture and a unique user registration."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import uuid
import winreg


def exercise_choice(uninstaller, delete=False, cancel=False):
    import ctypes as c
    from ctypes import wintypes as w
    import psutil
    import time
    user = c.windll.user32
    callback = c.WINFUNCTYPE(w.BOOL,w.HWND,w.LPARAM)
    def windows(parent=None):
        result=[]
        collect=callback(lambda hwnd,_: result.append(hwnd) or True)
        if parent: user.EnumChildWindows(parent,collect,0)
        else: user.EnumWindows(collect,0)
        return result
    def caption(hwnd):
        buf=c.create_unicode_buffer(256); user.GetWindowTextW(hwnd,buf,256); return buf.value
    log=uninstaller.parent.parent/'interactive-uninstall.log'
    proc=subprocess.Popen([str(uninstaller),'/NORESTART','/LOG='+str(log)])
    clicked=set(); choice=False; deadline=time.monotonic()+45
    watched={psutil.Process(proc.pid)}
    while time.monotonic()<deadline:
        for process in tuple(watched):
            try: watched.update(process.children(recursive=True))
            except psutil.NoSuchProcess: pass
        pids={p.pid for p in watched if p.is_running()}
        if not pids: break
        for form in windows():
            pid=w.DWORD(); user.GetWindowThreadProcessId(form,c.byref(pid))
            if pid.value not in pids or not user.IsWindowVisible(form): continue
            controls={caption(h):h for h in windows(form)}
            option=controls.get('同时删除本机 LinguaFloat 配置'); button=None
            if option and not choice:
                assert user.SendMessageW(option,0xf0,0,0)==0
                if delete: user.SendMessageW(option,0xf5,0,0); assert user.SendMessageW(option,0xf0,0,0)==1
                button=controls['取消' if cancel else '继续卸载']; choice=True
            elif not option and choice:
                button=next((h for title,h in controls.items() if title in ('是(&Y)','Yes','确定','OK','&Yes','确定(&O)')),None) or user.GetDlgItem(form,6) or user.GetDlgItem(form,1)
            if button and (form,button) not in clicked:
                clicked.add((form,button)); user.PostMessageW(button,0xf5,0,0)
        time.sleep(.1)
    rc=proc.wait(timeout=3)
    assert choice and (cancel or rc==0), (rc,log.read_text('utf-8-sig',errors='replace')[-2200:])


def run(compiler, assets, interactive=False):
    guid = str(uuid.uuid4()).upper()
    group = 'LinguaFloat-QA-' + guid
    key = rf'Software\Microsoft\Windows\CurrentVersion\Uninstall\{{{guid}}}_is1'
    def registration():
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as entry:
            return [winreg.QueryValueEx(entry, v)[0] for v in ('InstallLocation','DisplayVersion','UninstallString')]
    with tempfile.TemporaryDirectory(prefix='lf-setup-qa-') as tmp:
        root = Path(tmp)
        target = root / '中文 QA' / 'Installed'
        payload = root / 'payload'
        payload.mkdir()
        for name in ('app.ico', 'wizard.bmp', 'wizard-small.bmp'):
            shutil.copyfile(assets / name, root / name)
        template = Path(__file__).parent / 'installer/LinguaFloat.iss'
        shutil.copyfile(template, root / template.name)
        shutil.copyfile(template.with_name('remove-local-settings.ps1'), root / 'remove-local-settings.ps1')
        if interactive:
            from keyring.backends.Windows import WinVaultKeyring
            vault=WinVaultKeyring(); settings=root/'fake-profile'; settings.mkdir()
            helper=root/'remove-local-settings.ps1'; text=helper.read_text('utf8'); service=group+' Test Key'
            oldroot="Join-Path ([Environment]::GetFolderPath('ApplicationData')) 'LinguaFloat'"
            assert text.count(oldroot)==1 and text.count("'LinguaFloat OpenAI API'")==1
            helper.write_text(text.replace(oldroot,"'"+str(settings).replace("'","''")+"'").replace("'LinguaFloat OpenAI API'",repr(service)),encoding='utf-8-sig')
            cfg=settings/'config.json'; cfg.write_text('{"providers":[{"id":"test"}]}')
            history=settings/'jobs.sqlite3'; history.write_bytes(b'keep'); vault.set_password(service,'test','qa-only')
        shutil.copyfile(Path(os.environ['WINDIR'])/'System32/whoami.exe', payload/'LinguaFloat.exe')
        (payload/'runtime.dat').write_bytes(b'QA runtime fixture')
        flags = ['/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-', '/TASKS=!desktopicon', '/GROUP='+group]
        marker = target / 'my-paper.pdf'
        data = b'%PDF-reader-owned'
        for index, version in enumerate(('0.20.0','0.20.1')):
            (payload/'VERSION.txt').write_text(version)
            (root/'QA.iss').write_text(f'#define ProductGuid "{guid}"\n#define MenuGroup "{group}"\n#define AppVersion "{version}"\n'
                '#define DistributionBuild "1"\n#define PayloadDir "payload"\n#define DistOutput "."\n#include "LinguaFloat.iss"\n', encoding='utf-8-sig')
            subprocess.run([compiler,'/Q',root/'QA.iss'], check=True, timeout=120)
            setup = root / f'LinguaFloat-v{version}-windows-x64-Setup.exe'
            if not index:
                foreign = root/'unrelated'; foreign.mkdir(); (foreign/'my-paper.pdf').write_bytes(data)
                attempt = subprocess.run([setup,*flags,'/DIR='+str(foreign)],timeout=60)
                assert attempt.returncode and list(foreign.iterdir()) == [foreign/'my-paper.pdf']
            subprocess.run([setup,*flags,'/DIR='+str(target)],check=True,timeout=120)
            location, installed, uninstall = registration()
            assert Path(location) == target and installed == version and (target/'VERSION.txt').read_text() == version
            if not index:
                marker.write_bytes(data)
            assert marker.read_bytes() == data
        uninstaller = Path(uninstall.strip('"'))
        assert uninstaller.is_file() and uninstaller.parent == target
        subprocess.run([uninstaller,*flags[:3]],check=True,timeout=120)
        try:
            registration()
        except FileNotFoundError:
            pass
        else:
            raise AssertionError('Uninstall registration survived')
        assert not (target/'LinguaFloat.exe').exists() and marker.read_bytes() == data
        if interactive:
            assert cfg.exists() and vault.get_password(service,'test')=='qa-only'
            # Reinstall into an empty fixture directory (the prior one contains a user PDF).
            target=root/'second'; subprocess.run([setup,*flags,'/DIR='+str(target)],check=True,timeout=90)
            uninstaller=Path(registration()[2].strip('"'))
            try:
                exercise_choice(uninstaller,delete=True,cancel=True)
                assert cfg.exists() and (target/'LinguaFloat.exe').exists() and vault.get_password(service,'test')=='qa-only'
                exercise_choice(uninstaller,delete=True)
                assert not cfg.exists() and not (target/'LinguaFloat.exe').exists(), (cfg.exists(), (target/'LinguaFloat.exe').exists(), (root/'interactive-uninstall.log').read_text('utf-8-sig',errors='replace')[-3500:])
                assert history.read_bytes()==b'keep' and vault.get_password(service,'test') is None
            finally:
                if vault.get_password(service,'test') is not None: vault.delete_password(service,'test')
            print('Isolated uninstall choices: cancel and delete, fake credential and history verified.')
        print(json.dumps(dict(qa_guid=guid, setup_versions=['0.20.0','0.20.1'],
            nonempty_blocked=True, installed_in_place=True, uninstalled=True, pdf_preserved=True)))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--compiler',required=True,type=Path)
    p.add_argument('--assets',required=True,type=Path)
    p.add_argument('--interactive',action='store_true')
    args = p.parse_args()
    run(args.compiler,args.assets,args.interactive)
