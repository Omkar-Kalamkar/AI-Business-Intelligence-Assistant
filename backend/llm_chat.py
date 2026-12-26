"""LLM-assisted query planning for the chatbot.

Gemini receives only dataset schema metadata and the question, and returns a
JSON query plan. The plan is validated and executed with pandas. No eval/exec
and no model-calculated numbers are used in responses.
"""
import json
import os
import urllib.error
import urllib.request

import pandas as pd

from chatbot_engine import (
    MAX_CHART_POINTS,
    MAX_TABLE_ROWS,
    _chart,
    _choose_category,
    _choose_date,
    _choose_metric,
    _classify_columns,
    _correlations,
    _format_number,
    _mentioned_column,
    _normalize,
    _numeric_series,
    _response,
    _table,
    profile_dataset,
    suggest_questions,
)
from config import load_env_file
from dashboard_builder import infer_columns

ALLOWED_AGGREGATIONS = {"sum", "mean", "min", "max", "count"}
ALLOWED_FILTER_OPS = {"eq", "neq", "gt", "gte", "lt", "lte", "contains", "in"}
ALLOWED_SORT_DIR = {"asc", "desc"}
ALLOWED_GRANULARITY = {"month", "year"}


class LLMChatError(Exception):
    """Raised when the LLM plan cannot be produced or applied."""


def _get_config():
    load_env_file()
    api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    model = (os.environ.get("GEMINI_MODEL") or "").strip() or "gemini-3.5-flash-lite"
    return api_key, model


def _sample_values(df, column, limit=20):
    series = df[column].dropna()
    if series.empty:
        return []
    # preserve order of appearance, unique
    values = []
    seen = set()
    for value in series.astype(str).tolist():
        cleaned = value.strip()
        if not cleaned or cleaned.lower() in seen:
            continue
        seen.add(cleaned.lower())
        values.append(cleaned[:80])
        if len(values) >= limit:
            break
    return values


def build_dataset_schema(df, sample_limit=20):
    meta = infer_columns(df)
    numeric, categorical, dates, text, boolean = _classify_columns(df)
    columns = []
    for item in meta:
        name = item["name"]
        col = {
            "name": name,
            "type": item.get("type"),
            "non_null": int(item.get("non_null", 0)),
        }
        if name not in numeric:
            col["sample_values"] = _sample_values(df, name, limit=sample_limit)
        columns.append(col)
    return {
        "row_count": int(len(df)),
        "column_count": int(len(df.columns)),
        "columns": columns,
        "numeric_columns": numeric,
        "categorical_columns": categorical,
        "date_columns": dates,
        "text_columns": text,
        "boolean_columns": boolean,
    }


def _last_user_questions(history, limit=3):
    questions = []
    for msg in reversed(history or []):
        if str(msg.get("role", "")).lower() == "user":
            content = str(msg.get("content") or "").strip()
            if content:
                questions.append(content)
        if len(questions) >= limit:
            break
    return list(reversed(questions))


def _build_prompt(schema, question, history):
    recent = _last_user_questions(history, limit=3)
    payload = {
        "task": "Return a JSON query plan for answering a dataset question. Do not calculate numbers.",
        "rules": [
            "Use only column names that exist in the schema.",
            "Return ONLY valid JSON. No markdown, no explanation.",
            "Never compute totals/averages/min/max/count yourself; specify the operation instead.",
            "Prefer a simple plan that can be executed with pandas filters/groupby/aggregation/sort.",
            "If the question is unrelated or cannot be answered from available columns, set intent to 'unsupported' and use empty operations.",
        ],
        "allowed_filter_ops": sorted(ALLOWED_FILTER_OPS),
        "allowed_aggregations": sorted(ALLOWED_AGGREGATIONS),
        "allowed_date_granularity": sorted(ALLOWED_GRANULARITY),
        "response_schema": {
            "intent": "string",
            "filters": [{"column": "string", "op": "string", "value": "string|number|list"}],
            "group_by": ["string"],
            "date_group": {"column": "string", "granularity": "month|year"},
            "metric": "string or null",
            "aggregation": "sum|mean|min|max|count or null",
            "sort": {"by": "value|label", "direction": "asc|desc"},
            "limit": "integer",
            "chart_type": "bar|line|none",
            "answer_template": "short string with no numbers",
        },
        "dataset_schema": schema,
        "last_user_questions": recent,
        "question": question,
    }
    return json.dumps(payload, ensure_ascii=False)


def _extract_json(text):
    text = (text or "").strip()
    if not text:
        raise LLMChatError("Empty model response.")
    # strip code fences
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    # try direct parse
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    # find first object
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except json.JSONDecodeError as exc:
            raise LLMChatError("Model response was not valid JSON.") from exc
    raise LLMChatError("Model response was not valid JSON.")


