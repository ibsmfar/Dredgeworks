"""Historical layout compatibility and adversarial freeze checks, offline."""

import ast
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "_experiment_audit", ROOT / "docs/cleanup_freeze/audit.py"
)
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


class ExperimentLayoutTests(unittest.TestCase):
    def test_root_lookups_through_both_canonical_and_compatibility_paths(self):
        record = json.loads((ROOT / "docs/experiments/relocations.json").read_text())
        count = 0
        for e in record["files"]:
            if not e["source"].endswith(".py"):
                continue
            depth = len(Path(e["destination"]).parts) - 1
            text = (ROOT / e["destination"]).read_text()
            for match in re.finditer(
                r"Path\(__file__\)\.resolve\(\)\.parents\[(\d+)\]", text
            ):
                if int(match[1]) != depth:
                    continue
                spellings = (
                    (e["source"], e["destination"])
                    if (ROOT / e["source"]).exists()
                    else (e["destination"],)
                )
                for spelling in spellings:
                    actual = eval(
                        match[0], {"Path": Path, "__file__": str(ROOT / spelling)}
                    )
                    self.assertEqual(actual, ROOT, (spelling, match[0]))
                count += 1
        self.assertGreater(count, 50)

    def test_old_modules_load_the_moved_implementations(self):
        script = f"""
import sys, importlib
from pathlib import Path
sys.path[:0]=[{str(ROOT)!r},{str(ROOT / "past_experiments")!r},{str(ROOT / "past_experiments/analysis")!r}]
for name, folder in [('alpha.gru.contract','alpha'),('ml_lab.build_candidate_dataset','ml_lab'),('rl_trader.config','rl_trader'),('killtrenches_analysis','analysis')]:
    m=importlib.import_module(name)
    assert Path(m.__file__).resolve().is_relative_to(Path({str(ROOT)!r})/'past_experiments'/folder),name
"""
        subprocess.run([sys.executable, "-I", "-c", script], check=True, cwd="/tmp")


class ExperimentFreezeTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.output = self.root / "docs/cleanup_freeze"
        self.output.mkdir(parents=True)
        (self.root / "docs/experiments").mkdir()
        self.target = self.root / "past_experiments/alpha/source.py"
        self.target.parent.mkdir(parents=True)
        self.target.write_text("original\n")
        (self.root / "alpha").symlink_to(
            "past_experiments/alpha", target_is_directory=True
        )
        self.digest = hashlib.sha256(self.target.read_bytes()).hexdigest()
        self.manifest = dict(
            repository_root=str(self.root),
            files=[dict(path="alpha/source.py", sha256=self.digest, immutable=True)],
            symlinks=[],
            directory_holds=[dict(path="alpha", present_at_baseline=True)],
        )
        self.record = dict(
            schema="experiment-relocations-v1",
            directories=[dict(source="alpha", destination="past_experiments/alpha")],
            files=[
                dict(
                    source="alpha/source.py",
                    destination="past_experiments/alpha/source.py",
                    before_sha256=self.digest,
                    after_sha256=self.digest,
                )
            ],
            symlinks=[],
        )
        self.save()

    def save(self):
        (self.output / "manifest.json").write_text(json.dumps(self.manifest))
        (self.root / "docs/experiments/relocations.json").write_text(
            json.dumps(self.record)
        )

    def check(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            failed = audit.check(self.root, self.output)
        return failed, json.loads(out.getvalue())

    def test_reviewed_move_preserves_original_immutable_baseline(self):
        self.assertFalse(self.check()[0])
        self.assertEqual(
            json.loads((self.output / "manifest.json").read_text()), self.manifest
        )

    def test_missing_or_external_file_is_rejected(self):
        self.target.unlink()
        self.assertTrue(self.check()[0])
        self.target.symlink_to("/never-open-this-external-source")
        self.assertTrue(self.check()[0])

    def test_changed_content_cannot_hide_behind_a_move(self):
        self.target.write_text("changed\n")
        self.assertTrue(self.check()[0])
        self.record["files"][0]["after_sha256"] = hashlib.sha256(
            self.target.read_bytes()
        ).hexdigest()
        self.save()
        # Even an updated move record cannot rewrite an original immutable hash.
        failed, result = self.check()
        self.assertTrue(failed)
        self.assertIn("content_changed: alpha/source.py", result["errors"])

    def test_external_root_alias_is_rejected(self):
        (self.root / "alpha").unlink()
        (self.root / "alpha").symlink_to("/never-open-this-external-root")
        self.assertTrue(self.check()[0])

    def test_traversal_in_move_record_is_rejected(self):
        self.record["files"][0]["destination"] = (
            "past_experiments/alpha/../../outside.py"
        )
        self.save()
        self.assertTrue(self.check()[0])

    def test_nested_alias_retarget_is_explicit_and_checked(self):
        (self.root / "zeta").mkdir()
        nested = self.target.parent / "zeta"
        nested.symlink_to("../../zeta", target_is_directory=True)
        self.manifest["symlinks"] = [dict(path="alpha/zeta", target="../zeta")]
        self.record["symlinks"] = [
            dict(
                source="alpha/zeta",
                destination="past_experiments/alpha/zeta",
                before_target="../zeta",
                after_target="../../zeta",
                resolved_destination="zeta",
            )
        ]
        self.save()
        self.assertFalse(self.check()[0])
        nested.unlink()
        nested.symlink_to("../../wrong")
        self.assertTrue(self.check()[0])

    def test_only_recorded_checkout_root_change_is_accepted(self):
        self.manifest["repository_root"] = "/old/checkout"
        self.save()
        self.assertTrue(self.check()[0])
        self.record["repository_relocation"] = dict(
            source="/old/checkout", destination=str(self.root)
        )
        self.save()
        self.assertFalse(self.check()[0])
        self.record["repository_relocation"]["destination"] = "/different/checkout"
        self.save()
        self.assertTrue(self.check()[0])


if __name__ == "__main__":
    unittest.main()
