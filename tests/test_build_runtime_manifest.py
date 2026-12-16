"""Regression tests for Batch 1: reproducible runtime manifest and strict corpus gate."""
from __future__ import annotations

import importlib.util
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def test_discover_worker_modules_captures_recent_and_core_modules():
    mod = _load_module("prepare_document_runtime_test", SCRIPTS / "prepare_document_runtime.py")
    discovered = set(mod.discover_worker_modules(ROOT))
    for required in (
        "__init__",
        "api_compat",
        "document_worker",
        "document_pdf",
        "document_layout",
        "document_references",
        "document_graphics",
        "document_scientific",
        "document_preflight",
        "document_artifacts",
        "document_clip",
        "document_contents",
        "document_form_clip",
        "document_formula_boundaries",
        "document_formula_index",
        "document_outline_copy",
        "document_glyph_patch",
        "latex_project",
        "latex_manuscript",
    ):
        assert required in discovered, f"Missing worker module in closure: {required}"
    for forbidden in mod.GUI_ONLY_MODULES:
        assert forbidden not in discovered, f"GUI module leaked into worker closure: {forbidden}"


def test_audit_environment_against_lock_catches_mismatch_normalization_and_missing(tmp_path):
    mod = _load_module("prepare_document_runtime_test", SCRIPTS / "prepare_document_runtime.py")
    missing_lock = tmp_path / "missing.lock.txt"
    missing_errors, _ = mod.audit_environment_against_lock({}, missing_lock)
    assert any("lockfile missing" in err for err in missing_errors)

    lock = tmp_path / "document-requirements.lock.txt"
    lock.write_text(
        "# core pins\n"
        "BabelDOC==0.6.2  # inline comment\n"
        "pdf2zh_next==2.9.0; sys_platform == 'win32'\n"
        "PyMuPDF==1.25.2\n"
        "rapidocr==3.9.2\n",
        encoding="utf-8",
    )

    errors, warnings = mod.audit_environment_against_lock(
        {
            "babeldoc": "0.6.3",
            "pdf2zh-next": "2.9.0",
            "pymupdf": "1.25.2",
            "rapidocr": "3.9.2",
            "onnxruntime": "1.30.0",
            "ruff": "0.16.10",
            "opencv_python": "5.0.0.93",
            "opencv-python-headless": "5.0.0.93",
        },
        lock,
    )
    assert any("BabelDOC" in err and "0.6.3" in err for err in errors)
    assert any("onnxruntime" in err and "missing from lockfile" in err for err in errors)
    assert not any("pdf2zh-next" in err for err in errors)
    assert any("ruff" in warn for warn in warnings)
    assert any("duplicate OpenCV" in warn for warn in warnings)


def test_strict_corpus_reason_classifier_precision():
    conftest = _load_module("linguafloat_conftest_test", ROOT / "tests" / "conftest.py")

    assert conftest.is_corpus_skip_reason("Set LINGUAFLOAT_TEST_HOBSON_PDF to an optional local PDF")
    assert conftest.is_corpus_skip_reason("Set LINGUAFLOAT_TEST_FOOTER_EVIDENCE to the six-paper bundle")
    assert conftest.is_corpus_skip_reason("Local frozen QA corpus unavailable")
    assert conftest.is_corpus_skip_reason("Set WALNUT_SOURCE_PDF to run actual local native test")
    # Non-corpus UI / Windows font skips (including similar wording) must remain skippable
    assert not conftest.is_corpus_skip_reason("Requires a visible Windows desktop")
    assert not conftest.is_corpus_skip_reason("Windows fonts not installed")
    assert not conftest.is_corpus_skip_reason("Local licensed font not installed")


def test_pruned_site_package_patterns_preserve_required_runtime_libs():
    import fnmatch

    mod = _load_module("prepare_document_runtime_test", SCRIPTS / "prepare_document_runtime.py")
    patterns = mod.PRUNED_SITE_PACKAGE_PATTERNS

    def is_pruned(name: str) -> bool:
        return any(fnmatch.fnmatch(name, pat) for pat in patterns)

    for should_prune in ("gradio", "gradio-5.35.0.dist-info", "fastapi", "ruff", "deepl", "ollama", "azure"):
        assert is_pruned(should_prune), f"Expected pruned: {should_prune}"
    for must_keep in ("onnx", "onnx-1.23.2.dist-info", "onnxruntime", "onnxruntime-1.30.0.dist-info", "scipy", "pandas", "sklearn", "skimage", "cv2", "pymupdf", "rapidocr", "PIL", "shapely", "babeldoc", "pdf2zh_next"):
        assert not is_pruned(must_keep), f"Must NOT prune required runtime package: {must_keep}"

