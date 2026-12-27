"""Dynamic dataset understanding and grounded question answering for the mini chatbot.

All numerical results are calculated directly from the active pandas DataFrame using
validated, predefined analytical operations. No LLM-generated code is executed and
no business-specific column names are assumed.
"""
import math
import re

import pandas as pd

from ai_assistant import answer_question
from dashboard_builder import infer_columns

MAX_TABLE_ROWS = 20
MAX_CHART_POINTS = 12
CORRELATION_THRESHOLD = 0.5

FIELD_TERMS = {
    "profit", "region", "revenue", "sale", "customer", "product", "quantity",
    "cost", "price", "employee", "salary", "stock", "inventory", "discount",
    "margin", "order", "warehouse", "account", "fee", "amount", "department",
    "unit", "sku", "category", "date", "month", "year",
}


def _format_number(value):
    if value is None:
        return "N/A"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if pd.isna(number) or not math.isfinite(number):
        return "N/A"
    if abs(number - round(number)) < 1e-9:
        return f"{int(round(number)):,}"
    return f"{number:,.2f}"


def _normalize(text):
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def _column_tokens(name):
    split = re.sub(r"[^a-z0-9]+", " ", str(name).lower()).split()
    tokens = set(split)
    compact = re.sub(r"[^a-z0-9]", "", str(name).lower())
    if compact:
        tokens.add(compact)
    return {t for t in tokens if len(t) >= 3}


def _mentioned_column(columns, question):
    q = _normalize(question)
    compact_q = re.sub(r"[^a-z0-9]", "", str(question).lower())
    best = None
    best_score = 0
    for column in columns:
        name = str(column)
        tokens = _column_tokens(name)
        score = sum(1 for t in tokens if re.search(r"\b" + re.escape(t) + r"\b", q))
        compact = re.sub(r"[^a-z0-9]", "", name.lower())
        if compact and len(compact) >= 3 and compact in compact_q:
            score += 2
        if score > best_score:
            best_score = score
            best = name
    return best if best_score > 0 else None


def _numeric_series(df, column):
    return pd.to_numeric(df[column], errors="coerce").dropna()


def _classify_columns(df):
    meta = {item["name"]: item for item in infer_columns(df)}
    numeric, categorical, dates, text, boolean = [], [], [], [], []
    for column in df.columns:
        name = str(column)
        if pd.api.types.is_bool_dtype(df[column]):
            boolean.append(name)
            continue
        kind = meta.get(name, {}).get("type")
        if kind == "number":
            numeric.append(name)
        elif kind == "date":
            dates.append(name)
        elif kind == "category":
            categorical.append(name)
        else:
            text.append(name)
    return numeric, categorical, dates, text, boolean


def _numeric_stats(df, columns):
    stats = {}
    for column in columns:
        series = _numeric_series(df, column)
        if series.empty:
            continue
        stats[column] = {
            "count": int(series.count()),
            "sum": round(float(series.sum()), 2),
            "average": round(float(series.mean()), 2),
            "minimum": round(float(series.min()), 2),
            "maximum": round(float(series.max()), 2),
            "median": round(float(series.median()), 2),
        }
    return stats


def _correlations(df, numeric):
    if len(numeric) < 2:
        return []
    frame = df[numeric].apply(pd.to_numeric, errors="coerce")
    matrix = frame.corr(numeric_only=True)
    items = []
    seen = set()
    for i, col_a in enumerate(numeric):
        for col_b in numeric[i + 1:]:
            value = matrix.iloc[i, matrix.columns.get_loc(col_b)]
            if pd.isna(value) or abs(float(value)) < CORRELATION_THRESHOLD:
                continue
            key = tuple(sorted((col_a, col_b)))
            if key in seen:
                continue
            seen.add(key)
            items.append({
                "column_a": col_a,
                "column_b": col_b,
                "coefficient": round(float(value), 3),
            })
    items.sort(key=lambda item: abs(item["coefficient"]), reverse=True)
    return items[:10]


