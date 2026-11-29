"""Native Windows main-window acceptance using local synthetic manuscripts and real tools."""
import json
import os
from pathlib import Path
import shutil
import sys
import time
from zipfile import ZipFile

import pytest
from PySide6.QtCore import QMimeData, QPoint, QPointF, QTimer, QUrl, Qt
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QDialogButtonBox
from linguafloat.config import AppSettings
from linguafloat.ui import MainWindow
from linguafloat.latex_queue import history


def window_at(root):
    app=QApplication.instance() or QApplication([]); assert app.platformName()=='windows'
    w=MainWindow(AppSettings(),'missing'); w.latex.root=root; w.resize(1062,872); w.show(); QTest.qWait(120)
    nav=w.workbench.navigation; QTest.mouseClick(nav.viewport(),Qt.MouseButton.LeftButton,pos=nav.visualItemRect(nav.item(3)).center()); assert w.latex.isVisible()
    return app,w,w.latex


def drop(widget,paths):
    mime=QMimeData(); mime.setUrls([QUrl.fromLocalFile(str(p)) for p in paths]); typ=Qt.DropAction.CopyAction
    for event in (QDragEnterEvent(QPoint(8,8),typ,mime,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier),QDropEvent(QPointF(8,8),typ,mime,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier)):
        QApplication.sendEvent(widget,event); assert event.isAccepted()


def wait(condition):
    end=time.monotonic()+240
    while not condition() and time.monotonic()<end: QTest.qWait(70)
    assert condition()


def verify_reopened(root,out):
    app,w,p=window_at(root)
    try:
        p.tabs.setCurrentIndex(1)
        for i in range(p.log.topLevelItemCount()):
            item=p.log.topLevelItem(i)
            if item.text(0)=='B.docx' and item.text(3)=='编译通过': break
        else: raise AssertionError('Missing prior Word attempt')
        p.log.setCurrentItem(item); p.preview.click(); QTest.qWait(180)
        assert p.loaded and p.pdf.pageCount()>0 and p.archive.isEnabled()
        with ZipFile(p.receipt().archive) as z: assert z.read('main.pdf')==p.loaded.read_bytes()
        assert w.grab().save(str(out/'history.png')); print('Fresh process reopened archive and PDF:',p.receipt().folder,flush=True)
    finally: p.release(); w.allow_close(); w.close()


