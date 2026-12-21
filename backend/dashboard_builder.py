"""Chart data computation for custom dashboards."""
import math
import pandas as pd

from insight_utils import find_business_columns


CHART_TYPES = {"bar", "line", "pie", "donut", "area", "scatter", "histogram", "kpi"}
AGGREGATIONS = {"sum", "average", "count", "min", "max"}
NUMERIC_AGGS = {"sum", "average", "min", "max"}


def _clean_number(v):
    if v is None:
        return None
    try:
        n = float(v)
    except Exception:
        return None
    if math.isnan(n) or math.isinf(n):
        return None
    return n


def infer_columns(df):
    cols = []
    for c in df.columns:
        s = df[c]
        is_num = pd.api.types.is_numeric_dtype(s)

        if not is_num and s.dtype == object:
            coerced = pd.to_numeric(s, errors="coerce")
            non_null = s.notna().sum()
            if non_null > 0 and coerced.notna().sum() / max(non_null, 1) > 0.8:
                is_num = True
        is_date = False
        if not is_num:
            if pd.api.types.is_datetime64_any_dtype(s):
                is_date = True
            elif s.dtype == object:
                sample = s.dropna().astype(str).head(20)
                if len(sample) > 0:
                    parsed = pd.to_datetime(sample, errors="coerce")
                    if parsed.notna().sum() / len(sample) > 0.8:
                        is_date = True
        kind = "number" if is_num else ("date" if is_date else "category")
        cols.append({"name": str(c), "type": kind})
    return cols



def _agg_series(df, y_key, aggregation):

    if aggregation == "count" and not y_key:
        return float(len(df))
    if not y_key:
        raise ValueError("Y-axis column is required.")
    if y_key not in df.columns:
        raise ValueError(f"Column '{y_key}' not found.")
    s = pd.to_numeric(df[y_key], errors="coerce")
    if aggregation == "sum":
        v = s.sum(min_count=0)
    elif aggregation == "average":
        v = s.mean()
    elif aggregation == "count":
        v = s.count()
    elif aggregation == "min":
        v = s.min()
    elif aggregation == "max":
        v = s.max()
    else:
        raise ValueError("Unsupported aggregation.")
    if pd.isna(v):
        return 0.0 if aggregation == "count" else None
    return float(v)


def _group_agg(df, x_key, y_key, aggregation):
    if x_key not in df.columns:
        raise ValueError(f"Column '{x_key}' not found.")
    if y_key and y_key not in df.columns:
        raise ValueError(f"Column '{y_key}' not found.")
    if aggregation in NUMERIC_AGGS and not y_key:
        raise ValueError("Y-axis column is required for this aggregation.")
    if y_key and aggregation in NUMERIC_AGGS:

        s = pd.to_numeric(df[y_key], errors="coerce")
        if s.notna().sum() == 0:
            raise ValueError(f"Column '{y_key}' has no numeric values for {aggregation}.")

    grouped = df.groupby(x_key, dropna=False)
    rows = []
    for name, g in grouped:
        label = "(blank)" if pd.isna(name) else str(name)
        if aggregation == "count":
            val = float(len(g)) if not y_key else float(pd.to_numeric(g[y_key], errors="coerce").count())
        else:
            s = pd.to_numeric(g[y_key], errors="coerce")
            if aggregation == "sum":
                val = float(s.sum(min_count=1)) if s.notna().any() else 0.0
            elif aggregation == "average":
                val = float(s.mean()) if s.notna().any() else 0.0
            elif aggregation == "min":
                val = float(s.min()) if s.notna().any() else 0.0
            elif aggregation == "max":
                val = float(s.max()) if s.notna().any() else 0.0
            else:
                raise ValueError("Unsupported aggregation.")
        rows.append({"name": label, "value": _clean_number(val) or 0.0, "_sort": val})

    rows.sort(key=lambda r: (-(r["_sort"] or 0), r["name"]))
    for r in rows:
        r.pop("_sort", None)
    return rows[:50]


