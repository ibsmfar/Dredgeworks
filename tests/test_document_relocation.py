"""The cleanup checker honors explicit doc moves without relaxing file checks."""

import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "docs/cleanup_freeze/audit.py"
spec = importlib.util.spec_from_file_location("cleanup_doc_audit", SCRIPT)
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


class DocumentRelocationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.output = self.root / "docs/cleanup_freeze"
        self.output.mkdir(parents=True)
        self.target = self.root / "docs/REPORT.md"
        self.target.write_text("original report\n")
        self.sha = hashlib.sha256(self.target.read_bytes()).hexdigest()
        self.manifest = dict(
            repository_root=str(self.root),
            files=[dict(path="REPORT.md", sha256=self.sha, immutable=False)],
            symlinks=[],
            directory_holds=[],
        )
        self.relocations = dict(
            schema="documentation-relocations-v1",
            files=[
                dict(source="REPORT.md", destination="docs/REPORT.md", sha256=self.sha)
            ],
            directories=[],
            compatibility_links=[],
        )
        self.save()

    def save(self):
        (self.output / "manifest.json").write_text(json.dumps(self.manifest))
        (self.root / "docs/relocations.json").write_text(json.dumps(self.relocations))

    def check(self, strict=False):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            failed = audit.check(self.root, self.output, strict)
        return failed, json.loads(buffer.getvalue())

    def test_approved_move_passes_without_rebuilding_baseline(self):
        self.assertFalse(self.check()[0])
        self.assertFalse((self.root / "REPORT.md").exists())
        self.assertEqual(
            json.loads((self.output / "manifest.json").read_text()), self.manifest
        )

    def test_missing_or_edited_destination_is_rejected(self):
        self.target.write_text("changed")
        self.assertTrue(self.check()[0])
        self.target.unlink()
        self.assertTrue(self.check()[0])

    def test_external_destination_alias_is_rejected_without_reading_it(self):
        self.target.unlink()
        self.target.symlink_to("/never-open-this-external-target/REPORT.md")
        failed, result = self.check()
        self.assertTrue(failed)
        self.assertTrue(any("alias_or_external" in e for e in result["errors"]))

    def test_parent_traversal_in_move_record_is_rejected(self):
        self.relocations["files"][0]["source"] = "../REPORT.md"
        self.save()
        failed, result = self.check()
        self.assertTrue(failed)
        self.assertIn("invalid_document_relocations", result["errors"][0])

    def test_declared_link_edit_remains_visible_against_old_hash(self):
        self.target.write_text("same report, adjusted Markdown link\n")
        self.relocations["files"][0]["sha256"] = hashlib.sha256(
            self.target.read_bytes()
        ).hexdigest()
        self.save()
        failed, result = self.check()
        self.assertFalse(failed)
        self.assertEqual(result["content_changes"], ["REPORT.md"])
        self.assertTrue(self.check(strict=True)[0])

    def test_handoff_alias_and_immutable_contents_are_checked(self):
        source = "zeta/handoff"
        target = "docs/zeta/handoff"
        (self.root / target).mkdir(parents=True)
        dossier = self.root / target / "DOSSIER.txt"
        dossier.write_text("preserved dossier\n")
        digest = hashlib.sha256(dossier.read_bytes()).hexdigest()
        (self.root / "zeta").mkdir()
        alias = self.root / source
        alias.symlink_to("../docs/zeta/handoff", target_is_directory=True)
        self.manifest["files"].append(
            dict(path=source + "/DOSSIER.txt", sha256=digest, immutable=True)
        )
        self.manifest["directory_holds"].append(
            dict(path=source, present_at_baseline=True)
        )
        self.relocations["files"].append(
            dict(
                source=source + "/DOSSIER.txt",
                destination=target + "/DOSSIER.txt",
                sha256=digest,
            )
        )
        self.relocations["directories"] = [dict(source=source, destination=target)]
        self.relocations["compatibility_links"] = [
            dict(source=source, target="../docs/zeta/handoff", destination=target)
        ]
        self.save()
        self.assertFalse(self.check()[0])
        alias.unlink()
        alias.symlink_to("/never-open-this-external-target")
        self.assertTrue(self.check()[0])


if __name__ == "__main__":
    unittest.main()