@pytest.mark.skipif(not os.getenv('LF_LATEX_EVIDENCE'),reason='requires Windows TeX Live and offline fixtures')
def test_windows_latex_queue(tmp_path,monkeypatch):
    out=Path(os.environ['LF_LATEX_EVIDENCE']); out.mkdir(parents=True,exist_ok=True)
    docs=Path(os.environ['LF_LATEX_INPUTS']); app,w,p=window_at(out/'results'); runtime=Path(os.environ['LF_LATEX_RUNTIME'])
    p.worker_command=lambda:(runtime/'python.exe',runtime/'worker_entry.py'); nav=w.workbench.navigation
    second=tmp_path/'Second.docx'; shutil.copyfile(docs/'B.docx',second); inputs=[docs/'B.docx',second,docs/'columns.pdf']
    def select(t): p.queue.clearSelection(); p.queue.setCurrentItem(p.items[t.identity]); p.items[t.identity].setSelected(True); app.processEvents()
    try:
        with monkeypatch.context() as mp:
            def multi(parent,title,cwd,filters):
                dlg=QFileDialog(parent,title,str(tmp_path),filters); dlg.setOption(QFileDialog.Option.DontUseNativeDialog); dlg.setFileMode(QFileDialog.FileMode.ExistingFiles)
                from PySide6.QtWidgets import QLineEdit
                dlg.findChild(QLineEdit,'fileNameEdit').setText(' '.join('"'+str(f)+'"' for f in inputs)); QTimer.singleShot(200,dlg.accept); QTimer.singleShot(4000,dlg.reject)
                assert dlg.exec(); return dlg.selectedFiles(),filters
            mp.setattr(QFileDialog,'getOpenFileNames',multi); p.pick.click()
        assert len(p.tasks)==3; drop(p,inputs); assert len(p.tasks)==3
        first,bad,pdf=p.tasks.values(); assert pdf.state=='待确认'
        select(first); p.templates.setCurrentText('PRB'); p.apply.click(); assert first.preset.key=='PRB' and bad.preset.key!='PRB'
        select(pdf); p.side.setFocus(); QTest.keyClick(p.side,Qt.Key.Key_Down); assert pdf.spec.get('scope')=='all'
        second.rename(tmp_path/'held.docx')  # A source can disappear after being queued.
        p.start.click(); assert p.job; p.pause.click(); assert '本篇完成后暂停' in p.status.text()
        QTest.qWait(150); assert w.grab().save(str(out/'queue.png')); nav.setCurrentRow(2); wait(lambda:p.job is None); nav.setCurrentRow(3)
        assert p.paused and first.state=='编译通过' and bad.state=='排队中'; stamp=first.result.archive.stat().st_mtime_ns
        p.pause.click(); wait(lambda:not p.running); assert bad.state=='失败' and pdf.state=='编译通过',[(t.state,t.detail) for t in p.tasks.values()]
        with ZipFile(pdf.result.archive) as z: assert b'left last' in z.read('body.tex')
        (tmp_path/'held.docx').rename(second); select(bad); assert p.retry.isEnabled(); p.retry.click(); wait(lambda:not p.running)
        assert bad.state=='编译通过' and first.result.archive.stat().st_mtime_ns==stamp
        assert len(history(p.root))==4; select(first); p.preview.click(); assert p.pdf.pageCount()>0
        shutil.copyfile(first.result.archive,out/'sample.zip'); shutil.copyfile(first.result.pdf,out/'sample.pdf')
        p.templates.setCurrentText('JPCM'); p.apply.click(); assert not p.pdf.pageCount() and first.result is None
        p.start.click(); wait(lambda:not p.running); assert first.state=='已导出工程，未编译' and first.result.archive.is_file() and not first.result.pdf.exists()
        with ZipFile(first.result.archive) as z: assert 'main.pdf' not in z.namelist()
        p.templates.setCurrentText('通用学术'); p.apply.click(); p.start.click(); p.cancel.click(); wait(lambda:not p.running); assert first.state=='已取消'
        select(first); p.remove.click(); assert inputs[0].is_file() and len(p.tasks)==2
        from linguafloat.document_export import create_manuscript
        mono=tmp_path/'result.pdf'; shutil.copyfile(inputs[2],mono); key='qa-history'
        record=create_manuscript(mono,tmp_path,key,{},[{'start':0,'count':1,'source':0}],outputs=[mono]); info={'outputs':[str(mono)],'export_manuscript':record}
        w.documents.set_history([(key,str(mono),'completed',0,json.dumps(info))]); QTimer.singleShot(200,lambda:app.activeModalWidget().findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()); p.from_history.click()
        t=p.selected()[0]; assert t.spec['identity']==key; p.templates.setCurrentText('JPCM'); p.apply.click(); p.start.click(); wait(lambda:not p.running); assert t.result.archive.is_file(),t.detail
        # The receipt remains visible even if the whole result directory was moved.
        receipt=t.result; receipt.folder.rename(receipt.folder.with_name(receipt.folder.name+'-moved')); p.tabs.setCurrentIndex(1); p.log.setCurrentItem(p.log.topLevelItem(0)); assert '已移动或删除' in p.message.text() and not p.archive.isEnabled()
    finally:
        p.release(); w.allow_close(); w.close()
    import subprocess
    subprocess.run([sys.executable,str(Path(__file__).resolve()),str(p.root),str(out)],check=True,timeout=40)


if __name__=='__main__': verify_reopened(Path(sys.argv[1]),Path(sys.argv[2]))
