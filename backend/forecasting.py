import math

import numpy as np
import pandas as pd
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error

from insight_utils import (
    find_business_columns,
    parse_dates,
    period_labels,
    round_or_none,
    safe_pct_change,
)


MIN_PERIODS = 6
MIN_TRAIN_PERIODS = 4
DEFAULT_HORIZON = 3
MAX_HORIZON = 6


def _confidence_label(mape, periods_used):
    if mape is None:
        return "low", "Not enough history to validate forecast accuracy."
    if periods_used < 8 or mape > 35:
        return "low", "Limited history or higher validation error; use as a directional estimate."
    if mape > 20:
        return "medium", "Moderate validation error; treat as an estimate, not a guarantee."
    return "high", "Lower validation error on recent history; still an estimate."


def _build_series(df, value_col, date_col):
    dates = parse_dates(df, date_col)
    if dates is None:
        return None, "The date column could not be parsed for forecasting."

    values = pd.to_numeric(df[value_col], errors="coerce")
    working = pd.DataFrame({"period": period_labels(dates), "value": values})
    grouped = working.groupby("period", sort=True)["value"].sum(min_count=1).dropna()

    if len(grouped) < MIN_PERIODS:
        return None, (
            f"Forecasting needs at least {MIN_PERIODS} distinct dated periods; "
            f"found {len(grouped)}."
        )
    return grouped, None


def _fit_and_validate(y):
    n = len(y)
    test_size = 2 if n >= 8 else 1
    if n - test_size < MIN_TRAIN_PERIODS:
        test_size = 1
    if n - test_size < MIN_TRAIN_PERIODS:
        return None

    train_y = y[: n - test_size]
    test_y = y[n - test_size :]
    train_x = np.arange(len(train_y)).reshape(-1, 1)
    test_x = np.arange(len(train_y), n).reshape(-1, 1)

    model = LinearRegression()
    model.fit(train_x, train_y)
    preds = model.predict(test_x)
    mae = float(mean_absolute_error(test_y, preds))
    denom = float(np.mean(np.abs(test_y)))
    mape = float((mae / denom) * 100) if denom else None
    return {
        "mae": mae,
        "mape": mape,
        "test_size": test_size,
        "predictions": preds.tolist(),
        "actuals": test_y.tolist(),
    }


def _future_period_labels(last_label, horizon, index):
    try:
        if len(last_label) == 10:
            last = pd.Timestamp(last_label)
            if len(index) >= 2:
                prev = pd.Timestamp(str(index[-2]))
                delta_days = (last - prev).days
                freq = "W" if 5 <= delta_days <= 9 else "D"
            else:
                freq = "D"
            future = pd.date_range(last + pd.tseries.frequencies.to_offset(freq), periods=horizon, freq=freq)
            return [d.strftime("%Y-%m-%d") for d in future]
        if len(last_label) == 7:
            last = pd.Timestamp(last_label + "-01")
            future = pd.date_range(last + pd.offsets.MonthBegin(1), periods=horizon, freq="MS")
            return [d.strftime("%Y-%m") for d in future]
    except Exception:
        pass
    return [f"Next {i + 1}" for i in range(horizon)]


