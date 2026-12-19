import pandas as pd


def _format_value(value):
    try:
        return f"{float(value):,.2f}"
    except (TypeError, ValueError):
        return str(value)


def _finding_items(key_findings):
    if isinstance(key_findings, dict):
        return key_findings.get("items") or []
    if isinstance(key_findings, list):
        return key_findings
    return []


def _answer_from_insights(question, insights):
    if any(word in question for word in [
        "forecast", "predict", "projection", "next period", "future"
    ]):
        forecast = insights.get("forecast") or {}
        if not forecast.get("available"):
            return (
                "Forecasting is not available for this dataset. "
                + str(forecast.get("message", "")).strip()
            )

        forecasts = forecast.get("forecasts") or []
        if not forecasts:
            return "Forecast data is not available for this dataset."

        parts = []
        for item in forecasts[:2]:
            if not isinstance(item, dict):
                continue
            label = item.get("label") or item.get("metric") or "Metric"
            next_period = item.get("next_period")
            next_predicted = item.get("next_predicted")
            if next_period is None or next_predicted is None:
                upcoming = item.get("forecast") or []
                if upcoming and isinstance(upcoming[0], dict):
                    next_period = upcoming[0].get("period")
                    next_predicted = upcoming[0].get("predicted")
            if next_period is None or next_predicted is None:
                continue
            parts.append(
                f"{label} forecast for {next_period} is "
                f"{_format_value(next_predicted)} "
                f"(directional estimate, {item.get('confidence', 'low')} confidence)."
            )

        if not parts:
            return "Forecast data is not available for this dataset."
        return " ".join(parts)

    if any(word in question for word in [
        "correlation", "relationship", "related"
    ]):
        correlations = insights.get("correlations") or {}
        items = correlations.get("items") or []
        if not items:
            return "No notable numeric correlations were found in the uploaded data."

        item = items[0]
        coefficient = item.get("coefficient")
        if coefficient is not None:
            coefficient_text = _format_value(coefficient)
        else:
            coefficient_text = "unavailable"
        return (
            f"Strongest observed correlation: {item.get('column_a')} vs "
            f"{item.get('column_b')} (r={coefficient_text}). "
            "This is correlation, not proven causation."
        )

    if any(word in question for word in [
        "summary", "executive", "overview", "findings", "key findings"
    ]):
        narrative = str(insights.get("executive_summary_text") or "").strip()
        items = _finding_items(insights.get("key_findings"))
        if narrative:
            parts = [f"Executive summary: {narrative}"]
            if items:
                highlights = []
                for item in items[:3]:
                    if not isinstance(item, dict):
                        continue
                    title = item.get("title")
                    detail = item.get("detail")
                    if title and detail:
                        highlights.append(f"{title}: {detail}")
                if highlights:
                    parts.append("Key findings: " + "; ".join(highlights))
            return " ".join(parts)
        if items:
            highlights = []
            for item in items[:3]:
                if not isinstance(item, dict):
                    continue
                title = item.get("title")
                detail = item.get("detail")
                if title and detail:
                    highlights.append(f"{title}: {detail}")
            if highlights:
                return "Key findings: " + "; ".join(highlights)

    if any(word in question for word in [
        "anomal", "unusual", "outlier", "abnormal"
    ]):
        anomalies = insights.get("anomalies") or {}
        trends = insights.get("trends") or {}

        if not anomalies.get("available"):
            return (
                "Anomaly detection is not available for this dataset. "
                + anomalies.get("message", "")
            )

        parts = [
            f"{anomalies['anomaly_count']} unusual record(s) were "
            f"detected out of {anomalies['total_records']} rows."
        ]

        if anomalies.get("severity_counts"):
            counts = ", ".join(
                f"{count} {severity}"
                for severity, count in anomalies["severity_counts"].items()
            )
            parts.append(f"Severity breakdown: {counts}.")

        if anomalies["anomalies"]:
            worst = anomalies["anomalies"][0]
            if worst["flagged_columns"]:
                flag = worst["flagged_columns"][0]
                parts.append(
                    f"The strongest deviation is row {worst['row_index']}: "
                    f"{flag['column']} = {flag['value']} "
                    f"(typical value {flag['expected_median']})."
                )

        if trends.get("available") and trends.get("anomaly_count"):
            parts.append(
                f"{trends['anomaly_count']} unusual sales period(s) "
                f"were also detected."
            )

        return " ".join(parts)

    if "alert" in question or "warning" in question:
        alerts = insights.get("kpi_alerts") or {}

        if not alerts.get("available"):
            return "KPI alerts are not available for this dataset."

        if not alerts.get("alerts"):
            return "No significant KPI changes were detected."

        lines = [
            f"{len(alerts['alerts'])} KPI alert(s):"
        ]
        for alert in alerts["alerts"][:5]:
            lines.append(f"- [{alert['severity']}] {alert['message']}")

        return "\n".join(lines)

    if "recommend" in question or "suggestion" in question:
        recommendations = insights.get("recommendations") or []

        if not recommendations:
            return "No recommendations have been generated yet."

        lines = ["Top recommendations:"]
        for item in recommendations[:3]:
            if not isinstance(item, dict):
                continue
            title = item.get("title") or "Recommendation"
            observation = (
                item.get("observation")
                or item.get("reason")
                or item.get("recommendation")
                or "Review this area."
            )
            action = (
                item.get("suggested_action")
                or item.get("recommendation")
                or "Review the supporting data and define an action."
            )
            line = f"- {title}: {observation} Suggested action: {action}."
            impact = item.get("expected_impact")
            if impact:
                line += f" Expected impact (estimate): {impact}"
            lines.append(line)

        return "\n".join(lines) if len(lines) > 1 else "No recommendations have been generated yet."

    if "root cause" in question or "why" in question:
        root_cause = insights.get("root_cause") or {}

        if not root_cause.get("available"):
            return (
                "Root cause analysis is not available for this dataset."
            )

        return root_cause.get("summary", "No root cause summary.")

    return None