def _call_gemini(prompt, api_key, model, timeout=20):
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:generateContent?key={api_key}"
    )
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
        },
    }
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")[:300]
        raise LLMChatError(f"Gemini request failed ({exc.code}).") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise LLMChatError("Gemini request failed.") from exc

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise LLMChatError("Gemini response was not JSON.") from exc

    candidates = payload.get("candidates") or []
    for candidate in candidates:
        parts = (((candidate or {}).get("content") or {}).get("parts") or [])
        texts = [p.get("text") for p in parts if isinstance(p, dict) and p.get("text")]
        if texts:
            return "\n".join(texts)
    raise LLMChatError("Gemini response contained no text.")
def _normalize_name(name):
    return str(name or "").strip().lower()


def _resolve_column(name, columns):
    if not name:
        return None
    wanted = _normalize_name(name)
    by_lower = {str(c).lower(): str(c) for c in columns}
    if wanted in by_lower:
        return by_lower[wanted]
    # tolerate minor model variations by normalized token form
    wanted_norm = _normalize(name)
    for col in columns:
        if _normalize(col) == wanted_norm:
            return str(col)
    return None


def _validate_plan(plan, schema):
    if not isinstance(plan, dict):
        raise LLMChatError("Plan must be a JSON object.")
    columns = [c["name"] for c in schema.get("columns", [])]
    colset = set(columns)

    intent = str(plan.get("intent") or "query").strip().lower()[:40] or "query"
    validated = {
        "intent": intent,
        "filters": [],
        "group_by": [],
        "date_group": None,
        "metric": None,
        "aggregation": None,
        "sort": None,
        "limit": None,
        "chart_type": "none",
        "answer_template": str(plan.get("answer_template") or "").strip()[:200],
    }

    filters = plan.get("filters") or []
    if not isinstance(filters, list):
        raise LLMChatError("Plan filters must be a list.")
    for item in filters[:10]:
        if not isinstance(item, dict):
            continue
        col = _resolve_column(item.get("column"), columns)
        op = str(item.get("op") or "").strip().lower()
        if item.get("column") and not col:
            raise LLMChatError(f"Unknown filter column: {item.get('column')}")
        if not col or op not in ALLOWED_FILTER_OPS:
            continue
        value = item.get("value")
        if op == "in":
            if not isinstance(value, list) or not value:
                continue
            value = [str(v)[:200] for v in value[:50]]
        elif isinstance(value, (str, int, float, bool)):
            value = value if not isinstance(value, str) else value[:200]
        else:
            continue
        validated["filters"].append({"column": col, "op": op, "value": value})

    group_by = plan.get("group_by") or []
    if isinstance(group_by, str):
        group_by = [group_by]
    if not isinstance(group_by, list):
        group_by = []
    seen = set()
    for name in group_by[:2]:
        col = _resolve_column(name, columns)
        if name and not col:
            raise LLMChatError(f"Unknown group_by column: {name}")
        if col and col not in seen:
            validated["group_by"].append(col)
            seen.add(col)

    date_group = plan.get("date_group")
    if isinstance(date_group, dict):
        col = _resolve_column(date_group.get("column"), columns)
        gran = str(date_group.get("granularity") or "").strip().lower()
        if col and gran in ALLOWED_GRANULARITY and col in set(schema.get("date_columns") or []):
            validated["date_group"] = {"column": col, "granularity": gran}
            if col not in validated["group_by"]:
                validated["group_by"].insert(0, col)

    metric = plan.get("metric")
    if metric is not None and str(metric).strip():
        metric_col = _resolve_column(metric, columns)
        if not metric_col:
            raise LLMChatError(f"Unknown metric column: {metric}")
        validated["metric"] = metric_col

    aggregation = plan.get("aggregation")
    if aggregation is not None and str(aggregation).strip():
        agg = str(aggregation).strip().lower()
        if agg in ALLOWED_AGGREGATIONS:
            validated["aggregation"] = agg

    sort = plan.get("sort")
    if isinstance(sort, dict):
        by = str(sort.get("by") or "value").strip().lower()
        direction = str(sort.get("direction") or "desc").strip().lower()
        if by in {"value", "label"} and direction in ALLOWED_SORT_DIR:
            validated["sort"] = {"by": by, "direction": direction}

    limit = plan.get("limit")
    if isinstance(limit, int) and 1 <= limit <= MAX_TABLE_ROWS:
        validated["limit"] = limit
    else:
        validated["limit"] = MAX_TABLE_ROWS

    chart_type = str(plan.get("chart_type") or "none").strip().lower()
    if chart_type in {"bar", "line", "none"}:
        validated["chart_type"] = chart_type

    # sanity: aggregation on non-numeric metric (except count) is invalid
    if validated["aggregation"] and validated["aggregation"] != "count":
        if not validated["metric"] or validated["metric"] not in set(schema.get("numeric_columns") or []):
            # allow count without metric; others need numeric metric
            raise LLMChatError("Aggregation requires a numeric metric column.")

    # unsupported intent or empty plan with no actionable signal -> reject
    if validated["intent"] == "unsupported":
        raise LLMChatError("Model marked question as unsupported.")
    actionable = any([
        validated["filters"],
        validated["group_by"],
        validated["metric"],
        validated["aggregation"],
        validated["date_group"],
    ])
    if not actionable:
        raise LLMChatError("Plan has no actionable operations.")

    return validated


