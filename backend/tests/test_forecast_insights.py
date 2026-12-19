import pandas as pd
from forecasting import generate_forecast
from insights_engine import build_executive_summary, compute_correlations, compute_key_findings
from analytics import generate_analysis
from reporting import build_report_payload, validate_report_payload


def make_monthly_df():
    rows = []
    months = pd.date_range("2023-01-01", periods=12, freq="MS")
    for i, m in enumerate(months):
        for day in (1, 15):
            rows.append({
                "Date": m + pd.Timedelta(days=day - 1),
                "Product": "A" if day == 1 else "B",
                "Region": "North" if i % 2 == 0 else "South",
                "Sales": 1000 + i * 100 + (50 if day == 15 else 0),
                "Profit": 100 + i * 10,
                "Quantity": 10 + i,
            })
    return pd.DataFrame(rows)


def test_forecast_generates_predictions_and_validation():
    df = make_monthly_df()
    result = generate_forecast(df, horizon=3)
    assert result["available"] is True
    assert result["forecasts"]
    sales = next(f for f in result["forecasts"] if f["metric"] == "sales")
    assert len(sales["forecast"]) == 3
    assert sales["next_predicted"] is not None
    assert sales["confidence"] in {"low", "medium", "high"}
    assert sales["validation"]["method"] == "time-based holdout"
    assert sales["validation"]["holdout_periods"] >= 1


def test_forecast_unavailable_without_dates():
    df = pd.DataFrame({"Sales": [1, 2, 3, 4, 5, 6], "Quantity": [1, 1, 1, 1, 1, 1]})
    result = generate_forecast(df)
    assert result["available"] is False
    assert "date" in result["message"].lower()


def test_correlation_and_key_findings():
    df = make_monthly_df()
    analysis = generate_analysis(df)
    corr = compute_correlations(df)
    assert corr["available"] is True
    findings = compute_key_findings(df, analysis, forecast=generate_forecast(df))
    assert findings["available"] is True
    assert len(findings["items"]) >= 1
    summary = build_executive_summary("x.csv", analysis, correlations=corr, forecast=generate_forecast(df))
    assert "contains" in summary.lower()
    assert "x.csv" in summary


def test_report_payload_includes_phase16_sections():
    df = make_monthly_df()
    analysis = generate_analysis(df)
    forecast = generate_forecast(df)
    correlations = compute_correlations(df)
    key_findings = compute_key_findings(df, analysis, forecast=forecast)
    narrative = build_executive_summary(
        "insights.csv",
        analysis,
        forecast=forecast,
        correlations=correlations,
    )

    payload = build_report_payload(analysis, {
        "filename": "insights.csv",
        "forecast": forecast,
        "correlations": correlations,
        "key_findings": key_findings,
        "executive_summary_text": narrative,
        "recommendations": [],
    })

    assert payload["forecast"]["available"] is True
    assert payload["correlations"]["available"] is True
    assert payload["key_findings"]["items"]
    assert payload["executive_summary_narrative"] == narrative
    table_ids = {table["id"] for table in payload["tables"]}
    assert {"forecast_estimates", "correlations", "key_findings"}.issubset(table_ids)
    assert validate_report_payload(payload) is True
