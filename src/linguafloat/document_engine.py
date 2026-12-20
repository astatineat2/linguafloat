"""Isolated BabelDOC engine adapter boundary (zero pdf2zh-next dependency).

Centralizes engine version/contract verification, direct TranslationConfig
construction, and BabelDOC BaseTranslator bridging so upstream upgrades only
require updating this module rather than scattered call sites.
"""
from __future__ import annotations

from importlib.metadata import PackageNotFoundError, distributions, version
from pathlib import Path
from typing import Any

from linguafloat.document_core import DocumentError

SUPPORTED_BABELDOC_VERSIONS: frozenset[str] = frozenset({"0.6.4"})

_REQUIRED_CONTRACT: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "babeldoc.format.pdf.high_level",
        "",
        ("do_translate", "_do_translate_single", "get_translation_stage", "fix_media_box"),
    ),
    (
        "babeldoc.format.pdf.translation_config",
        "",
        ("TranslationConfig", "WatermarkOutputMode"),
    ),
    (
        "babeldoc.format.pdf.document_il.backend.pdf_creater",
        "PDFCreater",
        ("save_pdf_with_timeout", "subset_fonts_in_subprocess", "render_paragraph_to_char", "create_render_units_for_page", "write"),
    ),
    (
        "babeldoc.format.pdf.document_il.midend.typesetting",
        "Typesetting",
        ("typesetting_document", "render_paragraph", "create_typesetting_units", "_layout_typesetting_units", "_find_optimal_scale_and_layout"),
    ),
    (
        "babeldoc.format.pdf.document_il.midend.il_translator",
        "ILTranslator",
        ("translate", "translate_paragraph", "pre_translate_paragraph", "post_translate_paragraph", "get_translate_input"),
    ),
    (
        "babeldoc.format.pdf.document_il.midend.il_translator_llm_only",
        "ILTranslatorLLMOnly",
        ("translate", "translate_paragraph"),
    ),
    (
        "babeldoc.format.pdf.document_il.midend.styles_and_formulas",
        "StylesAndFormulas",
        ("process",),
    ),
    (
        "babeldoc.format.pdf.document_il.frontend.il_creater_active",
        "ActiveILCreater",
        ("on_lt_char", "on_passthrough_per_char"),
    ),
    (
        "babeldoc.format.pdf.document_il.utils.fontmap",
        "FontMapper",
        ("map", "add_font"),
    ),
)


def _highest_installed_version(package_name: str) -> str:
    """Return the highest installed PEP 440 version if duplicate dist-info dirs coexist."""
    target = package_name.lower().replace("_", "-")
    found: list[str] = []
    for dist in distributions():
        name = (dist.metadata.get("Name") or "").lower().replace("_", "-")
        if name == target and dist.version:
            found.append(dist.version)
    if not found:
        return version(package_name)
    if len(found) == 1:
        return found[0]
    try:
        from packaging.version import Version
        return max(found, key=Version)
    except Exception:
        return max(found)


def installed_babeldoc_version() -> str:
    try:
        return _highest_installed_version("babeldoc")
    except PackageNotFoundError as exc:
        raise DocumentError("缺少版式引擎组件（BabelDOC），请使用完整文档运行环境。") from exc


def verify_babeldoc_contract(*, check_symbols: bool = True) -> str:
    """Verify the installed BabelDOC version and required hook contract."""
    import importlib

    ver = installed_babeldoc_version()
    if ver not in SUPPORTED_BABELDOC_VERSIONS:
        supported = ", ".join(sorted(SUPPORTED_BABELDOC_VERSIONS))
        raise DocumentError(
            f"版式引擎版本不匹配（当前 BabelDOC {ver}，需要 {supported}），请使用配套文档运行环境。"
        )
    if check_symbols:
        for mod_name, cls_name, members in _REQUIRED_CONTRACT:
            try:
                mod = importlib.import_module(mod_name)
            except Exception as exc:
                raise DocumentError(f"版式引擎契约检查失败：无法加载模块 {mod_name}（{exc}）。") from exc
            target = getattr(mod, cls_name, None) if cls_name else mod
            if target is None:
                raise DocumentError(f"版式引擎契约检查失败：模块 {mod_name} 缺少 {cls_name}。")
            for member in members:
                if not hasattr(target, member):
                    owner = f"{mod_name}.{cls_name}" if cls_name else mod_name
                    raise DocumentError(f"版式引擎契约检查失败：{owner} 缺少 {member}。")
    return ver


def engine_runtime_versions() -> dict[str, str]:
    """Versions that define layout snapshot compatibility (no pdf2zh-next)."""
    return {name: _highest_installed_version(name) for name in ("babeldoc", "pymupdf", "xsdata")}