def _apply_filters(df, filters):
    out = df
    for flt in filters:
        col = flt["column"]
        op = flt["op"]
        value = flt["value"]
        series = out[col]
        if op == "eq":
            mask = series.astype(str).str.lower() == str(value).lower()
        elif op == "neq":
            mask = series.astype(str).str.lower() != str(value).lower()
        elif op == "contains":
            mask = series.astype(str).str.lower().str.contains(str(value).lower(), na=False)
        elif op == "in":
            wanted = {str(v).lower() for v in value}
            mask = series.astype(str).str.lower().isin(wanted)
        else:
            numeric_series = pd.to_numeric(series, errors="coerce")
            try:
                target = float(value)
            except (TypeError, ValueError):
                continue
            if op == "gt":
                mask = numeric_series > target
            elif op == "gte":
                mask = numeric_series >= target
            elif op == "lt":
                mask = numeric_series < target
            elif op == "lte":
                mask = numeric_series <= target
            else:
                continue
        out = out[mask]
    return out


def _format_filter_summary(filters):
    if not filters:
        return ""
    parts = []
    for flt in filters[:3]:
        val = flt["value"]
        if isinstance(val, list):
            val = ", ".join(str(v) for v in val[:3])
        parts.append(f"{flt['column']} {flt['op']} {val}")
    return " for " + "; ".join(parts)


