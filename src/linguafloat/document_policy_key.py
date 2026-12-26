"""AST-normalized policy key builder to eliminate manual version-tag drift."""
from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path


CORE_POLICY_MODULES = (
    "document_layout",
    "document_geometry",
    "document_native_blocks",
    "document_structure",
    "document_contents",
    "document_leaders",
    "document_frontmatter",
    "document_proof_fragments",
    "document_source_fidelity",
    "document_scientific",
    "document_richtext",
    "document_quantities",
    "document_graphics",
    "document_graphic_layout",
    "document_references",
    "document_form_clip",
    "document_formula_boundaries",
    "document_formula_index",
    "document_running_header",
    "document_rotated_tables",
    "document_split_words",
    "document_terms",
)


def ast_module_digest(path: Path) -> str:
    """Return a 16-char SHA256 digest of the normalized AST (ignores comments & blank lines)."""
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    dumped = ast.dump(tree, include_attributes=False).encode("utf-8")
    return hashlib.sha256(dumped).hexdigest()[:16]


def explain_layout_policy_key(
    *,
    babeldoc_version: str,
    settings: dict,
    reference_boundary: dict | None = None,
    skip_references: bool = False,
    extra_tags: tuple[str, ...] | list[str] = (),
    modules: tuple[str, ...] = CORE_POLICY_MODULES,
    src_dir: Path | None = None,
) -> dict:
    """Return an explainable breakdown of all inputs contributing to the layout policy key."""
    base_dir = src_dir or Path(__file__).resolve().parent
    module_digests: dict[str, str] = {}
    for mod in sorted(set(modules)):
        mod_path = base_dir / f"{mod}.py"
        if not mod_path.is_file():
            raise FileNotFoundError(f"Core layout policy module missing: {mod_path}")
        module_digests[mod] = ast_module_digest(mod_path)
    ref_hash = (
        hashlib.sha256(
            json.dumps(
                {"present": reference_boundary is not None, "value": reference_boundary},
                sort_keys=True,
                ensure_ascii=False,
                default=str,
            ).encode("utf-8")
        ).hexdigest()[:24]
        if skip_references
        else None
    )
    return {
        "schema": "ast-policy-v1",
        "babeldoc_version": str(babeldoc_version),
        "modules": module_digests,
        "settings": dict(sorted(settings.items())),
        "extra_tags": sorted({str(t) for t in extra_tags if t}),
        "reference_hash": ref_hash,
    }


def build_layout_policy_key(
    *,
    babeldoc_version: str,
    settings: dict,
    reference_boundary: dict | None = None,
    skip_references: bool = False,
    extra_tags: tuple[str, ...] | list[str] = (),
    modules: tuple[str, ...] = CORE_POLICY_MODULES,
    src_dir: Path | None = None,
) -> str:
    """Build a deterministic, AST-backed policy key for LayoutSnapshot invalidation."""
    payload = explain_layout_policy_key(
        babeldoc_version=babeldoc_version,
        settings=settings,
        reference_boundary=reference_boundary,
        skip_references=skip_references,
        extra_tags=extra_tags,
        modules=modules,
        src_dir=src_dir,
    )
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
    digest = hashlib.sha256(encoded).hexdigest()[:24]
    return f"ast-policy-v1-{babeldoc_version}-{digest}"
