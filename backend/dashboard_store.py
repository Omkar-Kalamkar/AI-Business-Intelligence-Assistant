"""Dashboard persistence and query helpers."""
import json
from contextlib import closing
from datetime import datetime, timezone

import insight_history


CHART_TYPES = {"bar", "line", "pie", "donut", "area", "scatter", "histogram", "kpi"}
AGGREGATIONS = {"sum", "average", "count", "min", "max"}


def _now():
    return datetime.now(timezone.utc).isoformat()


def _connect():
    return insight_history._connect()



def _row_to_dashboard(row, charts=None):
    if row is None:
        return None
    d = dict(row)
    for key in ("layout_json", "filters_json"):
        if d.get(key):
            try:
                d[key.replace("_json", "")] = json.loads(d[key])
            except Exception:
                d[key.replace("_json", "")] = {}
        else:
            d[key.replace("_json", "")] = {}
    d.pop("layout_json", None)
    d.pop("filters_json", None)
    if charts is not None:
        d["charts"] = charts
    return d


def _row_to_chart(row):
    d = dict(row)
    if d.get("options_json"):
        try:
            d["options"] = json.loads(d["options_json"])
        except Exception:
            d["options"] = {}
    else:
        d["options"] = {}
    d.pop("options_json", None)
    return d


def init_dashboard_tables(connection):
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS dashboards (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            workspace_id INTEGER NOT NULL,
            owner_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            description TEXT DEFAULT '',
            dataset_id INTEGER,
            layout_json TEXT,
            filters_json TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(workspace_id) REFERENCES workspaces(id),
            FOREIGN KEY(owner_id) REFERENCES users(id)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS dashboard_charts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            dashboard_id INTEGER NOT NULL,
            chart_type TEXT NOT NULL,
            title TEXT NOT NULL,
            x_key TEXT,
            y_key TEXT,
            aggregation TEXT DEFAULT 'sum',
            options_json TEXT,
            position_index INTEGER DEFAULT 0,
            width INTEGER DEFAULT 1,
            height INTEGER DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(dashboard_id) REFERENCES dashboards(id) ON DELETE CASCADE
        )
        """
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_dashboards_workspace ON dashboards (workspace_id, id DESC)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_dashboards_owner ON dashboards (owner_id, id DESC)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_dashboard_charts_dashboard ON dashboard_charts (dashboard_id, position_index, id)"
    )


def create_dashboard(workspace_id, owner_id, name, description="", dataset_id=None, layout=None, filters=None):
    now = _now()
    with closing(_connect()) as connection:
        with connection:
            cur = connection.execute(
                """
                INSERT INTO dashboards
                    (workspace_id, owner_id, name, description, dataset_id, layout_json, filters_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    workspace_id,
                    owner_id,
                    name.strip(),
                    (description or "").strip(),
                    dataset_id,
                    json.dumps(layout or {}, default=str),
                    json.dumps(filters or {}, default=str),
                    now,
                    now,
                ),
            )
            dash_id = cur.lastrowid
            row = connection.execute("SELECT * FROM dashboards WHERE id = ?", (dash_id,)).fetchone()
    return _row_to_dashboard(row, charts=[])


def list_dashboards(workspace_id, limit=100, offset=0):
    with closing(_connect()) as connection:
        rows = connection.execute(
            """
            SELECT d.*, u.full_name AS owner_name, u.email AS owner_email,
                   ih.filename AS dataset_filename
            FROM dashboards d
            LEFT JOIN users u ON u.id = d.owner_id
            LEFT JOIN insight_history ih ON ih.id = d.dataset_id
            WHERE d.workspace_id = ?
            ORDER BY d.updated_at DESC, d.id DESC
            LIMIT ? OFFSET ?
            """,
            (workspace_id, limit, offset),
        ).fetchall()
        total = connection.execute(
            "SELECT COUNT(*) AS total FROM dashboards WHERE workspace_id = ?",
            (workspace_id,),
        ).fetchone()["total"]
    items = []
    for row in rows:
        d = _row_to_dashboard(row)
        d["owner_name"] = row["owner_name"]
        d["owner_email"] = row["owner_email"]
        d["dataset_filename"] = row["dataset_filename"]
        items.append(d)
    return {"items": items, "total": total, "limit": limit, "offset": offset}


def get_dashboard(dashboard_id):
    with closing(_connect()) as connection:
        row = connection.execute(
            """
            SELECT d.*, u.full_name AS owner_name, u.email AS owner_email,
                   ih.filename AS dataset_filename
            FROM dashboards d
            LEFT JOIN users u ON u.id = d.owner_id
            LEFT JOIN insight_history ih ON ih.id = d.dataset_id
            WHERE d.id = ?
            """,
            (dashboard_id,),
        ).fetchone()
        if row is None:
            return None
        charts = connection.execute(
            "SELECT * FROM dashboard_charts WHERE dashboard_id = ? ORDER BY position_index ASC, id ASC",
            (dashboard_id,),
        ).fetchall()
    d = _row_to_dashboard(row, charts=[_row_to_chart(c) for c in charts])
    d["owner_name"] = row["owner_name"]
    d["owner_email"] = row["owner_email"]
    d["dataset_filename"] = row["dataset_filename"]
    return d


