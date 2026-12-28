"""Topic 11: Amazon QuickSight S3 manifest generator & zero-cost interactive HTML dashboard."""

from __future__ import annotations

import html
import json
from collections import Counter
from pathlib import Path
from typing import Any

import boto3

from feedback_analyzer.config import LabConfig, lab_root
from feedback_analyzer.etl.cleaning import load_processed_records


def build_quicksight_manifest(bucket: str, prefix: str = "processed/") -> dict[str, Any]:
    """Generate a valid Amazon QuickSight S3 manifest pointing at the enriched JSON prefix."""
    return {
        "fileLocations": [{"URIPrefixes": [f"s3://{bucket}/{prefix.rstrip('/')}/"]}],
        "globalUploadSettings": {"format": "JSON"},
    }


def render_executive_html(
    *,
    processed_records: list[dict[str, Any]],
    summary: dict[str, Any] | None = None,
    forecast: dict[str, Any] | None = None,
    fairness: dict[str, Any] | None = None,
    drift: dict[str, Any] | None = None,
) -> str:
    """Render a self-contained HTML executive dashboard covering Sentiment Over Time, Top Keywords,
    Complaint Forecast, SHAP/Fairness Metrics, Drift Status, and Weekly Bedrock Summary."""
    sentiments = Counter(str(r.get("sentiment", "UNKNOWN")).upper() for r in processed_records)
    by_day: dict[str, Counter[str]] = {}
    phrases: Counter[str] = Counter()

    for r in processed_records:
        day = str(r.get("timestamp", "unknown"))[:10]
        by_day.setdefault(day, Counter())[str(r.get("sentiment", "UNKNOWN")).upper()] += 1
        for kp in r.get("key_phrases", []):
            phrases[str(kp).lower()] += 1

    day_rows = "".join(
        f"<tr><td>{html.escape(day)}</td><td>{cnt['POSITIVE']}</td>"
        f"<td>{cnt['NEGATIVE']}</td><td>{cnt['NEUTRAL'] + cnt['MIXED']}</td></tr>"
        for day, cnt in sorted(by_day.items())
    )
    keyword_rows = "".join(
        f"<li><strong>{html.escape(k)}</strong> ({v})</li>" for k, v in phrases.most_common(10)
    )

    summary_text = html.escape(
        (summary or {}).get(
            "executive_summary", "Run `task summarize` to generate Bedrock insights."
        )
    )
    issues_html = "".join(
        f"<li>{html.escape(str(i))}</li>" for i in (summary or {}).get("top_issues", [])
    )
    forecast_rows = "".join(
        f"<tr><td>{html.escape(str(f['date']))}</td><td>{f['predicted_complaints']}</td>"
        f"<td>{'SPIKE' if f.get('spike_alert') else 'Normal'}</td></tr>"
        for f in (forecast or {}).get("forecast", [])
    )
    shap_rows = "".join(
        f"<tr><td>{html.escape(feat)}</td><td>{imp}</td></tr>"
        for feat, imp in (fairness or {}).get("shap_mean_abs_importance", {}).items()
    )
    dpd = (fairness or {}).get("demographic_parity_diff_dpd", "n/a")
    di = (fairness or {}).get("disparate_impact_di", "n/a")
    psi = (drift or {}).get("psi", "n/a")
    drift_sev = (drift or {}).get("drift_severity", "n/a")

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>Sentilytics Executive Feedback Dashboard</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, sans-serif; margin: 2rem; background: #0f172a; color: #e2e8f0; }}
    h1, h2 {{ color: #38bdf8; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 1.25rem; }}
    .card {{ background: #1e293b; border-radius: 10px; padding: 1.25rem; box-shadow: 0 2px 10px rgba(0,0,0,0.3); }}
    table {{ width: 100%; border-collapse: collapse; margin-top: 0.5rem; }}
    th, td {{ text-align: left; padding: 0.4rem 0.6rem; border-bottom: 1px solid #334155; }}
    .kpi {{ font-size: 1.8rem; font-weight: 700; color: #f8fafc; }}
    .muted {{ color: #94a3b8; font-size: 0.9rem; }}
  </style>
</head>
<body>
  <h1>Sentilytics Smart Feedback Analyzer — Executive Report</h1>
  <p class="muted">Zero-cost local companion to the Amazon QuickSight S3 manifest (`quicksight/manifest.json`).</p>

  <div class="grid">
    <div class="card">
      <h2>Sentiment Totals</h2>
      <p class="kpi">{len(processed_records)} records</p>
      <p>Positive: <strong>{sentiments["POSITIVE"]}</strong> | Negative: <strong>{sentiments["NEGATIVE"]}</strong> | Neutral/Mixed: <strong>{sentiments["NEUTRAL"] + sentiments["MIXED"]}</strong></p>
    </div>

    <div class="card">
      <h2>Weekly GenAI Summary (Bedrock)</h2>
      <p>{summary_text}</p>
      <ul>{issues_html}</ul>
    </div>

    <div class="card">
      <h2>Sentiment Over Time</h2>
      <table>
        <thead><tr><th>Date</th><th>Positive</th><th>Negative</th><th>Other</th></tr></thead>
        <tbody>{day_rows or '<tr><td colspan="4">No processed records yet.</td></tr>'}</tbody>
      </table>
    </div>

    <div class="card">
      <h2>Top Key Phrases (Comprehend)</h2>
      <ul>{keyword_rows or "<li>No key phrases extracted yet.</li>"}</ul>
    </div>

    <div class="card">
      <h2>7-Day Complaint Volume Forecast</h2>
      <table>
        <thead><tr><th>Date</th><th>Predicted</th><th>Status</th></tr></thead>
        <tbody>{forecast_rows or '<tr><td colspan="3">Run `task train` to populate forecast.</td></tr>'}</tbody>
      </table>
    </div>

    <div class="card">
      <h2>SHAP Fairness &amp; Drift Health</h2>
      <p>Demographic Parity Diff (DPD): <strong>{dpd}</strong> | Disparate Impact (DI): <strong>{di}</strong></p>
      <p>Prediction Drift PSI: <strong>{psi}</strong> (Severity: <strong>{html.escape(str(drift_sev))}</strong>)</p>
      <table>
        <thead><tr><th>Feature</th><th>Mean |SHAP|</th></tr></thead>
        <tbody>{shap_rows or '<tr><td colspan="2">Run `task train` to compute SHAP importance.</td></tr>'}</tbody>
      </table>
    </div>
  </div>
</body>
</html>
"""


def generate_reports(
    cfg: LabConfig,
    *,
    s3_client: Any | None = None,
) -> dict[str, str]:
    """Upload QuickSight manifest.json to S3 and write a self-contained HTML dashboard to reports/."""
    s3 = s3_client or boto3.client("s3", region_name=cfg.region)

    manifest = build_quicksight_manifest(cfg.data_bucket or "local-demo")
    manifest_uri = ""
    if cfg.data_bucket:
        s3.put_object(
            Bucket=cfg.data_bucket,
            Key="quicksight/manifest.json",
            Body=json.dumps(manifest, indent=2).encode("utf-8"),
            ContentType="application/json",
        )
        manifest_uri = f"s3://{cfg.data_bucket}/quicksight/manifest.json"

    def _get_json(key: str) -> dict[str, Any] | None:
        if not cfg.data_bucket:
            return None
        try:
            body = s3.get_object(Bucket=cfg.data_bucket, Key=key)["Body"].read().decode("utf-8")
            return json.loads(body)
        except Exception:
            return None

    records = load_processed_records(cfg, s3_client=s3) if cfg.data_bucket else []
    html_doc = render_executive_html(
        processed_records=records,
        summary=_get_json("summaries/latest.json"),
        forecast=_get_json("forecasts/latest.json"),
        fairness=_get_json("fairness/shap_fairness_report.json"),
        drift=_get_json("monitoring/drift_latest.json"),
    )

    out_dir: Path = lab_root() / "reports"
    out_dir.mkdir(parents=True, exist_ok=True)
    html_path = out_dir / "dashboard.html"
    html_path.write_text(html_doc, encoding="utf-8")
    manifest_local = out_dir / "quicksight_manifest.json"
    manifest_local.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    return {
        "dashboard_html": str(html_path),
        "local_manifest": str(manifest_local),
        "s3_manifest_uri": manifest_uri,
    }
