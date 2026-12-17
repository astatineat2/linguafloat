"""Regression tests for v0.30.1 fixes (Hotfixes + M1-M5)."""
from __future__ import annotations

import inspect
import threading
from types import SimpleNamespace

import httpx
import openai
import pytest

from linguafloat import (
    document_contents,
    document_core,
    document_failures,
    document_form_clip,
    document_pdf,
    document_quantities,
)


class _DummyGate:
    def __init__(self):
        self.backoff_calls = []
        self.stopped = []

    def acquire(self, messages, on_wait=None):
        return SimpleNamespace()

    def release(self, reservation, actual=None):
        pass

    def backoff(self, seconds, rate_limited=False):
        self.backoff_calls.append((seconds, rate_limited))

    def stop(self, exc=None):
        self.stopped.append(exc)

    def success(self):
        pass


class _DummyStore:
    def get(self, digest):
        return None

    def put(self, digest, value):
        pass

    def discard(self, digest):
        pass

    def record_usage(self, job, usage):
        pass


class _DummyControl:
    def __init__(self):
        self.paused = SimpleNamespace(elapsed=lambda: 0.0)

    def checkpoint(self):
        pass

    def sleep(self, seconds):
        pass


def _make_translator(adapter):
    t = object.__new__(document_core.DocumentTranslator)
    t.gate = _DummyGate()
    t.store = _DummyStore()
    t.control = _DummyControl()
    t.adapter = adapter
    t.provider = {"id": "test", "name": "TestProvider", "base_url": "https://example.invalid/v1", "model": "test-model", "api_mode": "chat"}
    t.job = SimpleNamespace(relayout_only=False)
    t.fatal_error = None
    t.lock = threading.Lock()
    t.inflight = {}
    t.request_sequence = 0
    t.hits = 0
    t.calls = 0
    t.retries = 1
    t._key = "sk-test-secret"
    t._network = threading.local()
    t._locations = threading.local()
    t._owner_thread = threading.get_ident()
    t.token_usage = {"prompt": 0, "completion": 0, "total": 0, "requests": 0, "unreported_requests": 0}
    t.events = []
    t.traces = []
    t.location = "P1"
    t.cache_key = lambda messages: "digest-001"
    t.contextual_messages = lambda messages: messages
    t.usage = lambda: None
    t.wait = lambda seconds: None
    t.emit = lambda event: t.events.append(event)
    t.trace_request = lambda *args, **kwargs: t.traces.append((args, kwargs))
    t.record_tokens = lambda raw: None
    return t


# ---------------------------------------------------------------------------
# M1: Off-page glyph exclusion (dual bbox check + Cropbox wrapper + origin guard)
# ---------------------------------------------------------------------------

def test_m1_offpage_exclusion_strictly_outside_vs_edge_intersecting():
    # Both raw tuple and Cropbox(box=Box(...)) wrapper must work
    crop_wrapper = SimpleNamespace(box=SimpleNamespace(x=0.0, y=0.0, x2=612.0, y2=792.0))
    off = SimpleNamespace(
        box=SimpleNamespace(x=620.0, y=100.0, x2=630.0, y2=110.0),
        visual_bbox=SimpleNamespace(box=SimpleNamespace(x=620.0, y=100.0, x2=630.0, y2=110.0)),
    )
    assert document_form_clip.offpage_exclusion(off, crop_wrapper) == "offpage-cropbox"
    assert document_form_clip.offpage_exclusion(off, (0.0, 0.0, 612.0, 792.0)) == "offpage-cropbox"

    # Intersecting right edge -> must NOT be dropped
    edge = SimpleNamespace(
        box=SimpleNamespace(x=610.0, y=100.0, x2=620.0, y2=110.0),
        visual_bbox=SimpleNamespace(box=SimpleNamespace(x=610.0, y=100.0, x2=620.0, y2=110.0)),
    )
    assert document_form_clip.offpage_exclusion(edge, crop_wrapper) is None

    # Box outside but visual_bbox inside -> must NOT be dropped
    mixed = SimpleNamespace(
        box=SimpleNamespace(x=620.0, y=100.0, x2=630.0, y2=110.0),
        visual_bbox=SimpleNamespace(box=SimpleNamespace(x=605.0, y=100.0, x2=625.0, y2=110.0)),
    )
    assert document_form_clip.offpage_exclusion(mixed, crop_wrapper) is None

    # Non-zero cropbox origin -> conservatively disabled
    shifted = SimpleNamespace(box=SimpleNamespace(x=10.0, y=10.0, x2=622.0, y2=802.0))
    assert document_form_clip.offpage_exclusion(off, shifted) is None


