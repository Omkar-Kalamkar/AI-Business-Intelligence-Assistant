import math

import numpy as np
import pandas as pd

from insight_utils import find_business_columns, numeric_columns, round_or_none, safe_pct_change


def _corr_strength(value):
    av = abs(value)
    if av >= 0.75:
        return "strong"
    if av >= 0.45:
        return "moderate"
    return "weak"


def compute_correlations(df, max_items=4):
    cols = numeric_columns(df)
    if len(cols) < 2:
        return {"available": False, "message": "Correlation analysis needs at least two numeric columns.", "items": []}

    frame = df[cols].apply(pd.to_numeric, errors="coerce")
    # keep columns with enough variance/data
    usable = [c for c in cols if frame[c].notna().sum() >= 5 and frame[c].nunique(dropna=True) > 1]
    if len(usable) < 2:
        return {"available": False, "message": "Not enough numeric variation for correlation analysis.", "items": []}

    corr = frame[usable].corr()
    items = []
    for i, a in enumerate(usable):
        for b in usable[i + 1 :]:
            value = corr.loc[a, b]
            if pd.isna(value):
                continue
            value = float(value)
            if abs(value) < 0.45:
                continue
            direction = "increases" if value > 0 else "decreases"
            strength = _corr_strength(value)
            items.append({
                "column_a": a,
                "column_b": b,
                "coefficient": round(value, 3),
                "strength": strength,
                "direction": "positive" if value > 0 else "negative",
                "statement": (
                    f"{strength.capitalize()} {('positive' if value>0 else 'negative')} correlation: "
                    f"when {a} is higher, {b} tends to be {('higher' if value>0 else 'lower')} (r={value:.2f}). "
                    "This is a correlation, not proven causation."
                ),
            })
    items.sort(key=lambda x: abs(x["coefficient"]), reverse=True)
    return {
        "available": True,
        "message": f"{len(items)} notable correlation(s) found." if items else "No strong correlations found among numeric columns.",
        "items": items[:max_items],
    }


def _pct(part, total):
    if not total:
        return None
    return round_or_none((part / total) * 100)


def compute_key_findings(df, analysis, anomalies=None, trends=None, root_cause=None, forecast=None):
    summary = (analysis or {}).get("summary", {}) or {}
    columns = find_business_columns(df)
    findings = []

    if summary.get("total_sales"):
        findings.append({
            "type": "kpi",
            "title": "Total sales",
            "value": round_or_none(summary.get("total_sales")),
            "detail": f"Total sales are {float(summary['total_sales']):,.2f} across {int(summary.get('total_records', 0)):,} records.",
        })
    if summary.get("total_profit") and summary.get("total_sales"):
        margin = (float(summary["total_profit"]) / float(summary["total_sales"])) * 100
        findings.append({
            "type": "kpi",
            "title": "Profit margin",
            "value": round_or_none(margin),
            "detail": f"Overall profit margin is {margin:.2f}% (profit {float(summary['total_profit']):,.2f}).",
        })

    product_data = (analysis or {}).get("product_data") or []
    if product_data and summary.get("total_sales"):
        top = max(product_data, key=lambda x: x.get("sales", 0))
        low = min(product_data, key=lambda x: x.get("sales", 0))
        share = _pct(top.get("sales", 0), summary.get("total_sales"))
        findings.append({
            "type": "category",
            "title": "Top category/product",
            "detail": f"Top performer is {top['name']} with sales {float(top['sales']):,.2f}" + (f" ({share:.2f}% of sales)." if share is not None else "."),
        })
        if len(product_data) > 1 and low["name"] != top["name"]:
            findings.append({
                "type": "category",
                "title": "Underperforming category/product",
                "detail": f"Lowest performer is {low['name']} with sales {float(low['sales']):,.2f}. This is based on observed totals, not a causal explanation.",
            })

    region_data = (analysis or {}).get("region_data") or []
    if region_data:
        top_r = max(region_data, key=lambda x: x.get("value", 0))
        low_r = min(region_data, key=lambda x: x.get("value", 0))
        findings.append({
            "type": "region",
            "title": "Regional performance",
            "detail": f"Highest region is {top_r['name']} ({float(top_r['value']):,.2f}); lowest is {low_r['name']} ({float(low_r['value']):,.2f}).",
        })

    if trends and trends.get("available"):
        if trends.get("anomaly_count"):
            flagged = [p for p in trends.get("periods", []) if p.get("is_anomaly")]
            if flagged:
                worst = max(flagged, key=lambda p: abs(p.get("zscore", 0)))
                findings.append({
                    "type": "trend",
                    "title": "Unusual period",
                    "detail": f"{worst['period']} is an unusual sales period ({worst.get('direction','') } typical by {abs(worst.get('deviation_pct') or 0):.2f}%).",
                })
        else:
            # give a simple trend direction
            periods = trends.get("periods", [])
            if len(periods) >= 2:
                first = periods[0]["sales"]
                last = periods[-1]["sales"]
                change = safe_pct_change(last, first)
                if change is not None:
                    findings.append({
                        "type": "trend",
                        "title": "Sales trend",
                        "detail": f"Sales moved {change:+.2f}% from {periods[0]['period']} to {periods[-1]['period']} (observed trend).",
                    })

    if root_cause and root_cause.get("available") and root_cause.get("mode") == "period_comparison":
        findings.append({
            "type": "root_cause",
            "title": "Period change",
            "detail": root_cause.get("summary", "Period comparison available."),
        })

    if anomalies and anomalies.get("available") and anomalies.get("anomaly_count"):
        findings.append({
            "type": "anomaly",
            "title": "Unusual records",
            "detail": f"Detected {anomalies['anomaly_count']} unusual record(s) out of {anomalies.get('total_records', 0)} rows.",
        })

    if forecast and forecast.get("available") and forecast.get("forecasts"):
        f = forecast["forecasts"][0]
        if f.get("next_predicted") is not None:
            findings.append({
                "type": "forecast",
                "title": "Forecast (estimate)",
                "detail": f"Next-period {f['label']} forecast is {float(f['next_predicted']):,.2f} ({f.get('direction','flat')} trend, {f.get('confidence','low')} confidence). Estimate only.",
            })

    return {"available": True, "items": findings[:8]}


def build_executive_summary(filename, analysis, anomalies=None, trends=None, root_cause=None, forecast=None, correlations=None):
    summary = (analysis or {}).get("summary", {}) or {}
    parts = []
    parts.append(f"Dataset '{filename}' contains {int(summary.get('total_records', 0)):,} records across {int(summary.get('total_columns', 0)):,} columns.")
    if summary.get("total_sales"):
        parts.append(f"Total sales are {float(summary['total_sales']):,.2f}.")
    if summary.get("total_profit"):
        parts.append(f"Total profit is {float(summary['total_profit']):,.2f}.")
    if anomalies and anomalies.get("available") and anomalies.get("anomaly_count"):
        parts.append(f"{anomalies['anomaly_count']} unusual record(s) were detected and should be reviewed.")
    if root_cause and root_cause.get("available") and root_cause.get("mode") == "period_comparison":
        change = root_cause.get("total_change_pct")
        if change is not None:
            direction = "increased" if change >= 0 else "decreased"
            parts.append(f"Sales {direction} by {abs(float(change)):.2f}% between the last two periods; contributors are shown as correlations/contributions, not proven causes.")
    if forecast and forecast.get("available"):
        parts.append("A data-driven forecast is available (estimate with confidence information).")
    if correlations and correlations.get("available") and correlations.get("items"):
        parts.append("Notable numeric correlations were found; these indicate relationships, not causation.")
    return " ".join(parts)
