import pandas as pd
from fastapi.testclient import TestClient

import main
import llm_chat

client = TestClient(main.app)


def upload_df(df, filename="data.csv"):
    content = df.to_csv(index=False).encode("utf-8")
    r = client.post("/upload", files={"file": (filename, content, "text/csv")})
    assert r.status_code == 200
    return r.json()


def make_df():
    return pd.DataFrame({
        "Date": ["2025-01-01", "2025-01-02", "2025-02-01"],
        "Region": ["North", "South", "North"],
        "Sales": [100, 200, 150],
    })


def _plan(df_in, **overrides):
    plan = {
        "mode": "query",
        "intent": "aggregate",
        "filters": [],
        "group_by": [],
        "date_group": None,
        "metric": "Sales",
        "aggregation": "sum",
        "sort": None,
        "limit": 20,
        "chart_type": "none",
    }
    plan.update(overrides)
    return llm_chat._execute_plan(
        df_in,
        llm_chat._validate_plan(plan, llm_chat.build_dataset_schema(df_in)),
        date_columns=["Date"],
    )


def test_chat_mode_no_figures(monkeypatch):
    upload_df(make_df(), "modes.csv")

    def fake(df, question, history=None):
        return {
            "answer": "Hello! I can help you explore this dataset.",
            "intent": "chat",
            "table": None,
            "chart": None,
            "suggestions": [],
            "meta": {"columns_used": [], "filters": [], "calculation": "none (chat response)", "record_count": None},
        }

    monkeypatch.setattr(main, "ask_with_llm_plan", fake)
    r = client.post("/chatbot/ask", json={"question": "hello"})
    assert r.status_code == 200
    body = r.json()
    assert body["intent"] == "chat"
    assert body["answer"] == "Hello! I can help you explore this dataset."
    assert not any(ch.isdigit() for ch in body["answer"])
    assert body["meta"]["calculation"] == "none (chat response)"


def test_unknown_mode_message(monkeypatch):
    upload_df(make_df(), "unknown.csv")

    def fake(df, question, history=None):
        return {
            "answer": "I don't know that from this dataset. There is no customer satisfaction column.",
            "intent": "unknown",
            "table": None,
            "chart": None,
            "suggestions": [],
            "meta": {"columns_used": [], "filters": [], "calculation": "unknown (unsupported by dataset)", "record_count": 3},
        }

    monkeypatch.setattr(main, "ask_with_llm_plan", fake)
    r = client.post("/chatbot/ask", json={"question": "what is customer satisfaction?"})
    body = r.json()
    assert body["intent"] == "unknown"
    assert body["answer"].startswith("I don't know that from this dataset")
    assert "customer satisfaction" in body["answer"].lower()


def test_clarify_mode(monkeypatch):
    upload_df(make_df(), "clarify.csv")

    def fake(df, question, history=None):
        return {
            "answer": "Which metric should I use?",
            "intent": "clarify",
            "table": None,
            "chart": None,
            "suggestions": [],
            "meta": {"columns_used": [], "filters": [], "calculation": "none (clarification needed)", "record_count": None},
        }

    monkeypatch.setattr(main, "ask_with_llm_plan", fake)
    r = client.post("/ask", json={"question": "which one is best?"})
    body = r.json()
    assert body["intent"] == "clarify"
    assert body["answer"].endswith("?")
    assert body["meta"]["columns_used"] == []


def test_no_match_filter_returns_message(monkeypatch):
    df = make_df()
    upload_df(df, "nomatch.csv")
    monkeypatch.setattr(main, "ask_with_llm_plan", lambda d, q, history=None: _plan(d, filters=[{"column": "Region", "op": "eq", "value": "West"}]))

    r = client.post("/chatbot/ask", json={"question": "total sales in West"})
    body = r.json()
    assert body["answer"] == "No matching records were found for the requested filters."
    assert body["meta"]["record_count"] == 0
    assert body["meta"]["filters"][0]["column"] == "Region"


def test_llm_unavailable_uses_deterministic_fallback(monkeypatch):
    upload_df(make_df(), "nofallback.csv")

    def boom(df, question, history=None):
        raise llm_chat.LLMChatError("Gemini down")

    monkeypatch.setattr(main, "ask_with_llm_plan", boom)
    for route in ["/chatbot/ask", "/ask"]:
        r = client.post(route, json={"question": "total sales"})
        assert r.status_code == 200
        body = r.json()
        assert body["intent"] != "error"
        assert "450" in body["answer"]
        assert body["meta"]["record_count"] == 3
        assert body["meta"]["calculation"]

    r = client.post("/chatbot/ask", json={"question": "what is customer satisfaction?"})
    body = r.json()
    assert r.status_code == 200
    assert body["intent"] in {"missing_columns", "clarify", "unsupported", "unknown"}
    assert "could not answer that question from the available data" not in body["answer"].lower()


def test_query_meta_present_and_pandas_numbers(monkeypatch):
    df = make_df()
    upload_df(df, "meta.csv")
    monkeypatch.setattr(main, "ask_with_llm_plan", lambda d, q, history=None: _plan(d, filters=[{"column": "Region", "op": "eq", "value": "North"}]))

    r = client.post("/ask", json={"question": "total sales in North"})
    body = r.json()
    assert "250.00" in body["answer"]
    assert body["meta"]["columns_used"] == ["Sales", "Region"]
    assert body["meta"]["filters"] == [{"column": "Region", "op": "eq", "value": "North"}]
    assert body["meta"]["calculation"] == "sum(Sales)"
    assert body["meta"]["record_count"] == 2


def test_date_filter_and_monthly_group(monkeypatch):
    df = make_df()
    upload_df(df, "dates.csv")
    monkeypatch.setattr(
        main,
        "ask_with_llm_plan",
        lambda d, q, history=None: _plan(
            d,
            filters=[{"column": "Date", "op": "gte", "value": "2025-01-02"}],
            date_group={"column": "Date", "granularity": "month"},
        ),
    )

    r = client.post("/chatbot/ask", json={"question": "monthly sales since January 2"})
    body = r.json()
    assert body["meta"]["record_count"] == 2
    assert body["meta"]["filters"] == [{"column": "Date", "op": "gte", "value": "2025-01-02"}]
    assert "Date" in body["meta"]["columns_used"]
    assert body["chart"]["type"] == "line"
    assert body["chart"]["data"][0]["value"] == 200.0


def test_gemini_json_modes_validated():
    schema = llm_chat.build_dataset_schema(make_df())
    try:
        llm_chat._validate_plan({"mode": "chat", "reply": "Total is 100."}, schema)
        assert False, "should have raised"
    except llm_chat.LLMChatError:
        pass

    plan = llm_chat._validate_plan({"mode": "unknown", "reason": "No profit column exists."}, schema)
    assert plan["reply"].startswith("I don't know that from this dataset")
    assert "No profit column exists." in plan["reply"]

    plan = llm_chat._validate_plan({"mode": "clarify", "reply": "Which region do you mean?"}, schema)
    assert plan["mode"] == "clarify"

    try:
        llm_chat._validate_plan({"mode": "query", "intent": "aggregate"}, schema)
        assert False, "empty query plan should be rejected"
    except llm_chat.LLMChatError:
        pass