def _forecast_series(grouped, label, value_key, horizon=DEFAULT_HORIZON):
    y = grouped.astype(float).to_numpy()
    n = len(y)
    horizon = max(1, min(int(horizon), MAX_HORIZON))

    validation = _fit_and_validate(y)
    x = np.arange(n).reshape(-1, 1)
    model = LinearRegression()
    model.fit(x, y)

    future_x = np.arange(n, n + horizon).reshape(-1, 1)
    future_pred = model.predict(future_x)

    fitted = model.predict(x)
    residuals = y - fitted
    resid_std = float(np.std(residuals, ddof=1)) if len(residuals) > 2 else float(np.std(residuals))
    if not math.isfinite(resid_std):
        resid_std = 0.0

    intervals = []
    for i in range(horizon):
        spread = 1.28 * resid_std * math.sqrt(1 + (i + 1) / max(n, 1))
        intervals.append(spread)

    mape = validation["mape"] if validation else None
    confidence, confidence_note = _confidence_label(mape, n)

    history = []
    for period, value in grouped.items():
        history.append({
            "period": str(period),
            "actual": round_or_none(float(value)),
            "predicted": None,
            "lower": None,
            "upper": None,
            "kind": "history",
        })
    for idx, item in enumerate(history):
        item["trend"] = round_or_none(float(fitted[idx]))

    last_period = str(grouped.index[-1])
    future_periods = _future_period_labels(last_period, horizon, grouped.index)

    forecast = []
    for i, period in enumerate(future_periods):
        pred = float(max(0.0, future_pred[i])) if value_key != "profit" else float(future_pred[i])
        lower = pred - intervals[i]
        upper = pred + intervals[i]
        if value_key != "profit":
            lower = max(0.0, lower)
        forecast.append({
            "period": period,
            "actual": None,
            "predicted": round_or_none(pred),
            "lower": round_or_none(lower),
            "upper": round_or_none(upper),
            "kind": "forecast",
        })

    last_actual = float(y[-1])
    next_pred = float(forecast[0]["predicted"]) if forecast else None
    change_pct = safe_pct_change(next_pred, last_actual) if next_pred is not None else None
    direction = "flat"
    if change_pct is not None:
        if change_pct > 2:
            direction = "upward"
        elif change_pct < -2:
            direction = "downward"

    return {
        "available": True,
        "metric": value_key,
        "label": label,
        "horizon": horizon,
        "periods_used": n,
        "direction": direction,
        "next_period": forecast[0]["period"] if forecast else None,
        "next_predicted": forecast[0]["predicted"] if forecast else None,
        "last_actual": round_or_none(last_actual),
        "expected_change_pct": change_pct,
        "confidence": confidence,
        "confidence_note": confidence_note,
        "validation": {
            "method": "time-based holdout",
            "holdout_periods": validation["test_size"] if validation else 0,
            "mae": round_or_none(validation["mae"]) if validation else None,
            "mape": round_or_none(validation["mape"]) if validation else None,
        },
        "history": history,
        "forecast": forecast,
        "series": history + forecast,
        "message": (
            f"{label} forecast generated for next {horizon} period(s) using linear trend "
            f"on {n} historical periods. {confidence_note}"
        ),
    }


def generate_forecast(df, horizon=DEFAULT_HORIZON):
    columns = find_business_columns(df)
    date_col = columns["date"]
    sales_col = columns["sales"]
    quantity_col = columns["quantity"]

    if not date_col:
        return {
            "available": False,
            "message": "Forecasting needs a date column and sufficient historical data.",
            "forecasts": [],
        }

    forecasts = []
    notes = []

    for col, key, label in ((sales_col, "sales", "Sales/Revenue"), (quantity_col, "quantity", "Demand (Quantity)")):
        if not col:
            continue
        series, err = _build_series(df, col, date_col)
        if err:
            notes.append(f"{label}: {err}")
            continue
        try:
            forecasts.append(_forecast_series(series, label, key, horizon=horizon))
        except Exception:
            notes.append(f"{label}: unable to generate a reliable forecast from this data.")

    if not forecasts:
        return {
            "available": False,
            "message": " ".join(notes) or "Forecasting needs a date column and a Sales/Revenue or Quantity column.",
            "forecasts": [],
        }

    primary = forecasts[0]
    return {
        "available": True,
        "horizon": primary["horizon"],
        "periods_used": primary["periods_used"],
        "confidence": primary["confidence"],
        "confidence_note": primary["confidence_note"],
        "validation": primary["validation"],
        "forecasts": forecasts,
        "notes": notes,
        "message": "Forecasts are estimates based on historical trends. " + " ".join(
            f"{f['label']}: {f['direction']} trend." for f in forecasts
        ),
    }
