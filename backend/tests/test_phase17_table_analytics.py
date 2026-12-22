import io

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

import dashboard_store
import data_processing
import insight_history
import main

client = TestClient(main.app)


@pytest.fixture(autouse=True)
def isolated_dataset_storage(tmp_path, monkeypatch):
    monkeypatch.setenv("DATASET_STORAGE_DIR", str(tmp_path / "uploads"))


def make_custom_df(rows=40):
    rng = np.random.default_rng(7)
    return pd.DataFrame({
        "Order Day": pd.date_range("2025-01-01", periods=rows, freq="D").strftime("%Y-%m-%d"),
        "Warehouse": rng.choice(["Depot A", "Depot B"], rows),
        "Item Ref": [f"SKU-{i % 4}" for i in range(rows)],
        "Net Weight": rng.integers(10, 50, rows),
        "Handling Fee": rng.uniform(1.5, 9.5, rows).round(2),
        "Comment": [f"freeform note number {i}" for i in range(rows)],
    })


def upload_file(filename, content, media_type="application/octet-stream"):
    response = client.post(
        "/upload",
        files={"file": (filename, content, media_type)},
    )
    assert response.status_code == 200, response.text
    record = next(
        item for item in insight_history.list_insights(kind="upload_analysis")["items"]
        if item["filename"] == filename
    )
    return response.json(), record["id"]


def upload_df(df, filename="custom.csv"):
    return upload_file(filename, df.to_csv(index=False).encode("utf-8"), "text/csv")


def encode_excel(df, extension):
    buffer = io.BytesIO()
    if extension == "xls":
        import xlwt

        book = xlwt.Workbook()
        sheet = book.add_sheet("Sheet1")
        for col_idx, name in enumerate(df.columns):
            sheet.write(0, col_idx, str(name))
        for row_idx, row in enumerate(df.itertuples(index=False, name=None), start=1):
            for col_idx, value in enumerate(row):
                sheet.write(row_idx, col_idx, "" if pd.isna(value) else value)
        book.save(buffer)
    else:
        with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
            df.to_excel(writer, index=False, sheet_name="Sheet1")
    return buffer.getvalue()


