#!/usr/bin/env python3
"""Static cleanup dependency inventory. Never imports project code or uses RPC.

Default: check the saved baseline. --build --acknowledge-new-baseline explicitly
replaces the baseline; it must not be used to hide an unexplained cleanup change.
"""
import argparse
import ast
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import plistlib
import posixpath
import re
import stat

SKIP = {'.git', '.venv', '.venv-ml', '.venv-rl', 'node_modules', 'target',
        '__pycache__', '.ruff_cache', 'secrets', 'data', 'frozen', 'handoff'}
CODE = {'.py', '.rs', '.sh', '.sql', '.toml'}
TOPS = ('alpha', 'zeta', 'ml_pipeline', 'ml_lab', 'rl_trader', 'analysis',
        'watcher', 'scripts', 'src', 'acquisition_sprint_20260907', 'data',
        'target', '.venv', '.venv-ml', '.venv-rl', 'secrets')
HOLDS = {
    'src': 'Rust module layout and Cargo automatic binary discovery',
    'watcher/src': 'Rust module layout; independent watcher crate',
    'analysis/killtrenches_analysis': 'Installed Python package and console entry points',
    'ml_pipeline': 'Bare sibling imports, PYTHONPATH, shell entry points, shared decoders',
    'ml_lab': 'Sibling imports, script entry points, historical dataset consumers',
    'rl_trader': 'Python package identity, CLI modules, shared decoding imports',
    'alpha': 'Python package identity, shared utilities, historical aliases and data paths',
    'zeta': 'Python package identity, parent-depth root discovery, frozen inputs and runtime paths',
    'scripts': 'Relative root discovery plus shell and LaunchAgent bindings',
    'acquisition_sprint_20260907': 'Queue identities, manifests, claims and restart paths',
    'data': 'Databases, manifests, numerical caches and saved absolute paths; not content-scanned',
    '.venv': 'Local interpreter and installed command paths; preserve locally until migrated',
    '.venv-ml': 'Hard-coded local interpreter paths; Git untracking is a separate decision',
    '.venv-rl': 'Hard-coded local interpreter paths; preserve locally until migrated',
    'zeta/.venv': 'Zeta-local interpreter location; preserve locally if present',
    'target/rl-deployed': 'Pinned deployed collector binary; rebuilding target/release is not equivalent',
    'target/release': 'Shell and LaunchAgent executable paths; runtime contents not hashed',
    'watcher/target/release': 'Strategy 1 supervisor executable path',
    'zeta/frozen': 'Preserved immutable research snapshot and pinned inference model',
    'zeta/handoff': 'Completed checksummed handoff packages',
    'zeta/generated': 'Cross-experiment inputs, model files, recorded hashes and artifact paths',
    'alpha/generated': 'Cross-experiment inputs plus compatibility symlinks',
    'zeta/execution/runtime': 'Operational ledger/funding state; never reinitialize during cleanup',
    'zeta/execution/evidence': 'Historical fixtures and audited evidence; references are not authorization to rerun',
    'secrets': 'Credential location only; contents deliberately not read',
}
IMMUTABLE = ('zeta/frozen/', 'zeta/handoff/', 'alpha/frozen/')


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def lexical(root, value):
    """Resolve local aliases lexically. Never dereference an external target."""
    if value.startswith(str(root) + '/'):
        value = value[len(str(root)) + 1:]
    elif value.startswith('/'):
        return None
    value = posixpath.normpath(value)
    if value == '..' or value.startswith('../'):
        return None
    for _ in range(20):
        parts = Path(value).parts
        replaced = False
        for i in range(1, len(parts) + 1):
            prefix = Path(*parts[:i])
            p = root / prefix
            if p.is_symlink():
                target = os.readlink(p)
                if target.startswith('/'):
                    if not target.startswith(str(root) + '/'):
                        return None
                    target = target[len(str(root)) + 1:]
                else:
                    target = str(prefix.parent / target)
                value = posixpath.normpath(str(Path(target) / Path(*parts[i:])))
                if value == '..' or value.startswith('../'):
                    return None
                replaced = True
                break
        if not replaced:
            return value
    return None


