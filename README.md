# diff-guard · Silent Data-Change Diff Guard

English | [简体中文](README.zh-CN.md)

**After an AI edits your spreadsheet or cleans your data, one command shows what it changed "on the side" — a column flattened to a constant, 100 turned into 1000, rows quietly dropped, every date reformatted — for anyone who hands CSV/JSON to an AI or a script.**

![Python](https://img.shields.io/badge/Python-3-blue) ![Dependencies](https://img.shields.io/badge/dependencies-zero-brightgreen) ![Tests](https://img.shields.io/badge/tests-22%20passing-brightgreen) ![CI](https://img.shields.io/badge/CI-exit%20codes-orange)

![diff-guard overview](docs/overview.png)

A purely local Python tool (standard library, zero dependencies, no network, no API key): give it the before/after CSV or JSON, it aligns rows by primary key, compares field by field, detects 11 typical "silent change" patterns, produces a Markdown audit report, and uses exit codes to tell CI whether to block.

## What it does

- **Primary-key alignment**: `--key` pairs rows by key so reordering doesn't false-alarm (reordering is reported separately); without it, rows align by position with an explicit warning. Duplicate keys keep the first row and are reported; empty-key rows are counted separately, never silently merged.
- **Row add/remove + field-level diff**: added/removed key lists, old→new value and relative change per field.
- **11 silent-change patterns**: numeric mutation, column flattened to a constant, row-count swing, null-rate jump, type change, precision truncation, new duplicate rows, column deleted / suspected rename, row order shuffled, date format changed, primary-key integrity issues — each with an explicit rule (see Features).
- **Audit report + machine-readable output**: `--report file.md` for Markdown, `--json` for structured results.
- **CI exit codes**: `0` clean or minor, `1` high risk, `2` usage/file error.

**Example scenario**: you ask an AI to clean a price table and the returned file "looks fine" → run `diff_guard.py old.csv new.csv --key id` → it finds the `status` column flattened to `active`, 3 rows deleted, and a price changed by over 50% — high risk, exit code 1, so you block it before merging instead of discovering bad data in production.

```mermaid
flowchart LR
    A["Before / After<br/>CSV · JSON"] --> B["Align by key"]
    B --> C["Field-level diff"]
    C --> D["11 pattern checks"]
    D --> E["Report + exit code<br/>high risk = exit 1, CI blocks"]
```

## Versus git diff / database audit logs

| | git diff | DB audit log | Diff Guard |
|---|---|---|---|
| Target | text lines | in-database transactions | CSV / JSON data files |
| Rows reordered | everything lights up red | n/a | aligned by primary key, no false alarm (reordering reported separately) |
| 100 → 1000 | looks like a typo fix | one UPDATE row | numeric mutation over threshold, high-risk alert |
| Column flattened to one value | a pile of row diffs, no pattern | a pile of UPDATEs | calls out "column replaced by constant" directly |
| Prerequisite | file is in git | data in a DB with auditing on | just two files; run it right after the AI edit |

It fills the gap where data moves as files between AI, scripts, and Excel with no audit at all.

## Real sample output

Running `python3 diff_guard.py sample/before.csv sample/after.csv --key id` — the sample plants all 11 patterns (12 rows → 10 rows, 24 field changes), concludes high risk, and exits 1. Excerpt (full output in the Chinese section above; full Markdown report in `sample_output/审计报告样例.md`):

```text
Diff 守卫: sample/before.csv (12行) → sample/after.csv (10行)
行增删: +0 / -3；字段改动: 24 处
[high] 整列被替换为常数: 列「status」新值 9/9 都是「active」，旧值有 3 种……
结论: ⚠️ 高风险（退出码 1）
```

## Quick start

Python 3, no third-party dependencies.

```bash
python3 diff_guard.py sample/before.csv sample/after.csv --key id
python3 diff_guard.py old.csv new.csv --key id --report audit.md
python3 diff_guard.py sample/before.json sample/after.json --key id
python3 diff_guard.py old.csv new.csv --key id --threshold 0.2 --json
python3 diff_guard.py before.csv after.csv --key id || echo "high-risk data change; confirm manually before merging"
python3 -m unittest discover -s tests -v
```

## Features

| Feature | Description |
|---|---|
| Formats | CSV (UTF-8, BOM tolerated), JSON arrays of objects |
| Primary-key alignment | `--key` pairs rows by key; positional fallback with warning; duplicate/empty keys reported, never silently merged |
| Row + field diff | Added/removed keys; old→new and relative change per field |
| Float tolerance | `--tolerance` (default 1e-9): `0.30000000000000004` vs `0.3` is not a change |
| Audit report | `--report file.md` (conclusion, warnings, row changes, pattern evidence, field-change table) |
| Machine-readable | `--json` full structured result |

The 11 patterns, each with an explicit rule: numeric mutation over `--threshold` (default 50%; 0→non-zero counts); column replaced by a constant (≥95% same new value, diverse old values); row-count swing ≥±10%; null-rate jump ≥15pp; field type change; numeric precision truncation; new duplicate rows; column deleted / suspected rename (≥50% aligned values equal); row order shuffled (≥30% of shared keys moved, medium); date format changed (medium); primary-key integrity issues (duplicate/empty keys in the new file).

## Output and exit codes

| Case | Output | Exit code |
|---|---|---|
| Clean or minor changes | Change summary + conclusion | `0` |
| Over-threshold / high-risk patterns | Per-pattern evidence + high-risk conclusion | `1` (CI can block) |
| Usage / file error | Error message | `2` |
| `--json` / `--report` | Structured result / Markdown report | By risk, as above |

## Layout

```
diff-guard/
├── README.md
├── diff_guard.py              # the tool (standard library, single file)
├── docs/overview.png          # overview diagram
├── sample/                    # before/after CSV + JSON with planted patterns
├── sample_output/             # sample audit report from a real run
├── tests/test_diff_guard.py   # 22 unittests
└── landing.html
```

## Tests

```bash
python3 -m unittest discover -s tests -v
# Ran 22 tests ... OK
```

## Honest limitations

- **It reports differences; it cannot judge whether a change is "correct."** 100→1000 may be the AI's mistake or your instruction. The tool surfaces suspicious changes; a human decides.
- **Primary-key assumption**: alignment quality depends on a stable, unique key. Without one, row inserts/deletes/sorts cause large misaligned false alarms (the tool warns). A row whose key itself changed looks like delete+add.
- **Large-file ceiling**: everything loads into memory and compares cell by cell. Roughly 100k rows × 20 columns is fine in seconds; beyond ~1M rows, sample or shard first. Not a streaming/distributed diff engine.
- **Coarse type inference**: CSV values are strings; types are guessed from content (leading-zero IDs like `00123` look numeric); dates only in common separator formats (`20261229` is not recognized; DD/MM vs MM/DD are indistinguishable).
- **Thresholds are rules of thumb** (row count ±10%, null rate +15pp, constant column 95%): normal business fluctuation can trigger them. It would rather over-report for your confirmation than wave changes through.
- **Not handled**: Excel .xlsx, nested JSON, multi-table joins, cell formulas. Save as CSV / export a JSON array first.
- **Report truncation**: the Markdown field-change table caps at 200 entries (full list in `--json`).
