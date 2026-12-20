---
name: linguafloat-pdf-qa
description: >-
  LinguaFloat PDF translation root-cause class-fix methodology and full-book
  automated QA gates. Activate whenever diagnosing PDF translation bugs,
  modifying document_* modules, running PDF quality verification, or preparing
  a LinguaFloat release.
---

# LinguaFloat PDF 同类根治与全本硬门禁规程

本 Skill 补充并严格服从仓库根目录 [AGENTS.md](../../../AGENTS.md) 的验收与发版纪律（以 `AGENTS.md` 为单一事实源，不覆写其中的冻结三页门禁、累计总表与真机实时 API 验收要求）。

---

## 一、核心原则：同类根治，严禁单篇打地鼠

1. **先在真实失败输入上追踪第一个出错阶段（First Incorrect Stage）**：
   - 禁止仅凭猜测或汇总文本下结论；动手改代码前必须先 dump 真实 IL / 内容流 / `validation-evidence` 或用最小 PyMuPDF 实机复现脚本确认根因。
2. **按根因家族批量根治，严禁按文件名/页码/单句硬编码**：
   遇到任何 PDF 故障，先归类到以下 7 大底层机制家族之一，修复必须覆盖整类版式：
   - **旋转页坐标家族**（所有 `/Rotate 90/180/270` 页面：双语并排贴图、`mark_pdf` 红框与标签坐标系、局部原文恢复与参考文献旋转守卫）。
   - **图表红线与白底遮挡家族**（所有紧邻 `graphic_regions` 的图注/表注：排版层按目标字体真实上下伸部留足障碍缓冲 + `apply_redactions` 前后框外译文字形零丢失不变量）。
   - **跨公式数字/小数边界家族**（所有公式前后被拆分的前导/尾随小数点，无论是否被 `<style>` 包裹：送译前锁死边界，禁止靠全局 `。→.` 掩盖错误）。
   - **科学数值与维度正则家族**（维度词 `1D–4D` 仅匹配大写 `D` 且使用 ASCII 边界，绝不误伤 `3d` 轨道/`1d` 天数；中文维度排除 `第|统` 等前缀）。
   - **参考文献分栏与多节家族**（右栏单条起头强证据切分；正文 + `Methods` 多段独立 `References` 各自独立截止，绝不吞掉中间 `Methods` 或末尾 `Acknowledgements`；升级 `policy` 版本防旧缓存混用）。
   - **目录拆分与孤立字形所有权家族**（先 dump IL 确认重复字形来源，按来源精准去重，严禁盲清无关 `page.pdf_character`）。
   - **安装包覆盖升级与运行契约家族**（`[InstallDelete]` 清理旧运行时残留 + `verify_babeldoc_contract()` + `accept_setup_update.py`）。
3. **三组对照测试缺一不可**：每项修复必须同时覆盖：
   - 失败用例（应修复）；
   - 相似但不可改动用例（防误伤，如 `3d 轨道`、`第一维度`、`统一维度`、公式编号 `(1)`）；
   - 已知正常对照组（防回归）。

---

## 二、禁止只看说明文件放行：5 项非循环全本硬门禁

**严禁仅阅读 `未翻译说明.txt` 或人工抽查 4–5 页就宣称验收通过。** 每次改动 `document_*` 模块后，必须对完整输出运行 [scripts/pdf_blind_audit.py](../../../scripts/pdf_blind_audit.py)（以及 `scripts/pdf_blind_workflow.py` / `scripts/replay_quality_samples.py`），逐页通过以下 5 项独立于应用自报结果的硬门禁：

1. **门禁 1 — 独立 PDF 大片未译门禁（反循环取证）**：
   - 不只检查 `未翻译问题.jsonl` / `uncertain_pages`，还必须直接扫描双语/译文 PDF 译文栏的成段未译英文（扣除已保护参考文献与图形区）；
   - 凡 `未翻译问题.jsonl` 中任意单块面积 `> 5%` 页面（或 `> 5` 行正文/图注），或出现 `uncertain_pages`，必须判为未通过（`fail`/`hold`），并强制读取 `validation-evidence` 原始输入输出 + 渲染该页 PNG 目检。
2. **门禁 2 — 静默丢字与白框遮挡门禁**：
   - 逐页检测宽空洞纯中文行（如英文/年份被 `apply_redactions` 静默删空），并对译文字形 bbox 抽检实际渲染墨迹，拦截“文字层还在但已被白框盖住”的静默缺陷。
3. **门禁 3 — 字形重叠门禁**：
   - 动态读取该任务的实际译文字体，逐页检测「译文字形 vs 原文字形」以及「同位双原文字形」强重叠（面积重合 `>= 45%`），拦截目录/标题叠字。
4. **门禁 4 — 旋转页完整门禁**：
   - 对原稿全部 `rotation != 0` 页面，检查双语左右两栏方向、宽高比、复制文字完整度（`panel-copy` 旋转页丢词升级为 `fail`）以及红框位置与可读性。
5. **门禁 5 — 多段参考文献双向门禁**：
   - 既查“是否漏跳过”（正文或 `Methods` 后的独立 `References` 被误译成中文），也反查“是否保护过头”（`Methods`、`Data availability`、`Acknowledgements` 等正文被误当成参考文献留成英文）。

---

## 三、发版前必过闭环

1. 离线三页冻结门禁：`scripts/replay_quality_samples.py` 通过（不替代实时 API 验收）。
2. 全量相关单元测试 + 新增三组对照单测 100% 通过。
3. 候选安装包构建后，必须通过 `accept_setup_update.py` 隔离升级验收、本地真机覆盖升级验证 `verify_babeldoc_contract()`，以及公网 `update_core.check_latest()` 推送验签检查。
4. 实机 API 未重跑验证的条目必须在交付说明中明确标注「未实测」，绝不虚报通过。