def discover(root):
    sources, texts, aliases = [], [], {}
    for base, ds, fs in os.walk(root, followlinks=False):
        for d in list(ds):
            p = Path(base) / d
            if p.is_symlink():
                aliases[p.relative_to(root).as_posix()] = os.readlink(p)
                ds.remove(d)
            elif d in SKIP or d.startswith('.'):
                ds.remove(d)
        for name in fs:
            p = Path(base) / name
            rel = p.relative_to(root).as_posix()
            if rel in {'docs/cleanup_freeze/manifest.json', 'docs/cleanup_freeze/dependencies.json'}:
                continue
            if p.is_symlink():
                aliases[rel] = os.readlink(p)
                continue
            if name.startswith('.') or name.endswith(('.key', '.pem')):
                continue
            if p.suffix in CODE or name == 'Cargo.lock' or name.startswith('requirements'):
                sources.append(rel)
                texts.append(rel)
            elif p.suffix in {'.json', '.md', '.txt'} and p.stat().st_size <= 512_000:
                # No raw data, model-weight .txt files, snapshot copies or .env values.
                if p.suffix != '.txt' or any(x in name.upper() for x in ('REPORT', 'RESULT', 'START', 'INDEX', 'METHOD', 'REQUIREMENTS')):
                    texts.append(rel)
    # Preserve the old frozen alias and interpreter symlinks without walking
    # either snapshots or installed dependency trees, or opening their targets.
    for rel in ('alpha/frozen', '.venv/bin', '.venv-ml/bin', '.venv-rl/bin', 'zeta/.venv/bin'):
        canonical = lexical(root, rel)
        if canonical is None or not (root / canonical).is_dir():
            continue
        for p in (root / canonical).iterdir():
            if p.is_symlink():
                aliases[p.relative_to(root).as_posix()] = os.readlink(p)
    return sorted(sources), sorted(texts), aliases


def host_bindings(root):
    """Only emit local path references, never complete config lines or env values."""
    bindings = []
    for p in sorted((Path.home() / 'Library/LaunchAgents').glob('*.plist')):
        try:
            d = plistlib.loads(p.read_bytes())
        except (OSError, plistlib.InvalidFileException):
            continue
        args = d.get('ProgramArguments', [])
        refs = [a for a in args if isinstance(a, str) and a.startswith(str(root) + '/')
                and not any(x in a.lower() for x in ('key=', 'secret=', 'token='))]
        if refs or d.get('WorkingDirectory') == str(root):
            bindings.append({'consumer': str(p), 'kind': 'launchagent',
                             'repo_paths': refs, 'working_directory': d.get('WorkingDirectory')})
    pattern = re.compile(re.escape(str(root)) + r'/[A-Za-z0-9_./-]+')
    for name in ('.zshrc', '.zprofile', '.bash_profile'):
        p = Path.home() / name
        if p.is_file():
            refs = sorted(set(pattern.findall(p.read_text())))
            if refs:
                bindings.append({'consumer': str(p), 'kind': 'shell_shortcuts', 'repo_paths': refs})
    return bindings


