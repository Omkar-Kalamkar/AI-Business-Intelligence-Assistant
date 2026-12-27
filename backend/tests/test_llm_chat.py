import pandas as pd

import llm_chat


def sample_df():
    return pd.DataFrame({
        "Date": ["2025-01-01", "2025-01-15", "2025-02-01", "2025-02-20"],
        "Region": ["South", "North", "South", "East"],
        "Product": ["Tablet", "Laptop", "Tablet", "Mobile"],
        "Sales": [100.0, 200.0, 150.0, 300.0],
        "Profit": [10.0, 40.0, 20.0, 50.0],
        "Quantity": [1, 2, 3, 4],
    })


def test_build_dataset_schema_has_columns_and_samples():
    schema = llm_chat.build_dataset_schema(sample_df(), sample_limit=20)
    names = [c["name"] for c in schema["columns"]]
    assert names == ["Date", "Region", "Product", "Sales", "Profit", "Quantity"]
    region = next(c for c in schema["columns"] if c["name"] == "Region")
    assert "South" in region["sample_values"]
    sales = next(c for c in schema["columns"] if c["name"] == "Sales")
    assert "sample_values" not in sales
    assert "Sales" in schema["numeric_columns"]
    assert "Date" in schema["date_columns"]


def test_validate_plan_rejects_unknown_columns():
    schema = llm_chat.build_dataset_schema(sample_df())
    bad = {
        "intent": "sum",
        "filters": [{"column": "Nope", "op": "eq", "value": "x"}],
        "metric": "Sales",
        "aggregation": "sum",
    }
    try:
        llm_chat._validate_plan(bad, schema)
        assert False, "expected error"
    except llm_chat.LLMChatError:
        pass


def test_execute_plan_filters_and_sums_without_model_math():
    schema = llm_chat.build_dataset_schema(sample_df())
    plan = llm_chat._validate_plan({
        "intent": "total_sales",
        "filters": [{"column": "Region", "op": "eq", "value": "South"}],
        "group_by": [],
        "metric": "Sales",
        "aggregation": "sum",
        "sort": {"by": "value", "direction": "desc"},
        "limit": 10,
        "chart_type": "none",
    }, schema)
    result = llm_chat._execute_plan(sample_df(), plan, date_columns=schema.get("date_columns"))
    assert "Total of 'Sales'" in result["answer"]
    assert "250.00" in result["answer"]
    assert result["meta"]["filters"] == [{"column": "Region", "op": "eq", "value": "South"}]
    assert result["meta"]["record_count"] == 2
    assert result["table"]["rows"][0]["value"] == 250.0
    assert result["chart"] is None


def test_execute_plan_grouped_count():
    schema = llm_chat.build_dataset_schema(sample_df())
    plan = llm_chat._validate_plan({
        "intent": "count_by_region",
        "filters": [{"column": "Product", "op": "eq", "value": "Tablet"}],
        "group_by": ["Region"],
        "metric": "Quantity",
        "aggregation": "sum",
        "sort": {"by": "value", "direction": "desc"},
        "limit": 10,
        "chart_type": "bar",
    }, schema)
    result = llm_chat._execute_plan(sample_df(), plan, date_columns=schema.get("date_columns"))
    assert "South" in result["answer"]
    assert result["table"]["rows"][0]["Region"] == "South"
    assert result["table"]["rows"][0]["sum(Quantity)"] == 4.0


def test_execute_plan_month_grouping_and_min():
    schema = llm_chat.build_dataset_schema(sample_df())
    plan = llm_chat._validate_plan({
        "intent": "monthly_min_profit",
        "filters": [],
        "group_by": [],
        "date_group": {"column": "Date", "granularity": "month"},
        "metric": "Profit",
        "aggregation": "min",
        "sort": {"by": "value", "direction": "asc"},
        "limit": 10,
        "chart_type": "line",
    }, schema)
    result = llm_chat._execute_plan(sample_df(), plan, date_columns=schema.get("date_columns"))
    # lowest month is 2025-01 with min profit 10
    assert "2025-01" in result["answer"]
    assert result["chart"]["type"] == "line"
    assert result["table"]["rows"][0]["Date"] == "2025-01"


def test_apply_filters_date_comparison_works():
    df = sample_df()
    filters = [{"column": "Date", "op": "gte", "value": "2025-02-01"}]
    out = llm_chat._apply_filters(df, filters, date_columns=["Date"])
    assert out["Date"].tolist() == ["2025-02-01", "2025-02-20"]


def test_apply_filters_raises_on_invalid_filter():
    df = sample_df()
    bad_cases = [
        [{"column": "Missing", "op": "eq", "value": "x"}],
        [{"column": "Region", "op": "badop", "value": "x"}],
        [{"column": "Date", "op": "gte", "value": "not-a-date"}],
        [{"column": "Sales", "op": "gt", "value": "NaNish"}],
        [{"column": "Region", "op": "in", "value": "South"}],
    ]
    for filters in bad_cases:
        try:
            llm_chat._apply_filters(df, filters, date_columns=["Date"])
            assert False, f"expected error for {filters}"
        except llm_chat.LLMChatError:
            pass


def test_ask_with_llm_plan_uses_gemini_and_returns_safe_shape(monkeypatch):
    df = sample_df()
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.5-flash-lite")

    captured = {}

    def fake_call(prompt, api_key, model, timeout=20):
        captured["prompt"] = prompt
        captured["api_key"] = api_key
        captured["model"] = model
        return '{"intent":"south_sales","filters":[{"column":"Region","op":"eq","value":"South"}],"group_by":[],"metric":"Sales","aggregation":"sum","sort":{"by":"value","direction":"desc"},"limit":10,"chart_type":"none"}'

    monkeypatch.setattr(llm_chat, "_call_gemini", fake_call)

    result = llm_chat.ask_with_llm_plan(df, "What were total sales in the South region?", history=[
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
        {"role": "user", "content": "previous question"},
    ])

    assert captured["api_key"] == "test-key"
    assert captured["model"] == "gemini-3.5-flash-lite"
    assert "South" in captured["prompt"]
    assert "What were total sales in the South region?" in captured["prompt"]
    assert "previous question" in captured["prompt"]
    # no raw data rows leaked as full dataset; prompt contains schema/samples only
    assert "Tablet" in captured["prompt"]  # sample value ok
    assert result["intent"] == "south_sales"
    assert "250.00" in result["answer"]
    assert result["table"]["rows"][0]["value"] == 250.0
    assert "suggestions" in result


def test_ask_with_llm_plan_raises_when_key_missing(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    try:
        llm_chat.ask_with_llm_plan(sample_df(), "total sales")
        assert False, "expected error"
    except llm_chat.LLMChatError as e:
        assert "GEMINI_API_KEY" in str(e)


def test_ask_with_llm_plan_rejects_bad_json(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(llm_chat, "_call_gemini", lambda *a, **k: "not json")
    try:
        llm_chat.ask_with_llm_plan(sample_df(), "total sales")
        assert False, "expected error"
    except llm_chat.LLMChatError:
        pass
