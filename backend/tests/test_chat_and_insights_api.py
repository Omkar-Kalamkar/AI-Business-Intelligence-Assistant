import io

import pandas as pd
from fastapi.testclient import TestClient

import main

client = TestClient(main.app)


def upload_df(df, filename="chat.csv"):
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    return client.post("/upload", files={"file": (filename, buf.getvalue(), "text/csv")})


def make_monthly_df():
    rows = []
    months = pd.date_range("2023-01-01", periods=12, freq="MS")
    for i, m in enumerate(months):
        for day in (1, 15):
            rows.append({
                "Date": m + pd.Timedelta(days=day - 1),
                "Product": "A" if day == 1 else "B",
                "Region": "North" if i % 2 == 0 else "South",
                "Sales": 1000 + i * 100,
                "Profit": 100 + i * 10,
                "Quantity": 10 + i,
            })
    return pd.DataFrame(rows)


def test_insights_contains_forecast_and_findings():
    df = make_monthly_df()
    assert upload_df(df).status_code == 200
    r = client.get("/insights")
    assert r.status_code == 200
    body = r.json()
    assert "forecast" in body
    assert "key_findings" in body
    assert "executive_summary_text" in body
    assert isinstance(body["recommendations"], list)
    if body["recommendations"]:
        rec = body["recommendations"][0]
        assert "observation" in rec
        assert "suggested_action" in rec
        assert "expected_impact" in rec


def test_forecast_endpoint():
    df = make_monthly_df()
    assert upload_df(df).status_code == 200
    r = client.get("/forecast")
    assert r.status_code == 200
    body = r.json()
    assert body["available"] is True
    assert body["forecasts"]


def test_chat_uses_dataset_and_history():
    df = make_monthly_df()
    assert upload_df(df).status_code == 200
    client.get("/insights")
    r = client.post("/chatbot/ask", json={
        "question": "Give me forecast for next period",
        "dataset_id": None,
        "history": [
            {"role": "user", "content": "total sales"},
            {"role": "assistant", "content": "Total sales are 100."},
        ],
    })
    assert r.status_code == 200
    body = r.json()
    # endpoint should keep response shape used by frontend
    assert "answer" in body
    assert "intent" in body
    assert "table" in body
    assert "chart" in body
    assert "suggestions" in body
    assert isinstance(body["answer"], str) and body["answer"]


def test_chat_does_not_invent_when_no_data():
    c = TestClient(main.app)
    r = c.post("/chatbot/ask", json={"question": "total sales"})
    assert r.status_code == 400
