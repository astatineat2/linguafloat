"""Assemble a relocatable Windows Python runtime with pinned document dependencies."""
from __future__ import annotations

import argparse
import ast
import importlib.metadata
import re
import shutil
import sys
from pathlib import Path


PREFLIGHT_WORKER_MODULES = (
    "document_formula_binding",
    "document_native_review",
    "document_proof_fragments",
    "document_repair_output",
    "document_running_header",
)

WORKER_ENTRY_SCRIPTS = (
    "scripts/document_worker_entry.py",
)

WORKER_SEED_MODULES = (
    "__init__",
    "document_worker",
    "document_preflight",
    "document_glyph_patch",
    "latex_project",
    "latex_manuscript",
    *PREFLIGHT_WORKER_MODULES,
)

# Never ship desktop GUI modules inside the headless document worker runtime.
GUI_ONLY_MODULES = frozenset({
    "__main__",
    "app",
    "ui",
    "ui_layout",
    "document_ui",
    "document_review_ui",
    "config_transfer_ui",
    "help_ui",
    "import_ui",
    "latex_ui",
    "screen_ui",
    "cc_switch_ui",
    "workbench",
})

CORE_PINNED_PACKAGES = (
    "BabelDOC",
    "pdf2zh-next",
    "PyMuPDF",
    "rapidocr",
    "onnxruntime",
)

FORBIDDEN_RUNTIME_PACKAGES = frozenset({
    "ruff",
    "pytest",
})

# Verified non-imported web UI, unused translator SDKs, and dev tools safe to prune
# from the packaged document-runtime (preserves onnxruntime, scipy, pandas, sklearn,
# skimage, PIL, shapely, cv2, pymupdf, rapidocr).
PRUNED_SITE_PACKAGE_PATTERNS = (
    "__pycache__",
    "*.pyc",
    "pip",
    "pip-*.dist-info",
    "pytest",
    "_pytest",
    "pytest-*.dist-info",
    "ruff",
    "ruff-*.dist-info",
    "gradio",
    "gradio-*.dist-info",
    "gradio_client",
    "gradio_client-*.dist-info",
    "gradio_pdf",
    "gradio_pdf-*.dist-info",
    "gradio_i18n",
    "gradio_i18n-*.dist-info",
    "fastapi",
    "fastapi-*.dist-info",
    "starlette",
    "starlette-*.dist-info",
    "uvicorn",
    "uvicorn-*.dist-info",
    "onnx",
    "onnx-*.dist-info",
    "deepl",
    "deepl-*.dist-info",
    "ollama",
    "ollama-*.dist-info",
    "azure",
    "azure_*.dist-info",
    "pydub",
    "pydub-*.dist-info",
    "ffmpy",
    "ffmpy-*.dist-info",
)


