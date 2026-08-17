from __future__ import annotations

import html
import json
from pathlib import Path

PALETTE = [
    "#67e8f9",
    "#a3e635",
    "#fbbf24",
    "#fb7185",
    "#c084fc",
    "#38bdf8",
    "#f472b6",
    "#4ade80",
    "#f97316",
    "#818cf8",
    "#2dd4bf",
    "#e879f9",
]


def write_report(
    path: Path,
    assignments: list[dict[str, object]],
    summaries: list[dict[str, object]],
    diagnostics: dict[str, object],
) -> None:
    points = [
        {
            "mint": row["mint"],
            "x": round(float(row["embedding_x"]), 5),
            "y": round(float(row["embedding_y"]), 5),
            "cluster": int(row["cluster"]),
            "split": row["split"],
            "probability": round(float(row["membership_probability"]), 4),
        }
        for row in assignments
    ]
    summary_rows = "".join(_summary_row(row) for row in summaries)
    diagnostics_text = html.escape(json.dumps(diagnostics, sort_keys=True))
    document = f"""<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Kill Trenches cluster report</title>
<style>
  :root {{ color-scheme: dark; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }}
  body {{ margin: 0; background: #07111f; color: #dbeafe; }}
  main {{ max-width: 1400px; margin: auto; padding: 24px; }}
  h1 {{ margin: 0 0 8px; font-size: 22px; }}
  .note {{ color: #93a4b8; margin-bottom: 18px; }}
  .panel {{ background: #0c1a2b; border: 1px solid #24364c; border-radius: 12px; padding: 16px; margin-bottom: 18px; }}
  canvas {{ width: 100%; height: 620px; background: #081522; border-radius: 8px; }}
  table {{ border-collapse: collapse; width: 100%; font-size: 12px; }}
  th, td {{ padding: 8px; border-bottom: 1px solid #24364c; text-align: right; }}
  th:first-child, td:first-child, th:nth-child(2), td:nth-child(2) {{ text-align: left; }}
  .controls {{ display: flex; gap: 14px; margin-bottom: 10px; }}
  label {{ color: #a9bdd2; }}
</style>
<main>
  <h1>Behavioural cluster map</h1>
  <div class="note">Decision-time features only. Position is a 2D projection; HDBSCAN uses the higher-dimensional representation. Noise is cluster -1.</div>
  <section class="panel">
    <div class="controls">
      <label><input id="train" type="checkbox" checked> train</label>
      <label><input id="test" type="checkbox" checked> forward test</label>
      <label><input id="noise" type="checkbox" checked> noise</label>
    </div>
    <canvas id="map" width="1300" height="620"></canvas>
  </section>
  <section class="panel">
    <table><thead><tr><th>cluster</th><th>split</th><th>observed</th><th>median peak</th><th>1.2x</th><th>1.4x</th><th>2x</th><th>median drawdown</th></tr></thead>
    <tbody>{summary_rows}</tbody></table>
  </section>
  <div class="note">Diagnostics: {diagnostics_text}</div>
</main>
<script>
const points={json.dumps(points, separators=(",", ":"))};
const palette={json.dumps(PALETTE)};
const canvas=document.getElementById('map'), ctx=canvas.getContext('2d');
function draw() {{
  const showTrain=document.getElementById('train').checked;
  const showTest=document.getElementById('test').checked;
  const showNoise=document.getElementById('noise').checked;
  const visible=points.filter(p => (p.split==='train'?showTrain:showTest) && (p.cluster!==-1||showNoise));
  ctx.clearRect(0,0,canvas.width,canvas.height);
  if (!visible.length) return;
  const xs=visible.map(p=>p.x), ys=visible.map(p=>p.y);
  const minX=Math.min(...xs), maxX=Math.max(...xs), minY=Math.min(...ys), maxY=Math.max(...ys);
  for (const p of visible) {{
    const x=30+(p.x-minX)/(maxX-minX||1)*(canvas.width-60);
    const y=30+(1-(p.y-minY)/(maxY-minY||1))*(canvas.height-60);
    ctx.beginPath(); ctx.arc(x,y,p.split==='test'?3.2:2.0,0,Math.PI*2);
    ctx.fillStyle=p.cluster<0?'#52657a':palette[p.cluster%palette.length];
    ctx.globalAlpha=p.split==='test'?0.95:0.42; ctx.fill();
  }}
  ctx.globalAlpha=1;
}}
document.querySelectorAll('input').forEach(input=>input.addEventListener('change',draw)); draw();
</script>
</html>"""
    path.write_text(document, encoding="utf-8")


def _summary_row(row: dict[str, object]) -> str:
    def percent(key: str) -> str:
        return f"{100 * float(row[key]):.1f}%"

    return (
        "<tr>"
        f"<td>{int(row['cluster'])}</td>"
        f"<td>{html.escape(str(row['split']))}</td>"
        f"<td>{int(row['fully_observed_launches'])}</td>"
        f"<td>{float(row['median_peak_multiple']):.3f}x</td>"
        f"<td>{percent('hit_1_2x_rate')}</td>"
        f"<td>{percent('hit_1_4x_rate')}</td>"
        f"<td>{percent('hit_2x_rate')}</td>"
        f"<td>{percent('median_max_drawdown')}</td>"
        "</tr>"
    )