def build(root, output):
    sources, texts, aliases = discover(root)
    modules = defaultdict(set)
    for path in sources:
        if not path.endswith('.py'):
            continue
        module = path[:-3].replace('/', '.')
        if module.endswith('.__init__'):
            module = module[:-9]
        modules[module].add(path)
        if path.startswith('analysis/killtrenches_analysis/'):
            modules[module[len('analysis.'):]].add(path)
        # These directories deliberately use bare imports after sys.path/PYTHONPATH setup.
        if path.startswith(('ml_pipeline/', 'ml_lab/')):
            modules[Path(path).stem].add(path)
    refs = set()
    signals = []
    parse_errors = []
    path_pattern = re.compile(r'(?:' + re.escape(str(root)) + r'/|(?<![\w/])(?:'
                              + '|'.join(re.escape(t) for t in TOPS) + r')/)[A-Za-z0-9_./-]+')
    for path in texts:
        text = (root / path).read_text(errors='replace')
        is_code = path in sources
        for number, line in enumerate(text.splitlines(), 1):
            for hit in path_pattern.findall(line):
                candidate = hit.rstrip('.;,')
                canonical = lexical(root, candidate)
                if canonical is not None and (root / canonical).exists():
                    refs.add((path, number, candidate, canonical,
                              'code_path_literal' if is_code else 'recorded_reference'))
            if is_code and any(x in line for x in ('__file__', 'sys.path', 'PYTHONPATH', '${0:A:h:h}', 'dirname')):
                signals.append({'consumer': path, 'line': number,
                                'kind': 'relative_layout_or_search_path'})
        if not path.endswith('.py'):
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError as e:
            parse_errors.append({'path': path, 'line': e.lineno})
            continue
        package = path[:-3].replace('/', '.').split('.')[:-1]
        for n in ast.walk(tree):
            names = []
            if isinstance(n, ast.Import):
                names = [a.name for a in n.names]
            elif isinstance(n, ast.ImportFrom):
                if n.level:
                    prefix = package[:len(package) - n.level + 1]
                    base = '.'.join(prefix + ([n.module] if n.module else []))
                else:
                    base = n.module or ''
                names = [base] + [(base + '.' if base else '') + a.name for a in n.names]
            for name in names:
                for target in modules.get(name, ()):
                    refs.add((path, n.lineno, name, target, 'python_import_candidate'))
    bindings = host_bindings(root)
    entries = {}

    def lock(path, reason, consumer=None):
        canonical = lexical(root, path)
        if canonical is None:
            return
        p = root / canonical
        if not p.exists() or not p.is_file():
            return
        entry = entries.setdefault(canonical, {'path': canonical, 'reasons': [], 'consumers': [],
                                               'immutable': canonical.startswith(IMMUTABLE)})
        if reason not in entry['reasons']:
            entry['reasons'].append(reason)
        if consumer and consumer not in entry['consumers']:
            entry['consumers'].append(consumer)

    for path in sources:
        lock(path, 'operational_source_or_build_contract')
    for source, line, literal, target, kind in refs:
        lock(target, kind, {'path': source, 'line': line})
    for b in bindings:
        for path in b['repo_paths']:
            lock(path, 'host_binding', {'path': b['consumer']})
    # Split/joined Path literals cannot all be recovered statically. Pin critical
    # runtime/model contracts explicitly, with verified source evidence in the guide.
    critical = [
        '.env', '.env.strategy5',
        'zeta/research/FROZEN_CURRENT.json', 'zeta/research/BASELINE.json',
        'zeta/execution/direct_pumpswap_idl.json', 'zeta/execution/readiness.json',
        'zeta/execution/runtime/funding.json',
        'zeta/frozen/zeta_20261004_v1/feature_order.json',
        'zeta/frozen/zeta_20261004_v1/workspace/alpha/generated/zeta_tune_20261004_v1/model.txt',
        'acquisition_sprint_20260907/continuous_first12h/plan.json',
        'acquisition_sprint_20260907/continuous_first12h/parts.json',
        'acquisition_sprint_20260907/continuous_first12h/progress.json',
        'acquisition_sprint_20260907/continuous_first12h/venue_coverage.json',
        'watcher/wallets.txt', 'watcher/wallets_2cq.txt',
    ]
    absent = []
    for path in critical:
        canonical = lexical(root, path)
        if canonical is None or not (root / canonical).is_file():
            absent.append(path)
        else:
            lock(path, 'explicit_critical_contract')
    for path, e in sorted(entries.items()):
        e['bytes'] = (root / path).stat().st_size
        # Runtime/binary/data records are location-only; no database or wallet reads.
        if not Path(path).name.startswith('.env') and not path.startswith(('data/', 'target/', 'watcher/target/', 'zeta/execution/runtime/', 'secrets/')):
            e['sha256'] = sha(root / path)
    holds = []
    for path, reason in HOLDS.items():
        p = root / path
        holds.append({'path': path, 'reason': reason, 'present_at_baseline': p.exists(),
                      'scope': 'policy_hold_not_recursive_content_hash'})
    manifest = {'schema': 'kill-trenches-cleanup-freeze-v1',
                'created_utc': datetime.now(timezone.utc).isoformat(),
                'repository_root': str(root), 'policy': 'no_move_rename_delete_without_reviewed_migration',
                'files': sorted(entries.values(), key=lambda x: x['path']),
                'symlinks': [{'path': k, 'target': v} for k, v in sorted(aliases.items())],
                'directory_holds': holds, 'host_bindings': bindings,
                'missing_critical_paths_at_baseline': absent,
                'coverage': {'source_build_files_scanned': len(sources), 'text_files_scanned': len(texts),
                             'reference_edges': len(refs), 'parse_errors': parse_errors,
                             'excluded_directory_names': sorted(SKIP),
                             'external_drive_access': False, 'project_modules_imported': False,
                             'dynamic_paths_exhaustively_resolved': False}}
    edges = {'references': [dict(consumer=s, line=n, spelling=l, target=t, kind=k)
                            for s, n, l, t, k in sorted(refs)], 'layout_signals': signals,
             'note': 'Import matches are static candidates, not proof of execution. Recorded references are historical.'}
    output.mkdir(parents=True, exist_ok=True)
    for name, payload in [('manifest.json', manifest), ('dependencies.json', edges)]:
        (output / name).write_text(json.dumps(payload, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'frozen_files': len(entries), 'symlinks': len(aliases),
                      'reference_edges': len(refs), 'text_files_scanned': len(texts),
                      'missing_critical_paths_at_baseline': absent, 'parse_errors': parse_errors}, indent=2))


