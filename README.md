# AI 静默改数据 Diff 守卫

让 AI 帮你改表格、清洗数据、合并 CSV 之后，你怎么知道它**只改了你让它改的**？
它可能顺手把一列刷成常数、把 100 写成 1000、删掉几行、把日期格式全换了——而文件看起来"挺正常"。

Diff 守卫是一个纯本地 Python 工具（标准库、零依赖、无需联网、无需 API key）：
给它改前、改后两个 CSV/JSON，它按主键对齐，逐行逐字段比对，
识别 11 种典型的"静默改动模式"，生成 Markdown 审计报告，并用退出码告诉 CI 该不该拦。

## 与 git diff / 数据库审计的区别

| | git diff | 数据库审计日志 | Diff 守卫 |
|---|---|---|---|
| 对象 | 文本行 | 库内事务 | CSV / JSON 数据文件 |
| 行序变了 | 整片飘红 | 不涉及 | 按主键对齐，换序不误报（另单独报告"行序被打乱"） |
| 100 → 1000 | 和改个错别字一样普通 | 记一笔 UPDATE | 数值突变超阈值，高风险报警 |
| 整列刷成同一值 | 一堆行 diff，看不出规律 | 一堆 UPDATE | 直接点名"整列被替换为常数" |
| 前提 | 文件进了 git | 数据在数据库里且开了审计 | 两个文件即可，AI 改完顺手跑 |

它补的是中间那段空白：数据以文件形式在 AI、脚本、Excel 之间流转时，没有任何审计。

## 快速开始

```bash
# 基本用法（--key 指定主键列，强烈建议）
python3 diff_guard.py sample/before.csv sample/after.csv --key id

# 生成 Markdown 审计报告
python3 diff_guard.py 旧表.csv 新表.csv --key id --report 审计报告.md

# JSON 同样支持（顶层为对象数组）
python3 diff_guard.py sample/before.json sample/after.json --key id

# 机器可读输出 + 自定义突变阈值（变化超过 20% 算突变）
python3 diff_guard.py 旧表.csv 新表.csv --key id --threshold 0.2 --json

# CI 里用退出码拦截
python3 diff_guard.py before.csv after.csv --key id || echo "数据改动高风险，人工确认后再合并"
```

样例实跑输出（`sample/` 里埋了 11 种静默改动）：

```
Diff 守卫: sample/before.csv (12行) → sample/after.csv (10行)
行增删: +0 / -3；字段改动: 24 处
[high] 数值突变超阈值: 1 处数值相对变化超过阈值 50%……
[high] 整列被替换为常数: 列「status」新值 9/9 都是「active」，旧值有 3 种……
[high] 行数异常增减: 行数 12 → 10（-16.7%）……
[high] 空值率骤升: 列「rating」空值率 0% → 33%……
……（共 11 种模式触发，完整报告见 sample_output/审计报告样例.md）
结论: ⚠️ 高风险（退出码 1）
```

## 功能清单

- **格式**：CSV（UTF-8，含 BOM）、JSON 对象数组 `[{"id":1,...}, ...]`。
- **主键对齐**：`--key` 指定主键列后按主键配对，行序变化不误报；
  不指定则按行序对齐并明确警告。重复主键保留首行并报告，空主键行单列计数，不静默合并。