def answer_question(df, question, insights=None, history=None):

    raw_question = (question or "").strip()
    question = raw_question.lower().strip()
    history = history or []

    followup_markers = ["that", "it", "this", "those", "them", "same", "previous", "above"]
    if history and any(m in question for m in followup_markers):
        last_user = ""
        for msg in reversed(history):
            if str(msg.get("role", "")).lower() == "user" and msg.get("content"):
                last_user = str(msg.get("content")).lower()
                break
        if last_user:
            question = (question + " " + last_user).strip()

    if insights:
        insight_answer = _answer_from_insights(question, insights)
        if insight_answer is not None:
            return insight_answer

    # Identify available columns
    columns = {
        str(col).strip().lower(): col
        for col in df.columns
    }

    sales_col = columns.get("sales") or columns.get("revenue")
    profit_col = columns.get("profit")
    quantity_col = columns.get("quantity")
    product_col = columns.get("product")
    region_col = columns.get("region")

    df = df.copy()
    for column in (sales_col, profit_col, quantity_col):
        if column is not None:
            df[column] = pd.to_numeric(df[column], errors="coerce")

    # Total sales
    if any(word in question for word in [
        "total sale",
        "total sales",
        "total revenue",
        "how much did we sell",
        "sales amount",
        "revenue generated"
    ]):

        if sales_col:
            total = df[sales_col].sum()
            return f"Total sales are ₹{total:,.2f}."

        return "I couldn't find a Sales or Revenue column."

    # Average sales
    elif any(word in question for word in [
        "average sales",
        "average sale",
        "average revenue"
    ]):

        if sales_col:
            average = df[sales_col].mean()
            return f"Average sales per record are ₹{average:,.2f}."

        return "I couldn't find a Sales or Revenue column."

    # Total profit
    elif any(word in question for word in [
        "profit",
        "total earnings"
    ]):

        if profit_col:
            total = df[profit_col].sum()
            return f"Total profit is ₹{total:,.2f}."

        return "I couldn't find a Profit column."

    # Highest selling product
    elif (
        any(word in question for word in [
            "top product",
            "best product",
            "highest sales product",
            "highest selling product"
        ])
        or (
            "product" in question
            and any(word in question for word in [
                "highest", "top", "best", "most"
            ])
        )
    ):

        if sales_col and product_col:
            grouped = df.groupby(product_col)[sales_col].sum()
            product = grouped.idxmax()
            amount = grouped.max()

            return (
                f"{product} is the top-selling product "
                f"with sales of ₹{amount:,.2f}."
            )

        return "Product or Sales information is unavailable."

    # Best performing region
    elif "region" in question:

        if sales_col and region_col:
            grouped = df.groupby(region_col)[sales_col].sum()
            region = grouped.idxmax()
            amount = grouped.max()

            return (
                f"{region} is the highest-performing region "
                f"with sales of ₹{amount:,.2f}."
            )

        return "Region or Sales information is unavailable."

    # Total quantity
    elif any(word in question for word in [
        "quantity",
        "units sold",
        "total units"
    ]):

        if quantity_col:
            total = df[quantity_col].sum()
            return f"Total quantity sold is {total} units."

        return "I couldn't find a Quantity column."

    # Total orders / records
    elif any(word in question for word in [
        "total orders",
        "number of orders",
        "total records",
        "how many orders"
    ]):

        return f"The dataset contains {len(df)} records."

    # Dataset information
    elif any(word in question for word in [
        "columns",
        "dataset information",
        "dataset details"
    ]):

        return (
            f"Your dataset contains {len(df)} records "
            f"and {len(df.columns)} columns: "
            f"{', '.join(map(str, df.columns))}."
        )

    else:
        return (
            "I can answer questions about KPIs (sales, profit, quantity), "
            "trends, anomalies, root-cause drivers, correlations, forecasts "
            "and recommendations. Answers are dataset-grounded, and I do not "
            "invent numbers that are not present in the uploaded data."
        )
