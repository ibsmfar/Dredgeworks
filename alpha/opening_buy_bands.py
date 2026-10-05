"""Opening-buy 10 SOL bands on additional chronological cohorts; summaries only."""
import json
from collections import Counter
import opening_buy_audit as audit


def band(amount):
    for low in range(50, 100, 10):
        high = low + 10
        if low * 10**9 <= amount and (amount < high * 10**9 or high == 100 and amount == high * 10**9):
            return f'{low}-{high}'
    return None


def main():
    audit.DAYS = ['2026-08-06', '2026-08-07']
    audit.OUT = audit.s.HERE / 'generated/opening_buy_bands_aug06_07'
    audit.main()
    rows = json.loads((audit.OUT / 'coins.json').read_text())
    bands = {f'{low}-{low+10}': [] for low in range(50, 100, 10)}
    for row in rows:
        if row['status'] == 'ok':
            key = band(row['max_buy_lamports'])
            if key:
                bands[key].append(row)
    for values in bands.values():
        values.sort(key=lambda r: (r['max_buy_lamports'], r['mint']))
    result = dict(days=audit.DAYS, status=dict(Counter(r['status'] for r in rows)),
                  definition='Largest individual fee-exclusive SOL buy in first recorded swap transaction. Lower inclusive, upper exclusive, except final band includes exactly 100 SOL. Each coin appears once. Not a manipulation classification.',
                  bands=bands)
    (audit.OUT / 'bands.json').write_text(json.dumps(result, indent=2)+'\n')
    lines = ['# Opening buys: August 6–7, 2026', '', result['definition'], '',
             f"Coverage: {result['status']}", '', '| Band, SOL | Aug 6 | Aug 7 | Total |',
             '|---|---:|---:|---:|']
    for key, values in bands.items():
        counts = [sum(r['day'] == day for r in values) for day in audit.DAYS]
        lines.append(f'| {key} | {counts[0]} | {counts[1]} | {len(values)} |')
    for key, values in bands.items():
        lines += ['', f'## {key} SOL', '', '| Mint | SOL | Date | Seconds after recorded graduation |', '|---|---:|---|---:|']
        for r in values:
            lines.append(f"| `{r['mint']}` | {r['max_buy_lamports']/10**9:.9f} | {r['day']} | {r['seconds_after_graduation']} |")
    (audit.OUT / 'report.md').write_text('\n'.join(lines)+'\n')
    print('BAND COUNTS', {k: len(v) for k,v in bands.items()}, flush=True)


if __name__ == '__main__':
    assert band(50*10**9) == '50-60'
    assert band(60*10**9) == '60-70'
    assert band(100*10**9) == '90-100'
    assert band(100*10**9+1) is None
    assert band(50*10**9-1) is None
    main()