- **行增删 + 字段级 diff**：新增/删除的主键清单，每处字段改动的旧值→新值、相对变化。
- **11 种静默改动模式检测**（每种有明确判定方法）：
  1. 数值突变超阈值 — 相对变化 > `--threshold`（默认 50%）；旧值 0→非 0 也算。
  2. 整列被替换为常数 — 新列非空值 ≥95% 相同且旧列取值多样（唯一值占比 ≥30%）。
  3. 行数异常增减 — 行数变化 ≥ ±10%。
  4. 空值率骤升 — 某列空值率上升 ≥ 15 个百分点。
  5. 字段类型被改 — 粗粒度类型变化（数字→字符串、日期→文本等，CSV 按内容推断）。
  6. 数值精度被截断 — ≥2 处小数位削减且数值随之改变（如 88.456 → 88）。
  7. 重复行新增 — 新文件整行重复数多于旧文件。
  8. 列被删/疑似改名 — 删列报告；删+增且对齐行取值 ≥50% 相同判定疑似改名。
  9. 行序被打乱 — 共同主键 ≥30% 位置变化（medium）。
  10. 日期格式被改 — 仍可识别为日期但格式串变化，如 YYYY-MM-DD → DD/MM/YYYY（medium）。
  11. 主键完整性问题 — 新文件出现重复主键或空主键。
- **浮点容差**：`--tolerance`（默认 1e-9），`0.30000000000000004` 与 `0.3` 不算改动。
- **退出码**：`0` 无异常或仅小改动；`1` 发现超阈值/高风险模式；`2` 用法/文件错误。CI 可直接用。
- **审计报告**：`--report 报告.md` 生成 Markdown 报告（结论、警告、行增删、模式证据、字段改动表）。
- **机器可读**：`--json` 输出完整结构化结果，方便接脚本/流水线。

## 诚实边界

- **只能报告差异，不能判断改动是否"正确"**。100→1000 可能是 AI 写错，也可能是你让它改的；
  工具负责把可疑改动摆到你面前，接受与否由人决定。
- **主键假设**：对齐质量取决于主键是否稳定唯一。没有主键时按行序比对，
  行增删/排序会造成大面积错位误报（工具会警告）。主键本身被改的行会被看成"删一行+加一行"。
- **大文件性能上限**：全量载入内存、逐格比对。经验上 10 万行 × 20 列量级秒级可用；
  百万行以上请先抽样或分片，本工具不是流式/分布式 diff 引擎。
- **类型推断是粗粒度**：CSV 里所有值本是字符串，类型靠内容猜测
  （`00123` 这类前导零编号会被看成数字）；日期只认常见分隔符格式，`20261229` 八位数字不认作日期，
  DD/MM 与 MM/DD 同形无法区分。
- **阈值是经验值**：行数 ±10%、空值率 +15pp、常数列 95% 等都是默认警戒线，
  正常业务波动也可能触发——它宁可多报让你确认，不替你放行。
- **不处理**：Excel .xlsx（二进制）、嵌套 JSON、跨文件多表关联、单元格公式。
  先另存为 CSV / 导出 JSON 数组再比。
- **报告截断**：Markdown 字段改动表最多列 200 处（完整清单在 `--json` 里）。

## 目录结构

```
diff-guard/
├── README.md                  # 本文件
├── diff_guard.py              # 工具本体（标准库，单文件）
├── sample/
│   ├── before.csv / after.csv     # 埋了 11 种静默改动的样例
│   └── before.json / after.json   # JSON 样例（类型被改、库存突变、删行、日期格式）
├── sample_output/
│   └── 审计报告样例.md         # 对 CSV 样例真跑生成的报告
├── tests/
│   └── test_diff_guard.py     # 22 个 unittest：各模式/退出码/容差/主键对齐
└── landing.html               # 单文件落地页（内联 CSS，无外部资源）
```

## 跑测试

```bash
python3 -m unittest discover -s tests -v
# Ran 22 tests ... OK
```

---

# diff-guard · Silent Data-Change Diff Guard (English)

After an AI edits your spreadsheet, cleans your data, or merges your CSVs, how do you know it **only changed what you asked**? It may have flattened a column to a constant, turned 100 into 1000, dropped rows, or reformatted every date — while the file still looks "fine".

Diff Guard is a purely local Python tool (standard library, zero dependencies, no network, no API key): give it the before/after CSV or JSON, it aligns rows by primary key, compares field by field, detects 11 typical "silent change" patterns, produces a Markdown audit report, and uses exit codes to tell CI whether to block.