def documentation_relocations(root):
    """Load reviewed document moves without replacing the original baseline."""
    path = root / 'docs/relocations.json'
    if not path.is_file():
        return {}, [], []
    value = json.loads(path.read_text())
    if value.get('schema') != 'documentation-relocations-v1':
        raise ValueError('unsupported documentation relocation record')
    files, directories, aliases = {}, value['directories'], value['compatibility_links']
    for entry in value['files']:
        source, target = entry['source'], entry['destination']
        if (source.startswith('/') or posixpath.normpath(source) != source
                or source.startswith('../') or target != 'docs/' + source
                or not (source.startswith('zeta/handoff/') or source.endswith(('.md', '.txt')))
                or source in files):
            raise ValueError('unsafe or duplicate document relocation: ' + source)
        files[source] = entry
    for entry in directories:
        if entry != {'source': 'zeta/handoff', 'destination': 'docs/zeta/handoff'}:
            raise ValueError('unsupported documentation directory relocation')
    for entry in aliases:
        if entry != {'source': 'zeta/handoff', 'target': '../docs/zeta/handoff',
                     'destination': 'docs/zeta/handoff'}:
            raise ValueError('unsupported documentation compatibility alias')
    return files, directories, aliases



def experiment_relocations(root):
    """Validate the explicitly authorized experiment layout, retaining the baseline."""
    path = root / 'docs/experiments/relocations.json'
    if not path.is_file():
        return {}, [], [], None
    value = json.loads(path.read_text())
    if value.get('schema') != 'experiment-relocations-v1':
        raise ValueError('unsupported experiment relocation record')
    names = {'alpha', 'ml_lab', 'rl_trader', 'analysis'}
    directories = value['directories']
    if len({e['source'] for e in directories}) != len(directories):
        raise ValueError('duplicate experiment directory')
    for e in directories:
        if e['source'] not in names or e['destination'] != 'past_experiments/' + e['source']:
            raise ValueError('unsafe experiment directory')
    sources = {e['source'] for e in directories}
    files = {}
    for e in value['files']:
        source, target = e['source'], e['destination']
        if (posixpath.normpath(source) != source or source.split('/')[0] not in sources
                or target != 'past_experiments/' + source or source in files):
            raise ValueError('unsafe or duplicate experiment file: ' + source)
        files[source] = e
    aliases = value['symlinks']
    for e in aliases:
        source, target = e['source'], e['destination']
        if (posixpath.normpath(source) != source or source.split('/')[0] not in sources
                or target != 'past_experiments/' + source):
            raise ValueError('unsafe experiment alias: ' + source)
        for key in ('before_target', 'after_target'):
            if e[key].startswith('/'):
                raise ValueError('external experiment alias')
            parent = posixpath.dirname(source if key == 'before_target' else target)
            resolved = posixpath.normpath(posixpath.join(parent, e[key]))
            if resolved == '..' or resolved.startswith('../'):
                raise ValueError('experiment alias escapes checkout')
        if posixpath.normpath(posixpath.join(posixpath.dirname(target), e['after_target'])) != e['resolved_destination']:
            raise ValueError('inconsistent experiment alias')
    return files, directories, aliases, value.get('repository_relocation')