def _normalize_babel_lang(code: str) -> str:
    return "zh" if code == "zh-Hans" else code


def create_babel_translator(*, job: Any, translator: Any, policy: Any):
    """Bridge LinguaFloat's DocumentTranslator into BabelDOC's BaseTranslator."""
    from babeldoc.translator.translator import BaseTranslator

    class LinguaFloatBabelTranslator(BaseTranslator):
        name = "linguafloat"

        def __init__(self):
            # Never initialize BabelDOC's shared peewee cache or unbounded retries;
            # LinguaFloat owns caching, concurrency gating, and retry budgets.
            self.ignore_cache = True
            self.lang_in = _normalize_babel_lang(job.source_language)
            self.lang_out = _normalize_babel_lang(job.target)
            self.model = job.provider["model"]
            self.translate_call_count = 0
            self.translate_cache_call_count = 0

        def translate(self, text, ignore_cache=False, rate_limit_params=None):
            return self.do_translate(text, rate_limit_params)

        def llm_translate(self, text, ignore_cache=False, rate_limit_params=None):
            return self.do_llm_translate(text, rate_limit_params)

        def do_translate(self, text, rate_limit_params=None):
            return translator.request(self.prompt(text))

        def do_llm_translate(self, text, rate_limit_params=None):
            if not text:
                return text
            is_batch = bool(
                getattr(policy.active, "batch", False)
                and len(getattr(policy.active, "paragraphs", ())) > 1
            )
            return translator.request([{"role": "user", "content": text}], adaptive=is_batch)

        def get_formular_placeholder(self, placeholder_id: int | str):
            return "{v" + str(placeholder_id) + "}", f"{{\\s*v\\s*{placeholder_id}\\s*}}"

        def get_rich_text_left_placeholder(self, placeholder_id: int | str):
            return (
                f"<style id='{placeholder_id}'>",
                f"<\\s*style\\s*id\\s*=\\s*'\\s*{placeholder_id}\\s*'\\s*>",
            )

        def get_rich_text_right_placeholder(self, placeholder_id: int | str):
            return "</style>", r"<\s*\/\s*style\s*>"

        def prompt(self, text: str) -> list[dict[str, str]]:
            return [
                {
                    "role": "user",
                    "content": (
                        f"You are a professional,authentic machine translation engine.\n\n"
                        f";; Treat next line as plain text input and translate it into {self.lang_out}, "
                        f"output translation ONLY. If translation is unnecessary (e.g. proper nouns, codes, "
                        f"'{{{{1}}}}, etc. '), return the original text. NO explanations. NO notes. Input:\n\n{text}"
                    ),
                },
            ]

    return LinguaFloatBabelTranslator()


def build_babeldoc_config(*, job: Any, translator: Any, policy: Any, output: Path, pages: list[int]):
    """Construct BabelDOC TranslationConfig directly without pdf2zh-next."""
    from babeldoc.format.pdf.translation_config import TranslationConfig, WatermarkOutputMode

    adapter = create_babel_translator(job=job, translator=translator, policy=policy)
    return TranslationConfig(
        input_file=Path(job.source),
        font=None,
        pages=",".join(str(p + 1) for p in pages),
        output_dir=str(output),
        doc_layout_model=None,
        translator=adapter,
        debug=False,
        lang_in=_normalize_babel_lang(job.source_language),
        lang_out=_normalize_babel_lang(job.target),
        no_dual=True,
        no_mono=False,
        qps=1,
        formular_font_pattern=None,
        formular_char_pattern=None,
        split_short_lines=False,
        short_line_split_factor=0.8,
        disable_rich_text_translate=False,
        dual_translate_first=False,
        enhance_compatibility=False,
        use_alternating_pages_dual=job.bilingual_layout == "alternating",
        watermark_output_mode=WatermarkOutputMode.NoWatermark,
        min_text_length=5,
        report_interval=0.1,
        skip_clean=False,
        split_strategy=None,
        table_model=None,
        skip_scanned_detection=False,
        ocr_workaround=False,
        custom_system_prompt=None,
        glossaries=None,
        auto_enable_ocr_workaround=False,
        pool_max_workers=translator.gate.maximum,
        auto_extract_glossary=False,
        save_auto_extracted_glossary=False,
        primary_font_family=None,
        only_include_translated_page=False,
        merge_alternating_line_numbers=True,
        remove_non_formula_lines=True,
        non_formula_line_iou_threshold=0.9,
        figure_table_protection_threshold=0.9,
        skip_formula_offset_calculation=False,
        term_extraction_translator=adapter,
        term_pool_max_workers=None,
    )
