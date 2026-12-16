# Release Versioning

- From the v0.20.0 Windows release onward, publish the application as Setup.exe only. Keep corresponding source archives separate. Do not add legacy portable migration, bridge ZIPs or v0.11 repair tools to future releases. Test Setup installation and uninstall with user-data retention; subsequent Setup releases also require an in-place update test. This replaces earlier installer-acceptance pauses for future releases only and does not authorize a GitHub upload.

The user requests versioned releases from 2026-10-12 onward.

- The recorded starting baseline is v0.8.0. Previous unversioned updates must not be presented as independently numbered historical releases.
- Increment the patch version for bug fixes, minor for new compatible features, and major for incompatible changes. Read the current version before choosing the next number. Do not bump for discussion or documentation-only work.
- Keep pyproject.toml, src/linguafloat/__init__.py, README.md, CHANGELOG.md, and the installed portable VERSION.txt consistent for each delivered release.
- The single supported user launch path is exe/LinguaFloat.exe (changed by the user for v0.8.2). Update it in place after verification; avoid creating more directories called new, latest, final, or update2.
- Keep build output and recoverable backups separate from the supported launch directory. Identify backups by version and timestamp; never delete user files to simplify version management without authorization.
- Keep the version visible beside the app name, in the main window title and tray tooltip. Never claim an installed EXE shows a version until verified.
- For each release record changes, tests, known limitations, and whether the EXE, document runtime, or both changed. Verify installed code matches source, including runtime-only updates.
- Final delivery must clearly state version, main changes, verified scope, known limitations, and the one supported launch path.

See RELEASES.md for the baseline and release process.

# Bug-fix acceptance

- Final acceptance for document translation changes requires a fresh task in the candidate Windows LinguaFloat app, starting from the complete original and using a configured real translation API. Use a test document authorized for submission to that API; verify that live requests actually occurred, and inspect the generated bilingual PDF visually and by copying text at affected and known-good locations. Offline replay, mocked or recorded responses, and unit tests are supplementary; keep the separate offline gate and never submit its private corpus. If a live API or authorized test input is unavailable, record live acceptance as unverified.
- Trace the first incorrect stage on a real failing input before choosing a fix. For every change, test the failure it should correct, a similar case it must leave alone, and a previously working control. Use evidence from another input or format; never special-case a filename, page, or sentence.
- For document fixes, explicitly check whether the change could drop content, restore English, join unrelated regions, change scientific notation, or hide an error. Verify first-run and offline replay paths independently, including mixed success and stale intermediate data. Keep accepted text and report unresolved fragments rather than treating missing output as success.
- For caption layout, distinguish one wrapped caption from adjacent numbered captions, separate columns, panel labels, and table notes. Include long translations and scientific markup. Accept a fix only against the rendered and copied text of a full output document, including neighboring body and artwork; a successful page-only run is not full-document evidence. Record unverified formats as such.

# Local storage retention

- Scientific prose recovery: do not equate an HTTP success, missing red marker or a manually corrected paragraph with an automatic fix. From the original PDF, run a failed page and a held-out page with zero network retries. Record actual cache hits and inspect both panels and the copied target. Use `scripts/check_reviewed_paragraph.py CASE.json SAVED.pdf` for the source-bound witnesses (local cases: `D:/翻译测试资料/测试结果/20261125-第四批新论文盲扫/独立纠错验收/29.json` and `31.json`). Fixtures are acceptance inputs only, never translator input. A failed holdout stays failed in the ledger even when the unit tests pass.

- Every blind scan includes remediation. Record the untouched baseline, fix confirmed defects by mechanism, and recheck the final translation panel and copy text on affected and control cases. Keep a failed or regressed candidate out of the delivery column. Record unresolved items and why in the existing cumulative table; a detector change alone is not a content repair.

- For a re-typeset reading copy, check the actual saved translation-panel spans against the approved roles and point sizes with `scripts/check_reading_typography.py` (regression: `tests/test_reading_typography.py`). Treat the title, body, captions and genuine scientific scripts separately. Use one base size per comparable prose role; rewrap within the column rather than fitting each paragraph at its own size. Retain a same-zoom visual comparison and verify the prior reviewed text and untouched artwork.

- For all full-paper translation QA batches deliver one cumulative table, `D:/翻译测试资料/测试结果/翻译质量测试总表.md`. Register finalized runs there by source hash, including failed papers; link per-batch evidence from the table, not as separate user-facing deliverables. Exclude diagnostic fixtures and excerpt replays (`--diagnostic`). Never add historical paid usage twice or imply a clean scan is a translation sign-off.

- For batch PDF QA, use `scripts/pdf_blind_workflow.py` (see `docs/PDF质量复查.md`). Audit saved files offline; use `--rebuild` on affected cases when testing changed worker code. Compare the same originals using `--previous`. Review the final bilingual PDF, keep blocked cases in the sample, and do not equate a clean automated scan with scientific sign-off. This complements, not replaces, the frozen three-page gate below.

- PDF translation/layout changes: run `tests/test_pdf_sample_gate.py` and `tests/test_pdf_quality_corpus.py` as fast offline checks. The latter verifies that the detector still catches the frozen bad outputs; it is not a test of a newly rendered PDF. Before delivering a changed PDF worker, run `scripts/replay_quality_samples.py CORPUS NEW_OUTPUT` against the candidate and review its three `check.json` reports and rendered samples. Local corpus: `D:/翻译测试资料/测试结果/20261123-生物首轮`. Never upload these papers, silently replace the baseline, or count a skipped corpus / missing cache / outstanding review as a quality pass. The replay exits nonzero for unresolved cases. No real API is needed for this gate.

- After a verified portable update, keep one complete rollback package: the immediately preceding installed version, identified by its internal VERSION.txt and checked for its launcher and document runtime. Prune older generated build backups only after verification. Never prune the known-good rollback on failure.
- At the end of each test run, retain final deliverables and necessary evidence, then clean that run's disposable intermediates. Protect active runs, original manuscripts, real job outputs and their graphics-source material, credentials, and history. Keep final outputs outside disposable test directories.

# Repository and publication authorization

- The development repository astatineat2/linguafloat is private again at the owner's request on 2026-11-05. Keep it private unless the owner explicitly asks to open it in a subsequent instruction.
- v0.11.2, v0.12.0, v0.13.0 v0.14.0 v0.14.1 v0.15.0 v0.15.1 v0.15.2 and v0.15.3 are local-only deliveries. Do not push code, upload assets, create a GitHub release/tag, or update the public update metadata for this delivery. The public download repository and existing corresponding-source assets remain available.
- On 2026-11-12 the owner explicitly authorized synchronizing the current v0.17.0 source and preparing a draft in the existing release repository, including portable ZIP, installer and checksums. This supersedes the earlier push restriction for the current source snapshot, not historical standalone releases. Installer acceptance remains paused; do not resume it, publish the draft, change repository visibility or update stable-channel metadata without further authorization.
- Subsequently on 2026-11-12 the owner explicitly requested publication and unrestricted source visibility. Publish v0.17.0-build1 and open astatineat2/linguafloat; this supersedes draft-only and private-repository restrictions above. Installer acceptance stays paused and limitations must remain public. Preserve the old signed automatic-update channel because the existing updater cannot accept the confirmed build-suffixed tag; provide direct manual downloads for this release.