def update_dashboard(dashboard_id, **fields):
    sets = []

    params = []
    mapping = {
        "name": "name",
        "description": "description",
        "dataset_id": "dataset_id",
        "layout": "layout_json",
        "filters": "filters_json",
    }
    for key, col in mapping.items():
        if key not in fields:
            continue
        if fields[key] is None and key != "dataset_id":
            continue
        val = fields[key]
        if col.endswith("_json"):
            val = json.dumps(val, default=str)
        if key in ("name", "description") and isinstance(val, str):
            val = val.strip()
        sets.append(f"{col} = ?")
        params.append(val)

    if not sets:
        return get_dashboard(dashboard_id)
    sets.append("updated_at = ?")
    params.append(_now())
    params.append(dashboard_id)
    with closing(_connect()) as connection:
        with connection:
            connection.execute(
                f"UPDATE dashboards SET {', '.join(sets)} WHERE id = ?",
                params,
            )
    return get_dashboard(dashboard_id)


def delete_dashboard(dashboard_id):
    with closing(_connect()) as connection:
        with connection:
            connection.execute("DELETE FROM dashboard_charts WHERE dashboard_id = ?", (dashboard_id,))
            connection.execute("DELETE FROM dashboard_shares WHERE dashboard_id = ?", (dashboard_id,))
            cur = connection.execute("DELETE FROM dashboards WHERE id = ?", (dashboard_id,))

            return cur.rowcount > 0


def add_chart(dashboard_id, chart_type, title, x_key=None, y_key=None, aggregation="sum", options=None, width=1, height=1):
    now = _now()
    with closing(_connect()) as connection:
        with connection:
            row = connection.execute(
                "SELECT COALESCE(MAX(position_index), -1) AS m FROM dashboard_charts WHERE dashboard_id = ?",
                (dashboard_id,),
            ).fetchone()
            pos = int(row["m"]) + 1
            cur = connection.execute(
                """
                INSERT INTO dashboard_charts
                    (dashboard_id, chart_type, title, x_key, y_key, aggregation, options_json, position_index, width, height, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dashboard_id,
                    chart_type,
                    title.strip(),
                    x_key,
                    y_key,
                    aggregation,
                    json.dumps(options or {}, default=str),
                    pos,
                    int(width or 1),
                    int(height or 1),
                    now,
                    now,
                ),
            )
            chart_id = cur.lastrowid
            chart = connection.execute("SELECT * FROM dashboard_charts WHERE id = ?", (chart_id,)).fetchone()
            connection.execute("UPDATE dashboards SET updated_at = ? WHERE id = ?", (now, dashboard_id))
    return _row_to_chart(chart)


def get_chart(chart_id):
    with closing(_connect()) as connection:
        row = connection.execute("SELECT * FROM dashboard_charts WHERE id = ?", (chart_id,)).fetchone()
    return _row_to_chart(row) if row else None


def update_chart(chart_id, **fields):
    mapping = {
        "chart_type": "chart_type",
        "title": "title",
        "x_key": "x_key",
        "y_key": "y_key",
        "aggregation": "aggregation",
        "options": "options_json",
        "position_index": "position_index",
        "width": "width",
        "height": "height",
    }
    sets = []
    params = []
    for key, col in mapping.items():
        if key in fields and fields[key] is not None:
            val = fields[key]
            if col == "options_json":
                val = json.dumps(val, default=str)
            if isinstance(val, str):
                val = val.strip()
            sets.append(f"{col} = ?")
            params.append(val)
    if not sets:
        return get_chart(chart_id)
    sets.append("updated_at = ?")
    params.append(_now())
    params.append(chart_id)
    with closing(_connect()) as connection:
        with connection:
            row = connection.execute("SELECT dashboard_id FROM dashboard_charts WHERE id = ?", (chart_id,)).fetchone()
            if row is None:
                return None
            connection.execute(f"UPDATE dashboard_charts SET {', '.join(sets)} WHERE id = ?", params)
            connection.execute("UPDATE dashboards SET updated_at = ? WHERE id = ?", (_now(), row["dashboard_id"]))
    return get_chart(chart_id)


def delete_chart(chart_id):
    with closing(_connect()) as connection:
        with connection:
            row = connection.execute("SELECT dashboard_id FROM dashboard_charts WHERE id = ?", (chart_id,)).fetchone()
            if row is None:
                return False
            connection.execute("DELETE FROM dashboard_charts WHERE id = ?", (chart_id,))
            connection.execute("UPDATE dashboards SET updated_at = ? WHERE id = ?", (_now(), row["dashboard_id"]))
            return True


def replace_charts_layout(dashboard_id, items):
    """items: [{id, position_index, width, height}, ...]"""
    now = _now()
    with closing(_connect()) as connection:
        with connection:
            for item in items:
                cid = item.get("id")
                if cid is None:
                    continue
                connection.execute(
                    """
                    UPDATE dashboard_charts
                    SET position_index = ?, width = ?, height = ?, updated_at = ?
                    WHERE id = ? AND dashboard_id = ?
                    """,
                    (
                        int(item.get("position_index", 0)),
                        int(item.get("width", 1)),
                        int(item.get("height", 1)),
                        now,
                        int(cid),
                        dashboard_id,
                    ),
                )
            connection.execute("UPDATE dashboards SET updated_at = ? WHERE id = ?", (now, dashboard_id))
    return get_dashboard(dashboard_id)