def suggest_questions(profile):
    suggestions = ["Give me a complete summary of this dataset."]
    numeric = profile.get("numeric_columns") or []
    categorical = profile.get("categorical_columns") or []
    dates = profile.get("date_columns") or []
    missing_total = profile.get("missing_values", {}).get("total", 0)

    if numeric:
        primary = numeric[0]
        suggestions.append(f"What is the average and total of {primary}?")
        suggestions.append(f"What is the highest value of {primary}?")
    if categorical and numeric:
        cat = categorical[0]
        num = numeric[0]
        suggestions.append(f"Which {cat} has the highest {num}?")
        suggestions.append(f"Compare the top and bottom {cat} by {num}.")
    if dates and numeric:
        suggestions.append(f"Show monthly trends for {numeric[0]}.")
    if missing_total:
        suggestions.append("Find missing values.")
    if len(numeric) >= 2:
        suggestions.append("Are there relationships between numerical columns?")
    if profile.get("row_count", 0) > 0:
        suggestions.append("What are the most important findings?")
        suggestions.append("Give recommendations based on the findings.")
    return suggestions[:8]


def profile_dataset(df):
    if df is None or df.empty:
        raise ValueError("The dataset is empty.")
    meta = infer_columns(df)
    numeric, categorical, dates, text, boolean = _classify_columns(df)
    missing_by_column = {
        item["name"]: int(item["missing_count"])
        for item in meta
        if item["missing_count"]
    }
    date_ranges = {}
    for column in dates:
        parsed = pd.to_datetime(df[column], errors="coerce", format="mixed").dropna()
        if not parsed.empty:
            date_ranges[column] = {
                "min": str(parsed.min().date()),
                "max": str(parsed.max().date()),
            }
    stats = _numeric_stats(df, numeric)
    relationships = _correlations(df, numeric)
    profile = {
        "row_count": int(len(df)),
        "column_count": int(len(df.columns)),
        "columns": meta,
        "column_names": [str(c) for c in df.columns],
        "missing_values": {
            "total": int(df.isnull().sum().sum()),
            "by_column": missing_by_column,
        },
        "duplicate_records": int(df.duplicated().sum()),
        "numeric_columns": numeric,
        "categorical_columns": categorical,
        "date_columns": dates,
        "text_columns": text,
        "boolean_columns": boolean,
        "metrics": stats,
        "date_ranges": date_ranges,
        "relationships": relationships,
    }
    profile["suggestions"] = suggest_questions(profile)
    return profile


def _response(answer, intent, table=None, chart=None, suggestions=None):
    result = {
        "answer": answer,
        "intent": intent,
        "table": table,
        "chart": chart,
        "suggestions": suggestions or [],
    }
    return result


def _table(columns, rows):
    return {"columns": [str(c) for c in columns], "rows": rows[:MAX_TABLE_ROWS]}


def _chart(chart_type, title, x_label, y_label, rows, x_key="label", y_key="value"):
    return {
        "type": chart_type,
        "title": title,
        "x_label": x_label,
        "y_label": y_label,
        "x_key": x_key,
        "y_key": y_key,
        "data": rows[:MAX_CHART_POINTS],
    }


def _choose_metric(profile, question):
    numeric = profile.get("numeric_columns") or []
    mentioned = _mentioned_column(numeric, question)
    return mentioned or (numeric[0] if numeric else None)


def _choose_category(profile, question, df=None):
    categorical = profile.get("categorical_columns") or []
    mentioned = _mentioned_column(categorical, question)
    if mentioned:
        return mentioned
    if df is not None and categorical:
        q = _normalize(question)
        best_col, best_hits = None, 0
        for col in categorical:
            hits = sum(
                1 for value in df[col].dropna().astype(str).unique()
                if len(_normalize(value)) >= 2 and re.search(r"\b" + re.escape(_normalize(value)) + r"\b", q)
            )
            if hits > best_hits:
                best_col, best_hits = col, hits
        if best_col:
            return best_col
    return categorical[0] if categorical else None


def _choose_date(profile, question):
    dates = profile.get("date_columns") or []
    mentioned = _mentioned_column(dates, question)
    return mentioned or (dates[0] if dates else None)


