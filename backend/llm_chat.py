"""LLM-assisted query planning for the chatbot.

Gemini receives only dataset schema metadata and the question, and returns a
JSON query plan. The plan is validated and executed with pandas. No eval/exec
and no model-calculated numbers are used in responses.
"""
import json
import os
import re
import urllib.error
import urllib.request

import pandas as pd

from chatbot_engine import (
    MAX_CHART_POINTS,
    MAX_TABLE_ROWS,
    _chart,
    _choose_metric,
    _format_number,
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
ALLOWED_MODES = {"query", "chat", "clarify", "unknown"}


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
    from chatbot_engine import _classify_columns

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
        "task": "Decide how to handle a dataset question and return JSON only.",
        "modes": {
            "query": "Use for data questions answerable from schema/columns. Return a pandas-executable plan. Do not calculate numbers.",
            "chat": "Use for greetings or help requests. Reply must not include any data figures.",
            "clarify": "Use when the question is ambiguous and one short clarification is needed. Ask one short question only.",
            "unknown": "Use when the question cannot be answered from this dataset. Provide a short reason.",
        },
        "rules": [
            "Return ONLY valid JSON. No markdown, no explanation.",
            "Set mode to one of: query, chat, clarify, unknown.",
            "For query: use only existing column names, never compute numbers, and prefer simple filters/groupby/aggregation/sort.",
            "For chat/clarify/unknown: do not include any numbers, totals, averages, counts, or data figures in reply.",
            "For clarify: reply must be one short question.",
            "For unknown: reply must start with \"I don't know that from this dataset\" and include the reason.",
        ],
        "allowed_filter_ops": sorted(ALLOWED_FILTER_OPS),
        "allowed_aggregations": sorted(ALLOWED_AGGREGATIONS),
        "allowed_date_granularity": sorted(ALLOWED_GRANULARITY),
        "response_schema": {
            "mode": "query|chat|clarify|unknown",
            "reply": "string (required for chat/clarify/unknown, optional for query)",
            "reason": "string (required for unknown)",
            "intent": "string (for query)",
            "filters": [{"column": "string", "op": "string", "value": "string|number|list"}],
            "group_by": ["string"],
            "date_group": {"column": "string", "granularity": "month|year"},
            "metric": "string or null",
            "aggregation": "sum|mean|min|max|count or null",
            "sort": {"by": "value|label", "direction": "asc|desc"},
            "limit": "integer",
            "chart_type": "bar|line|none",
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
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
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
        raise LLMChatError(f"Gemini request failed ({exc.code}): {detail}") from exc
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
    wanted_norm = _normalize(name)
    for col in columns:
        if _normalize(col) == wanted_norm:
            return str(col)
    return None


def _has_data_figures(text):
    return bool(re.search(r"\d", str(text or "")))


def _meta(columns_used=None, filters=None, calculation=None, record_count=None):
    return {
        "columns_used": [str(c) for c in (columns_used or [])],
        "filters": filters or [],
        "calculation": str(calculation or "none"),
        "record_count": record_count,
    }


def _with_meta(result, meta):
    result["meta"] = meta
    result["explanation"] = meta
    return result


def _validate_plan(plan, schema):
    if not isinstance(plan, dict):
        raise LLMChatError("Plan must be a JSON object.")
    columns = [c["name"] for c in schema.get("columns", [])]
    mode = str(plan.get("mode") or "").strip().lower()
    if not mode:
        mode = "unknown" if str(plan.get("intent") or "").strip().lower() == "unsupported" else "query"
    if mode not in ALLOWED_MODES:
        raise LLMChatError("Invalid response mode.")

    if mode in {"chat", "clarify", "unknown"}:
        reply = str(plan.get("reply") or plan.get("answer") or "").strip()
        reason = str(plan.get("reason") or "").strip()
        if mode == "unknown":
            if not reason and reply.lower().startswith("i don't know that from this dataset"):
                reason = reply.split(".", 1)[1].strip() or "The requested information is not available in the dataset columns."
            if not reason:
                raise LLMChatError("Unknown response missing reason.")
            reply = f"I don't know that from this dataset. {reason}".strip()
        if not reply:
            raise LLMChatError("Response missing reply text.")
        if _has_data_figures(reply):
            raise LLMChatError("Non-query reply contained data figures.")
        if mode == "clarify":
            reply = reply.split("\n")[0].strip()
        return {"mode": mode, "reply": reply, "reason": reason}

    intent = str(plan.get("intent") or "query").strip().lower()[:40] or "query"
    validated = {
        "mode": "query",
        "intent": intent,
        "filters": [],
        "group_by": [],
        "date_group": None,
        "metric": None,
        "aggregation": None,
        "sort": None,
        "limit": None,
        "chart_type": "none",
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

    if validated["aggregation"] and validated["aggregation"] != "count":
        if not validated["metric"] or validated["metric"] not in set(schema.get("numeric_columns") or []):
            raise LLMChatError("Aggregation requires a numeric metric column.")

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


def _apply_filters(df, filters, date_columns=None):
    out = df
    date_columns = set(date_columns or [])
    for flt in filters:
        col = flt.get("column")
        op = str(flt.get("op") or "").strip().lower()
        value = flt.get("value")
        if col not in out.columns:
            raise LLMChatError(f"Invalid filter column: {col}")
        if op not in ALLOWED_FILTER_OPS:
            raise LLMChatError(f"Invalid filter operator: {op}")
        series = out[col]
        if op == "eq":
            mask = series.astype(str).str.lower() == str(value).lower()
        elif op == "neq":
            mask = series.astype(str).str.lower() != str(value).lower()
        elif op == "contains":
            if value is None or isinstance(value, (list, dict)):
                raise LLMChatError(f"Invalid filter value for {col}")
            mask = series.astype(str).str.lower().str.contains(str(value).lower(), na=False)
        elif op == "in":
            if not isinstance(value, list) or not value:
                raise LLMChatError(f"Invalid filter value for {col}")
            wanted = {str(v).lower() for v in value}
            mask = series.astype(str).str.lower().isin(wanted)
        else:
            if isinstance(value, (list, dict)) or value is None or str(value).strip() == "":
                raise LLMChatError(f"Invalid filter value for {col}")
            if col in date_columns or pd.api.types.is_datetime64_any_dtype(series):
                left = pd.to_datetime(series, errors="coerce", format="mixed")
                right = pd.to_datetime(value, errors="coerce", format="mixed")
                if pd.isna(right):
                    raise LLMChatError(f"Invalid date filter value for {col}: {value}")
                if op == "gt":
                    mask = left > right
                elif op == "gte":
                    mask = left >= right
                elif op == "lt":
                    mask = left < right
                elif op == "lte":
                    mask = left <= right
                else:
                    raise LLMChatError(f"Invalid filter operator: {op}")
            else:
                numeric_series = pd.to_numeric(series, errors="coerce")
                try:
                    target = float(value)
                except (TypeError, ValueError):
                    left = pd.to_datetime(series, errors="coerce", format="mixed")
                    right = pd.to_datetime(value, errors="coerce", format="mixed")
                    if pd.isna(right) or left.notna().sum() == 0:
                        raise LLMChatError(f"Invalid filter value for {col}: {value}")
                    if op == "gt":
                        mask = left > right
                    elif op == "gte":
                        mask = left >= right
                    elif op == "lt":
                        mask = left < right
                    elif op == "lte":
                        mask = left <= right
                    else:
                        raise LLMChatError(f"Invalid filter operator: {op}")
                else:
                    if op == "gt":
                        mask = numeric_series > target
                    elif op == "gte":
                        mask = numeric_series >= target
                    elif op == "lt":
                        mask = numeric_series < target
                    elif op == "lte":
                        mask = numeric_series <= target
                    else:
                        raise LLMChatError(f"Invalid filter operator: {op}")
        out = out[mask.fillna(False)] if hasattr(mask, "fillna") else out[mask]
    return out


def _filter_meta(filters):
    return [
        {"column": f["column"], "op": f["op"], "value": f["value"]}
        for f in (filters or [])
    ]


def _no_match_result(df, plan):
    meta = _meta(
        columns_used=[f["column"] for f in plan.get("filters", [])],
        filters=_filter_meta(plan.get("filters")),
        calculation="no matching records after filters",
        record_count=0,
    )
    res = _response(
        "No matching records were found for the requested filters.",
        plan.get("intent") or "no_match",
        suggestions=suggest_questions(profile_dataset(df)),
    )
    return _with_meta(res, meta)


def _execute_plan(df, plan, date_columns=None):
    filtered = _apply_filters(df, plan["filters"], date_columns=date_columns)
    metric = plan["metric"]
    agg = plan["aggregation"]
    group_by = list(plan["group_by"])
    date_group = plan["date_group"]

    work = filtered
    label_col = None
    display_group = group_by[0] if group_by else None
    if date_group:
        col = date_group["column"]
        parsed = pd.to_datetime(work[col], errors="coerce", format="mixed")
        period = parsed.dt.to_period("M" if date_group["granularity"] == "month" else "Y").astype(str)
        work = work.copy()
        label_col = f"__{col}_{date_group['granularity']}__"
        work[label_col] = period
        work = work[parsed.notna()]
        group_by = [label_col if g == col else g for g in group_by]
        display_group = date_group["column"]

    if not group_by:
        if not agg:
            agg = "count"
        columns_used = []
        if metric:
            columns_used.append(metric)
        columns_used.extend(f["column"] for f in plan["filters"])
        columns_used = list(dict.fromkeys(columns_used))
        meta = _meta(
            columns_used=columns_used,
            filters=_filter_meta(plan["filters"]),
            calculation=f"{agg}({metric or 'records'})",
            record_count=int(len(work)),
        )
        if len(work) == 0:
            return _no_match_result(df, plan)
        if agg == "count":
            value = int(len(work))
            metric_label = metric or "records"
            answer = f"Count of {metric_label} is {value:,}."
            table = _table(["metric", "value"], [{"metric": f"count({metric_label})", "value": value}])
            return _with_meta(_response(answer, plan["intent"] or "count", table=table, suggestions=suggest_questions(profile_dataset(df))), meta)
        if not metric:
            raise LLMChatError("Metric required for aggregation.")
        series = _numeric_series(work, metric)
        if series.empty:
            no_num_meta = _meta(
                columns_used=columns_used or [metric],
                filters=_filter_meta(plan["filters"]),
                calculation=f"{agg}({metric}) on non-empty numeric values",
                record_count=0,
            )
            return _with_meta(_response(f"No matching numeric records were found for '{metric}'.", plan["intent"] or "aggregate", suggestions=suggest_questions(profile_dataset(df))), no_num_meta)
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
        answer = f"{label} of '{metric}' is {value:,.2f}."
        table = _table(["metric", "value", "records"], [{"metric": f"{agg}({metric})", "value": round(value, 2), "records": int(series.count())}])
        return _with_meta(_response(answer, plan["intent"] or agg, table=table, suggestions=suggest_questions(profile_dataset(df))), meta)

    if agg == "count" or (agg is None and not metric):
        grouped = work.groupby(group_by, dropna=False).size().reset_index(name="value")
        value_name = "count"
        agg_label = "count"
    else:
        if not metric:
            raise LLMChatError("Metric required for grouped aggregation.")
        if not agg:
            agg = "sum"
        series = pd.to_numeric(work[metric], errors="coerce")
        work2 = work.copy()
        work2["__metric__"] = series
        grouped = work2.groupby(group_by, dropna=False)["__metric__"].agg(agg).reset_index(name="value")
        value_name = metric
        agg_label = agg

    used_cols = list(dict.fromkeys(([metric] if metric else []) + group_by + [f["column"] for f in plan["filters"]]))
    used_cols = [c for c in used_cols if not (isinstance(c, str) and c.startswith("__") and c.endswith("__"))]
    if date_group and date_group["column"] not in used_cols:
        used_cols.insert(0, date_group["column"])
    meta = _meta(
        columns_used=used_cols,
        filters=_filter_meta(plan["filters"]),
        calculation=f"{agg_label}({value_name}) grouped by {display_group or group_by[0]}",
        record_count=int(len(work)),
    )

    if grouped.empty:
        return _with_meta(_response("No matching records were found for the requested filters.", plan["intent"] or "grouped", suggestions=suggest_questions(profile_dataset(df))), meta)

    out_label_col = group_by[0]
    if len(group_by) > 1:
        grouped["__label__"] = grouped[group_by].astype(str).agg(" | ".join, axis=1)
        out_label_col = "__label__"
        display_group = " | ".join([g for g in group_by if not (isinstance(g, str) and g.startswith("__"))])

    sort = plan["sort"] or {"by": "value", "direction": "desc"}
    sort_col = "value" if sort["by"] == "value" else out_label_col
    grouped = grouped.sort_values(sort_col, ascending=(sort["direction"] == "asc"))
    if date_group and (plan["sort"] is None):
        grouped = grouped.sort_values(out_label_col, ascending=True)

    limited = grouped.head(plan["limit"] or MAX_TABLE_ROWS)
    rows = []
    for _, row in limited.iterrows():
        label = row[out_label_col]
        if label_col and out_label_col == label_col:
            label = row[label_col]
        val = row["value"]
        rows.append({"label": str(label), "value": round(float(val), 2) if pd.notna(val) else 0})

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

    top = rows[-1] if (sort.get("direction") == "asc" and rows) else (rows[0] if rows else None)
    bottom = rows[0] if (sort.get("direction") == "asc" and rows) else (rows[-1] if rows else None)
    parts = [f"{agg_label.title()} of '{value_name}' grouped by '{display_group_name}' ({len(grouped)} group(s))."]
    if top:
        parts.append(f"Top: {top['label']} = {_format_number(top['value'])}.")
    if bottom and bottom is not top:
        parts.append(f"Bottom: {bottom['label']} = {_format_number(bottom['value'])}.")
    if agg == "count" and not metric:
        parts[0] = f"Count grouped by '{display_group_name}' ({len(grouped)} group(s))."

    return _with_meta(_response(" ".join(parts), plan["intent"] or "grouped", table=table, chart=chart, suggestions=suggest_questions(profile_dataset(df))), meta)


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

    if validated.get("mode") in {"chat", "clarify", "unknown"}:
        meta = _meta(columns_used=[], filters=[], calculation="none (non-data response)", record_count=None)
        return _with_meta(_response(validated["reply"], validated["mode"], suggestions=suggest_questions(profile_dataset(df))), meta)

    if validated["aggregation"] in {"sum", "mean", "min", "max"} and not validated["metric"]:
        metric = _choose_metric(profile_dataset(df), question)
        if metric:
            validated["metric"] = metric
        else:
            raise LLMChatError("No numeric metric available.")

    if validated["group_by"] and not validated["aggregation"]:
        if validated["metric"] and validated["metric"] in set(schema.get("numeric_columns") or []):
            validated["aggregation"] = "sum"
        else:
            validated["aggregation"] = "count"

    result = _execute_plan(df, validated, date_columns=schema.get("date_columns") or [])
    return result
