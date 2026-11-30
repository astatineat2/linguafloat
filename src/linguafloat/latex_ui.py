"""Local multi-file LaTeX workbench. Navigation never owns the lifetime of a run."""
from collections import deque
from concurrent.futures import CancelledError
from pathlib import Path
import os
import shutil
import sqlite3
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile, BadZipFile

import qtawesome as qta
from PySide6.QtCore import Qt, QThread, Signal, QSettings, QStandardPaths, QUrl, QEvent, QTimer, QPoint, QMargins
from PySide6.QtGui import QDesktopServices
from PySide6.QtPdf import QPdfDocument
from PySide6.QtPdfWidgets import QPdfView
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QFileDialog, QFrame,
    QDialog, QDialogButtonBox, QLineEdit, QHeaderView, QHBoxLayout, QLabel, QMessageBox, QProgressBar, QPushButton, QStackedWidget,
    QScrollArea, QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from linguafloat.document_ui import TaskSummary
from linguafloat.latex_project import PRESETS, import_template
from linguafloat.config import default_config_path
from linguafloat.latex_library import TemplateLibrary
from linguafloat.latex_queue import Task, convert, history
from linguafloat.theme import section_heading
from linguafloat.ui_layout import ActionBar


def button(text, icon, slot, primary=False):
    b = QPushButton(text); b.setIcon(qta.icon('mdi6.'+icon, color='#ffffff' if primary else '#626980'))
    if primary: b.setObjectName('primary')
    b.clicked.connect(slot)
    return b


def files(event, suffixes):
    return [p for u in event.mimeData().urls() if u.isLocalFile() and
            (p := Path(u.toLocalFile())).suffix.lower() in suffixes and p.is_file()]


class TemplateButton(QPushButton):
    selected = Signal(str)

    def dragEnterEvent(self, e):
        if len(files(e, {'.tex'})) == 1: e.acceptProposedAction()

    def dropEvent(self, e):
        paths = files(e, {'.tex'})
        if len(paths) == 1: e.acceptProposedAction(); self.selected.emit(str(paths[0]))


class PreviewView(QPdfView):
    def wheelEvent(self,event):
        super().wheelEvent(event)
        event.accept()  # At the last page, don't pass a wheel event on to the workbench.


class Job(QThread):
    stage = Signal(str)

    def __init__(self, task, command, root, parent):
        super().__init__(parent); self.task = task; self.command = command; self.root = root
        self.result = None; self.error = ''

    def run(self):
        def stage(text):
            if self.isInterruptionRequested(): raise CancelledError()
            self.stage.emit(text)
        try: self.result = convert(self.task, self.command, self.root, stage)
        except Exception as e: self.error = str(e) or type(e).__name__


def tree(headers):
    w = QTreeWidget(); w.setHeaderLabels(headers); w.setRootIsDecorated(False)
    w.setAlternatingRowColors(True); w.setUniformRowHeights(True); w.setTextElideMode(Qt.TextElideMode.ElideMiddle)
    h = w.header(); h.setStretchLastSection(False)
    for i in range(len(headers)):
        h.setSectionResizeMode(i, QHeaderView.ResizeMode.Stretch if i in (0,len(headers)-1) else QHeaderView.ResizeMode.ResizeToContents)
    return w