def _expand_followup(question, history):
    q = _normalize(question)
    markers = ["that", "it", "this", "those", "them", "same", "previous", "above", "again"]
    if not history or not any(re.search(r"\b" + m + r"\b", q) for m in markers):
        return question
    last_user = ""
    for msg in reversed(history):
        if str(msg.get("role", "")).lower() == "user" and msg.get("content"):
            last_user = str(msg["content"])
            break
    last_user = re.sub(
        r"\b(average|mean|avg|total|sum|highest|maximum|max|lowest|minimum|min|calculate|show|give|what|which|how many)\b",
        " ",
        last_user,
        flags=re.IGNORECASE,
    )
    return f"{question} {last_user}".strip() if last_user.strip() else question


def _summary_answer(df, profile, question):
    row_count = profile["row_count"]
    col_count = profile["column_count"]
    numeric = profile["numeric_columns"]
    categorical = profile["categorical_columns"]
    dates = profile["date_columns"]
    missing = profile["missing_values"]["total"]
    duplicates = profile["duplicate_records"]

    parts = [
        f"Dataset contains {row_count:,} rows and {col_count:,} columns: "
        f"{', '.join(profile['column_names'])}."
    ]
    type_parts = []
    if numeric:
        type_parts.append(f"{len(numeric)} numeric ({', '.join(numeric)})")
    if categorical:
        type_parts.append(f"{len(categorical)} categorical ({', '.join(categorical)})")
    if dates:
        type_parts.append(f"{len(dates)} date/time ({', '.join(dates)})")
    if type_parts:
        parts.append("Detected column types: " + "; ".join(type_parts) + ".")
    parts.append(f"Missing values: {missing:,}. Duplicate records: {duplicates:,}.")

    stats = profile["metrics"]
    if stats:
        rows = [
            {
                "column": col,
                "count": s["count"],
                "sum": s["sum"],
                "average": s["average"],
                "minimum": s["minimum"],
                "maximum": s["maximum"],
            }
            for col, s in stats.items()
        ]
        table = _table(
            ["column", "count", "sum", "average", "minimum", "maximum"], rows
        )
        highlights = "; ".join(
            f"{col}: avg {_format_number(s['average'])}, min {_format_number(s['minimum'])}, "
            f"max {_format_number(s['maximum'])}"
            for col, s in list(stats.items())[:4]
        )
        parts.append("Numerical summary - " + highlights + ".")
    else:
        table = None

    if profile["date_ranges"]:
        ranges = "; ".join(
            f"{col}: {rng['min']} to {rng['max']}"
            for col, rng in profile["date_ranges"].items()
        )
        parts.append("Date coverage: " + ranges + ".")

    if profile["relationships"]:
        rel = profile["relationships"][0]
        parts.append(
            f"Notable relationship: {rel['column_a']} vs {rel['column_b']} "
            f"(r={_format_number(rel['coefficient'])}; correlation is not causation)."
        )

    return _response(
        " ".join(parts),
        "summary",
        table=table,
        suggestions=suggest_questions(profile),
    )


def _findings_answer(df, profile):
    parts = []
    table = None
    stats = profile["metrics"]
    if stats:
        best = max(stats.items(), key=lambda kv: kv[1]["maximum"])
        parts.append(
            f"Highest recorded numeric value is {_format_number(best[1]['maximum'])} "
            f"in '{best[0]}'."
        )
        total_col = max(stats.items(), key=lambda kv: abs(kv[1]["sum"]))
        parts.append(
            f"Largest total is {_format_number(total_col[1]['sum'])} for '{total_col[0]}'."
        )
        table = _table(
            ["column", "average", "minimum", "maximum", "sum"],
            [
                {
                    "column": col,
                    "average": s["average"],
                    "minimum": s["minimum"],
                    "maximum": s["maximum"],
                    "sum": s["sum"],
                }
                for col, s in stats.items()
            ],
        )

    cat = _choose_category(profile, "", df)
    metric = _choose_metric(profile, "")
    if cat and metric:
        grouped = (
            df.groupby(cat)[metric].apply(lambda s: pd.to_numeric(s, errors="coerce").sum())
            .dropna().sort_values(ascending=False)
        )
        if not grouped.empty:
            parts.append(
                f"Top '{cat}' by '{metric}': {grouped.index[0]} "
                f"({_format_number(grouped.iloc[0])})."
            )
            if len(grouped) > 1:
                parts.append(
                    f"Lowest '{cat}' by '{metric}': {grouped.index[-1]} "
                    f"({_format_number(grouped.iloc[-1])})."
                )

    missing = profile["missing_values"]["total"]
    if missing:
        parts.append(f"There are {missing:,} missing values across the dataset.")
    if profile["duplicate_records"]:
        parts.append(f"There are {profile['duplicate_records']:,} duplicate records.")
    if profile["relationships"]:
        rel = profile["relationships"][0]
        parts.append(
            f"Strongest numeric relationship: {rel['column_a']} and {rel['column_b']} "
            f"(r={_format_number(rel['coefficient'])})."
        )
    if not parts:
        parts.append("No notable numerical patterns were found in the available columns.")
    return _response(" ".join(parts), "findings", table=table)


