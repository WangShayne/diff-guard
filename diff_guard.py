#!/usr/bin/env python3
"""AI 静默改数据 Diff 守卫 — 纯本地、纯标准库。

检测 AI / 脚本静默改动 CSV / JSON 数据：改了哪些行/字段、
是否超阈值、有哪些高风险改动模式，并生成审计报告。

用法:
    python3 diff_guard.py 旧文件 新文件 [--key 主键列]
        [--threshold 数值突变比例] [--tolerance 浮点容差]
        [--report 报告.md] [--json]

退出码:
    0  无异常，或只有小改动（未触发高风险模式）
    1  发现超阈值数值突变 / 高风险静默改动模式（CI 可据此拦截）
    2  用法错误 / 文件错误（文件不存在、格式不支持、主键列不存在等）
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

# ---------------------------------------------------------------- 基础判定

_DATE_PATTERNS = [
    ("YYYY-MM-DD", re.compile(r"^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2})?)?$")),
    ("YYYY/MM/DD", re.compile(r"^\d{4}/\d{2}/\d{2}$")),
    ("DD/MM/YYYY", re.compile(r"^\d{2}/\d{2}/\d{4}$")),
    ("MM/DD/YYYY", re.compile(r"^\d{2}/\d{2}/\d{4}$")),  # 与上一条同形，仅作占位说明
    ("YYYY.MM.DD", re.compile(r"^\d{4}\.\d{2}\.\d{2}$")),
    ("YYYYMMDD", re.compile(r"^\d{8}$")),
    ("DD-MM-YYYY", re.compile(r"^\d{2}-\d{2}-\d{4}$")),
]
_INT_RE = re.compile(r"^[+-]?\d+$")
_FLOAT_RE = re.compile(r"^[+-]?(\d+\.\d*|\.\d+|\d+)([eE][+-]?\d+)?$")


def is_empty(v) -> bool:
    return v is None or (isinstance(v, str) and v.strip() == "")


def date_format(v):
    """返回日期格式名；不是日期样字符串返回 None。"""
    if not isinstance(v, str):
        return None
    s = v.strip()
    # 8 位纯数字太容易和普通整数混淆，只在含分隔符时认日期
    for name, pat in _DATE_PATTERNS:
        if name in ("YYYYMMDD", "MM/DD/YYYY"):
            continue
        if pat.match(s):
            # 简单合法性校验：月 1-12、日 1-31
            nums = [int(x) for x in re.findall(r"\d+", s)[:3]]
            if name.startswith("YYYY"):
                _, mo, d = nums
            else:
                d, mo, _ = nums
            if 1 <= mo <= 12 and 1 <= d <= 31:
                return name
    return None


def infer_type(v) -> str:
    """粗粒度类型：empty / bool / number / date / string / other。"""
    if is_empty(v):
        return "empty"
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, float)):
        return "number"
    if isinstance(v, str):
        s = v.strip()
        if s.lower() in ("true", "false"):
            return "bool"
        if date_format(s):
            return "date"
        if _FLOAT_RE.match(s):
            return "number"
        return "string"
    return "other"


def to_number(v):
    """能转成 float 返回 float，否则 None。bool 不算数字。"""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str) and _FLOAT_RE.match(v.strip()):
        try:
            return float(v.strip())
        except ValueError:
            return None
    return None


def decimal_places(v):
    """字符串/数字表示的小数位数；非数字返回 None。"""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return 0
    if isinstance(v, float):
        s = repr(v)
    elif isinstance(v, str) and _FLOAT_RE.match(v.strip()):
        s = v.strip()
    else:
        return None
    if "e" in s.lower():
        return None
    return len(s.split(".")[1]) if "." in s else 0


def values_equal(a, b, tolerance: float) -> bool:
    if is_empty(a) and is_empty(b):
        return True
    na, nb = to_number(a), to_number(b)
    if na is not None and nb is not None:
        return abs(na - nb) <= tolerance or abs(na - nb) <= tolerance * max(abs(na), abs(nb), 1.0)
    return str(a).strip() == str(b).strip()


def display(v) -> str:
    if is_empty(v):
        return "(空)"
    s = str(v)
    return s if len(s) <= 60 else s[:57] + "..."


# ---------------------------------------------------------------- 读取

class GuardError(Exception):
    """用法/文件错误 → 退出码 2。"""


def load_file(path: str):
    """返回 (rows: list[dict], columns: list[str])。"""
    p = Path(path)
    if not p.is_file():
        raise GuardError(f"文件不存在: {path}")
    suffix = p.suffix.lower()
    try:
        if suffix == ".csv":
            with p.open(newline="", encoding="utf-8-sig") as f:
                reader = csv.DictReader(f)
                if reader.fieldnames is None:
                    raise GuardError(f"CSV 没有表头: {path}")
                columns = [c for c in reader.fieldnames if c is not None]
                rows = []
                for raw in reader:
                    rows.append({c: (raw.get(c) if raw.get(c) is not None else "") for c in columns})
            return rows, columns
        if suffix == ".json":
            with p.open(encoding="utf-8-sig") as f:
                data = json.load(f)
            if not isinstance(data, list):
                raise GuardError(f"JSON 顶层必须是对象数组，如 [{{\"id\":1}}, ...]: {path}")
            rows, columns = [], []
            for i, item in enumerate(data):
                if not isinstance(item, dict):
                    raise GuardError(f"JSON 第 {i + 1} 项不是对象: {path}")
                row = {str(k): v for k, v in item.items()}
                for k in row:
                    if k not in columns:
                        columns.append(k)
                rows.append(row)
            return rows, columns
    except GuardError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, csv.Error) as e:
        raise GuardError(f"读取失败 {path}: {e}") from e
    raise GuardError(f"不支持的文件类型（仅 .csv / .json）: {path}")


# ---------------------------------------------------------------- 对齐

def align(old_rows, new_rows, key):
    """按主键对齐。返回 dict，含 pairs/added/removed/重复/缺失/警告。"""
    warnings = []
    if key is None:
        warnings.append("未指定 --key：按行序对齐。行增删/排序变化会造成大面积错位误报，"
                        "建议用 --key 指定主键列（如 id）。")
        n = min(len(old_rows), len(new_rows))
        pairs = [(str(i + 1), old_rows[i], new_rows[i]) for i in range(n)]
        removed = [str(i + 1) for i in range(n, len(old_rows))]
        added = [str(i + 1) for i in range(n, len(new_rows))]
        return {"pairs": pairs, "added": added, "removed": removed,
                "duplicate_keys_old": [], "duplicate_keys_new": [],
                "missing_key_old": 0, "missing_key_new": 0, "warnings": warnings}

    def index(rows, label):
        idx, dups, missing = {}, [], 0
        for r in rows:
            kv = r.get(key)
            if is_empty(kv):
                missing += 1
                continue
            ks = str(kv).strip()
            if ks in idx:
                dups.append(ks)
                continue  # 重复主键：保留首行，其余单列报告，不静默合并
            idx[ks] = r
        if dups:
            warnings.append(f"{label}存在重复主键 {sorted(set(dups))}（共 {len(dups)} 行重复），"
                            "对齐时保留首行，重复行未参与字段 diff。")
        if missing:
            warnings.append(f"{label}有 {missing} 行主键为空，未参与对齐。")
        return idx, sorted(set(dups)), missing

    old_idx, dup_old, miss_old = index(old_rows, "旧文件")
    new_idx, dup_new, miss_new = index(new_rows, "新文件")
    common = [k for k in old_idx if k in new_idx]  # 保持旧文件顺序
    pairs = [(k, old_idx[k], new_idx[k]) for k in common]
    removed = [k for k in old_idx if k not in new_idx]
    added = [k for k in new_idx if k not in old_idx]
    return {"pairs": pairs, "added": added, "removed": removed,
            "duplicate_keys_old": dup_old, "duplicate_keys_new": dup_new,
            "missing_key_old": miss_old, "missing_key_new": miss_new,
            "warnings": warnings,
            "old_key_order": list(old_idx), "new_key_order": list(new_idx)}


# ---------------------------------------------------------------- 模式检测
# 每种模式: {id, name, severity: high|medium, detail, evidence: [...]}

def _pattern(pid, name, severity, detail, evidence=None):
    return {"id": pid, "name": name, "severity": severity,
            "detail": detail, "evidence": (evidence or [])[:10]}


def detect_patterns(old_rows, new_rows, old_cols, new_cols, aligned,
                    key, threshold, field_changes):
    patterns = []
    pairs = aligned["pairs"]
    common_cols = [c for c in old_cols if c in new_cols]
    deleted_cols = [c for c in old_cols if c not in new_cols]
    added_cols = [c for c in new_cols if c not in old_cols]

    # 1) 数值突变超阈值：相对变化 > threshold（旧值 0 时新值非 0 也算）
    mutations = [c for c in field_changes if c.get("numeric_mutation")]
    if mutations:
        patterns.append(_pattern(
            "numeric_mutation", "数值突变超阈值", "high",
            f"{len(mutations)} 处数值相对变化超过阈值 {threshold:.0%}"
            "（AI 改表时最常见的静默事故：小数点移位、单位换算、把总数写进单行）。",
            [f"{key or '行'}={c['key']} 列 {c['column']}: {display(c['old'])} → {display(c['new'])}"
             for c in mutations]))

    # 2) 整列被替换为常数：新列非空值几乎全相同，旧列原本多样
    for col in common_cols:
        if col == key:
            continue
        old_vals = [str(o.get(col)).strip() for _, o, _ in pairs if not is_empty(o.get(col))]
        new_vals = [str(n.get(col)).strip() for _, _, n in pairs if not is_empty(n.get(col))]
        if len(new_vals) >= 3 and len(old_vals) >= 3:
            new_top, new_top_n = Counter(new_vals).most_common(1)[0]
            old_unique_ratio = len(set(old_vals)) / len(old_vals)
            if new_top_n / len(new_vals) >= 0.95 and old_unique_ratio >= 0.3 \
                    and len(set(new_vals)) < len(set(old_vals)):
                patterns.append(_pattern(
                    "constant_column", "整列被替换为常数", "high",
                    f"列「{col}」新值 {new_top_n}/{len(new_vals)} 都是「{new_top}」，"
                    f"旧值有 {len(set(old_vals))} 种——像是公式/填充把整列刷成了同一个值。",
                    [f"列 {col}: 旧 {len(set(old_vals))} 种取值 → 新 {len(set(new_vals))} 种"]))

    # 3) 行数异常增减：变化比例 >= 10%（且至少 1 行）
    if old_rows:
        ratio = (len(new_rows) - len(old_rows)) / len(old_rows)
        if abs(ratio) >= 0.10:
            patterns.append(_pattern(
                "row_count_anomaly", "行数异常增减", "high",
                f"行数 {len(old_rows)} → {len(new_rows)}（{ratio:+.1%}），"
                "超过 ±10% 警戒线——确认是正常增删还是被静默截断/去重。",
                [f"新增 {len(aligned['added'])} 行，删除 {len(aligned['removed'])} 行"]))

    # 4) 空值率骤升：某列空值率上升 >= 15 个百分点
    for col in common_cols:
        if not pairs:
            break
        old_null = sum(1 for _, o, _ in pairs if is_empty(o.get(col))) / len(pairs)
        new_null = sum(1 for _, _, n in pairs if is_empty(n.get(col))) / len(pairs)
        if new_null - old_null >= 0.15:
            patterns.append(_pattern(
                "null_rate_spike", "空值率骤升", "high",
                f"列「{col}」空值率 {old_null:.0%} → {new_null:.0%}"
                f"（+{new_null - old_null:.0%}）——像是没匹配上的行被整列置空。",
                [f"列 {col}: 对齐 {len(pairs)} 行中空值 "
                 f"{round(old_null * len(pairs))} → {round(new_null * len(pairs))}"]))

    # 5) 类型被改：对齐行中粗粒度类型变化（数字→字符串、日期→字符串等）
    type_changes = []
    for k, o, n in pairs:
        for col in common_cols:
            if col == key or is_empty(o.get(col)) or is_empty(n.get(col)):
                continue
            ot, nt = infer_type(o.get(col)), infer_type(n.get(col))
            if ot != nt and "empty" not in (ot, nt):
                type_changes.append((k, col, ot, nt, o.get(col), n.get(col)))
    if type_changes:
        patterns.append(_pattern(
            "type_change", "字段类型被改", "high",
            f"{len(type_changes)} 处类型变化（如数字变字符串、日期变文本），"
            "下游求和/排序/入库会在这里悄悄出错。",
            [f"{key or '行'}={k} 列 {c}: {ot}「{display(ov)}」→ {nt}「{display(nv)}」"
             for k, c, ot, nt, ov, nv in type_changes]))

    # 6) 精度截断：多行小数位被削减且数值随之改变（四舍五入/取整刷列）
    trunc = []
    for k, o, n in pairs:
        for col in common_cols:
            if col == key:
                continue
            od, nd = decimal_places(o.get(col)), decimal_places(n.get(col))
            on, nn = to_number(o.get(col)), to_number(n.get(col))
            if od is not None and nd is not None and on is not None and nn is not None \
                    and od - nd >= 1 and od >= 2 and abs(on - nn) > 1e-12:
                trunc.append((k, col, o.get(col), n.get(col)))
    if len(trunc) >= 2:
        patterns.append(_pattern(
            "precision_truncation", "数值精度被截断", "medium",
            f"{len(trunc)} 处小数位被削减且数值改变（如 88.456 → 88.5 / 88），"
            "金额/评分列被批量四舍五入时常见。",
            [f"{key or '行'}={k} 列 {c}: {display(ov)} → {display(nv)}"
             for k, c, ov, nv in trunc]))

    # 7) 重复行新增：新文件整行重复数多于旧文件
    def dup_count(rows, cols):
        sigs = Counter(tuple(str(r.get(c, "")).strip() for c in cols) for r in rows)
        return sum(v - 1 for v in sigs.values() if v > 1), [s for s, v in sigs.items() if v > 1]
    old_dup, _ = dup_count(old_rows, old_cols)
    new_dup, dup_sigs = dup_count(new_rows, new_cols)
    if new_dup > old_dup:
        patterns.append(_pattern(
            "duplicate_rows_added", "重复行新增", "high",
            f"整行重复：旧 {old_dup} 行 → 新 {new_dup} 行"
            "（含重复主键行）——拼接/合并时重复导入的典型痕迹。",
            [f"重复行示例: {dict(zip(new_cols, sig))}" for sig in dup_sigs[:3]]))

    # 8) 列被删 / 疑似改名：删列；删+增且对齐行取值重合率高 → 疑似改名
    if deleted_cols:
        renames = []
        for dc in deleted_cols:
            for ac in added_cols:
                both = [(str(o.get(dc)).strip(), str(n.get(ac)).strip())
                        for _, o, n in pairs
                        if not is_empty(o.get(dc)) and not is_empty(n.get(ac))]
                if both and sum(1 for a, b in both if a == b) / len(both) >= 0.5:
                    renames.append(f"「{dc}」→「{ac}」（对齐行取值 {sum(1 for a, b in both if a == b)}/{len(both)} 相同）")
        detail = f"删除列 {deleted_cols}，新增列 {added_cols}。"
        if renames:
            detail += " 疑似改名: " + "；".join(renames) + "——下游按列名取数的脚本会直接报错或取到空。"
        patterns.append(_pattern(
            "column_deleted_or_renamed", "列被删/疑似改名", "high", detail,
            [f"旧列 {old_cols}", f"新列 {new_cols}"]))

    # 9) 排序被打乱：共同主键在新旧文件中的相对顺序大面积变化
    if key and pairs:
        old_order = [k for k in aligned["old_key_order"] if k in set(aligned["new_key_order"])]
        new_order = [k for k in aligned["new_key_order"] if k in set(aligned["old_key_order"])]
        if len(old_order) >= 3 and old_order != new_order:
            moved = sum(1 for a, b in zip(old_order, new_order) if a != b)
            if moved / len(old_order) >= 0.3:
                patterns.append(_pattern(
                    "order_shuffled", "行序被打乱", "medium",
                    f"共同主键 {len(old_order)} 个中 {moved} 个位置变化"
                    "（按行序贴回 Excel / 与其他表逐行拼接时会全错位）。",
                    [f"旧序 {old_order[:10]}", f"新序 {new_order[:10]}"]))

    # 10) 日期格式被改：仍是日期，但格式串变了
    fmt_changes = []
    for k, o, n in pairs:
        for col in common_cols:
            of, nf = date_format(o.get(col)), date_format(n.get(col))
            if of and nf and of != nf:
                fmt_changes.append((k, col, of, nf, o.get(col), n.get(col)))
    if fmt_changes:
        patterns.append(_pattern(
            "date_format_change", "日期格式被改", "medium",
            f"{len(fmt_changes)} 处日期格式变化（如 YYYY-MM-DD → DD/MM/YYYY），"
            "日/月互换的日期会被下游解析成另一个月。",
            [f"{key or '行'}={k} 列 {c}: {of}「{display(ov)}」→ {nf}「{display(nv)}」"
             for k, c, of, nf, ov, nv in fmt_changes]))

    # 附加：重复/缺失主键本身也是高风险信号
    if aligned["duplicate_keys_new"] or aligned["missing_key_new"]:
        patterns.append(_pattern(
            "key_integrity", "主键完整性问题", "high",
            f"新文件重复主键 {aligned['duplicate_keys_new']}，"
            f"主键为空 {aligned['missing_key_new']} 行。",
            []))
    return patterns


# ---------------------------------------------------------------- 主比较

def compare(old_rows, new_rows, old_cols, new_cols, key=None,
            threshold=0.5, tolerance=1e-9):
    if key is not None:
        for label, cols in (("旧文件", old_cols), ("新文件", new_cols)):
            if key not in cols:
                raise GuardError(f"--key 列「{key}」不在{label}中（列: {cols}）")
    aligned = align(old_rows, new_rows, key)
    common_cols = [c for c in old_cols if c in new_cols]

    field_changes = []
    for k, o, n in aligned["pairs"]:
        for col in common_cols:
            if col == key:
                continue
            ov, nv = o.get(col), n.get(col)
            if values_equal(ov, nv, tolerance):
                continue
            on, nn = to_number(ov), to_number(nv)
            mutation, rel = False, None
            if on is not None and nn is not None:
                if on == 0:
                    mutation = nn != 0
                    rel = None
                else:
                    rel = abs(nn - on) / abs(on)
                    mutation = rel > threshold
            field_changes.append({
                "key": k, "column": col, "old": ov, "new": nv,
                "old_type": infer_type(ov), "new_type": infer_type(nv),
                "relative_change": rel, "numeric_mutation": mutation,
            })

    patterns = detect_patterns(old_rows, new_rows, old_cols, new_cols,
                               aligned, key, threshold, field_changes)
    high = [p for p in patterns if p["severity"] == "high"]
    return {
        "key": key, "threshold": threshold, "tolerance": tolerance,
        "old_rows": len(old_rows), "new_rows": len(new_rows),
        "old_columns": old_cols, "new_columns": new_cols,
        "added_keys": aligned["added"], "removed_keys": aligned["removed"],
        "duplicate_keys_old": aligned["duplicate_keys_old"],
        "duplicate_keys_new": aligned["duplicate_keys_new"],
        "missing_key_old": aligned["missing_key_old"],
        "missing_key_new": aligned["missing_key_new"],
        "warnings": aligned["warnings"],
        "field_changes": field_changes,
        "patterns": patterns,
        "verdict": "high_risk" if high else ("changed" if field_changes
                                             or aligned["added"] or aligned["removed"]
                                             else "clean"),
        "exit_code": 1 if high else 0,
    }


# ---------------------------------------------------------------- 报告

def render_report(result, old_path, new_path) -> str:
    r = result
    verdict_cn = {"high_risk": "⚠️ 高风险：发现超阈值/静默改动模式",
                  "changed": "有改动，但未触发高风险模式",
                  "clean": "✅ 无差异"}[r["verdict"]]
    lines = [
        "# Diff 守卫审计报告", "",
        f"- 旧文件：`{old_path}`（{r['old_rows']} 行，列 {r['old_columns']}）",
        f"- 新文件：`{new_path}`（{r['new_rows']} 行，列 {r['new_columns']}）",
        f"- 主键：{r['key'] or '（未指定，按行序对齐）'}；数值突变阈值：{r['threshold']:.0%}；"
        f"浮点容差：{r['tolerance']:g}",
        f"- 结论：**{verdict_cn}**（退出码 {r['exit_code']}）", "",
    ]
    if r["warnings"]:
        lines += ["## 警告", ""] + [f"- {w}" for w in r["warnings"]] + [""]
    lines += ["## 行增删", "",
              f"- 新增 {len(r['added_keys'])} 行：{r['added_keys'][:20]}",
              f"- 删除 {len(r['removed_keys'])} 行：{r['removed_keys'][:20]}", ""]
    lines += [f"## 静默改动模式（{len(r['patterns'])} 种触发）", ""]
    if not r["patterns"]:
        lines += ["未触发任何已知静默改动模式。", ""]
    for p in r["patterns"]:
        lines.append(f"### [{p['severity']}] {p['name']}（{p['id']}）")
        lines.append("")
        lines.append(p["detail"])
        lines.append("")
        lines += [f"- 证据：{e}" for e in p["evidence"]]
        lines.append("")
    lines += [f"## 字段级改动（{len(r['field_changes'])} 处）", ""]
    if r["field_changes"]:
        lines += ["| 主键/行 | 列 | 旧值 | 新值 | 相对变化 | 突变 |",
                  "|---|---|---|---|---|---|"]
        for c in r["field_changes"][:200]:
            rel = "—" if c["relative_change"] is None else f"{c['relative_change']:+.1%}"
            lines.append(f"| {c['key']} | {c['column']} | {display(c['old'])} | "
                         f"{display(c['new'])} | {rel} | {'⚠️' if c['numeric_mutation'] else ''} |")
        if len(r["field_changes"]) > 200:
            lines.append(f"\n（仅列前 200 处，共 {len(r['field_changes'])} 处；完整清单见 --json 输出）")
        lines.append("")
    else:
        lines += ["无字段级改动。", ""]
    lines += ["---",
              "本报告只报告「改了什么」，不判断改动是否正确；是否接受改动请人工确认。",
              "日更三作 ThreeADay · 日更三个 AI 项目，成败都公开", ""]
    return "\n".join(lines)


def render_summary(result, old_path, new_path) -> str:
    r = result
    out = [f"Diff 守卫: {old_path} ({r['old_rows']}行) → {new_path} ({r['new_rows']}行)",
           f"行增删: +{len(r['added_keys'])} / -{len(r['removed_keys'])}；"
           f"字段改动: {len(r['field_changes'])} 处"]
    out += [f"警告: {w}" for w in r["warnings"]]
    for p in r["patterns"]:
        out.append(f"[{p['severity']}] {p['name']}: {p['detail']}")
    verdict = {"high_risk": "结论: ⚠️ 高风险（退出码 1）",
               "changed": "结论: 有改动，未触发高风险模式（退出码 0）",
               "clean": "结论: ✅ 无差异（退出码 0）"}[r["verdict"]]
    out.append(verdict)
    return "\n".join(out)


# ---------------------------------------------------------------- CLI

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="diff_guard.py",
        description="AI 静默改数据 Diff 守卫：检测 CSV/JSON 被 AI/脚本静默改动了什么。")
    parser.add_argument("old", help="旧文件（.csv / .json 对象数组）")
    parser.add_argument("new", help="新文件（.csv / .json 对象数组）")
    parser.add_argument("--key", default=None, help="主键列名，如 id；不指定则按行序对齐并警告")
    parser.add_argument("--threshold", type=float, default=0.5,
                        help="数值突变相对变化阈值，默认 0.5（即变化超过 50%% 算突变）")
    parser.add_argument("--tolerance", type=float, default=1e-9,
                        help="浮点容差，默认 1e-9")
    parser.add_argument("--report", default=None, help="把 Markdown 审计报告写到该路径")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出机器可读结果")
    args = parser.parse_args(argv)

    if args.threshold < 0 or args.tolerance < 0:
        parser.error("--threshold / --tolerance 不能为负数")  # argparse 以退出码 2 结束
    try:
        old_rows, old_cols = load_file(args.old)
        new_rows, new_cols = load_file(args.new)
        result = compare(old_rows, new_rows, old_cols, new_cols,
                         key=args.key, threshold=args.threshold,
                         tolerance=args.tolerance)
        if args.report:
            Path(args.report).parent.mkdir(parents=True, exist_ok=True)
            Path(args.report).write_text(
                render_report(result, args.old, args.new), encoding="utf-8")
    except GuardError as e:
        print(f"错误: {e}", file=sys.stderr)
        return 2
    except OSError as e:
        print(f"错误: {e}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    else:
        print(render_summary(result, args.old, args.new))
        if args.report:
            print(f"审计报告已写入: {args.report}")
    return result["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