def _extract_linguafloat_imports(path: Path) -> set[str]:
    """Return direct `linguafloat.<mod>` names imported anywhere in `path` (including lazy imports)."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("linguafloat."):
                    found.add(alias.name.split(".", 2)[1])
        elif isinstance(node, ast.ImportFrom):
            if node.level == 1:
                if node.module:
                    found.add(node.module.split(".", 1)[0])
                else:
                    for alias in node.names:
                        if alias.name != "*":
                            found.add(alias.name)
            elif node.module == "linguafloat":
                for alias in node.names:
                    if alias.name != "*":
                        found.add(alias.name)
            elif node.module and node.module.startswith("linguafloat."):
                found.add(node.module.split(".", 2)[1])
    return found


def discover_worker_modules(project: Path) -> list[str]:
    """Discover the full transitive `linguafloat.*` module closure used by the document worker."""
    pkg_dir = project / "src" / "linguafloat"
    available = {p.stem for p in pkg_dir.glob("*.py")}
    discovered: set[str] = set()
    queue: list[str] = []

    for seed in WORKER_SEED_MODULES:
        if seed in available and seed not in discovered:
            discovered.add(seed)
            queue.append(seed)

    for rel in WORKER_ENTRY_SCRIPTS:
        entry = project / rel
        if entry.is_file():
            for mod in _extract_linguafloat_imports(entry):
                if mod in available and mod not in GUI_ONLY_MODULES and mod not in discovered:
                    discovered.add(mod)
                    queue.append(mod)

    while queue:
        current = queue.pop()
        source = pkg_dir / f"{current}.py"
        if not source.is_file():
            continue
        for mod in _extract_linguafloat_imports(source):
            if mod in available and mod not in GUI_ONLY_MODULES and mod not in discovered:
                discovered.add(mod)
                queue.append(mod)

    return sorted(discovered)


def normalize_pkg_name(name: str) -> str:
    """PEP 503 package name normalization so `_`, `-`, and `.` compare equal."""
    return re.sub(r"[-_.]+", "-", name.strip()).lower()


def parse_lock_versions(lock_path: Path) -> dict[str, str]:
    versions: dict[str, str] = {}
    if not lock_path.is_file():
        return versions
    for raw in lock_path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].split(";", 1)[0].strip()
        if not line or "==" not in line:
            continue
        name, ver = line.split("==", 1)
        versions[normalize_pkg_name(name)] = ver.strip()
    return versions


def audit_environment_against_lock(installed_map: dict[str, str], lock_path: Path) -> tuple[list[str], list[str]]:
    """Return (errors, warnings) comparing installed distributions to the lockfile.

    Missing lockfiles or missing core pinned entries fail closed as errors.
    Dev-only packages (`ruff`, `pytest`) and duplicate OpenCV wheels emit warnings.
    """
    errors: list[str] = []
    warnings: list[str] = []
    norm_installed = {normalize_pkg_name(k): v for k, v in installed_map.items()}
    if not lock_path.is_file():
        return [f"lockfile missing: {lock_path}"], warnings
    locked = parse_lock_versions(lock_path)
    for pkg in CORE_PINNED_PACKAGES:
        key = normalize_pkg_name(pkg)
        expected = locked.get(key)
        actual = norm_installed.get(key)
        if not expected:
            errors.append(f"{pkg}: missing from lockfile {lock_path.name}")
        elif actual != expected:
            errors.append(f"{pkg}: locked={expected}, installed={actual or 'MISSING'}")
    for pkg in sorted(FORBIDDEN_RUNTIME_PACKAGES):
        key = normalize_pkg_name(pkg)
        if key in norm_installed:
            warnings.append(f"dev-only package present in document runtime env: {pkg}=={norm_installed[key]}")
    if "opencv-python" in norm_installed and "opencv-python-headless" in norm_installed:
        warnings.append(
            f"duplicate OpenCV distributions installed: opencv-python=={norm_installed['opencv-python']} "
            f"and opencv-python-headless=={norm_installed['opencv-python-headless']}"
        )
    return errors, warnings


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--update-lock",
        action="store_true",
        help="Explicitly refresh document-requirements.lock.txt from the current environment (skips pre-refresh lock verification).",
    )
    parser.add_argument(
        "--no-verify-lock",
        action="store_true",
        help="Skip verifying core pinned packages against document-requirements.lock.txt.",
    )
    args = parser.parse_args()
    project = Path(__file__).resolve().parents[1]
    lock_path = project / "document-requirements.lock.txt"

    installed_map: dict[str, str] = {}
    installed_set: set[str] = set()
    for d in importlib.metadata.distributions():
        name = d.metadata.get("Name") if d.metadata else None
        if not name or normalize_pkg_name(name) == "linguafloat":
            continue
        installed_map[normalize_pkg_name(name)] = d.version
        installed_set.add(f"{name}=={d.version}")
    installed = sorted(installed_set)

    if not args.no_verify_lock and not args.update_lock:
        errors, warnings = audit_environment_against_lock(installed_map, lock_path)
        for warning in warnings:
            print(f"[prepare_document_runtime] WARNING: {warning}", file=sys.stderr)
        if errors:
            raise SystemExit(
                "Document runtime environment does not match document-requirements.lock.txt:\n  - "
                + "\n  - ".join(errors)
            )

    base = Path(sys.base_prefix)
    destination = args.output.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    for name in ("python.exe", "pythonw.exe", "python313.dll", "python3.dll", "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt"):
        source = base / name
        if source.is_file():
            shutil.copy2(source, destination / name)
    shutil.copytree(base / "DLLs", destination / "DLLs", dirs_exist_ok=True)
    shutil.copytree(base / "Lib", destination / "Lib", dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("site-packages", "__pycache__", "test", "tests", "idlelib", "tkinter", "ensurepip"))
    packages = Path(sys.prefix) / "Lib" / "site-packages"
    shutil.copytree(packages, destination / "Lib" / "site-packages", dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns(*PRUNED_SITE_PACKAGE_PATTERNS))
    # Explicit paths make the runtime independent of Python installs and user site packages.
    (destination / "python313._pth").write_text(".\nDLLs\nLib\nLib/site-packages\nimport site\n", encoding="ascii")

    target_source = destination / "src" / "linguafloat"
    target_source.mkdir(parents=True, exist_ok=True)
    worker_modules = discover_worker_modules(project)
    for module in worker_modules:
        name = f"{module}.py"
        shutil.copy2(project / "src" / "linguafloat" / name, target_source / name)
    shutil.copy2(project / "scripts" / "document_worker_entry.py", destination / "worker_entry.py")
    (destination / "DEPENDENCIES.txt").write_text("\n".join(installed) + "\n", encoding="utf-8")
    if args.update_lock:
        lock_path.write_text("\n".join(installed) + "\n", encoding="utf-8")
    print(f"Portable document runtime: {destination} ({len(worker_modules)} linguafloat modules)")


if __name__ == "__main__":
    main()