def _missing_answer(profile):
    by_col = profile["missing_values"]["by_column"]
    total = profile["missing_values"]["total"]
    if total == 0:
        return _response("No missing values were found in the dataset.", "missing_values")
    rows = [{"column": col, "missing_values": count} for col, count in by_col.items()]
    table = _table(["column", "missing_values"], rows)
    parts = [f"Found {total:,} missing values in {len(by_col)} column(s):"]
    parts.extend(f"{col}: {count:,}" for col, count in by_col.items())
    return _response(" ".join(parts), "missing_values", table=table)


def _extremes_answer(df, profile, question, highest=True):
    metric = _choose_metric(profile, question)
    if not metric:
        return _response(
            "No numeric columns were detected, so a minimum or maximum value cannot be calculated.",
            "extremes",
        )
    series = _numeric_series(df, metric)
    if series.empty:
        return _response(
            f"Column '{metric}' has no valid numeric values.", "extremes"
        )
    value = series.max() if highest else series.min()
    label = "Highest" if highest else "Lowest"
    parts = [f"{label} value of '{metric}' is {_format_number(value)}."]
    idx = series.idxmax() if highest else series.idxmin()
    row = df.loc[idx]
    context = []
    for col in (profile.get("categorical_columns") or [])[:2] + (profile.get("date_columns") or [])[:1]:
        if col in row and pd.notna(row[col]):
            context.append(f"{col} = {row[col]}")
    if context:
        parts.append("Associated record: " + ", ".join(context) + ".")
    return _response(" ".join(parts), "extremes")


def _aggregate_answer(df, profile, question, operation):
    metric = _choose_metric(profile, question)
    if not metric:
        return _response(
            "No numeric columns were detected, so totals or averages cannot be calculated.",
            operation,
        )
    series = _numeric_series(df, metric)
    if series.empty:
        return _response(f"Column '{metric}' has no valid numeric values.", operation)
    if operation == "average":
        value = series.mean()
        text = f"Average of '{metric}' is {_format_number(value)} across {series.count():,} valid records."
    else:
        value = series.sum()
        text = f"Total of '{metric}' is {_format_number(value)} across {series.count():,} valid records."
    return _response(text, operation)


def _group_answer(df, profile, question):
    cat = _choose_category(profile, question, df)
    metric = _choose_metric(profile, question)
    if not cat and not metric:
        return _response(
            "Grouping requires at least one categorical and one numeric column, which were not detected.",
            "group_comparison",
        )
    if not cat:
        return _response(
            "No categorical column was detected for grouping records.",
            "group_comparison",
        )
    if not metric:
        counts = df[cat].value_counts(dropna=True).head(MAX_TABLE_ROWS)
        rows = [{"category": str(k), "count": int(v)} for k, v in counts.items()]
        parts = [f"Record counts by '{cat}':"]
        parts.extend(f"{r['category']}: {r['count']:,}" for r in rows)
        return _response(
            " ".join(parts), "group_comparison",
            table=_table(["category", "count"], rows),
        )

    grouped = (
        df.groupby(cat)[metric]
        .apply(lambda s: pd.to_numeric(s, errors="coerce").sum())
        .dropna()
        .sort_values(ascending=False)
    )
    if grouped.empty:
        return _response(
            f"No numeric values were found in '{metric}' to group by '{cat}'.",
            "group_comparison",
        )
    rows = [{"label": str(k), "value": round(float(v), 2)} for k, v in grouped.items()]
    table = _table([cat, metric], rows)
    chart = _chart("bar", f"{metric} by {cat}", cat, metric, rows, cat, metric)
    parts = [
        f"Grouped '{metric}' by '{cat}' ({len(rows)} groups). "
        f"Top: {rows[0]['label']} with {_format_number(rows[0]['value'])}."
    ]
    if len(rows) > 1:
        parts.append(
            f"Bottom: {rows[-1]['label']} with {_format_number(rows[-1]['value'])}."
        )
    return _response(" ".join(parts), "group_comparison", table=table, chart=chart)


