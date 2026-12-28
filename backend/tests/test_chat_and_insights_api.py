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


def test_ask_endpoint_uses_llm_plan_when_available(monkeypatch):
    df = make_monthly_df()
    assert upload_df(df).status_code == 200
    client.get("/insights")

    called = {}

    def fake_llm(df_arg, question, history=None):
        called["question"] = question
        called["history"] = history
        called["rows"] = len(df_arg)
        return {"answer": "LLM answer from plan", "intent": "x", "table": None, "chart": None, "suggestions": []}

    monkeypatch.setattr(main, "ask_with_llm_plan", fake_llm)
    r = client.post("/ask", json={
        "question": "Which one is best?",
        "history": [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}],
    })
    assert r.status_code == 200
    body = r.json()
    assert body["answer"] == "LLM answer from plan"
    assert body["question"] == "Which one is best?"
    assert "context_used" in body
    assert called["rows"] == len(df)
    assert called["history"][0]["content"] == "hi"


def test_ask_endpoint_answers_supported_question_deterministically(monkeypatch):
    df = make_monthly_df()
    assert upload_df(df).status_code == 200

    def should_not_call_gemini(*a, **k):
        raise AssertionError("Gemini should not be called for a supported deterministic question")

    monkeypatch.setattr(main, "ask_with_llm_plan", should_not_call_gemini)
    r = client.post("/ask", json={
        "question": "What were total sales in the South region?",
        "history": [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}],
    })
    assert r.status_code == 200
    body = r.json()
    expected = df[df["Region"] == "South"]["Sales"].sum()
    assert body["answer"] == f"Total of 'Sales' for the requested filter is {expected:,.2f} (records: 12)."
    assert body["meta"]["filters"] == [{"column": "Region", "op": "eq", "value": "South"}]
    assert body["meta"]["calculation"] == "sum(Sales)"
    assert body["meta"]["record_count"] == 12


def test_ask_endpoint_falls_back_deterministically_on_llm_failure(monkeypatch):
    import llm_chat
    df = make_monthly_df()
    assert upload_df(df).status_code == 200

    def boom(*a, **k):
        raise llm_chat.LLMChatError("no key")

    monkeypatch.setattr(main, "ask_with_llm_plan", boom)
    r = client.post("/ask", json={"question": "Give summary of this dataset"})
    assert r.status_code == 200
    body = r.json()
    assert body["intent"] != "error"
    assert "Dataset contains" in body["answer"]
    assert body["meta"]["record_count"] == len(df)
    assert body["question"] == "Give summary of this dataset"
    assert "context_used" in body
