"""Confirm the portable build contains the current Python code and assets."""
from pathlib import Path
import argparse
from types import CodeType
from PyInstaller.archive.readers import ZlibArchiveReader
from prepare_document_runtime import discover_worker_modules


def fingerprint(code):
    if not isinstance(code, CodeType):
        return code
    return (code.co_code, code.co_names, code.co_varnames, code.co_freevars,
            code.co_cellvars, code.co_flags, code.co_argcount, code.co_posonlyargcount,
            code.co_kwonlyargcount, code.co_exceptiontable,
            tuple(fingerprint(item) for item in code.co_consts))


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser()
    parser.add_argument("--build-dir", type=Path, default=root / "build/LinguaFloat")
    parser.add_argument("--dist-dir", type=Path, default=root / "exe")
    args = parser.parse_args()
    archive = ZlibArchiveReader(str(args.build_dir / "PYZ-00.pyz"))
    worker_modules = set(discover_worker_modules(root))
    checked = 0

    for mod in sorted(worker_modules):
        source = root / "src/linguafloat" / f"{mod}.py"
        runtime_source = args.dist_dir / "document-runtime/src/linguafloat" / f"{mod}.py"
        assert runtime_source.is_file(), f"Missing document worker module: {mod}.py"
        assert runtime_source.read_bytes() == source.read_bytes(), f"Stale document worker: {mod}.py"

    for path in (root / "src/linguafloat").glob("*.py"):
        # Retired import-preview UI is retained as legacy source, not shipped.
        if path.stem in {"__main__", "cc_switch_ui"}:
            continue
        module = "linguafloat" if path.stem == "__init__" else f"linguafloat.{path.stem}"
        in_pyz = module in archive.toc
        in_worker = path.stem in worker_modules
        assert in_pyz or in_worker, f"Module neither bundled in PYZ nor shipped in document-runtime: {module}"
        if in_pyz:
            expected = compile(path.read_text(encoding="utf-8"), str(path), "exec", dont_inherit=True)
            actual = archive.extract(module)
            assert fingerprint(actual) == fingerprint(expected), f"Stale bundled module: {module}"
        checked += 1

    for name in ("app.ico", "1.png", "backg.png", "chevron-down.png", "chevron-up.png", "check.png"):
        assert (args.dist_dir / "_internal/photo" / name).read_bytes() == (root / "photo" / name).read_bytes()
    assert (args.dist_dir / "LinguaFloat.exe").is_file()
    assert (args.dist_dir / "LinguaFloatUpdater.exe").is_file()
    guide = "首次使用指南.md"
    assert (args.dist_dir / "help" / guide).read_bytes() == (root / "docs/public" / guide).read_bytes()
    assert (args.dist_dir / "_internal/release/channel.json").read_bytes() == (root / "release/channel.json").read_bytes()
    assert (args.dist_dir / "document-runtime/worker_entry.py").read_bytes() == (root / "scripts/document_worker_entry.py").read_bytes()
    print(f"Portable build verified: {checked} Python modules ({len(worker_modules)} in document-runtime) and 6 image assets match source.")


if __name__ == "__main__":
    main()
