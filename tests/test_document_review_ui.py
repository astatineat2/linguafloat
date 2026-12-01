import hashlib
import json
import os
from pathlib import Path
import time

from PySide6.QtCore import QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel
import pytest

from linguafloat.document_review_ui import ReviewDialog
from test_credentials_ui import application, controller
from test_document_review import LINES, make_pair


def test_default_image_review_needs_one_confirmation_per_eligible_batch(controller, application, monkeypatch):
    from dataclasses import replace
    from linguafloat.document_core import DocumentJob
    from linguafloat.workbench import MessageBox

    ui = controller[0].documents
    job = DocumentJob('a.pdf', '.', {'api_mode': 'responses', 'base_url': 'https://example.org/v1'})
    offline = replace(job, relayout_only=True)
    calls = []
    def answer(*args):
        calls.append(args[-1]); return answer.value
    monkeypatch.setattr(MessageBox, 'question', answer)
    answer.value = MessageBox.StandardButton.Cancel
    ui.confirm_review_images([job, offline]); assert len(calls)==1 and not job.review_images
    answer.value = MessageBox.StandardButton.Yes
    other = replace(job, source='b.pdf')
    ui.confirm_review_images([job, other, offline]); assert len(calls)==2 and '2 份' in calls[-1] and 'example.org' in calls[-1]
    assert job.review_images and other.review_images and not offline.review_images
    ui.confirm_review_images([offline,replace(offline,relayout_only=False,post_review=False)])
    ui.page.review.images.setChecked(False)
    unchecked=replace(job,review_images=False); ui.confirm_review_images([unchecked])
    assert not unchecked.review_images and len(calls)==2


def test_saved_repair_shows_actual_after_text_and_network_counts(controller, application, tmp_path):
    make_pair(tmp_path, target_lines=LINES)
    row = dict(source_page=1,pdf_page=1,source='The current did not increase.',before='电流增加。',after='电流未增加。',verification='semantic')
    report = dict(issues=[],repairs=[row]); ai = dict(requests=3,network_attempts=2,cache_hits=1,reviewed=1,unchecked=0,input_tokens=12,output_tokens=8)
    dialog = ReviewDialog(controller[0].window, 'sample', tmp_path/'dual.pdf', report, ai)
    try:
        assert dialog.issues.topLevelItem(0).text(2) == '语义复检通过'
        assert '修订前\n电流增加。' in dialog.detail.toPlainText() and '成品回读\n电流未增加。' in dialog.detail.toPlainText()
        assert '联网尝试 2 次，缓存命中 1 次' in dialog.summary(report,ai)
    finally:
        dialog.close()


def test_history_review_runs_worker_and_opens_saved_pdf(controller, application, tmp_path, monkeypatch):
    make_pair(tmp_path, target_lines=LINES)
    source = tmp_path/'source.pdf'
    dual = tmp_path/'result.双语.pdf'
    (tmp_path/'dual.pdf').rename(dual)
    before = hashlib.sha256(dual.read_bytes()).hexdigest()
    page = controller[0].window.documents
    review = page.review
    assert review.findChild(QLabel, 'sectionTitle').text() == '译后校对'
    assert review.ai.isChecked() and review.ai.text() == 'AI校对'
    assert review.help.toolTip() == '译完还会对照原文检查一遍，修正错译和漏译'
    assert review.images.isChecked()

    def no_network(*args):
        raise AssertionError('offline review should not read credentials')

    monkeypatch.setattr(review, 'ai_key', no_network)
    info = {'outputs': [str(dual)], 'workflow': 'body'}
    page.set_history([('review-job', str(source), 'completed', 0, json.dumps(info))])
    page.select_export_result('review-job')
    review.open.click()
    deadline = time.monotonic() + 15
    while review.process and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(.01)
    assert not review.process
    data = review.reports['review-job']
    assert data['ai']['state'] == 'disabled'
    assert data['local']['issues'][0]['pdf_page'] == 1
    assert hashlib.sha256(dual.read_bytes()).hexdigest() == before
    assert Path(data['dual']) == dual

    seen = []

    def verify_dialog():
        dialog = review.findChild(ReviewDialog)
        if dialog is not None:
            seen.extend([dialog.issues.topLevelItem(0).text(1), dialog.pdf.pageCount(),
                         dialog.preview.current_page, dialog.detail.toPlainText()])
            dialog.accept()

    QTimer.singleShot(100, verify_dialog)
    QTimer.singleShot(3000, lambda: application.activeModalWidget().reject()
                      if isinstance(application.activeModalWidget(), ReviewDialog) else None)
    review.open.click()
    assert seen[:3] == ['整段保留原文', 1, 0]
    assert '双语 PDF 第 1 页' in seen[3]


def test_windows_full_pdf_issue_jumps_to_page_10(controller, application):
    if os.environ.get('QT_QPA_PLATFORM') != 'windows':
        pytest.skip('Visible Windows review check')
    root = Path(os.environ.get('LINGUAFLOAT_REVIEW_CORPUS', 'D:/翻译测试资料'))
    run = root/'测试结果'/'20261125-第四批新论文盲扫'/'job-005'
    if not run.is_dir():
        pytest.skip('Local frozen QA corpus unavailable')
    source = next((root/'生物').glob('32_*.pdf'))
    dual = next(run.glob('32_*/*.双语.pdf'))
    manifest_path = dual.parent/'.graphics-source'/'manifest.json'
    identity = json.loads(manifest_path.read_bytes())['parent_job_id']
    info = {'outputs': [str(dual)], 'workflow': 'body',
            'graphics_manifest_sha256': hashlib.sha256(manifest_path.read_bytes()).hexdigest()}
    window = controller[0].window
    window.resize(1052, 872)
    window.show()
    page = window.documents
    assert page.review.enqueue(identity, str(source), info)
    deadline = time.monotonic() + 15
    while page.review.process and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(.01)
    data = page.review.reports[identity]
    assert data['local'] is not None
    dialog = ReviewDialog(page.review, source.name, dual, data['local'], data['ai'])
    dialog.show()
    QApplication.processEvents()
    try:
        row = next(item for i in range(dialog.issues.topLevelItemCount())
                   if (item := dialog.issues.topLevelItem(i)).text(0) == '10')
        dialog.issues.setCurrentItem(row)
        QApplication.processEvents()
        assert row.text(1) == '整段保留原文' and row.text(2) == '已证实'
        assert dialog.pdf.pageCount() == 38
        assert dialog.preview.current_page == 9
        for _ in range(25):
            QTest.qWait(120)
            image = dialog.preview.grab().toImage()
            dark = sum(image.pixelColor(x, y).value() < 165
                       for x in range(image.width()//2+15, image.width()-20, 2)
                       for y in range(55, image.height()-35, 2))
            if dark > 25:
                break
        if evidence := os.environ.get('LINGUAFLOAT_REVIEW_SCREENSHOT'):
            assert dialog.grab().save(evidence)
        assert dark > 25, 'Translation panel remained blank'
    finally:
        dialog.close()
