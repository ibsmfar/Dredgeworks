"""Canonical package imports, historical aliases and recorded source paths."""

import ast
import importlib.util
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
ALIASES = {
    "core.pumpswap": "core.decoding.pumpswap",
    "core.reference_market": "core.prices.reference_market",
    "core.window_features": "core.ml.window_features",
    "core.barrier_labels": "core.ml.barrier_labels",
    "core.barrier_metrics": "core.ml.barrier_metrics",
    **{
        f"core.archive.{name}": f"core.readers.{name}"
        for name in (
            "hsp3",
            "spool_pages",
            "manifests",
            "day_reader",
            "source",
            "retained",
            "transactions",
        )
    },
}


class CoreLayoutTests(unittest.TestCase):
    def test_legacy_alias_identity_in_both_import_orders(self):
        script = f"""
import importlib, pickle, sys
sys.path.insert(0, {str(ROOT)!r})
for old, new in {ALIASES!r}.items():
    first, second = (new, old) if REVERSE else (old, new)
    a, b = importlib.import_module(first), importlib.import_module(second)
    assert a is b, (first, second)
assert pickle.loads(b'ccore.archive.source\\nSourcePage\\n.') is importlib.import_module('core.readers.source').SourcePage
assert pickle.loads(b'ccore.reference_market\\nCompletedCandle\\n.') is importlib.import_module('core.prices.reference_market').CompletedCandle
"""
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                subprocess.run(
                    [sys.executable, "-I", "-c", f"REVERSE={reverse!r}\n" + script],
                    check=True,
                    cwd="/tmp",
                )

    def test_legacy_reader_module_commands_still_work(self):
        for module in ("core.archive.source", "core.archive.day_reader"):
            script = (
                f"import sys, runpy; sys.path.insert(0, {str(ROOT)!r}); "
                f'sys.argv = [{module!r}, "--help"]; '
                f'runpy.run_module({module!r}, run_name="__main__")'
            )
            result = subprocess.run(
                [sys.executable, "-I", "-c", script],
                cwd="/tmp",
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertIn("--archive-root", result.stdout)

    def test_maintained_core_imports_and_source_paths_resolve(self):
        tracked = subprocess.check_output(
            ["git", "ls-files", "*.py"], cwd=ROOT, text=True
        ).splitlines()
        excluded = {
            "generated",
            "frozen",
            "evidence",
            "handoff",
            "snapshots",
            "workspace",
        }
        files = {
            ROOT / name
            for name in tracked
            if not any(
                part in excluded or part.startswith(".venv")
                for part in Path(name).parts
            )
        }
        files.update((ROOT / "core").rglob("*.py"))
        files.update((ROOT / "tests").glob("*.py"))
        files.update((ROOT / "docs/shared_components").glob("*.py"))
        checked = set()
        for file in files:
            if file.is_symlink():
                continue
            tree = ast.parse(file.read_text(), filename=str(file))
            for node in ast.walk(tree):
                modules = (
                    [node.module]
                    if isinstance(node, ast.ImportFrom) and node.module
                    else [item.name for item in node.names]
                    if isinstance(node, ast.Import)
                    else []
                )
                for module in modules:
                    if module.startswith("core."):
                        self.assertNotIn(module, ALIASES, (file, node.lineno, module))
                        if module not in checked:
                            self.assertIsNotNone(
                                importlib.util.find_spec(module), module
                            )
                            checked.add(module)
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    value = node.value
                    if (
                        value.startswith("core/")
                        and value.endswith(".py")
                        and "\n" not in value
                    ):
                        self.assertTrue(
                            (ROOT / value).is_file(), (file, node.lineno, value)
                        )
        self.assertGreater(len(checked), 10)


if __name__ == "__main__":
    unittest.main()
