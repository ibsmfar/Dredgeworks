#!/usr/bin/env python3
"""Offline source-contract checks for the shared research extraction.

Only pinned Git source is parsed. No old entry point, archive, collector or
training routine is executed. Behavioral parity lives in fixture tests.
"""
import ast
import copy
import hashlib
import json
from pathlib import Path
import subprocess

ROOT=Path(__file__).resolve().parents[2]
import importlib.util
_spec = importlib.util.spec_from_file_location('_experiment_relocations', ROOT/'docs/experiments/verify_relocations.py')
_layout = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_layout)

record=json.loads(Path(__file__).with_name('migration.json').read_text())['research_infrastructure']
BASE=record['baseline_commit']
checks=0


def definitions(path,old=False):
    text=(subprocess.check_output(['git','show',f'{BASE}:{path}'],cwd=ROOT,text=True)
          if old else (ROOT/path).read_text())
    found={}
    for node in ast.parse(text).body:
        if isinstance(node,(ast.FunctionDef,ast.ClassDef)):found[node.name]=node
        elif isinstance(node,ast.Assign):
            for target in node.targets:
                if isinstance(target,ast.Name):found[target.id]=node
    return found


def same(a,b,label):
    global checks
    assert ast.dump(a,include_attributes=False)==ast.dump(b,include_attributes=False),label
    checks+=1


def compare(old,new,names):
    a,b=definitions(old,True),definitions(new)
    for name in names.split():same(a[name],b[name],(new,name))


compare('alpha/gru/features.py','core/decoding/records.py','Swap is_zero_output_sell')
compare('alpha/gru/features.py','core/ml/tracked_features.py','TrackedContext transform Standardizer')
compare('alpha/gru/contract.py','core/ml/input_contract.py','SCHEMA_VERSION FEATURES INPUT_SIZE')
compare('alpha/gru/model.py','core/ml/return_labels.py','HORIZON_SECONDS BUCKET_BOUNDARIES return_bucket')
compare('alpha/gru/quiet.py','core/ml/quiet_features.py','SCHEMA FEATURES Context events group_shares weights Coin prepare')
compare('alpha/gru/archive.py','core/decoding/transfers.py','direct_base_donation')
compare('alpha/gru/run_trial.py','core/prices/daily.py','daily_rate')
compare('ml_pipeline/decode_enrichment_windows.py','core/decoding/quotes.py','WSOL_MINT NATIVE_SOL_SENTINEL normalize_quote_mint')

# Normalize only the declared extraction hooks, then compare complete bodies.
class Hooks(ast.NodeTransformer):
    def __init__(self,root=False,coin=False,decoder=False,archive=False):
        self.root,self.coin,self.decoder,self.archive=root,coin,decoder,archive
    def visit_Assign(self,node):
        if self.root and any(isinstance(t,ast.Name) and t.id=='s' for t in node.targets):return None
        return self.generic_visit(node)
    def visit_Attribute(self,node):
        if self.root and isinstance(node.value,ast.Name) and node.value.id=='s' and node.attr=='ROOT':return ast.Name(id='root',ctx=ast.Load())
        return self.generic_visit(node)
    def visit_Name(self,node):
        if self.archive and node.id=='ARCHIVE':return ast.Name(id='archive',ctx=node.ctx)
        if self.decoder and node.id=='transaction_events':return ast.Name(id='decoder',ctx=node.ctx)
        if self.coin and node.id=='helpers':return ast.Attribute(value=ast.Name(id='self',ctx=ast.Load()),attr='_helpers',ctx=ast.Load())
        return node


def body(node):return ast.Module(body=node.body,type_ignores=[])

for old,new,name,hook in [
    ('alpha/gru/cohort_preflight.py','core/prices/daily.py','reference',Hooks(root=True)),
    ('alpha/gru/cohort_preflight.py','core/readers/cohorts.py','candidates',Hooks(root=True)),
    ('alpha/summarize_first10.py','core/decoding/swaps.py','events',Hooks(decoder=True)),
]:
    a=hook.visit(definitions(old,True)[name]);b=definitions(new)[name]
    same(body(a),body(b),(new,name))
a=Hooks(archive=True).visit(definitions('alpha/summarize_first10.py',True)['locate'])
b=definitions('core/readers/corpus.py')['locate']
same(body(a),ast.Module(body=b.body[1:],type_ignores=[]),'locate archive-path injection')
a=Hooks(coin=True).visit(definitions('alpha/gru/archive.py',True)['CoinSource'])
b=definitions('core/readers/coins.py')['CoinSource']
b=copy.deepcopy(b);b.body=[n for n in b.body if not(isinstance(n,ast.FunctionDef) and n.name=='_helpers')]
same(a,b,'CoinSource helper hook')
a=definitions('alpha/gru/run_trial.py',True)['write'];a.name='write_plain'
same(a,definitions('core/util/research_io.py')['write_plain'],'plain FX writer')
for item in record['modified_sources']:
    before=subprocess.check_output(['git','show',f"{BASE}:{item['path']}"],cwd=ROOT)
    assert hashlib.sha256(before).hexdigest()==item['before_sha256'],item['path']
    _layout.verify_source_hash(ROOT, item['path'], item['after_sha256'])
for path,digest in record['added_sources'].items():
    _layout.verify_source_hash(ROOT, path, digest)
locked='zeta/research/downside_v3/run.py'
assert (ROOT/locked).read_bytes()==subprocess.check_output(['git','show',f'{BASE}:{locked}'],cwd=ROOT)
print(json.dumps(dict(status='passed',definitions_matched=checks,locked_run_unchanged=True,baseline_commit=BASE)))