def test_csv_excel_xls_upload_dynamic_columns_and_input_restriction():
    df = make_custom_df()
    expected_columns = list(df.columns)
    expected_types = {
        "Order Day": "date",
        "Warehouse": "category",
        "Item Ref": "category",
        "Net Weight": "number",
        "Handling Fee": "number",
        "Comment": "text",
    }

    formats = [
        ("custom.csv", df.to_csv(index=False).encode("utf-8"), "text/csv"),
        ("custom.xlsx", encode_excel(df, "xlsx"), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ("custom.xls", encode_excel(df, "xls"), "application/vnd.ms-excel"),
    ]
    for filename, content, media_type in formats:
        body, dataset_id = upload_file(filename, content, media_type)
        assert body["row_count"] == len(df)
        assert body["column_count"] == len(expected_columns)
        assert body["cleaned_records"] == len(df)
        assert [col["name"] for col in body["columns"]] == expected_columns
        assert {col["name"]: col["type"] for col in body["columns"]} == expected_types
        assert body["preview"] and set(body["preview"][0]) == set(expected_columns)

        columns = client.get(f"/datasets/{dataset_id}/columns")
        assert columns.status_code == 200
        assert columns.json()["row_count"] == len(df)
        assert columns.json()["column_count"] == len(expected_columns)
        assert {col["name"]: col["type"] for col in columns.json()["columns"]} == expected_types
        assert {opt["column"] for opt in columns.json()["filter_options"]} == {
            "Order Day", "Warehouse", "Item Ref"
        }
        kpi_columns = {kpi["column"] for kpi in columns.json()["suggested_kpis"] if kpi["column"]}
        assert kpi_columns <= set(expected_columns)
        assert kpi_columns == {"Net Weight", "Handling Fee"}

    for bad_name, payload in [
        ("report.pdf", b"%PDF-1.4 fake"),
        ("data.json", b'[{"a": 1}]'),
        ("data.xml", b"<root><a>1</a></root>"),
        ("image.png", b"\x89PNG\r\n\x1a\n"),
    ]:
        response = client.post(
            "/upload",
            files={"file": (bad_name, payload, "application/octet-stream")},
        )
        assert response.status_code == 400, bad_name
        assert "CSV or Excel" in response.json()["detail"]


def test_missing_invalid_values_and_original_data_preserved():
    df = make_custom_df(rows=12)
    df["Net Weight"] = df["Net Weight"].astype(object)
    df.loc[0, "Handling Fee"] = np.nan
    df.loc[1, "Net Weight"] = "not-a-number"
    df.loc[2, "Warehouse"] = None
    raw = df.to_csv(index=False).encode("utf-8")
    raw_copy = bytes(raw)

    body, dataset_id = upload_file("messy.csv", raw, "text/csv")
    assert body["column_count"] == len(df.columns)
    assert body["row_count"] == len(df)

    stored = data_processing.load_persisted_dataset(dataset_id)
    assert stored is not None
    assert list(stored.columns) == list(df.columns)
    assert len(stored) == len(df)
    assert pd.isna(stored.loc[0, "Handling Fee"])
    assert str(stored.loc[1, "Net Weight"]) == "not-a-number"
    assert pd.isna(stored.loc[2, "Warehouse"])

    table = client.post(f"/datasets/{dataset_id}/table", json={"page_size": 100})
    assert table.status_code == 200
    assert table.json()["missing_values"]["Handling Fee"] == 1
    assert table.json()["missing_values"]["Warehouse"] == 1
    assert table.json()["rows"][0]["Handling Fee"] is None
    assert table.json()["rows"][2]["Warehouse"] is None
    assert table.json()["rows"][1]["Net Weight"] == "not-a-number"

    grouped = client.post(
        f"/datasets/{dataset_id}/table",
        json={"group_by": "Warehouse", "value_column": "Handling Fee", "aggregation": "sum"},
    )
    assert grouped.status_code == 200
    assert {"(blank)", "Depot A", "Depot B"} <= {
        row["Warehouse"] for row in grouped.json()["rows"]
    }

    assert raw == raw_copy
    assert data_processing.load_persisted_dataset(dataset_id).equals(stored)

    for bad_request in [
        {"sort_by": "Unknown Column"},
        {"columns": ["Unknown Column"]},
        {"group_by": "Warehouse", "aggregation": "median", "value_column": "Net Weight"},
        {"filters": {"categories": [{"column": "Unknown Column", "values": ["x"]}]}},
    ]:
        bad = client.post(f"/datasets/{dataset_id}/table", json=bad_request)
        assert bad.status_code == 400


def test_table_display_sort_search_pagination_and_column_selection():
    df = make_custom_df(rows=25)
    _, dataset_id = upload_df(df)

    default = client.post(f"/datasets/{dataset_id}/table", json={"page": 1, "page_size": 10})
    assert default.status_code == 200
    body = default.json()
    assert body["row_count"] == 25
    assert body["column_count"] == 6
    assert body["filtered_row_count"] == 25
    assert body["display_columns"] == list(df.columns)
    assert len(body["rows"]) == 10
    assert body["total_pages"] == 3
    assert body["rows"][0]["Order Day"] == "2025-01-01"

    page2 = client.post(f"/datasets/{dataset_id}/table", json={"page": 2, "page_size": 10})
    assert page2.json()["page"] == 2
    assert page2.json()["rows"][0]["Order Day"] == "2025-01-11"

    searched = client.post(
        f"/datasets/{dataset_id}/table",
        json={"search": "SKU-2", "page_size": 100},
    )
    assert searched.status_code == 200
    assert searched.json()["filtered_row_count"] == 6
    assert all(row["Item Ref"] == "SKU-2" for row in searched.json()["rows"])

    sorted_desc = client.post(
        f"/datasets/{dataset_id}/table",
        json={"sort_by": "Net Weight", "sort_dir": "desc", "page_size": 100},
    )
    weights = [row["Net Weight"] for row in sorted_desc.json()["rows"]]
    assert weights == sorted(weights, reverse=True)

    subset = client.post(
        f"/datasets/{dataset_id}/table",
        json={"columns": ["Order Day", "Net Weight"], "page_size": 5},
    )
    assert subset.status_code == 200
    assert subset.json()["display_columns"] == ["Order Day", "Net Weight"]
    assert set(subset.json()["rows"][0]) == {"Order Day", "Net Weight"}


def test_table_filtering_grouping_and_aggregation():
    df = make_custom_df(rows=20)
    _, dataset_id = upload_df(df)

    filtered = client.post(
        f"/datasets/{dataset_id}/table",
        json={
            "filters": {
                "date_column": "Order Day",
                "date_from": "2025-01-05",
                "date_to": "2025-01-10",
                "categories": [{"column": "Warehouse", "values": ["Depot A"]}],
            },
            "page_size": 100,
        },
    )
    assert filtered.status_code == 200
    expected = df[
        (pd.to_datetime(df["Order Day"]) >= "2025-01-05")
        & (pd.to_datetime(df["Order Day"]) <= "2025-01-10")
        & (df["Warehouse"] == "Depot A")
    ]
    assert filtered.json()["filtered_row_count"] == len(expected)
    assert all(row["Warehouse"] == "Depot A" for row in filtered.json()["rows"])

    grouped = client.post(
        f"/datasets/{dataset_id}/table",
        json={
            "group_by": "Warehouse",
            "value_column": "Net Weight",
            "aggregation": "average",
        },
    )
    assert grouped.status_code == 200
    assert grouped.json()["display_columns"] == ["Warehouse", "average_Net Weight"]
    expected_avg = df.groupby("Warehouse")["Net Weight"].mean().to_dict()
    assert {row["Warehouse"]: row["average_Net Weight"] for row in grouped.json()["rows"]} == pytest.approx(expected_avg)

    multi = client.post(
        f"/datasets/{dataset_id}/table",
        json={
            "group_by": ["Warehouse", "Item Ref"],
            "value_column": "Handling Fee",
            "aggregation": "sum",
            "page_size": 100,
        },
    )
    assert multi.status_code == 200
    assert multi.json()["display_columns"] == ["Warehouse", "Item Ref", "sum_Handling Fee"]
    assert len(multi.json()["rows"]) > 2

    overall = client.post(
        f"/datasets/{dataset_id}/table",
        json={"value_column": "Net Weight", "aggregation": "max"},
    )
    assert overall.status_code == 200
    assert overall.json()["rows"][0]["max_Net Weight"] == float(df["Net Weight"].max())


def test_dynamic_chart_generation_and_dashboard_persistence():
    df = make_custom_df(rows=20)
    _, dataset_id = upload_df(df)

    created = client.post(
        "/dashboards",
        json={"name": "Logistics Overview", "dataset_id": dataset_id},
    )
    assert created.status_code == 201
    dashboard_id = created.json()["id"]

    filters = {"categories": [{"column": "Warehouse", "values": ["Depot A"]}]}
    patched = client.patch(f"/dashboards/{dashboard_id}", json={"filters": filters})
    assert patched.status_code == 200
    assert patched.json()["filters"] == filters

    chart = client.post(
        f"/dashboards/{dashboard_id}/charts",
        json={
            "chart_type": "bar",
            "title": "Weight by Item",
            "x_key": "Item Ref",
            "y_key": "Net Weight",
            "aggregation": "sum",
        },
    )
    assert chart.status_code == 201
    kpi = client.post(
        f"/dashboards/{dashboard_id}/charts",
        json={
            "chart_type": "kpi",
            "title": "Total Handling Fee",
            "y_key": "Handling Fee",
            "aggregation": "sum",
        },
    )
    assert kpi.status_code == 201

    expected = df[df["Warehouse"] == "Depot A"]
    expected_by_item = expected.groupby("Item Ref")["Net Weight"].sum().to_dict()

    data = client.get(f"/dashboards/{dashboard_id}/data")
    assert data.status_code == 200
    body = data.json()
    assert body["total_rows"] == len(df)
    assert body["row_count"] == len(expected)
    assert {col["name"] for col in body["columns"]} == set(df.columns)
    bar = next(item for item in body["charts"] if item["chart_type"] == "bar")
    assert bar["error"] is None
    assert {row["name"]: row["value"] for row in bar["data"]} == pytest.approx(expected_by_item)
    kpi_chart = next(item for item in body["charts"] if item["chart_type"] == "kpi")
    assert kpi_chart["data"]["value"] == pytest.approx(float(expected["Handling Fee"].sum()))

    preview = client.post(
        "/dashboards/chart-preview",
        json={
            "dataset_id": dataset_id,
            "chart_type": "line",
            "x_key": "Order Day",
            "y_key": "Handling Fee",
            "aggregation": "average",
            "filters": filters,
        },
    )
    assert preview.status_code == 200
    assert preview.json()["result"]["data"]
    assert preview.json()["row_count"] == len(expected)

    main.reset_dataset_states()
    persisted = dashboard_store.get_dashboard(dashboard_id)
    assert persisted["dataset_id"] == dataset_id
    assert persisted["filters"] == filters
    assert len(persisted["charts"]) == 2
    reloaded = client.get(f"/dashboards/{dashboard_id}/data")
    assert reloaded.status_code == 200
    assert reloaded.json()["charts"][0]["data"] == bar["data"]