def trajectory_relocations(root):
    """Read the reviewed file moves from the mixed pipeline."""
    record = root / 'docs/experiments/trajectory_relocation.json'
    if not record.is_file():
        return {}
    moves = {}
    for name, entry in json.loads(record.read_text())['files'].items():
        if Path(name).name != name or Path(name).suffix not in {'.py', '.sh'}:
            raise ValueError('unsafe trajectory relocation: ' + name)
        moves['ml_pipeline/' + name] = {
            'destination': 'past_experiments/forecasting/' + name,
            'after_sha256': entry['after_sha256'],
        }
    return moves


def acquisition_relocations(root):
    record = root / 'docs/experiments/acquisition_relocation.json'
    if not record.is_file():
        return {}, []
    moves = {}
    owners = {'tools/acquisition', 'past_experiments/forecasting',
              'past_experiments/ml_lab', 'past_experiments/rl_trader'}
    for name, entry in json.loads(record.read_text()).items():
        target = Path(entry['destination'])
        if (name in {'.', '..'} or Path(name).name != name or target.name != name
                or str(target.parent) not in owners):
            raise ValueError('unsafe acquisition relocation: ' + name)
        moves['ml_pipeline/' + name] = entry
    collector = 'live_stream_collector'
    directories = [{'source': 'ml_pipeline/' + collector,
                    'destination': 'tools/acquisition/' + collector}]
    return moves, directories


