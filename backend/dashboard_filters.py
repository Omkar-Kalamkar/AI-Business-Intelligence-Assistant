"""Read-only pandas filtering for dashboard chart computation."""
import pandas as pd


MAX_FILTERS = 10
MAX_CATEGORIES = 50


def _norm(s):
    return str(s or "").strip().lower()


def apply_dashboard_filters(df, filters, allowed_columns=None):
    """Return a filtered copy of df. filters is a dict.

    Supported keys:
      - date_column, date_from, date_to
      - categories: [{column, values: []}, ...]
      - (legacy flat) column->value handled via categories-like entries
    """
    if df is None or not isinstance(filters, dict) or not filters:
        return df

    out = df
    columns = allowed_columns if allowed_columns is not None else df.columns
    allowed = {str(c) for c in columns}



    date_col = filters.get("date_column")
    date_from = filters.get("date_from")
    date_to = filters.get("date_to")
    if date_col and (date_from or date_to):
        if date_col not in allowed or date_col not in out.columns:
            raise ValueError("Invalid date filter column.")
        series = pd.to_datetime(out[date_col], errors="coerce")
        mask = pd.Series([True] * len(out), index=out.index)
        if date_from:
            start = pd.to_datetime(date_from, errors="coerce")
            if pd.isna(start):
                raise ValueError("Invalid date_from value.")
            mask &= series >= start
        if date_to:
            end = pd.to_datetime(date_to, errors="coerce")
            if pd.isna(end):
                raise ValueError("Invalid date_to value.")

            if len(str(date_to)) <= 10:
                end = end + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)
            mask &= series <= end

        mask &= series.notna()
        out = out[mask]


    categories = filters.get("categories") or []
    if isinstance(categories, dict):

        categories = [{"column": k, "values": v} for k, v in categories.items()]
    if not isinstance(categories, list):
        categories = []
    if len(categories) > MAX_FILTERS:
        raise ValueError("Too many filters.")

    for entry in categories:
        if not isinstance(entry, dict):
            continue
        col = entry.get("column")
        values = entry.get("values")
        if not col or values is None:
            continue
        if col not in allowed or col not in out.columns:
            raise ValueError(f"Invalid filter column: {col}")
        if isinstance(values, str):
            values = [values]
        if not isinstance(values, list):
            raise ValueError("Filter values must be a list.")
        if len(values) == 0:
            continue
        if len(values) > MAX_CATEGORIES:
            raise ValueError("Too many filter values.")
        wanted = {str(v) for v in values}
        out = out[out[col].astype(str).isin(wanted)]

    return out


def collect_filter_options(df, max_columns=8, max_values=30):
    """Return selectable filter metadata from dataset."""
    options = []
    if df is None:
        return options
    for col in df.columns:
        s = df[col]

        nunique = s.nunique(dropna=True)
        is_date = False
        if pd.api.types.is_datetime64_any_dtype(s):
            is_date = True
        elif s.dtype == object:
            sample = s.dropna().astype(str).head(15)
            if len(sample) > 0:
                parsed = pd.to_datetime(sample, errors="coerce")
                if parsed.notna().sum() / len(sample) > 0.8:
                    is_date = True
        if is_date:
            parsed = pd.to_datetime(s, errors="coerce")
            if parsed.notna().any():
                options.append({
                    "column": str(col),
                    "type": "date",
                    "min": parsed.min().date().isoformat(),
                    "max": parsed.max().date().isoformat(),
                })
            continue
        if nunique <= 0 or nunique > max_values:
            continue
        vals = [str(v) for v in s.dropna().unique().tolist()[:max_values]]
        options.append({"column": str(col), "type": "category", "values": sorted(vals)})
        if len(options) >= max_columns:
            break
    return options
