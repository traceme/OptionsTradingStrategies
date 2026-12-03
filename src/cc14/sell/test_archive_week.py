"""Offline archive regression tests; every mutation is confined to temporary files."""
from contextlib import redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("archive_week", Path(__file__).with_name("archive_week.py"))
archive_week = importlib.util.module_from_spec(spec)
spec.loader.exec_module(archive_week)


class ArchiveTests(unittest.TestCase):
    def test_create_roundtrip_refuses_overwrite_and_detects_changes(self):
        asof = "2026-11-06"  # Generic archive, without registered report fixtures.
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "project"
            files = {
                "research/cc14/sell/data/run_manifest.json": json.dumps({"params": {"asof": asof}}),
                "research/cc14/sell/options/run_manifest.json": json.dumps({"params": {"asof": asof}}),
                "research/cc14/sell/valuation/composite.csv": "ticker,value\nTEST,1\n",
                "research/CC14_SELL_PLAN.md": "test plan\n",
                "data/cc14/valuation/snapshot.csv": "ticker,price\nTEST,1\n",
                "data/cc14/trading_calendar.csv": "date\n2026-11-20\n",
                f"data/cc14/refresh/{asof}/positions.csv": "ticker,shares\nTEST,100\n",
                f"data/cc14/chains/{asof}/TEST.parquet": "test fixture, not parsed",
                "src/example.py": "pass\n",
            }
            for rel, text in files.items():
                path = root / rel
                if not path.parent.exists():
                    path.parent.mkdir(parents=True)
                path.write_text(text)
            parent = root / archive_week.SELL / "archive"
            self.assertFalse(parent.exists())
            parent.mkdir()
            with redirect_stdout(io.StringIO()):
                archive = archive_week.create(root, asof)
            obj = archive_week.validate(archive, asof)
            self.assertEqual(set(obj["files"]), set(files))
            self.assertEqual((archive / "valuation/snapshot.csv").read_bytes(),
                             (root / "data/cc14/valuation/snapshot.csv").read_bytes())
            before = archive_week.sha(archive / archive_week.INDEX)
            with self.assertRaises(FileExistsError):
                archive_week.create(root, asof)
            self.assertEqual(before, archive_week.sha(archive / archive_week.INDEX))
            with self.assertRaises(ValueError):
                archive_week.validate(archive, "2026-11-13")
            target = archive / "fundamental_inputs/snapshot.csv"
            original = target.read_bytes()
            target.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                archive_week.validate(archive, asof)
            target.write_bytes(original)
            extra = archive / "unexpected.csv"
            extra.write_text("unexpected")
            with self.assertRaisesRegex(ValueError, "inventory mismatch"):
                archive_week.validate(archive, asof)
            extra.unlink()  # Temporary fixture only.
            target.unlink()
            with self.assertRaisesRegex(ValueError, "inventory mismatch"):
                archive_week.validate(archive, asof)

    def test_path_and_symlink_guards(self):
        root = Path("/temporary/project")
        for rel in ("/absolute", "../../outside", "data/../../outside"):
            with self.assertRaises(ValueError):
                archive_week.source_path(root, rel)
            with self.assertRaises(ValueError):
                archive_week.stored_path(root, rel)
        with self.assertRaises(ValueError):
            archive_week.source_path(root, archive_week.EXTERNAL + "../../outside")
        self.assertEqual(archive_week.source_path(root, archive_week.EXTERNAL + "source.txt"),
                         root.parent / "OptionsTradingStrategies-codex/source.txt")
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            (directory / "original").write_text("fixture")
            (directory / "linked").symlink_to(directory / "original")
            with self.assertRaisesRegex(ValueError, "symlink"):
                list(archive_week.regular_files(directory))

    def test_manifest_closure_preserves_baselines_without_following_old_current_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "project"
            def put(rel, obj):
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(obj))
                return archive_week.sha(path)
            raw = "data/raw/evidence.json"
            raw_sha = put(raw, {"evidence": 1})
            code = "src/verify.py"
            code_sha = put(code, {"code": 1})
            prior = str(archive_week.SELL / "archive/2026-11-13/options/run_manifest.json")
            prior_sha = put(prior, {"inputs": {"data/missing_old_current.csv": "0" * 64}})
            baseline = str(archive_week.REVIEW / "manifest.json")
            baseline_sha = put(baseline, {"sha256": {"src/drifted_old_current.py": "0" * 64}})
            nested = "research/active/run_manifest.json"
            nested_sha = put(nested, {"inputs": {raw: raw_sha, prior: prior_sha},
                                    "code": {code: code_sha}})
            seed = "research/report/manifest.json"
            put(seed, {"inputs_sha256": {nested: nested_sha},
                       "preserved_baseline_sha256": {baseline: baseline_sha},
                       "outputs_sha256": {raw: raw_sha},
                       "provenance": {"copy.json": {"source": raw, "sha256": raw_sha}}})
            refs = archive_week.manifest_references(root, [Path(seed)])
            self.assertEqual(set(refs), {seed, nested, raw, code, prior, baseline})
            (root / raw).write_text("changed")
            with self.assertRaisesRegex(ValueError, "already drifted"):
                archive_week.manifest_references(root, [Path(seed)])

    def test_manifest_closure_refuses_private_config_before_reading(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            seed = Path("research/manifest.json")
            (root / seed).parent.mkdir()
            (root / seed).write_text(json.dumps({"inputs": {"config/sec_contact.local": "0" * 64}}))
            with self.assertRaisesRegex(ValueError, "Out-of-scope"):
                archive_week.manifest_references(root, [seed])

    def test_historical_replay_ignores_current_files_and_environment(self):
        self.check_sealed_replay(archive_week.HISTORICAL_ASOF, archive_week.CHECKS)

    def test_weekly_replay_ignores_current_files_and_environment(self):
        asof = archive_week.WEEKLY_ASOF
        if not (ROOT / archive_week.SELL / "archive" / asof).exists():
            self.skipTest("Run create --asof 2026-11-20 before the sealed integration test")
        self.check_sealed_replay(asof, archive_week.WEEKLY_CHECKS)

    def check_sealed_replay(self, asof, checks):
        """Real sealed checks, with missing/poisoned current inputs and code."""
        source = ROOT / archive_week.SELL / "archive" / asof
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "project"
            archive = root / archive_week.SELL / "archive" / asof
            self.assertFalse(archive.exists())
            shutil.copytree(source, archive)
            if asof == archive_week.WEEKLY_ASOF:
                obj = archive_week.validate(archive, asof)
                required = {str(p) for p in archive_week.WEEKLY_MANIFESTS}
                required.update({"research/cc14/sell/ACTION_CARD.md",
                    "research/cc14/sell/cards/cards_2026-11-20-final.png",
                    "research/cc14/sell/cards/cards_2026-11-20-r2.png",
                    "data/cc14/refresh/2026-11-20/raw/sec/filings/NVDA_000104581026000088_q3fy27pr.htm",
                    "data/cc14/valuation/raw/sec/snap/2026-11-13/INTC_companyfacts.json"})
                self.assertTrue(required <= set(obj["files"]))
                self.assertFalse(any(p.startswith("config/") for p in obj["files"]))
            for rel in ("data/cc14/valuation/snapshot.csv",
                        "research/cc14/sell/options/surface_INTC.csv",
                        "research/cc14/sell/user_band/user_band.csv",
                        "research/cc14/sell/ACTION_CARD.md",
                        "research/cc14/sell/cards/cards_2026-11-20-final.png",
                        "research/valuation/six_weekly_2026-11-20/manifest.json",
                        "src/valuation/six_weekly/verify.py",
                        "src/valuation/reassessment/verify.py",
                        "src/cc14/sell/verify_weekly_card.py",
                        "src/cc14/sell/verify_reassessed_card.py",
                        "src/cc14/sell/data.py", "src/cc14/sell/plan.py"):
                path = root / rel
                if not path.parent.exists():
                    path.parent.mkdir(parents=True)
                path.write_text("poisoned current week; must never be read\n")
            before = {str(p.relative_to(root)): (p.stat().st_mtime_ns, archive_week.sha(p))
                      for p in root.rglob("*") if p.is_file()}
            output = io.StringIO()
            with patch.dict(os.environ, CC14_SELL_ASOF="2026-11-27"), redirect_stdout(output):
                rc = archive_week.verify(root, asof)
            self.assertEqual(rc, 0, output.getvalue())
            for name in checks:
                self.assertIn(f"{name}: rc=0", output.getvalue())
            after = {str(p.relative_to(root)): (p.stat().st_mtime_ns, archive_week.sha(p))
                     for p in root.rglob("*") if p.is_file()}
            self.assertEqual(before, after, "Historical replay changed archive/current files")


if __name__ == "__main__":
    unittest.main(verbosity=2)
