"""Read-only structured table queries for uploaded Excel/CSV datasets."""
import math

import pandas as pd

from dashboard_builder import AGGREGATIONS, NUMERIC_AGGS, infer_columns
from dashboard_filters import apply_dashboard_filters
from insight_utils import json_safe


MAX_PAGE_SIZE = 100
DEFAULT_PAGE_SIZE = 25


def _column_name(df, name):
    if name is None or str(name) == "":
        return None
    text = str(name)
    if text not in df.columns:
        raise ValueError(f"Column '{text}' not found.")
    return text


def _selected_columns(df, columns):
    if not columns:
        return [str(c) for c in df.columns]
    result = []
    for name in columns:
        resolved = _column_name(df, name)
        if resolved not in result:
            result.append(resolved)
    return result


def _aggregate_frame(df, value_column, aggregation):
    numeric = pd.to_numeric(df[value_column], errors="coerce")
    if aggregation == "count":
        return float(len(df)) if not value_column else float(numeric.count())
    if numeric.notna().sum() == 0:
        return 0.0
    if aggregation == "sum":
        return float(numeric.sum())
    if aggregation == "average":
        return float(numeric.mean())
    if aggregation == "min":
        return float(numeric.min())
    if aggregation == "max":
        return float(numeric.max())
    raise ValueError("Unsupported aggregation.")


def _clean_value(value):
    result = json_safe(value)
    if isinstance(result, float) and (math.isnan(result) or math.isinf(result)):
        return None
    return result


def _group_rows(df, group_by, value_column, aggregation):
    keys = df[group_by].copy()
    for col in group_by:
        keys[col] = keys[col].map(lambda v: "(blank)" if pd.isna(v) else str(v))
    numeric = (
        pd.to_numeric(df[value_column], errors="coerce")
        if value_column
        else None
    )
    frame = keys.copy()
    frame["_count"] = 1
    if numeric is not None:
        frame["_value"] = numeric
    grouped = frame.groupby(group_by, dropna=False, sort=False)
    rows = []
    for name, part in grouped:
        labels = name if isinstance(name, tuple) else (name,)
        row = {col: label for col, label in zip(group_by, labels)}
        if aggregation == "count":
            row["row_count"] = float(len(part)) if numeric is None else float(part["_value"].notna().sum())
        else:
            values = part["_value"]
            if values.notna().sum() == 0:
                row[f"{aggregation}_{value_column}"] = 0.0
            elif aggregation == "sum":
                row[f"{aggregation}_{value_column}"] = float(values.sum())
            elif aggregation == "average":
                row[f"{aggregation}_{value_column}"] = float(values.mean())
            elif aggregation == "min":
                row[f"{aggregation}_{value_column}"] = float(values.min())
            elif aggregation == "max":
                row[f"{aggregation}_{value_column}"] = float(values.max())
            else:
                raise ValueError("Unsupported aggregation.")
        rows.append(row)
    return rows


def build_table_view(
    df,
    search="",
    sort_by=None,
    sort_dir="asc",
    page=1,
    page_size=DEFAULT_PAGE_SIZE,
    columns=None,
    filters=None,
    group_by=None,
    value_column=None,
    aggregation=None,
):
    """Return a JSON-safe table view without mutating the source DataFrame."""
    if df is None:
        raise ValueError("No dataset available.")
    original_rows = int(len(df))
    column_meta = infer_columns(df)
    column_types = {item["name"]: item["type"] for item in column_meta}
    missing_values = {item["name"]: item["missing_count"] for item in column_meta}

    selected = _selected_columns(df, columns)
    aggregation = str(aggregation or "").lower().strip() or None
    if aggregation and aggregation not in AGGREGATIONS:
        raise ValueError("Unsupported aggregation.")

    group_cols = []
    if group_by:
        raw_groups = group_by if isinstance(group_by, (list, tuple)) else str(group_by).split(",")
        for item in raw_groups:
            col = _column_name(df, item)
            if col and col not in group_cols:
                group_cols.append(col)

    value_col = _column_name(df, value_column)
    sort_col = _column_name(df, sort_by)
    direction = str(sort_dir or "asc").lower().strip()
    if direction not in ("asc", "desc"):
        raise ValueError("Invalid sort direction.")

    page = max(1, int(page or 1))
    page_size = max(1, min(MAX_PAGE_SIZE, int(page_size or DEFAULT_PAGE_SIZE)))

    view = df.copy()
    filters_applied = filters or {}
    view = apply_dashboard_filters(view, filters_applied, allowed_columns=df.columns)

    search_text = str(search or "").strip()
    if search_text:
        search_scope = selected if not group_cols else group_cols
        mask = pd.Series([False] * len(view), index=view.index)
        for col in search_scope:
            mask |= view[col].astype("string").str.contains(
                search_text, case=False, na=False, regex=False
            ).fillna(False)
        view = view[mask]

    filtered_rows = int(len(view))
    grouped = bool(group_cols)

    if grouped:
        agg = aggregation or "count"
        if agg in NUMERIC_AGGS and not value_col:
            raise ValueError("Value column is required for this aggregation.")
        if not value_col and agg != "count":
            raise ValueError("Value column is required for this aggregation.")
        rows = _group_rows(view, group_cols, value_col, agg)
        agg_col = "row_count" if agg == "count" else f"{agg}_{value_col}"
        display_columns = group_cols + [agg_col]
        rows.sort(
            key=lambda r: (-(r.get(agg_col) or 0), tuple(str(r.get(c, "")) for c in group_cols))
        )
    elif aggregation:
        agg_col = "row_count" if aggregation == "count" and not value_col else (
            f"{aggregation}_{value_col}" if value_col else "row_count"
        )
        if aggregation in NUMERIC_AGGS and not value_col:
            raise ValueError("Value column is required for this aggregation.")
        rows = [{
            agg_col: _aggregate_frame(view, value_col, aggregation),
            "row_count": float(filtered_rows),
        }]
        display_columns = [agg_col, "row_count"]
    else:
        display_columns = selected
        if sort_col:
            if column_types.get(sort_col) == "number":
                sort_key = pd.to_numeric(view[sort_col], errors="coerce")
            else:
                sort_key = view[sort_col].astype("string")
            sort_frame = view.copy()
            sort_frame["_sort_key"] = sort_key
            view = sort_frame.sort_values(
                "_sort_key", ascending=(direction == "asc"), na_position="last", kind="stable"
            ).drop(columns=["_sort_key"])
        rows = [
            {col: _clean_value(row[col]) for col in display_columns}
            for _, row in view.iterrows()
        ]

    total_rows = len(rows)
    total_pages = max(1, math.ceil(total_rows / page_size))
    page = min(page, total_pages)
    start = (page - 1) * page_size
    page_rows = rows[start:start + page_size]

    return {
        "columns": column_meta,
        "column_count": int(len(df.columns)),
        "row_count": original_rows,
        "filtered_row_count": filtered_rows,
        "display_columns": display_columns,
        "rows": page_rows,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "total_group_rows": total_rows if (grouped or aggregation) else filtered_rows,
        "group_by": group_cols,
        "value_column": value_col,
        "aggregation": aggregation or ("count" if grouped else None),
        "sort_by": sort_col,
        "sort_dir": direction,
        "search": search_text,
        "filters_applied": filters_applied,
        "missing_values": missing_values,
    }