def _execute_plan(df, plan):
    filtered = _apply_filters(df, plan["filters"])
    metric = plan["metric"]
    agg = plan["aggregation"]
    group_by = list(plan["group_by"])
    date_group = plan["date_group"]

    # handle date grouping by creating a period column
    work = filtered
    label_col = None
    if date_group:
        col = date_group["column"]
        parsed = pd.to_datetime(work_by_col(work, col), errors="coerce", format="mixed")
        period = parsed.dt.to_period("M" if date_group["granularity"] == "month" else "Y").astype(str)
        work = work.copy()
        label_col = f"__{col}_{date_group['granularity']}__"
        work[label_col] = period
        work = work[parsed.notna()]
        # replace date col in group_by with label_col
        group_by = [label_col if g == col else g for g in group_by]
        display_group = date_group["column"]
    else:
        display_group = group_by[0] if group_by else None

    # no grouping: scalar aggregation
    if not group_by:
        if not agg:
            # default to count of rows when only filters present
            agg = "count"
        if agg == "count":
            value = int(len(work))
            metric_label = metric or "records"
            answer = f"Count of {metric_label}{_format_filter_summary(plan['filters'])} is {value:,}."
            table = _table(["metric", "value"], [{"metric": f"count({metric_label})", "value": value}])
            return _response(answer, plan["intent"] or "count", table=table, suggestions=suggest_questions(profile_dataset(df)))
        if not metric:
            raise LLMChatError("Metric required for aggregation.")
        series = _numeric_series(work, metric)
        if series.empty:
            return _response(
                f"No valid numeric values found for '{metric}'{_format_filter_summary(plan['filters'])}.",
                plan["intent"] or "aggregate",
                suggestions=suggest_questions(profile_dataset(df)),
            )
        if agg == "sum":
            value = float(series.sum())
        elif agg == "mean":
            value = float(series.mean())
        elif agg == "min":
            value = float(series.min())
        elif agg == "max":
            value = float(series.max())
        else:
            raise LLMChatError("Unsupported aggregation.")
        label = {"sum": "Total", "mean": "Average", "min": "Minimum", "max": "Maximum"}[agg]
        answer = f"{label} of '{metric}'{_format_filter_summary(plan['filters'])} is {value:,.2f} (based on {series.count():,} valid records)."
        table = _table(["metric", "value", "records"], [{"metric": f"{agg}({metric})", "value": round(value, 2), "records": int(series.count())}])
        return _response(answer, plan["intent"] or agg, table=table, suggestions=suggest_questions(profile_dataset(df)))

    # grouped aggregation
    if agg == "count" or (agg is None and not metric):
        grouped = work.groupby(group_by, dropna=False).size().reset_index(name="value")
        value_name = "count"
        agg_label = "count"
    else:
        if not metric:
            # pick a numeric metric as fallback? no, be explicit
            raise LLMChatError("Metric required for grouped aggregation.")
        if not agg:
            agg = "sum"
        series = pd.to_numeric(work[metric], errors="coerce")
        work2 = work.copy()
        work2["__metric__"] = series
        grouped = work2.groupby(group_by, dropna=False)["__metric__"].agg(agg).reset_index(name="value")
        value_name = metric
        agg_label = agg

    if grouped.empty:
        return _response(
            f"No results found{_format_filter_summary(plan['filters'])}.",
            plan["intent"] or "grouped",
            suggestions=suggest_questions(profile_dataset(df)),
        )

    # determine label column for output
    out_label_col = group_by[0]
    if len(group_by) > 1:
        grouped["__label__"] = grouped[group_by].astype(str).agg(" | ".join, axis=1)
        out_label_col = "__label__"
        display_group = " | ".join(group_by)

    sort = plan["sort"] or {"by": "value", "direction": "desc"}
    sort_col = "value" if sort["by"] == "value" else out_label_col
    grouped = grouped.sort_values(sort_col, ascending=(sort["direction"] == "asc"))

    # for date trends keep chronological order by default
    if date_group and (plan["sort"] is None):
        grouped = grouped.sort_values(out_label_col, ascending=True)

    limited = grouped.head(plan["limit"] or MAX_TABLE_ROWS)
    rows = []
    for _, row in limited.iterrows():
        label = row[out_label_col]
        if label_col and out_label_col == label_col:
            label = row[label_col]
        rows.append({"label": str(label), "value": round(float(row["value"]), 2) if pd.notna(row["value"]) else 0})

    display_group_name = display_group or "group"
    table = _table([display_group_name, f"{agg_label}({value_name})" if metric else "count"], [
        {display_group_name: r["label"], f"{agg_label}({value_name})" if metric else "count": r["value"]} for r in rows
    ])

    chart = None
    chart_type = plan["chart_type"]
    if chart_type == "none":
        chart_type = "line" if date_group else ("bar" if len(rows) > 1 else "none")
    if chart_type in {"bar", "line"} and rows:
        title_metric = metric or "records"
        chart = _chart(chart_type, f"{agg_label}({title_metric}) by {display_group_name}", display_group_name, title_metric, rows)

    # build deterministic answer from computed values
    top = rows[-1] if (sort.get("direction") == "asc" and rows) else (rows[0] if rows else None)
    bottom = rows[0] if (sort.get("direction") == "asc" and rows) else (rows[-1] if rows else None)
    parts = [f"{agg_label.title()} of '{value_name}' grouped by '{display_group_name}'{_format_filter_summary(plan['filters'])} ({len(grouped)} group(s))."]
    if top:
        parts.append(f"Top: {top['label']} = {_format_number(top['value'])}.")
    if bottom and bottom is not top:
        parts.append(f"Bottom: {bottom['label']} = {_format_number(bottom['value'])}.")
    if agg == "count" and not metric:
        parts[0] = f"Count grouped by '{display_group_name}'{_format_filter_summary(plan['filters'])} ({len(grouped)} group(s))."

    return _response(" ".join(parts), plan["intent"] or "grouped", table=table, chart=chart, suggestions=suggest_questions(profile_dataset(df)))


def work_by_col(df, col):
    return df[col]


def ask_with_llm_plan(df, question, history=None):
    """Return chatbot response using Gemini-planned pandas execution.

    Raises LLMChatError when planning/execution cannot be completed.
    """
    if df is None or df.empty:
        raise LLMChatError("Dataset is empty.")
    question = (question or "").strip()
    if not question:
        raise LLMChatError("Question is empty.")

    api_key, model = _get_config()
    if not api_key:
        raise LLMChatError("GEMINI_API_KEY is not configured.")

    schema = build_dataset_schema(df, sample_limit=20)
    prompt = _build_prompt(schema, question, history or [])
    raw = _call_gemini(prompt, api_key=api_key, model=model)
    plan = _extract_json(raw)
    validated = _validate_plan(plan, schema)

    # Ensure metric default for common aggregate intents when model omitted it
    if validated["aggregation"] in {"sum", "mean", "min", "max"} and not validated["metric"]:
        metric = _choose_metric(profile_dataset(df), question)
        if metric:
            validated["metric"] = metric
        else:
            raise LLMChatError("No numeric metric available.")

    # For grouped queries without aggregation but with numeric hint, default to sum
    if validated["group_by"] and not validated["aggregation"]:
        if validated["metric"] and validated["metric"] in set(schema.get("numeric_columns") or []):
            validated["aggregation"] = "sum"
        else:
            validated["aggregation"] = "count"

    result = _execute_plan(df, validated)
    # attach safe debug metadata-free shape only; keep response contract
    return result