class LatexPage(QWidget):
    def __init__(self, page, worker_command):
        super().__init__(); self.page = page; self.worker_command = worker_command
        self.root = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation))/'LinguaFloat'/'LaTeX'
        self.temp = TemporaryDirectory(prefix='lf-latex-', ignore_cleanup_errors=True)
        self.tasks = {}; self.items = {}; self.records = {}; self.todo = deque(); self.job = None
        self.running = self.paused = self.stopping = self.closing = False
        self.total = self.finished = 0; self.catalog = dict(PRESETS); self.open_preview = False; self.loaded = None
        self.library=TemplateLibrary(default_config_path().with_name('latex-templates.sqlite3'))
        library_error=''; saved={}
        try:
            saved=self.library.load()
            for t in saved.values():
                if t.library_id.startswith('builtin-'): self.catalog.pop(t.key,None)
            self.catalog.update(saved)
        except (sqlite3.Error,OSError,ValueError,KeyError,TypeError) as e: library_error='无法读取模板库：'+str(e)
        self.setAcceptDrops(True)
        shell=QVBoxLayout(self); shell.setContentsMargins(24,12,16,16); shell.setSpacing(8)
        self.scroll=QScrollArea(); self.scroll.setWidgetResizable(True); self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff); self.scroll.setAccessibleName('LaTeX 转换内容'); shell.addWidget(self.scroll,1)
        body=QWidget(); self.scroll.setWidget(body); layout=QVBoxLayout(body); layout.setContentsMargins(0,8,8,0); layout.setSpacing(10)
        row = QHBoxLayout(); layout.addLayout(row); title = QLabel('转为 LaTeX'); title.setObjectName('pageTitle'); row.addWidget(title,1)
        self.pick = button('添加文件','file-plus-outline',self.browse); self.remove = button('移除所选','trash-can-outline',self.remove_selected)
        self.from_history = button('从历史译文添加','history',self.add_history)
        for b in (self.pick,self.remove,self.from_history): row.addWidget(b)
        box = QFrame(); box.setObjectName('taskSummary'); summary = QVBoxLayout(box); layout.addWidget(box)
        self.status = TaskSummary('等待添加文件'); self.status.setObjectName('documentStatus'); summary.addWidget(self.status)
        self.count = QLabel(); self.count.setObjectName('muted'); summary.addWidget(self.count)
        self.progress = QProgressBar(); self.progress.setObjectName('taskProgress'); self.progress.setTextVisible(False); self.progress.setFixedHeight(5); summary.addWidget(self.progress)
        self.tabs = QTabWidget(); self.tabs.setDocumentMode(True); layout.addWidget(self.tabs,2)
        self.queue = tree(['文件名','模板','状态','结果']); self.queue.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.stack = QStackedWidget(); self.empty = QLabel('还没有待处理文件\n\n拖入 Word 或 PDF，或点击上方「添加文件」'); self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter); self.empty.setObjectName('emptyFiles')
        self.stack.addWidget(self.empty); self.stack.addWidget(self.queue); self.tabs.addTab(self.stack,'待处理文件')
        self.log = tree(['文件名','模板','转换时间','结果']); self.tabs.addTab(self.log,'历史记录')
        self.settings = QWidget(); form = QVBoxLayout(self.settings); form.setContentsMargins(0,0,0,0); layout.addWidget(self.settings)
        form.addWidget(section_heading('转换设置','mdi6.file-code-outline')); row = QHBoxLayout(); form.addLayout(row)
        row.addWidget(QLabel('模板导入')); self.tpl=TemplateButton('选择或拖入 .tex 文件'); self.tpl.setIcon(qta.icon('mdi6.file-import-outline')); self.tpl.setAcceptDrops(True); self.tpl.selected.connect(self.import_tex); self.tpl.clicked.connect(self.browse_template); row.addWidget(self.tpl)
        self.template_status=QLabel(library_error); self.template_status.setTextFormat(Qt.TextFormat.PlainText); self.template_status.setWordWrap(True); self.template_status.setObjectName('muted'); row.addWidget(self.template_status,1)
        if library_error: self.tpl.setEnabled(False)
        row=QHBoxLayout(); form.addLayout(row); row.addWidget(QLabel('稿件模板')); self.templates = QComboBox(); self.templates.setAccessibleName('稿件模板'); self.templates.addItems(self.catalog); row.addWidget(self.templates,1)
        if saved: self.templates.setCurrentText(next(reversed(saved)))
        self.rename=button('重命名','pencil-outline',self.rename_template); self.rename.setEnabled(not library_error); row.addWidget(self.rename)
        self.apply = button('应用到所选','check',self.apply_template); row.addWidget(self.apply)
        self.side = QComboBox(); self.side.addItems(['确认 PDF 范围…','整篇（单语）','左侧','右侧']); form.addWidget(self.side)
        self.message = QLabel(); self.message.setTextFormat(Qt.TextFormat.PlainText); self.message.setWordWrap(True); self.message.setObjectName('muted'); layout.addWidget(self.message)
        self.reader=QWidget(); reader=QVBoxLayout(self.reader); reader.setContentsMargins(0,0,0,0); reader.setSpacing(4); layout.addWidget(self.reader)
        tools=QHBoxLayout(); reader.addLayout(tools); tools.addWidget(section_heading('编译预览','mdi6.file-eye-outline')); tools.addStretch()
        self.zoom=QComboBox(); self.zoom.addItems(['适合整页','适合宽度']); self.zoom.setAccessibleName('预览缩放'); tools.addWidget(self.zoom)
        self.pdf=QPdfDocument(self); self.view=PreviewView(); self.view.setDocument(self.pdf); self.view.setPageMode(QPdfView.PageMode.MultiPage); self.view.setZoomMode(QPdfView.ZoomMode.FitInView); reader.addWidget(self.view,1); self.reader.hide()
        self.view.setDocumentMargins(QMargins(6,4,6,4)); self.view.setPageSpacing(20)
        self.zoom.currentIndexChanged.connect(lambda idx:self.view.setZoomMode(QPdfView.ZoomMode.FitToWidth if idx else QPdfView.ZoomMode.FitInView))
        self.scroll.viewport().installEventFilter(self)
        extras = QHBoxLayout(); shell.addLayout(extras); self.retry = button('重试所选','refresh',self.retry_selected); self.archive = button('打开工程 ZIP','folder-zip-outline',lambda:self.open_file('archive')); self.notes = button('查看核对项','text-box-check-outline',self.review)
        for b in (self.retry,self.archive,self.notes): extras.addWidget(b)
        extras.addStretch()
        self.start = button('开始转换','play',self.start_batch,True); self.pause = button('暂停队列','pause',self.pause_batch); self.cancel = button('取消','stop',self.cancel_batch)
        self.preview = button('预览所选','file-eye-outline',self.preview_selected); self.folder = button('打开结果文件夹','folder-open-outline',lambda:self.open_file('folder'))
        shell.addWidget(ActionBar((self.start,self.pause,self.cancel,self.preview,self.folder)))
        self.queue.itemSelectionChanged.connect(self.selection); self.log.itemSelectionChanged.connect(self.selection)
        self.log.currentItemChanged.connect(lambda *_:self.selection())
        self.tabs.currentChanged.connect(self.tab_changed); self.side.activated.connect(self.apply_scope)
        self.log.itemDoubleClicked.connect(lambda *_:self.preview_selected()); self.refresh(); self.selection()
        QApplication.instance().aboutToQuit.connect(self.release)

    def dragEnterEvent(self,e):
        if files(e,{'.pdf','.docx'}): e.acceptProposedAction()

    def dropEvent(self,e):
        paths = files(e,{'.pdf','.docx'})
        if paths: e.acceptProposedAction(); self.add_files(paths)

    def browse(self):
        names,_ = QFileDialog.getOpenFileNames(self,'添加稿件','','稿件 (*.pdf *.docx)'); self.add_files(names)

    def add_files(self,names):
        for name in names:
            path = Path(name).resolve()
            if path.is_file() and path.suffix.lower() in {'.pdf','.docx'}: self.add(path.name,{'path':str(path)})

    def add_history(self):
        if not self.page._export_records: self.message.setText('没有已保存的历史译文。'); return
        key = self.page.pick_export_result(select=False,parent=self)
        if key: self.add(self.page._export_records[key][0],{'identity':key,'scope':'history','info':self.page.export_result_info(key)})

    def add(self,name,spec):
        self.tabs.setCurrentIndex(0)
        for key,t in self.tasks.items():
            if t.spec.get('path') == spec.get('path') and t.spec.get('identity') == spec.get('identity'):
                self.queue.setCurrentItem(self.items[key]); return
        t = Task(Path(name).name,spec,self.catalog[self.templates.currentText()],Path(self.temp.name)/uuid4().hex); t.reset()
        item = QTreeWidgetItem(); item.setData(0,Qt.ItemDataRole.UserRole,t.identity); self.tasks[t.identity]=t; self.items[t.identity]=item
        self.queue.addTopLevelItem(item); self.paint_task(t); self.queue.setCurrentItem(item); self.refresh(); self.selection()

    def paint_task(self,t):
        item = self.items[t.identity]
        for i,text in enumerate((t.name,t.preset.label,t.state,t.detail or ('请选择整篇、左侧或右侧' if t.state=='待确认' else ''))):
            item.setText(i,text); item.setToolTip(i,text)

    def selected(self):
        return [self.tasks[i.data(0,Qt.ItemDataRole.UserRole)] for i in self.queue.selectedItems()] if self.tabs.currentIndex()==0 else []

    def editable(self):
        return [t for t in self.selected() if not (self.job and self.job.task is t) and t.identity not in self.todo]

    def remove_selected(self):
        for t in self.editable():
            item=self.items.pop(t.identity); self.queue.takeTopLevelItem(self.queue.indexOfTopLevelItem(item)); del self.tasks[t.identity]
        self.refresh(); self.selection()

    def browse_template(self):
        path,_=QFileDialog.getOpenFileName(self,'导入模板','','模板 (*.tex)')
        if path: self.import_tex(path)

    def import_tex(self,path):
        try: preset,note=import_template(path)
        except (ValueError,OSError,TimeoutExpired) as e: self.template_status.setText('未入库：'+str(e)); return
        def add(name):
            saved=self.library.add(name,preset)
            self.catalog[saved.label]=saved; self.templates.addItem(saved.label); self.templates.setCurrentText(saved.label)
        self.name_dialog('为模板命名',Path(path).stem,note,add,'模板已保存（尚未编译）')

    def rename_template(self):
        index=self.templates.currentIndex(); old=self.catalog[self.templates.currentText()]
        def rename(name):
            saved=self.library.rename(old,name)
            del self.catalog[old.label]; self.catalog[saved.label]=saved; self.templates.setItemText(index,saved.label)
            for t in self.tasks.values():
                if t.preset==old and not t.result and not (self.job and self.job.task is t):
                    t.preset=saved; self.paint_task(t)
        self.name_dialog('重命名模板',old.label,'',rename,'模板已重命名')

    def name_dialog(self,title,initial,note,persist,success):
        dlg=QDialog(self); dlg.setWindowTitle(title); dlg.setMinimumWidth(430); form=QVBoxLayout(dlg)
        if note:
            form.addWidget(section_heading('处理结果','mdi6.file-check-outline'))
            summary=QLabel(note); summary.setTextFormat(Qt.TextFormat.PlainText); summary.setWordWrap(True); form.addWidget(summary)
        form.addWidget(QLabel('模板名称')); name=QLineEdit(); name.setAccessibleName('模板名称'); name.setMaxLength(64); name.setText(initial); name.selectAll(); form.addWidget(name)
        error=QLabel(); error.setWordWrap(True); error.setTextFormat(Qt.TextFormat.PlainText); form.addWidget(error)
        actions=QDialogButtonBox(); save=actions.addButton('确定',QDialogButtonBox.ButtonRole.AcceptRole); save.setObjectName('primary'); save.setDefault(True); save.setEnabled(bool(name.text().strip())); name.textChanged.connect(lambda s:save.setEnabled(bool(s.strip())))
        actions.addButton('取消',QDialogButtonBox.ButtonRole.RejectRole); form.addWidget(actions); actions.rejected.connect(dlg.reject)
        def commit():
            try: persist(name.text())
            except (ValueError,sqlite3.Error,OSError) as e: error.setText(str(e)); return
            self.template_status.setText(success); dlg.accept()
        actions.accepted.connect(commit); name.setFocus(); dlg.exec(); dlg.deleteLater()

    def apply_template(self):
        for t in self.editable():
            preset=self.catalog[self.templates.currentText()]
            if t.preset!=preset: t.preset=preset; t.reset(); self.paint_task(t)
        self.refresh(); self.selection()

    def apply_scope(self,idx):
        for t in self.editable():
            if t.spec.get('path','').lower().endswith('.pdf'):
                scope=('','all','left','right')[idx]
                if t.spec.get('scope','')!=scope: t.spec['scope']=scope; t.reset(); self.paint_task(t)
        self.refresh(); self.selection()

    def tab_changed(self,idx):
        if idx:
            previous=self.receipt(); self.log.blockSignals(True); self.log.clear(); self.records={}
            for r in history(self.root):
                detail=r.status if r.archive.is_file() or r.status in ('失败','已取消') else '工程文件已移动或删除'
                item=QTreeWidgetItem([r.name,r.template,r.time[:19].replace('T',' '),detail]); item.setToolTip(3,r.detail)
                key=str(r.folder); self.records[key]=r; item.setData(0,Qt.ItemDataRole.UserRole,key); self.log.addTopLevelItem(item)
                if previous and previous.folder==r.folder: self.log.setCurrentItem(item)
            if self.log.currentItem() is None and self.log.topLevelItemCount():
                self.log.setCurrentItem(self.log.topLevelItem(0))
            self.log.blockSignals(False)
        self.settings.setVisible(not idx); self.selection()

    def receipt(self):
        if self.tabs.currentIndex():
            rows=self.log.selectedItems(); return self.records.get(rows[0].data(0,Qt.ItemDataRole.UserRole)) if rows else None
        rows=self.selected(); return rows[0].result if len(rows)==1 else None

    def selection(self):
        rows=self.selected(); edit=self.editable(); r=self.receipt()
        self.remove.setEnabled(bool(edit)); self.apply.setEnabled(bool(edit)); pdfs=[t for t in edit if t.spec.get('path','').lower().endswith('.pdf')]
        self.side.setVisible(bool(pdfs)); scopes={t.spec.get('scope','') for t in pdfs}; self.side.setCurrentIndex(('','all','left','right').index(scopes.pop()) if len(scopes)==1 else 0)
        self.retry.setEnabled(not self.running and any(t.state in ('失败','已取消','已导出工程，未编译') for t in rows)); self.retry.setVisible(not self.tabs.currentIndex())
        self.archive.setEnabled(bool(r and r.archive.is_file())); self.notes.setEnabled(self.archive.isEnabled()); self.folder.setEnabled(bool(r or self.root.is_dir()))
        self.preview.setEnabled(bool(r and r.pdf.is_file())); detail=''
        if r:
            detail=r.detail
            if r.status not in ('失败','已取消') and not r.archive.is_file(): detail+=' · 工程 ZIP 已移动或删除'
            if r.status not in ('失败','已取消','已导出工程，未编译') and not r.pdf.is_file(): detail+=' · 预览 PDF 已移动或删除'
        elif len(rows)==1: detail=rows[0].detail or ('请选择 PDF 的导出范围。' if rows[0].state=='待确认' else '')
        self.message.setText(detail); self.message.setToolTip(detail)
        path=r.pdf if r and r.pdf.is_file() and self.open_preview else None
        changed=self.loaded!=path
        if changed:
            self.pdf.close(); self.loaded=None
            if path and self.pdf.load(str(path))==QPdfDocument.Error.None_: self.loaded=path
            elif path: self.message.setText('无法打开预览 PDF：'+str(path))
        self.reader.setVisible(bool(self.loaded))
        if changed:
            self.tabs.setMaximumHeight(170 if self.loaded else 16777215)
            if self.loaded: self.first_page()

    def eventFilter(self,obj,event):
        if hasattr(self,'reader') and obj is self.scroll.viewport() and event.type()==QEvent.Type.Resize:
            self.reader.setFixedHeight(max(120,event.size().height()-4))
        return super().eventFilter(obj,event)

    def first_page(self):
        self.zoom.setCurrentIndex(0); target=self.loaded
        def reveal():
            if not target or target!=self.loaded or self.closing: return
            self.view.pageNavigator().jump(0,QPoint(0,0)); self.view.verticalScrollBar().setValue(0); self.view.horizontalScrollBar().setValue(0)
            self.scroll.verticalScrollBar().setValue(self.scroll.verticalScrollBar().maximum())
        QTimer.singleShot(0,self,reveal)

    def preview_selected(self):
        already_loaded=self.loaded; self.open_preview=True; self.selection()
        if self.loaded and self.loaded==already_loaded: self.first_page()

    def open_file(self,kind):
        r=self.receipt(); path=getattr(r,kind) if r else self.root
        if not path.exists() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))): self.message.setText('找不到或无法打开：'+str(path))

    def review(self):
        r=self.receipt()
        if r:
            try:
                with ZipFile(r.archive) as z: text=z.read('REVIEW.txt').decode('utf8')
                QMessageBox.information(self,'工程核对项',text)
            except (OSError,KeyError,BadZipFile) as e: self.message.setText(str(e))

    def start_batch(self): self.begin([t for t in self.tasks.values() if t.state=='待处理'])

    def retry_selected(self): self.begin([t for t in self.editable() if t.state in ('失败','已取消','已导出工程，未编译')])

    def begin(self,tasks):
        if self.running or not tasks: return
        if any(t.spec.get('path','').lower().endswith('.docx') for t in tasks):
            settings=QSettings('LinguaFloat','Latex'); path=shutil.which('pandoc') or settings.value('pandoc','') or str(Path(os.getenv('LOCALAPPDATA',''))/'Pandoc/pandoc.exe')
            if not Path(path).is_file():
                path,_=QFileDialog.getOpenFileName(self,'选择 Pandoc（取消则跳过缺少工具的 Word）','','Pandoc (pandoc.exe)')
                if path: settings.setValue('pandoc',path)
            for t in tasks:
                if t.spec.get('path','').lower().endswith('.docx'): t.spec['pandoc']=path
        self.todo=deque(t.identity for t in tasks); self.finished=0; self.total=len(tasks); self.running=True; self.stopping=self.paused=False
        for t in tasks: t.result=None; t.state='排队中'; t.detail=''; self.paint_task(t)
        self.advance()

    def advance(self):
        if self.closing or self.job: return
        if not self.todo:
            self.running=self.paused=self.stopping=False
        elif not self.paused:
            t=self.tasks[self.todo.popleft()]; t.state='提取稿件'; self.paint_task(t)
            self.job=Job(t,self.worker_command(),self.root,self); self.job.stage.connect(self.stage); self.job.finished.connect(self.complete); self.job.start()
        self.refresh(); self.selection()

    def stage(self,text):
        if self.job: self.job.task.state=text; self.paint_task(self.job.task); self.refresh()

    def complete(self):
        job=self.job; t=job.task; t.result=job.result; t.state=t.result.status if t.result else '失败'; t.detail=t.result.detail if t.result else job.error
        self.paint_task(t); self.finished+=1; self.job=None; job.deleteLater()
        if self.tabs.currentIndex(): self.tab_changed(1)
        self.advance()

    def pause_batch(self):
        if self.running and not self.stopping: self.paused=not self.paused; self.refresh(); self.advance()

    def cancel_batch(self):
        self.stopping=True; self.paused=False
        if self.job: self.job.requestInterruption()
        while self.todo:
            t=self.tasks[self.todo.popleft()]; t.state='已取消'; self.paint_task(t)
        self.refresh(); self.advance()

    def refresh(self):
        self.stack.setCurrentIndex(int(bool(self.tasks))); self.progress.setRange(0,max(1,self.total)); self.progress.setValue(self.finished)
        text='等待添加文件' if not self.tasks else '就绪'
        if self.job:
            text=f'{self.job.task.name} · {self.job.task.state}'
            if self.stopping: text+=' · 当前阶段结束后停止'
            elif self.paused: text+=' · 本篇完成后暂停'
        elif self.paused: text='队列已暂停'
        elif self.total: text='本轮已结束'
        self.status.setText(text); self.count.setText(f'共 {len(self.tasks)} 个文件'+(f'   ·   本轮已处理 {self.finished} / {self.total}' if self.total else ''))
        self.start.setEnabled(not self.running and any(t.state=='待处理' for t in self.tasks.values())); self.pause.setEnabled(self.running and not self.stopping and bool(self.todo)); self.pause.setText('继续' if self.paused else '暂停队列')
        self.cancel.setEnabled(self.running and not self.stopping); self.cancel.setToolTip('清空本轮待执行项；正在执行的阶段结束后停止，不删除已保存的结果。')

    def release(self):
        self.closing=True; self.todo.clear()
        if self.job: self.job.wait()
        self.pdf.close(); self.temp.cleanup()
