#!/usr/bin/env python3
"""Check extracted reader definitions against the pinned pre-extraction commit.

AST comparison ignores source layout but retains constants, signatures, decorators,
and full function bodies. File/codec behavior is exercised by fixture tests.
No historical module is imported or executed; only Git source text is parsed.
"""
import ast
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]
import importlib.util
_spec = importlib.util.spec_from_file_location('_experiment_relocations', ROOT/'docs/experiments/verify_relocations.py')
_layout = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_layout)

migration = json.loads(Path(__file__).with_name('migration.json').read_text())
record = migration['archive_readers']
current = migration.get('current_layout', record)
BASE = record['baseline_commit']
checks = 0


def tree(path, *, baseline=False):
    text = (subprocess.check_output(['git', 'show', f'{BASE}:{path}'], cwd=ROOT, text=True)
            if baseline else (ROOT / path).read_text())
    return ast.parse(text)


def definitions(module):
    result = {}
    for node in module.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            result[node.name] = node
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    result[target.id] = node
    return result


def compare(old_path, new_path, names):
    global checks
    old, new = definitions(tree(old_path, baseline=True)), definitions(tree(new_path))
    for name in names.split():
        assert ast.dump(old[name], include_attributes=False) == ast.dump(new[name], include_attributes=False), (old_path, name)
        checks += 1


compare('ml_pipeline/sharded_spool_v3.py', 'core/readers/hsp3.py',
        'MAGIC PREFIX DIGEST_BYTES FORMAT_VERSION RESUME_INDEX_VERSION FULL_PAGE_VERSION SWAP_DECODER_PAGE_VERSION SUPPORTED_PAGE_VERSIONS decode_record')
compare('ml_pipeline/spool_enrichment_pages.py', 'core/readers/spool_pages.py',
        'DEFAULT_SPOOL SPOOL_VERSION COMPRESSION_STATE PageMeta safe_policy window_dir page_paths zstd_decompressor decode_page_bytes load_meta verify_spooled_page load_verified_spooled_page read_verified_spooled_page')
compare('ml_pipeline/archive_day_shard.py', 'core/readers/manifests.py',
        'ARCHIVE_MANIFEST_VERSION COPY_CHUNK_BYTES sha256_file archive_directory manifest_path validate_existing')
compare('ml_pipeline/legacy_completion_snapshot.py', 'core/readers/manifests.py', 'SNAPSHOT_VERSION load_snapshot')
compare('ml_pipeline/day_archive_reader.py', 'core/readers/day_reader.py', 'ArchivedPage iter_archived_pages main')
compare('ml_pipeline/archive_training_source.py', 'core/readers/source.py',
        'LEGACY_READ_WORKERS LEGACY_PREFETCH_PAGES CACHE_VERSION SourcePage LegacyPageRequest _legacy_requests _load_legacy_page _ordered_bounded_load _legacy_pages _small_file_sha256 _cached_legacy_pages iter_day_pages main')
compare('rl_trader/historical_materialize.py', 'core/readers/retained.py', 'RawTransactionReader')
compare('ml_pipeline/decode_enrichment_windows.py', 'core/readers/retained.py', 'transaction_signature')
compare('alpha/gru/archive.py', 'core/readers/transactions.py', 'ordered_transactions flush')

# The coin-page method became a dependency-injected standalone iterator. Normalize
# only the deliberate extraction substitutions, then compare its entire body.
old_class = definitions(tree('alpha/gru/archive.py', baseline=True))['CoinSource']
old_pages = next(n for n in old_class.body if isinstance(n, ast.FunctionDef) and n.name == 'pages')
text = ast.unparse(old_pages)
text = text.replace('def pages(self):', 'def normalized():')
text = text.replace('    s = helpers()\n', '')
for name in ('windows', 'locations', 'graduation'):
    text = text.replace('self.' + name, name)
text = text.replace('s.decode_record', 'decode_record')
text = text.replace('json.loads(s.zstandard.ZstdDecompressor().decompress(raw))', 'decode_payload(raw)')
normalized = ast.parse(text).body[0]
new_pages = definitions(tree('core/readers/transactions.py'))['iter_window_pages']
assert ast.dump(ast.Module(body=normalized.body, type_ignores=[])) == ast.dump(ast.Module(body=new_pages.body, type_ignores=[]))
checks += 1

# Retain the original baseline hashes; ensure the current migration record has
# not drifted from either the pinned Git source or the working implementation.
for item in current['modified_sources']:
    before = subprocess.check_output(['git', 'show', f"{BASE}:{item['path']}"], cwd=ROOT)
    assert hashlib.sha256(before).hexdigest() == item['before_sha256'], item['path']
    _layout.verify_source_hash(ROOT, item['path'], item['after_sha256'])
for path, digest in current['canonical_sources'].items():
    assert hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == digest, path
print(json.dumps({'status': 'passed', 'definitions_matched': checks, 'baseline_commit': BASE}))
