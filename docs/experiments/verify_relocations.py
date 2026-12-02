#!/usr/bin/env python3
"""Verify experiment moves against pinned Git, without executing experiments."""
import ast
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[2]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def before_acquisition(root, path):
    current = digest(root / path)
    record = root / 'docs/experiments/acquisition_relocation.json'
    if Path(path).parent == Path('ml_pipeline') and record.is_file():
        entry = json.loads(record.read_text()).get(Path(path).name)
        if entry:
            assert current == entry['after_sha256'], path
            return entry['before_sha256']
    return current


def verify_source_hash(root, path, expected):
    """Accept only an explicitly recorded successor to an earlier source hash."""
    value = json.loads((root / 'docs/experiments/relocations.json').read_text())
    entries = {e['source']: e for e in value['files'] + value.get('support_files', [])}
    entry = entries.get(path)
    target = root / (entry['destination'] if entry else path)
    current = before_acquisition(root, str(target.relative_to(root)))
    support_file = root / 'docs/experiments/trajectory_relocation.json'
    if support_file.is_file():
        successor = json.loads(support_file.read_text())['updated_support'].get(path)
        if successor:
            assert current == successor['after_sha256'], path
            current = successor['before_sha256']
    if current != expected:
        assert entry and entry['before_sha256'] == expected, path
        assert entry['after_sha256'] == current, path


def normalized_source(text, old_path):
    """The only Python edits allowed by this move are deeper root lookups."""
    depth = len(Path(old_path).parts) - 1
    text = re.sub(r'Path\(__file__\)\.resolve\(\)\.parents\[(\d+)\]',
        lambda m: 'Path(__file__).resolve().parents[' + str(int(m[1])+1) + ']'
        if int(m[1]) >= depth else m[0], text)
    if depth == 1:
        text = text.replace('Path(__file__).resolve().parent.parent',
                            'Path(__file__).resolve().parents[2]')
    if old_path == 'alpha/summarize_first10.py':
        text = text.replace('ROOT = HERE.parent\n', 'ROOT = HERE.parent.parent\n')
    if old_path == 'alpha/feature_eda.py':
        text = text.replace('REPO = ALPHA.parent\n', 'REPO = ALPHA.parent.parent\n')
    return text


def verify(root=ROOT):
    value = json.loads((root / 'docs/experiments/relocations.json').read_text())
    assert {e['source'] for e in value['directories']} == {'alpha','ml_lab','rl_trader','analysis'}
    base = value['baseline_commit']
    trajectory_record = root / 'docs/experiments/trajectory_relocation.json'
    trajectory = json.loads(trajectory_record.read_text()) if trajectory_record.is_file() else {}
    support = trajectory.get('updated_support', {})

    def verify_previous(path, expected):
        if path in support:
            assert support[path]['before_sha256'] == expected, path
        elif trajectory and path == 'docs/experiments/verify_relocations.py':
            previous = subprocess.check_output(
                ['git', 'show', trajectory['baseline_commit'] + ':' + path], cwd=root)
            assert hashlib.sha256(previous).hexdigest() == expected, path
        else:
            assert digest(root / path) == expected, path

    count = 0
    for e in value['files'] + value.get('support_files', []):
        before = subprocess.check_output(['git','show',base+':'+e['source']],cwd=root)
        assert hashlib.sha256(before).hexdigest() == e['before_sha256'], e['source']
        verify_previous(e['destination'], e['after_sha256'])
        if e in value['files'] and e['source'].endswith('.py'):
            expected = ast.parse(normalized_source(before.decode(), e['source']))
            actual = ast.parse((root/e['destination']).read_text())
            assert ast.dump(expected,include_attributes=False) == ast.dump(actual,include_attributes=False),e['source']
        count += 1
    for path, expected in value.get('added_files', {}).items():
        assert not Path(path).is_absolute() and '..' not in Path(path).parts, path
        verify_previous(path, expected)
    tracked = set(subprocess.check_output(['git','ls-tree','-r','--name-only',base,'--',
        'alpha','ml_lab','rl_trader','analysis'],cwd=root,text=True).splitlines())
    assert tracked == ({e['source'] for e in value['files']} | {e['source'] for e in value['symlinks'] if e['tracked']}), 'incomplete tracked relocation inventory'
    spec = importlib.util.spec_from_file_location('_experiment_freeze',root/'docs/cleanup_freeze/audit.py')
    audit = importlib.util.module_from_spec(spec); spec.loader.exec_module(audit)
    audit.experiment_relocations(root)
    for e in value['directories']:
        assert (root/e['source']).is_symlink(), e['source']
        assert os.readlink(root/e['source']) == e['destination'], e['source']
    for e in value['symlinks']:
        assert os.readlink(root/e['destination']) == e['after_target'], e['source']
        assert audit.lexical(root,e['destination']) == e['resolved_destination'],e['source']
    for name, entry in trajectory.get('files', {}).items():
        source = 'ml_pipeline/' + name
        destination = 'past_experiments/forecasting/' + name
        previous = subprocess.check_output(
            ['git', 'show', trajectory['baseline_commit'] + ':' + source], cwd=root)
        assert hashlib.sha256(previous).hexdigest() == entry['before_sha256'], source
        assert audit.lexical(root, source) == destination, source
        assert digest(root / destination) == entry['after_sha256'], destination
    for path, entry in support.items():
        assert not Path(path).is_absolute() and '..' not in Path(path).parts, path
        previous = subprocess.check_output(
            ['git', 'show', trajectory['baseline_commit'] + ':' + path], cwd=root)
        assert hashlib.sha256(previous).hexdigest() == entry['before_sha256'], path
        assert before_acquisition(root, path) == entry['after_sha256'], path
    locked='zeta/research/downside_v3/run.py'
    assert (root/locked).read_bytes() == subprocess.check_output(['git','show',base+':'+locked],cwd=root)
    print(json.dumps({'status':'passed','files_verified':count,'nested_links_verified':len(value['symlinks']),
        'trajectory_files_verified':len(trajectory.get('files', {})),
        'python_edits':'repository-root lookups only','locked_zeta_run_unchanged':True}))


if __name__ == '__main__':
    verify()