def _compare_answer(df, profile, question):
    cat = _choose_category(profile, question, df)
    metric = _choose_metric(profile, question)
    if not cat:
        return _response(
            "No categorical column was detected to compare groups.", "comparison"
        )
    if not metric:
        return _response(
            "No numeric column was detected to compare values.", "comparison"
        )

    unique_values = [str(v) for v in df[cat].dropna().unique()]
    tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9 _-]*", question)
    found = []
    for token in tokens:
        cleaned = token.strip().lower()
        if len(cleaned) < 2:
            continue
        for value in unique_values:
            if cleaned in value.lower() or value.lower() in cleaned:
                if value not in found:
                    found.append(value)
                break
        if len(found) == 2:
            break

    selected = found[:2]
    if len(selected) < 2:
        grouped = (
            df.groupby(cat)[metric]
            .apply(lambda s: pd.to_numeric(s, errors="coerce").sum())
            .dropna().sort_values(ascending=False)
        )
        if len(grouped) < 2:
            return _response(
                f"At least two distinct '{cat}' values are needed to compare.",
                "comparison",
            )
        selected = [str(grouped.index[0]), str(grouped.index[1])]

    values = []
    for name in selected:
        subset = df[df[cat].astype(str) == name]
        values.append(round(float(_numeric_series(subset, metric).sum()), 2))
    rows = [{"label": selected[0], "value": values[0]}, {"label": selected[1], "value": values[1]}]
    higher = selected[0] if values[0] >= values[1] else selected[1]
    diff = abs(values[0] - values[1])
    parts = [
        f"Comparison of '{metric}' between '{selected[0]}' ({_format_number(values[0])}) "
        f"and '{selected[1]}' ({_format_number(values[1])}). "
        f"Higher: {higher} by {_format_number(diff)}."
    ]
    return _response(
        " ".join(parts), "comparison",
        table=_table([cat, metric], rows),
        chart=_chart("bar", f"{metric} comparison", cat, metric, rows, cat, metric),
    )


def _trend_answer(df, profile, question):
    date_col = _choose_date(profile, question)
    metric = _choose_metric(profile, question)
    if not date_col:
        return _response(
            "No date or time column was detected, so time-based trends cannot be shown.",
            "trend",
        )
    if not metric:
        return _response(
            "No numeric column was detected to chart over time.", "trend"
        )
    parsed = pd.to_datetime(df[date_col], errors="coerce", format="mixed")
    temp = pd.DataFrame({
        "period": parsed.dt.to_period("M").astype(str),
        "value": pd.to_numeric(df[metric], errors="coerce"),
    }).dropna(subset=["period", "value"])
    if temp.empty:
        return _response(
            f"Valid dates and numeric values were not found for '{date_col}' and '{metric}'.",
            "trend",
        )
    grouped = temp.groupby("period")["value"].sum().sort_index().tail(MAX_CHART_POINTS)
    rows = [{"label": str(k), "value": round(float(v), 2)} for k, v in grouped.items()]
    first, last = rows[0], rows[-1]
    change = ""
    if first["value"]:
        pct = ((last["value"] - first["value"]) / abs(first["value"])) * 100
        change = f" Change from {first['label']} to {last['label']}: {_format_number(pct)}%."
    parts = [
        f"Monthly trend of '{metric}' over '{date_col}' across {len(rows)} period(s). "
        f"Latest ({last['label']}): {_format_number(last['value'])}.{change}"
    ]
    return _response(
        " ".join(parts), "trend",
        table=_table(["month", metric], rows),
        chart=_chart("line", f"Monthly {metric}", "month", metric, rows, "label", "value"),
    )


