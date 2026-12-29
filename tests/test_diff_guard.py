#!/usr/bin/env python3
"""diff_guard 单元测试：python3 -m unittest discover -s tests -v"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import diff_guard as dg  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def rows(*dicts):
    cols = []
    for d in dicts:
        for k in d:
            if k not in cols:
                cols.append(k)
    return list(dicts), cols


def compare(old, new, **kw):
    orows, ocols = rows(*old)
    nrows, ncols = rows(*new)
    return dg.compare(orows, nrows, ocols, ncols, **kw)


def pattern_ids(result):
    return {p["id"] for p in result["patterns"]}


BASE = [{"id": str(i), "price": "10.00", "status": s, "score": f"{80 + i}.456",
         "note": f"n{i}", "updated_at": f"2026-12-{i:02d}"}
        for i, s in enumerate(["active", "pending", "inactive", "active",
                               "pending", "active", "inactive", "active",
                               "pending", "active"], start=1)]


class TestPatterns(unittest.TestCase):
    def test_numeric_mutation(self):
        new = [dict(r) for r in BASE]
        new[1]["price"] = "100.00"  # 10x
        r = compare(BASE, new, key="id")
        self.assertIn("numeric_mutation", pattern_ids(r))
        self.assertEqual(r["exit_code"], 1)

    def test_small_change_no_mutation(self):
        new = [dict(r) for r in BASE]
        new[0]["price"] = "11.00"  # +10% < 50% 阈值
        r = compare(BASE, new, key="id")
        self.assertNotIn("numeric_mutation", pattern_ids(r))
        self.assertEqual(r["exit_code"], 0)

    def test_constant_column(self):
        new = [dict(r, status="active") for r in BASE]
        self.assertIn("constant_column", pattern_ids(compare(BASE, new, key="id")))

    def test_row_count_anomaly(self):
        r = compare(BASE, BASE[:7], key="id")  # -30%
        self.assertIn("row_count_anomaly", pattern_ids(r))
        self.assertEqual(r["removed_keys"], ["8", "9", "10"])

    def test_null_rate_spike(self):
        new = [dict(r) for r in BASE]
        for r in new[:4]:
            r["score"] = ""
        self.assertIn("null_rate_spike", pattern_ids(compare(BASE, new, key="id")))

    def test_type_change(self):
        new = [dict(r) for r in BASE]
        new[0]["price"] = "十元"
        self.assertIn("type_change", pattern_ids(compare(BASE, new, key="id")))

    def test_precision_truncation(self):
        new = [dict(r, score=str(round(float(r["score"])))) for r in BASE]
        self.assertIn("precision_truncation", pattern_ids(compare(BASE, new, key="id")))

    def test_duplicate_rows_added(self):
        new = BASE + [dict(BASE[0])]
        r = compare(BASE, new, key="id")
        self.assertIn("duplicate_rows_added", pattern_ids(r))
        self.assertIn("key_integrity", pattern_ids(r))  # 重复主键同时报告

    def test_column_deleted_or_renamed(self):
        new = [{("remark" if k == "note" else k): v for k, v in r.items()} for r in BASE]
        r = compare(BASE, new, key="id")
        self.assertIn("column_deleted_or_renamed", pattern_ids(r))
        detail = [p for p in r["patterns"] if p["id"] == "column_deleted_or_renamed"][0]["detail"]
        self.assertIn("疑似改名", detail)

    def test_order_shuffled(self):
        new = list(reversed([dict(r) for r in BASE]))
        self.assertIn("order_shuffled", pattern_ids(compare(BASE, new, key="id")))

    def test_date_format_change(self):
        new = [dict(r, updated_at=f"{r['updated_at'][8:]}/12/2026") for r in BASE]
        self.assertIn("date_format_change", pattern_ids(compare(BASE, new, key="id")))


class TestAlignmentAndTolerance(unittest.TestCase):
    def test_key_alignment_ignores_order_for_field_diff(self):
        new = list(reversed([dict(r) for r in BASE]))
        r = compare(BASE, new, key="id")
        self.assertEqual(r["field_changes"], [])  # 只换序，字段无改动

    def test_no_key_warns_and_uses_row_order(self):
        r = compare(BASE, BASE, key=None)
        self.assertTrue(any("按行序" in w for w in r["warnings"]))
        self.assertEqual(r["verdict"], "clean")

    def test_float_tolerance(self):
        old = [{"id": "1", "v": "0.30000000000000004"}]
        new = [{"id": "1", "v": "0.3"}]
        r = compare(old, new, key="id", tolerance=1e-9)
        self.assertEqual(r["field_changes"], [])
        r2 = compare([{"id": "1", "v": "1.000"}], [{"id": "1", "v": "1.001"}],
                     key="id", tolerance=1e-9)
        self.assertEqual(len(r2["field_changes"]), 1)

    def test_duplicate_and_missing_key(self):
        new = [dict(BASE[0]), dict(BASE[0]), dict(BASE[1], id="")]
        r = compare(BASE[:2], new, key="id")
        self.assertEqual(r["duplicate_keys_new"], ["1"])
        self.assertEqual(r["missing_key_new"], 1)

    def test_missing_key_column_is_error(self):
        with self.assertRaises(dg.GuardError):
            compare(BASE, BASE, key="不存在的列")

    def test_identical_is_clean_exit0(self):
        r = compare(BASE, [dict(r) for r in BASE], key="id")
        self.assertEqual((r["verdict"], r["exit_code"]), ("clean", 0))


class TestCLI(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(ROOT / "diff_guard.py"), *args],
                              capture_output=True, text=True)

    def test_sample_csv_exit1_and_report(self):
        with tempfile.TemporaryDirectory() as td:
            report = Path(td) / "r.md"
            p = self.run_cli(str(ROOT / "sample/before.csv"),
                             str(ROOT / "sample/after.csv"),
                             "--key", "id", "--report", str(report))
            self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
            text = report.read_text(encoding="utf-8")
            for kw in ["数值突变", "整列被替换为常数", "空值率骤升", "字段级改动"]:
                self.assertIn(kw, text)

    def test_sample_json_and_json_output(self):
        p = self.run_cli(str(ROOT / "sample/before.json"),
                         str(ROOT / "sample/after.json"),
                         "--key", "id", "--json")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        data = json.loads(p.stdout)
        ids = {x["id"] for x in data["patterns"]}
        self.assertIn("type_change", ids)       # 49.5 → "495.00元"
        self.assertIn("numeric_mutation", ids)  # stock 300 → 30
        self.assertEqual(data["removed_keys"], ["4"])

    def test_missing_file_exit2(self):
        p = self.run_cli("nope.csv", str(ROOT / "sample/after.csv"))
        self.assertEqual(p.returncode, 2)

    def test_bad_key_exit2(self):
        p = self.run_cli(str(ROOT / "sample/before.csv"),
                         str(ROOT / "sample/after.csv"), "--key", "不存在")
        self.assertEqual(p.returncode, 2)

    def test_same_file_exit0(self):
        f = str(ROOT / "sample/before.csv")
        p = self.run_cli(f, f, "--key", "id")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