def check(root, output, strict=False):
    m = json.loads((output / 'manifest.json').read_text())
    errors, changed = [], []
    try:
        relocations, moved_directories, compatibility_links = documentation_relocations(root)
        experiments, experiment_directories, experiment_links, repository_move = experiment_relocations(root)
        trajectory = trajectory_relocations(root)
        acquisition, collector = acquisition_relocations(root)
        trajectory.update(acquisition)
    except (ValueError, KeyError, TypeError) as exc:
        print(json.dumps({'status': 'FAIL', 'errors': ['invalid_document_relocations: ' + str(exc)]}))
        return True

    def current_location(path):
        if path in trajectory:
            return trajectory[path]['destination']
        if path in relocations:
            return relocations[path]['destination']
        for entry in moved_directories + experiment_directories + collector:
            if path == entry['source'] or path.startswith(entry['source'] + '/'):
                return entry['destination'] + path[len(entry['source']):]
        return path

    for entry in relocations.values():
        target = entry['destination']
        if lexical(root, target) != target:
            errors.append('relocated_document_alias_or_external_path: ' + target)
        elif not (root / target).is_file():
            errors.append('relocated_document_missing: ' + target)
        elif sha(root / target) != entry['sha256']:
            errors.append('relocated_document_content_changed: ' + target)
    for entry in compatibility_links:
        p = root / entry['source']
        if (not p.is_symlink() or os.readlink(p) != entry['target']
                or lexical(root, entry['source']) != entry['destination']):
            errors.append('documentation_compatibility_link_changed: ' + entry['source'])
    for entry in collector:
        source = root / entry['source']
        expected = posixpath.relpath(entry['destination'], str(Path(entry['source']).parent))
        if (not source.is_symlink() or os.readlink(source) != expected
                or lexical(root, entry['source']) != entry['destination']):
            errors.append('collector_compatibility_link_changed')
    for entry in experiment_directories:
        p = root / entry['source']
        if (not p.is_symlink() or os.readlink(p) != entry['destination']
                or lexical(root, entry['source']) != entry['destination']):
            errors.append('experiment_compatibility_link_changed: ' + entry['source'])
    for source, entry in trajectory.items():
        parent = str(Path(source).parent)
        path = root / source
        expected = posixpath.relpath(entry['destination'], parent)
        if (lexical(root, parent) != parent or not path.is_symlink()
                or os.readlink(path) != expected
                or lexical(root, source) != entry['destination']):
            errors.append('trajectory_compatibility_link_changed: ' + source)
    for entry in list(experiments.values()) + list(trajectory.values()):
        target = entry['destination']
        if lexical(root, target) != target:
            errors.append('experiment_alias_or_external_path: ' + target)
        elif not (root / target).is_file():
            errors.append('experiment_file_missing: ' + target)
        elif sha(root / target) != entry['after_sha256']:
            errors.append('experiment_content_changed: ' + target)
    for entry in experiment_links:
        p = root / entry['destination']
        if (not p.is_symlink() or os.readlink(p) != entry['after_target']
                or lexical(root, entry['destination']) != entry['resolved_destination']):
            errors.append('experiment_nested_link_changed: ' + entry['source'])
    if str(root) != m['repository_root']:
        if (not repository_move or repository_move['source'] != m['repository_root']
                or repository_move['destination'] != str(root)):
            errors.append('repository_root_changed')
    for e in m['files']:
        path = e['path']
        current = current_location(path)
        canonical = lexical(root, current)
        if canonical != current:
            errors.append('file_replaced_by_alias_or_external_path: ' + path)
            continue
        p = root / current
        try:
            st = p.lstat()
        except FileNotFoundError:
            errors.append('missing_file: ' + path)
            continue
        if not stat.S_ISREG(st.st_mode):
            errors.append('file_type_changed: ' + path)
        elif 'sha256' in e and sha(p) != e['sha256']:
            changed.append(path)
            if e['immutable'] or strict:
                errors.append('content_changed: ' + path)
    moved_aliases = {e['source']: e for e in experiment_links}
    for e in m['symlinks']:
        current = current_location(e['path'])
        parent = lexical(root, str(Path(current).parent))
        if parent != str(Path(current).parent):
            errors.append('symlink_parent_changed: ' + e['path'])
            continue
        p = root / current
        move = moved_aliases.get(e['path'])
        target = move['after_target'] if move else e['target']
        if move and move['before_target'] != e['target']:
            errors.append('experiment_original_link_changed: ' + e['path'])
        if not p.is_symlink() or os.readlink(p) != target:
            errors.append('symlink_changed: ' + e['path'])
    for e in m['directory_holds']:
        current = current_location(e['path'])
        canonical = lexical(root, current)
        if e['present_at_baseline'] and (canonical != current or not (root / current).is_dir()):
            errors.append('held_directory_missing: ' + e['path'])
    print(json.dumps({'status': 'FAIL' if errors else 'PASS', 'errors': errors,
                      'content_changes': changed, 'relocated_files': len(relocations),
                      'limits': 'Directory holds are not recursive content verification; host configs are inventory only.'}, indent=2))
    return bool(errors)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, default=Path(__file__).absolute().parents[2])
    p.add_argument('--build', action='store_true')
    p.add_argument('--acknowledge-new-baseline', action='store_true')
    p.add_argument('--strict-content', action='store_true')
    args = p.parse_args()
    root = args.root.absolute()
    output = root / 'docs/cleanup_freeze'
    if args.build:
        if not args.acknowledge_new_baseline:
            p.error('--build requires --acknowledge-new-baseline; do not silently rebaseline changes')
        build(root, output)
        return 0
    return int(check(root, output, args.strict_content))


if __name__ == '__main__':
    raise SystemExit(main())