def _correlation_answer(profile):
    relationships = profile.get("relationships") or []
    if not relationships:
        return _response(
            "No strong numeric relationships (|r| >= 0.5) were found between numeric columns.",
            "relationships",
        )
    rows = [
        {
            "column_a": r["column_a"],
            "column_b": r["column_b"],
            "coefficient": r["coefficient"],
        }
        for r in relationships
    ]
    top = relationships[0]
    parts = [
        f"Found {len(relationships)} notable numeric relationship(s). "
        f"Strongest: {top['column_a']} vs {top['column_b']} "
        f"(r={_format_number(top['coefficient'])}). Correlation does not prove causation."
    ]
    return _response(
        " ".join(parts), "relationships",
        table=_table(["column_a", "column_b", "coefficient"], rows),
    )


def _unusual_answer(df, profile):
    metric = _choose_metric(profile, "")
    if not metric:
        return _response(
            "No numeric columns were detected for outlier analysis.", "unusual_patterns"
        )
    series = _numeric_series(df, metric)
    if len(series) < 4:
        return _response(
            "At least four numeric values are needed to identify unusual patterns.",
            "unusual_patterns",
        )
    mean = series.mean()
    std = series.std()
    if not std or pd.isna(std):
        return _response(
            f"Values in '{metric}' show no measurable variation.", "unusual_patterns"
        )
    flagged = series[(series - mean).abs() > 2 * std]
    if flagged.empty:
        return _response(
            f"No values in '{metric}' are more than two standard deviations from the mean "
            f"({_format_number(mean)}).",
            "unusual_patterns",
        )
    rows = [
        {"column": metric, "value": round(float(v), 2), "mean": round(float(mean), 2)}
        for v in flagged.head(MAX_TABLE_ROWS)
    ]
    parts = [
        f"Found {len(flagged)} unusual value(s) in '{metric}' beyond two standard deviations "
        f"from the mean ({_format_number(mean)}): "
        + ", ".join(_format_number(v) for v in flagged.head(5)) + "."
    ]
    return _response(
        " ".join(parts), "unusual_patterns",
        table=_table(["column", "value", "mean"], rows),
    )


def _recommendations_answer(df, profile):
    parts = []
    if profile["missing_values"]["total"]:
        by_col = profile["missing_values"]["by_column"]
        worst = max(by_col.items(), key=lambda kv: kv[1])
        parts.append(
            f"Review missing values in '{worst[0]}' ({worst[1]:,} blanks) before drawing conclusions."
        )
    if profile["duplicate_records"]:
        parts.append(f"Remove or investigate {profile['duplicate_records']:,} duplicate record(s).")
    cat = _choose_category(profile, "", df)
    metric = _choose_metric(profile, "")
    if cat and metric:
        grouped = (
            df.groupby(cat)[metric].apply(lambda s: pd.to_numeric(s, errors="coerce").sum())
            .dropna().sort_values(ascending=False)
        )
        if len(grouped) > 1:
            parts.append(
                f"Investigate why '{grouped.index[0]}' leads '{metric}' "
                f"({_format_number(grouped.iloc[0])}) while '{grouped.index[-1]}' trails "
                f"({_format_number(grouped.iloc[-1])})."
            )
    if profile["relationships"]:
        rel = profile["relationships"][0]
        parts.append(
            f"Examine the relationship between {rel['column_a']} and {rel['column_b']} "
            f"to validate drivers before acting (correlation is not causation)."
        )
    if not parts:
        parts.append(
            "The dataset is clean with no major gaps detected; monitor the key numeric "
            "metrics over time and confirm findings with domain context."
        )
    return _response(" ".join(parts), "recommendations")


def _record_count_answer(profile):
    return _response(
        f"The dataset contains {profile['row_count']:,} records and "
        f"{profile['column_count']:,} columns.",
        "record_count",
    )


def _missing_field_response(profile, question):
    q = _normalize(question)
    columns_norm = " ".join(_normalize(c) for c in profile["column_names"])
    available = set(re.findall(r"[a-z0-9]+", columns_norm))
    has_date = bool(profile.get("date_columns"))
    missing = []
    for term in sorted(FIELD_TERMS):
        if not re.search(r"\b" + re.escape(term) + r"s?\b", q):
            continue
        # accept singular/plural/substring token match against available columns
        if term in available or (term + "s") in available or (term + "es") in available:
            continue
        if term.endswith("s") and term[:-1] in available:
            continue
        if any(term in tok or tok in term for tok in available):
            # avoid overly loose matches for very short tokens
            if len(term) >= 4 or term in available:
                continue
        if term in {"date", "month", "year"} and has_date:
            continue
        missing.append(term)
    if not missing:
        return None
    return _response(
        "Requested field(s) " + ", ".join(missing) +
        " were not found in this dataset. Available columns: " +
        ", ".join(profile["column_names"]) +
        ". I can only answer using columns that exist in the uploaded data.",
        "missing_columns",
        suggestions=suggest_questions(profile),
    )