## Versus git diff / database audit logs

| | git diff | DB audit log | Diff Guard |
|---|---|---|---|
| Target | text lines | in-database transactions | CSV / JSON data files |
| Rows reordered | everything lights up red | n/a | aligned by primary key, no false alarm (reordering reported separately) |
| 100 → 1000 | looks like a typo fix | one UPDATE row | numeric mutation over threshold, high-risk alert |
| Column flattened to one value | a pile of row diffs, no pattern | a pile of UPDATEs | calls out "column replaced by constant" directly |
| Prerequisite | file is in git | data in a DB with auditing on | just two files; run it right after the AI edit |

It fills the gap where data moves as files between AI, scripts, and Excel with no audit at all.

## Quick start

```bash
python3 diff_guard.py sample/before.csv sample/after.csv --key id
python3 diff_guard.py old.csv new.csv --key id --report audit.md
python3 diff_guard.py sample/before.json sample/after.json --key id
python3 diff_guard.py old.csv new.csv --key id --threshold 0.2 --json
python3 diff_guard.py before.csv after.csv --key id || echo "high-risk data change; confirm manually before merging"
```

The sample in `sample/` plants all 11 silent-change patterns; the run flags them and concludes high risk (exit code 1). Full sample report: `sample_output/审计报告样例.md`.

## Features

- **Formats**: CSV (UTF-8, BOM tolerated), JSON arrays of objects.
- **Primary-key alignment**: `--key` pairs rows by key so reordering doesn't false-alarm; without it, rows align by position with an explicit warning. Duplicate keys keep the first row and are reported; empty-key rows are counted separately, never silently merged.
- **Row add/remove + field-level diff**: added/removed key lists, old→new value and relative change per field.
- **11 silent-change patterns**, each with an explicit rule: numeric mutation over `--threshold` (default 50%; 0→non-zero counts); column replaced by a constant (≥95% same new value, diverse old values); row-count swing ≥±10%; null-rate jump ≥15pp; field type change; numeric precision truncation; new duplicate rows; column deleted / suspected rename (≥50% aligned values equal); row order shuffled (≥30% of shared keys moved, medium); date format changed (medium); primary-key integrity issues (duplicate/empty keys in the new file).
- **Float tolerance** `--tolerance` (default 1e-9): `0.30000000000000004` vs `0.3` is not a change.
- **Exit codes**: `0` clean or minor, `1` over-threshold/high-risk patterns, `2` usage/file error. CI-ready.
- **Audit report** via `--report file.md`; **machine-readable** output via `--json`.

## Honest limitations

- **It reports differences; it cannot judge whether a change is "correct."** 100→1000 may be the AI's mistake or your instruction. The tool surfaces suspicious changes; a human decides.
- **Primary-key assumption**: alignment quality depends on a stable, unique key. Without one, row inserts/deletes/sorts cause large misaligned false alarms (the tool warns). A row whose key itself changed looks like delete+add.
- **Large-file ceiling**: everything loads into memory and compares cell by cell. Roughly 100k rows × 20 columns is fine in seconds; beyond ~1M rows, sample or shard first. Not a streaming/distributed diff engine.
- **Coarse type inference**: CSV values are strings; types are guessed from content (leading-zero IDs like `00123` look numeric); dates only in common separator formats (`20261229` is not recognized; DD/MM vs MM/DD are indistinguishable).
- **Thresholds are rules of thumb** (row count ±10%, null rate +15pp, constant column 95%): normal business fluctuation can trigger them. It would rather over-report for your confirmation than wave changes through.
- **Not handled**: Excel .xlsx, nested JSON, multi-table joins, cell formulas. Save as CSV / export a JSON array first.
- **Report truncation**: the Markdown field-change table caps at 200 entries (full list in `--json`).

## Tests

```bash
python3 -m unittest discover -s tests -v
# Ran 22 tests ... OK
```