def compute_kpi(df, y_key, aggregation):
    val = _agg_series(df, y_key, aggregation)
    return {"value": _clean_number(val) if val is not None else 0.0}


def compute_chart_data(df, chart_type, x_key=None, y_key=None, aggregation="sum", options=None):
    chart_type = (chart_type or "").lower().strip()
    aggregation = (aggregation or "sum").lower().strip()
    options = options or {}

    if chart_type not in CHART_TYPES:
        raise ValueError("Unsupported chart type.")
    if aggregation not in AGGREGATIONS:
        raise ValueError("Unsupported aggregation.")

    if chart_type == "kpi":
        return {"type": "kpi", "data": compute_kpi(df, y_key, aggregation), "x_key": x_key, "y_key": y_key, "aggregation": aggregation}

    if chart_type == "scatter":
        if not x_key or not y_key:
            raise ValueError("Scatter plot requires both X and Y columns.")
        if x_key not in df.columns or y_key not in df.columns:
            raise ValueError("Selected column not found.")
        xs = pd.to_numeric(df[x_key], errors="coerce")
        ys = pd.to_numeric(df[y_key], errors="coerce")
        if xs.notna().sum() == 0 or ys.notna().sum() == 0:
            raise ValueError("Scatter plot requires numeric X and Y columns.")
        pts = []
        for xv, yv in zip(xs, ys):
            if pd.notna(xv) and pd.notna(yv):
                pts.append({"x": float(xv), "y": float(yv)})

        if len(pts) > 500:
            step = max(1, len(pts) // 500)
            pts = pts[::step][:500]
        return {"type": "scatter", "data": pts, "x_key": x_key, "y_key": y_key, "aggregation": aggregation}

    if chart_type == "histogram":
        col = x_key or y_key
        if not col:
            raise ValueError("Histogram requires a column.")
        if col not in df.columns:
            raise ValueError(f"Column '{col}' not found.")
        s = pd.to_numeric(df[col], errors="coerce").dropna()
        if s.empty:
            raise ValueError("Histogram requires a numeric column with values.")
        bins = int(options.get("bins") or 10)
        bins = max(3, min(30, bins))
        counts, edges = pd.cut(s, bins=bins, retbins=True, include_lowest=True)
        vc = counts.value_counts(sort=False)
        data = []
        for interval, count in vc.items():
            label = f"{float(interval.left):.2g}-{float(interval.right):.2g}"
            data.append({"name": label, "value": int(count)})
        return {"type": "histogram", "data": data, "x_key": col, "y_key": "count", "aggregation": "count"}


    if not x_key:
        raise ValueError("X-axis column is required.")
    if aggregation in NUMERIC_AGGS and not y_key:
        raise ValueError("Y-axis column is required for this aggregation.")
    data = _group_agg(df, x_key, y_key, aggregation)
    return {"type": chart_type, "data": data, "x_key": x_key, "y_key": y_key, "aggregation": aggregation}


def suggest_kpis(df):
    cols = find_business_columns(df)
    out = []
    def add(label, col, agg, fmt="number"):
        if col and col in df.columns:
            out.append({"key": label.lower().replace(" ", "_"), "label": label, "column": col, "aggregation": agg, "format": fmt})
    add("Total Sales", cols.get("sales"), "sum", "currency")
    add("Total Profit", cols.get("profit"), "sum", "currency")
    add("Total Quantity", cols.get("quantity"), "sum", "number")

    out.append({"key": "total_records", "label": "Total Records", "column": None, "aggregation": "count", "format": "number"})

    sales = cols.get("sales")
    if sales:
        out.append({"key": "average_sales", "label": "Average Sales", "column": sales, "aggregation": "average", "format": "currency"})

    if len(out) <= 2:
        for c in df.columns:
            s = pd.to_numeric(df[c], errors="coerce")
            if s.notna().sum() > 0 and c not in [o.get("column") for o in out]:
                out.append({"key": f"sum_{c}", "label": f"Sum of {c}", "column": c, "aggregation": "sum", "format": "number"})
                if len(out) >= 5:
                    break
    return out[:6]