def answer_chatbot_question(df, question, profile=None, history=None):
    """Answer a natural-language question using validated Pandas calculations."""
    raw = (question or "").strip()
    if not raw:
        return _response("Please enter a question about the dataset.", "empty")
    if df is None or df.empty:
        return _response("Please upload a non-empty dataset first.", "no_dataset")

    profile = profile or profile_dataset(df)
    effective = _expand_followup(raw, history or [])
    q = _normalize(effective)

    unavailable = _missing_field_response(profile, effective)
    if unavailable:
        return unavailable

    mentioned_cat = _mentioned_column(profile.get("categorical_columns") or [], effective)
    group_extreme = bool(mentioned_cat) and any(
        w in q for w in ["highest", "lowest", "top", "best", "worst", "performs", "most"]
    )

    if any(w in q for w in ["complete summary", "full summary", "summary", "overview", "describe", "structure", "schema", "columns", "dataset details", "dataset information"]):
        return _summary_answer(df, profile, effective)
    if any(w in q for w in ["missing value", "missing data", "null", "blank", "empty cell"]):
        return _missing_answer(profile)
    if any(w in q for w in ["duplicate", "repeated record"]):
        return _response(
            f"Found {profile['duplicate_records']:,} duplicate record(s).",
            "duplicates",
        )
    if any(w in q for w in ["relationship", "correlation", "related", "associated"]):
        return _correlation_answer(profile)
    if any(w in q for w in ["unusual", "anomal", "outlier", "abnormal", "pattern"]):
        return _unusual_answer(df, profile)
    if any(w in q for w in ["monthly", "trend", "over time", "by month", "by date", "time series", "yearly", "daily"]):
        return _trend_answer(df, profile, effective)
    if any(w in q for w in ["compare", "versus", "vs", "comparison", "difference between"]):
        return _compare_answer(df, profile, effective)
    if any(w in q for w in ["recommend", "suggestion", "advice", "what should"]):
        return _recommendations_answer(df, profile)
    if any(w in q for w in ["important finding", "key finding", "most important", "insight", "findings"]):
        return _findings_answer(df, profile)
    if group_extreme and any(w in q for w in ["which", "what", "top", "best", "performs", "category", "group"]):
        return _group_answer(df, profile, effective)
    if any(w in q for w in ["highest", "maximum", "max", "top value", "largest"]) and not any(w in q for w in ["top and bottom", "top performing", "highest performing"]):
        return _extremes_answer(df, profile, effective, highest=True)
    if any(w in q for w in ["lowest", "minimum", "min", "bottom value", "smallest"]):
        return _extremes_answer(df, profile, effective, highest=False)
    if any(w in q for w in ["average", "mean", "avg"]):
        return _aggregate_answer(df, profile, effective, "average")
    if any(w in q for w in ["total", "sum", "calculate"]):
        return _aggregate_answer(df, profile, effective, "total")
    if any(w in q for w in ["how many", "record count", "number of rows", "number of records"]):
        return _record_count_answer(profile)
    if any(w in q for w in ["top", "bottom", "best", "performs", "performance", "category", "group", "by ", "breakdown", "rank"]):
        return _group_answer(df, profile, effective)

    # Delegate to the existing dataset-grounded answer engine when applicable.
    legacy = answer_question(df, raw, history=history)
    if legacy and not legacy.startswith("I can answer questions about KPIs"):
        return _response(legacy, "existing_engine")

    columns = ", ".join(profile["column_names"])
    return _response(
        "I can answer questions about this dataset using actual calculated values: "
        "summaries, totals, averages, highest/lowest values, group comparisons, "
        "date trends, missing values, unusual patterns, relationships and recommendations. "
        f"Available columns: {columns}. Please rephrase your question.",
        "help",
        suggestions=suggest_questions(profile),
    )
