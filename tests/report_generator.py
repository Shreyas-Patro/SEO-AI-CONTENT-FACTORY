"""
report_generator.py — renders sensitivity_report.html.

Self-contained: Chart.js is embedded as a data URI / inline script.
No external network calls. Works offline.
"""
import json
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Minimal Chart.js 4.x UMD build — fetched once and embedded.
# Replace this placeholder with the actual minified content of
# https://cdn.jsdelivr.net/npm/chart.js@4.4.4/dist/chart.umd.min.js
# Download it once: curl -o tests/_chartjs.min.js <url>
# Then: CHARTJS = open('tests/_chartjs.min.js').read()
# For development, we load it from disk if present, else stub.
def _load_chartjs() -> str:
    candidate = os.path.join(os.path.dirname(__file__), "_chartjs.min.js")
    if os.path.exists(candidate):
        with open(candidate, encoding="utf-8") as f:
            return f.read()
    # Stub — charts will not render but HTML structure is valid
    return "console.warn('Chart.js not embedded — run: python tests/download_chartjs.py');"


def generate_report(results: list) -> str:
    if not results:
        return "<html><body><h1>No results yet.</h1></body></html>"

    now      = datetime.now().strftime("%Y-%m-%d %H:%M")
    ok       = [r for r in results if r.get("status") == "completed"]
    failed   = [r for r in results if r.get("status") == "failed"]
    total_cost = sum((r.get("total_cost_usd") or 0) for r in ok)

    chartjs = _load_chartjs()

    # ── Data prep ──────────────────────────────────────────────────────────
    config_names   = [r["config_name"] for r in results]
    groups         = sorted({r.get("group", "") for r in results})
    group_colours  = {g: c for g, c in zip(groups, [
        "#6366f1", "#f59e0b", "#10b981", "#ef4444", "#3b82f6", "#8b5cf6",
    ])}

    def _val(r, *keys, default=0):
        v = r
        for k in keys:
            v = (v or {}).get(k, default) if isinstance(v, dict) else default
        return v if v is not None else default

    costs     = [_val(r, "total_cost_usd")         for r in results]
    durations = [_val(r, "total_duration_seconds")  for r in results]
    words     = [_val(r, "article", "word_count")   for r in results]
    scores    = [_val(r, "judge", "total_score")    for r in results]
    colours   = [group_colours.get(r.get("group",""), "#94a3b8") for r in results]

    # Input utilisation matrix (5 flags per config)
    UTIL_FLAGS = ["seo_brief_followed", "competitor_signals_used",
                  "trend_data_used", "faq_data_incorporated", "research_prompt_followed"]
    util_matrix = {
        r["config_name"]: {
            f: _val(r, "judge", "input_utilisation", f, default=False)
            for f in UTIL_FLAGS
        }
        for r in results
    }

    # Per-agent cost stacked bar data
    ALL_AGENTS = ["lead_writer", "fact_verifier", "brand_auditor", "rewriter", "meta_tagger",
                  "research_prompt_generator", "faq_architect", "content_architect",
                  "seo_intelligence_engine", "keyword_mapper"]
    AGENT_COLORS = ["#6366f1","#f59e0b","#10b981","#ef4444","#3b82f6",
                    "#8b5cf6","#ec4899","#14b8a6","#f97316","#84cc16"]
    agent_cost_datasets = []
    for i, agent in enumerate(ALL_AGENTS):
        agent_cost_datasets.append({
            "label": agent,
            "data":  [_val(r, "agent_metrics", agent, "cost_usd") for r in results],
            "backgroundColor": AGENT_COLORS[i % len(AGENT_COLORS)],
        })

    # Table rows
    table_rows = ""
    for r in results:
        status_badge = (
            '<span style="color:#10b981">&#10003;</span>' if r.get("status") == "completed"
            else '<span style="color:#ef4444">&#10007;</span>'
        )
        art   = r.get("article") or {}
        judge = r.get("judge") or {}
        aq    = (judge.get("article_quality") or {})
        iu    = (judge.get("input_utilisation") or {})
        snap  = r.get("writer_input_snapshot") or {}

        util_flags_html = "".join(
            f'<span title="{f}" style="color:{"#10b981" if iu.get(f) else "#ef4444"}">{"&#10003;" if iu.get(f) else "&#10007;"}</span> '
            for f in UTIL_FLAGS
        )

        table_rows += f"""
        <tr>
          <td>{status_badge} {r.get("config_name","")}</td>
          <td><span style="color:{group_colours.get(r.get('group',''),'#94a3b8')}">{r.get("group","")}</span></td>
          <td>{judge.get("total_score","&#8212;")}</td>
          <td>{aq.get("subtotal","&#8212;")}</td>
          <td>{iu.get("subtotal","&#8212;")}</td>
          <td>${(r.get("total_cost_usd") or 0):.4f}</td>
          <td>{int(r.get("total_duration_seconds") or 0)}s</td>
          <td>{art.get("word_count","&#8212;")}</td>
          <td>{art.get("brand_tone_score","&#8212;")}</td>
          <td>{art.get("fact_check_score","&#8212;")}</td>
          <td>{util_flags_html}</td>
          <td><a href="sensitivity_results/{r.get('config_name','')}.json" target="_blank">JSON</a></td>
        </tr>"""

    # Article preview cards
    article_cards = ""
    for r in ok[:15]:  # limit to first 15 to keep file manageable
        art_md = (r.get("article") or {}).get("content_md") or ""
        preview = art_md[:600].replace("<", "&lt;").replace(">", "&gt;")
        judge   = r.get("judge") or {}
        article_cards += f"""
        <details style="margin:8px 0;border:1px solid #334155;border-radius:6px;padding:8px">
          <summary style="cursor:pointer;font-weight:600">{r['config_name']}
            &#8212; score: {judge.get('total_score','?')} / 100
            &#8212; {(r.get('article') or {}).get('word_count','?')} words
          </summary>
          <p style="color:#94a3b8;font-size:13px;font-style:italic">{judge.get('verdict','')}</p>
          <pre style="font-size:12px;white-space:pre-wrap;color:#e2e8f0">{preview}...</pre>
        </details>"""

    best_score = max((judge.get("total_score") or 0) for r in ok for judge in [r.get("judge") or {}]) if ok else 0

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Sensitivity Test Report &#8212; HSR Layout &#8212; {now}</title>
<meta name="description" content="Sensitivity test results for the HSR Layout content pipeline run on {now}.">
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ background: #0f172a; color: #e2e8f0; font-family: system-ui, sans-serif; padding: 24px; }}
  h1 {{ font-size: 22px; color: #f8fafc; margin-bottom: 4px; }}
  h2 {{ font-size: 16px; color: #94a3b8; margin: 28px 0 12px; text-transform: uppercase; letter-spacing:.05em }}
  .meta {{ color: #64748b; font-size: 13px; margin-bottom: 24px; }}
  .stat-row {{ display: flex; gap: 16px; margin-bottom: 24px; flex-wrap: wrap; }}
  .stat {{ background: #1e293b; border-radius: 8px; padding: 16px 20px; min-width: 140px; }}
  .stat .val {{ font-size: 28px; font-weight: 700; color: #6366f1; }}
  .stat .lbl {{ font-size: 12px; color: #64748b; margin-top: 2px; }}
  .chart-row {{ display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-bottom: 24px; }}
  .chart-box {{ background: #1e293b; border-radius: 8px; padding: 16px; }}
  canvas {{ max-height: 280px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; background: #1e293b; border-radius: 8px; overflow: hidden; }}
  th {{ background: #0f172a; color: #94a3b8; padding: 10px 8px; text-align: left; font-weight: 600; font-size: 11px; text-transform: uppercase; }}
  td {{ padding: 9px 8px; border-top: 1px solid #0f172a; vertical-align: middle; }}
  tr:hover td {{ background: #263348; }}
  a {{ color: #6366f1; text-decoration: none; }}
  .overflow {{ overflow-x: auto; }}
</style>
</head>
<body>
<h1>Sensitivity Test Report &#8212; HSR Layout</h1>
<p class="meta">Generated: {now} | Baseline run + {len(results)} configurations</p>

<div class="stat-row">
  <div class="stat"><div class="val">{len(ok)}</div><div class="lbl">Completed</div></div>
  <div class="stat"><div class="val">{len(failed)}</div><div class="lbl">Failed</div></div>
  <div class="stat"><div class="val">${total_cost:.3f}</div><div class="lbl">Total cost (excl. baseline)</div></div>
  <div class="stat"><div class="val">{best_score}</div><div class="lbl">Best judge score</div></div>
</div>

<h2>Score &amp; Cost Comparison</h2>
<div class="chart-row">
  <div class="chart-box"><canvas id="scoreChart"></canvas></div>
  <div class="chart-box"><canvas id="costChart"></canvas></div>
</div>

<div class="chart-row">
  <div class="chart-box"><canvas id="timeChart"></canvas></div>
  <div class="chart-box"><canvas id="wordChart"></canvas></div>
</div>

<h2>Per-Agent Cost Breakdown</h2>
<div class="chart-box" style="margin-bottom:24px">
  <canvas id="agentCostChart" style="max-height:350px"></canvas>
</div>

<h2>All Configs &#8212; Results Table</h2>
<div class="overflow" style="margin-bottom:24px">
<table>
  <thead><tr>
    <th>Config</th><th>Group</th><th>Score</th><th>Quality</th><th>Utilisation</th>
    <th>Cost</th><th>Time</th><th>Words</th><th>Brand</th><th>Fact</th>
    <th>Input flags</th><th>Data</th>
  </tr></thead>
  <tbody>{table_rows}</tbody>
</table>
</div>

<h2>Article Previews</h2>
{article_cards}

<script>
{chartjs}
</script>
<script>
const names   = {json.dumps(config_names)};
const costs   = {json.dumps(costs)};
const dur     = {json.dumps(durations)};
const words   = {json.dumps(words)};
const scores  = {json.dumps(scores)};
const colours = {json.dumps(colours)};

function makeBar(id, label, data, colours) {{
  new Chart(document.getElementById(id), {{
    type: 'bar',
    data: {{ labels: names, datasets: [{{ label, data, backgroundColor: colours }}] }},
    options: {{
      plugins: {{ legend: {{ display: false }} }},
      scales: {{
        x: {{ ticks: {{ color: '#94a3b8', font: {{ size: 10 }} }}, grid: {{ color: '#1e293b' }} }},
        y: {{ ticks: {{ color: '#94a3b8' }}, grid: {{ color: '#334155' }} }},
      }},
    }},
  }});
}}

makeBar('scoreChart', 'Judge score (/100)', scores, colours);
makeBar('costChart',  'Cost (USD)',          costs,  colours);
makeBar('timeChart',  'Duration (s)',        dur,    colours);
makeBar('wordChart',  'Word count',          words,  colours);

// Stacked agent cost
new Chart(document.getElementById('agentCostChart'), {{
  type: 'bar',
  data: {{ labels: names, datasets: {json.dumps(agent_cost_datasets)} }},
  options: {{
    plugins: {{ legend: {{ labels: {{ color: '#94a3b8', font: {{ size: 11 }} }} }} }},
    scales: {{
      x: {{ stacked: true, ticks: {{ color: '#94a3b8', font: {{ size: 10 }} }}, grid: {{ color: '#1e293b' }} }},
      y: {{ stacked: true, ticks: {{ color: '#94a3b8' }}, grid: {{ color: '#334155' }} }},
    }},
  }},
}});
</script>
</body>
</html>"""
    return html