# ---------------------------------------------------------------------------
# M2 + Hotfix 3: Transient disconnect backoff & content_policy_violation
# ---------------------------------------------------------------------------

def test_m2_transient_disconnect_triggers_gate_backoff_and_uncertain_billing():
    calls = {"n": 0}

    class _DisconnectAdapter:
        def validate_request(self):
            pass

        def request(self, messages, on_response=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise httpx.RemoteProtocolError("Server disconnected without sending a response.")
            return SimpleNamespace(text="译文成功")

    t = _make_translator(_DisconnectAdapter())
    result = t.request([{"role": "user", "content": "Hello"}])
    assert result == "译文成功"
    assert calls["n"] == 2
    assert t.gate.backoff_calls, "Expected gate.backoff on transient disconnect"
    assert t.gate.backoff_calls[0][0] >= 5.0
    assert t.gate.backoff_calls[0][1] is False
    assert not t.gate.stopped
    retry_traces = [kw for args, kw in t.traces if len(args) >= 2 and args[1] == "retry"]
    assert retry_traces and retry_traces[0].get("uncertain_billing") is True


def test_m2_ssl_error_not_classified_as_transient_disconnect():
    class _SslAdapter:
        def validate_request(self):
            pass

        def request(self, messages, on_response=None):
            raise httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed")

    t = _make_translator(_SslAdapter())
    t.retries = 0
    with pytest.raises(document_core.DocumentRequestError) as exc_info:
        t.request([{"role": "user", "content": "Hello"}])
    assert "uncertain_billing" not in exc_info.value.details
    assert not t.gate.backoff_calls


def test_hotfix_content_policy_403_does_not_abort_whole_job():
    req = httpx.Request("POST", "https://example.invalid/v1/chat/completions")
    resp = httpx.Response(
        403,
        request=req,
        json={"error": {"code": "content_policy_violation", "type": "content_policy_violation", "message": "内容审计未通过"}},
    )
    api_err = openai.PermissionDeniedError("403 content_policy_violation", response=resp, body=resp.json())

    class _PolicyAdapter:
        def validate_request(self):
            pass

        def request(self, messages, on_response=None):
            raise api_err

    t = _make_translator(_PolicyAdapter())
    with pytest.raises(document_core.DocumentRequestError) as exc_info:
        t.request([{"role": "user", "content": "test formula"}])

    err = exc_info.value
    assert err.content_policy is True
    assert t.fatal_error is None, "content_policy_violation must not set job-wide fatal_error"
    assert not t.gate.stopped, "content_policy_violation must not stop the gate"
    assert document_failures.is_content_policy_rejection(err) is True
    # require_local must NOT re-raise content_policy_violation
    document_failures.require_local(err)

    # Also verify HTTP 400 content_policy_violation is handled identically
    resp400 = httpx.Response(
        400,
        request=req,
        json={"error": {"code": "content_policy_violation", "type": "invalid_request_error", "message": "content_policy_violation"}},
    )
    err400 = openai.BadRequestError("400 content_policy_violation", response=resp400, body=resp400.json())

    class _Policy400Adapter:
        def validate_request(self):
            pass

        def request(self, messages, on_response=None):
            raise err400

    t400 = _make_translator(_Policy400Adapter())
    with pytest.raises(document_core.DocumentRequestError) as exc400:
        t400.request([{"role": "user", "content": "test formula"}])
    assert exc400.value.content_policy is True
    assert t400.fatal_error is None
    assert not t400.gate.stopped


# ---------------------------------------------------------------------------
# M3: Date ranges, joined week-ending dates, 2D/3D symmetry, failure reasons
# ---------------------------------------------------------------------------

def test_m3_joined_week_ending_date_passes():
    src = "week ending23 JUNE 2006"
    dst = "截至2006年6月23日的一周"
    mismatch, _review = document_quantities.assess(src, dst)
    assert mismatch == "", mismatch


def test_m3_month_range_with_formula_slot_and_full_year():
    # RMP footer where year digits are split by formula placeholder {v0}
    src_slot = "Rev. Mod. Phys., Vol. 87, No. 4, October–December 20{v0}"
    dst_slot = "《现代物理评论》，第87卷，第4期，20{v0}年10月–12月"
    mismatch_slot, _ = document_quantities.assess(src_slot, dst_slot)
    assert mismatch_slot == "", mismatch_slot

    # Full year month range (including 'to' / 'through')
    mismatch_full, _ = document_quantities.assess(
        "October–December 2015",
        "2015年10月至12月",
    )
    assert mismatch_full == "", mismatch_full
    mismatch_to, _ = document_quantities.assess(
        "October to December 2015",
        "2015年10月至12月",
    )
    assert mismatch_to == "", mismatch_to

    # Reversed month order must still fail!
    mismatch_rev, _ = document_quantities.assess(
        "October–December 2015",
        "2015年12月至10月",
    )
    assert mismatch_rev != ""


def test_m3_dimension_symmetry_and_mismatch_detection():
    m_ok, _ = document_quantities.assess("a 2D and 3D lattice", "二维和三维晶格")
    assert m_ok == "", m_ok
    m_word, _ = document_quantities.assess("a three-dimensional lattice of 10 nm", "10 nm 的三维晶格")
    assert m_word == "", m_word
    m_lower, _ = document_quantities.assess("a 2d sheet of 5 nm", "5 nm 的二维薄片")
    assert m_lower == "", m_lower
    # Digit-free dimension tokens must not cause phantom number hard failures (e.g. 2DEG: Two-dimensional)
    m_abbrev, _ = document_quantities.assess("2DEG: Two-dimensional electron gas", "2DEG：二维电子气")
    assert m_abbrev == "", m_abbrev


def test_m3_diagnostic_preserves_date_mismatch_reason():
    err = document_core.DocumentError("格式标记校验失败：日期的年、月、日或出现次数发生变化")
    diag = document_failures.diagnostic(err, "翻译")
    assert "日期的年、月、日或出现次数发生变化" in diag["reason"]


# ---------------------------------------------------------------------------
# M4: Resilient multi-level ToC splitting
# ---------------------------------------------------------------------------

def test_m4_multilevel_indented_toc_entries():
    box = SimpleNamespace(x=50.0, y=500.0, x2=300.0, y2=700.0)
    # Multi-level indented entries: I. -> A. -> 1. -> II.
    # Also test slight vertical offset on page number (different font size)
    words = [
        ("I.", (55.0, 680.0, 68.0, 690.0)),
        ("Introduction", (75.0, 680.0, 140.0, 690.0)),
        ("1213", (275.0, 681.0, 295.0, 689.0)),
        ("A.", (65.0, 665.0, 78.0, 675.0)),
        ("Historical", (85.0, 665.0, 140.0, 675.0)),
        ("background", (145.0, 665.0, 210.0, 675.0)),
        ("1214", (275.0, 666.0, 295.0, 674.0)),
        ("1.", (75.0, 650.0, 86.0, 660.0)),
        ("Early", (92.0, 650.0, 125.0, 660.0)),
        ("models", (130.0, 650.0, 175.0, 660.0)),
        ("1215", (275.0, 651.0, 295.0, 659.0)),
        ("II.", (55.0, 635.0, 70.0, 645.0)),
        ("Theory", (75.0, 635.0, 120.0, 645.0)),
        ("1220", (275.0, 636.0, 295.0, 644.0)),
    ]
    page_numbers = {
        1213: "introduction",
        1214: "historicalbackground",
        1215: "earlymodels",
        1220: "theory",
    }
    res = document_contents.entries(words, box, page_numbers)
    assert len(res) == 4


# ---------------------------------------------------------------------------
# M5: External link restore runs before mark_pdf
# ---------------------------------------------------------------------------

def test_m5_external_links_restored_before_mark_pdf():
    src = inspect.getsource(document_pdf.assemble_layout_pdf)
    pos_restore = src.find("restore_external_anchors(source[number]")
    pos_mark = src.find("mark_pdf(fragment[0]")
    assert pos_restore != -1 and pos_mark != -1
    assert pos_restore < pos_mark, "restore_external_anchors must run before mark_pdf"
