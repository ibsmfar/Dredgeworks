"""Profile existing audited five-minute labels; no decoding or training."""
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
LABELS=['Below -20%','-20% to -5%','-5% to +5%','+5% to +20%','At least +20%']

def main():
    source=ROOT/'alpha/generated/scaling_20260930_v1/inspection.json'
    manifest=ROOT/'alpha/generated/emerald_cohort_200_local/manifest.json'
    data=json.loads(source.read_text()); cohort=json.loads(manifest.read_text())
    result=dict(target='Rolling five-minute endpoint return; carried last positive price within verified coverage',
        boundaries='[-inf,-.20),[-.20,-.05),[-.05,.05),[.05,.20),[.20,+inf)',
        labels=LABELS,source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        cohort_manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(),splits={})
    for split in ('train','validation','test'):
        rows={m:r for m,r in data.items() if r['split']==split}
        r=dict(day=cohort['splits'][split]['day'],coins=len(rows),
               swaps=sum(v['swaps'] for v in rows.values()),quiet_updates=sum(v['quiet_updates'] for v in rows.values()))
        objective=[0.]*5
        for key,name in (('0','active'),('1','quiet')):
            counts=[sum(v['class_counts'][key][j] for v in rows.values()) for j in range(5)]
            if sum(counts)!=sum(v[name+'_labels'] for v in rows.values()):
                raise ValueError('Class counts do not match audited label totals')
            eligible=[v['class_counts'][key] for v in rows.values() if sum(v['class_counts'][key])]
            mean=[sum(c[j]/sum(c) for c in eligible)/len(eligible) for j in range(5)]
            r[name]=dict(raw_counts=counts,observations=sum(counts),coins_with_labels=len(eligible),
                         raw_proportions=[c/sum(counts) for c in counts],equal_coin_proportions=mean)
            for v in rows.values():
                a,b=(sum(v['class_counts'][k]) for k in ('0','1'))
                share=(.8 if key=='0' else .2) if a and b else 1.
                c=v['class_counts'][key]
                if sum(c):
                    for j in range(5): objective[j]+=share*c[j]/sum(c)/len(rows)
        r['ordinary_80_20_objective_proportions']=objective
        r['ungraded_transaction_or_quiet_origins']=sum(v['transactions']+v['quiet_updates']-v['active_labels']-v['quiet_labels'] for v in rows.values())
        r['per_coin']={m:dict(active=v['class_counts']['0'],quiet=v['class_counts']['1']) for m,v in rows.items()}
        result['splits'][split]=r
    out=ROOT/'alpha/generated/cohort_class_profile_20260930'; out.mkdir(exist_ok=True)
    (out/'profile.json').write_text(json.dumps(result,indent=2)+'\n')
    lines=['# Frozen cohort: five-minute return class distribution','',
        '100 train coins (2026-08-04), 50 validation (2026-08-08), 50 evaluation (2026-08-09).',
        'Profiles use the current quiet-aware endpoint labeling, after the opening filter.',
        'Labels overlap in time; counts are forecast origins, not independent trades or whole-coin outcomes.','']
    for key,title in [('active','Active observations: equal coin weighting'),('quiet','Quiet observations: equal coin weighting')]:
        lines += ['## '+title,'','| Five-minute return | Train | Validation | Evaluation |','|---|---:|---:|---:|']
        for j,label in enumerate(LABELS):
            cells=[f'{100*result["splits"][s][key]["equal_coin_proportions"][j]:.2f}%' for s in ('train','validation','test')]
            lines.append('| '+label+' | '+' | '.join(cells)+' |')
        lines+=['']
    lines+=['## Raw label counts (active / quiet)','', '| Split | Active | Quiet | Ungraded origins |','|---|---:|---:|---:|']
    for s,r in result['splits'].items(): lines.append(f'| {s} | {r["active"]["observations"]:,} | {r["quiet"]["observations"]:,} | {r["ungraded_transaction_or_quiet_origins"]:,} |')
    lines+=['','The JSON additionally preserves per-class raw counts and raw proportions, the actual',
        'ordinary 80/20 training-objective mix, and per-coin counts for later comparisons.',
        'Quiet profiles average only coins with eligible quiet labels; a missing group is not a zero distribution.',
        'Ungraded origins include masked zero-output sell forecast origins and coverage-end targets;',
        'internal swaps are context, not separate transaction-end forecast origins.',
        'Compare future samples using the same target, eligibility, activity definitions and weighting.',
        'This is a bucket-frequency profile, not within-bucket return magnitudes or full-coin terminal returns.','']
    (out/'PROFILE.md').write_text('\n'.join(lines))
    print('\n'.join(lines))

if __name__=='__main__': main()
