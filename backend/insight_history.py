import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import config

config.load_env_file()

SCHEMA_VERSION = 7
DEFAULT_DB_PATH = Path(__file__).with_name("insights.db")


def _db_path():
    return Path(os.environ.get("INSIGHTS_DB_PATH", DEFAULT_DB_PATH))


def _connect():
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(path, timeout=30)
    connection.row_factory = sqlite3.Row
    _migrate(connection)
    return connection


def _now():
    return datetime.now(timezone.utc).isoformat()


def _table_columns(connection, table):
    return {
        row["name"]
        for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
    }


def _ensure_column(connection, table, column, definition):
    if column not in _table_columns(connection, table):
        connection.execute(
            f"ALTER TABLE {table} ADD COLUMN {column} {definition}"
        )


def _migrate(connection):
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS insight_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            kind TEXT NOT NULL,
            filename TEXT NOT NULL,
            dataset_hash TEXT,
            record_count INTEGER,
            payload TEXT NOT NULL,
            owner_id INTEGER,
            workspace_id INTEGER
        )
        """
    )
    _ensure_column(connection, "insight_history", "owner_id", "INTEGER")
    _ensure_column(connection, "insight_history", "workspace_id", "INTEGER")

    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL UNIQUE,
            full_name TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'viewer',
            is_active INTEGER NOT NULL DEFAULT 1,
            token_version INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS workspaces (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            owner_id INTEGER NOT NULL,
            kind TEXT NOT NULL DEFAULT 'personal',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(owner_id) REFERENCES users(id)
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS workspace_members (
            workspace_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            role TEXT NOT NULL DEFAULT 'member',
            created_at TEXT NOT NULL,
            PRIMARY KEY (workspace_id, user_id),
            FOREIGN KEY(workspace_id) REFERENCES workspaces(id),
            FOREIGN KEY(user_id) REFERENCES users(id)
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS report_shares (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            report_id INTEGER NOT NULL,
            workspace_id INTEGER NOT NULL,
            shared_by INTEGER NOT NULL,
            shared_with_user_id INTEGER NOT NULL,
            permission TEXT NOT NULL DEFAULT 'view',
            created_at TEXT NOT NULL,
            UNIQUE(report_id, shared_with_user_id),
            FOREIGN KEY(report_id) REFERENCES insight_history(id),
            FOREIGN KEY(workspace_id) REFERENCES workspaces(id),
            FOREIGN KEY(shared_by) REFERENCES users(id),
            FOREIGN KEY(shared_with_user_id) REFERENCES users(id)
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS dataset_shares (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            dataset_id INTEGER NOT NULL,
            workspace_id INTEGER NOT NULL,
            shared_by INTEGER NOT NULL,
            shared_with_user_id INTEGER NOT NULL,
            permission TEXT NOT NULL DEFAULT 'view',
            created_at TEXT NOT NULL,
            UNIQUE(dataset_id, shared_with_user_id),
            FOREIGN KEY(dataset_id) REFERENCES insight_history(id),
            FOREIGN KEY(workspace_id) REFERENCES workspaces(id),
            FOREIGN KEY(shared_by) REFERENCES users(id),
            FOREIGN KEY(shared_with_user_id) REFERENCES users(id)
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS workspace_activity (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            workspace_id INTEGER NOT NULL,
            actor_id INTEGER,
            action TEXT NOT NULL,
            resource_type TEXT,
            resource_id INTEGER,
            metadata TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY(workspace_id) REFERENCES workspaces(id),
            FOREIGN KEY(actor_id) REFERENCES users(id)
        )
        """
    )

    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_insight_history_created ON insight_history (created_at DESC)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_insight_history_owner ON insight_history (owner_id, id DESC)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_insight_history_workspace ON insight_history (workspace_id, id DESC)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_users_email ON users (email)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_workspaces_owner ON workspaces (owner_id, id DESC)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_workspace_members_user ON workspace_members (user_id, workspace_id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_report_shares_shared_with ON report_shares (shared_with_user_id, report_id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_report_shares_report ON report_shares (report_id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_dataset_shares_shared_with ON dataset_shares (shared_with_user_id, dataset_id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_dataset_shares_dataset ON dataset_shares (dataset_id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_workspace_activity_workspace ON workspace_activity (workspace_id, id DESC)"
    )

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
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS dashboard_shares (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            dashboard_id INTEGER NOT NULL,
            workspace_id INTEGER NOT NULL,
            shared_by INTEGER NOT NULL,
            shared_with_user_id INTEGER NOT NULL,
            permission TEXT NOT NULL DEFAULT 'view',
            created_at TEXT NOT NULL,
            UNIQUE(dashboard_id, shared_with_user_id),
            FOREIGN KEY(dashboard_id) REFERENCES dashboards(id),
            FOREIGN KEY(workspace_id) REFERENCES workspaces(id),
            FOREIGN KEY(shared_by) REFERENCES users(id),
            FOREIGN KEY(shared_with_user_id) REFERENCES users(id)
        )
        """
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_dashboard_shares_shared_with ON dashboard_shares (shared_with_user_id, dashboard_id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_dashboard_shares_dashboard ON dashboard_shares (dashboard_id)"
    )

    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_id INTEGER NOT NULL,
            workspace_id INTEGER,
            dataset_id INTEGER,
            dataset_name TEXT,
            title TEXT,
            context_json TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            last_message_at TEXT,
            FOREIGN KEY(owner_id) REFERENCES users(id),
            FOREIGN KEY(workspace_id) REFERENCES workspaces(id),
            FOREIGN KEY(dataset_id) REFERENCES insight_history(id)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS conversation_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id INTEGER NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            meta_json TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY(conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
        )
        """
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_conversations_owner_updated ON conversations (owner_id, updated_at DESC)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_conversations_owner_dataset ON conversations (owner_id, dataset_id, updated_at DESC)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_conversation_messages_conv ON conversation_messages (conversation_id, id ASC)"
    )

    _backfill_personal_workspaces(connection)

    connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    connection.commit()


def _backfill_personal_workspaces(connection):
    users = connection.execute(
        "SELECT id, full_name, email, created_at FROM users ORDER BY id"
    ).fetchall()
    for user in users:
        workspace = connection.execute(
            """
            SELECT id FROM workspaces
            WHERE owner_id = ? AND kind = 'personal'
            ORDER BY id LIMIT 1
            """,
            (user["id"],),
        ).fetchone()
        if workspace is None:
            now = user["created_at"] or _now()
            name = f"{(user['full_name'] or user['email'] or 'User').strip()}'s Workspace"
            cursor = connection.execute(
                """
                INSERT INTO workspaces (name, owner_id, kind, created_at, updated_at)
                VALUES (?, ?, 'personal', ?, ?)
                """,
                (name, user["id"], now, now),
            )
            workspace_id = cursor.lastrowid
        else:
            workspace_id = workspace["id"]

        connection.execute(
            """
            INSERT OR IGNORE INTO workspace_members (workspace_id, user_id, role, created_at)
            VALUES (?, ?, 'owner', ?)
            """,
            (workspace_id, user["id"], user["created_at"] or _now()),
        )
        connection.execute(
            """
            UPDATE insight_history
            SET workspace_id = ?
            WHERE owner_id = ? AND workspace_id IS NULL
            """,
            (workspace_id, user["id"]),
        )


def ensure_personal_workspace(user_id, full_name=None, email=None):
    with closing(_connect()) as connection:
        with connection:
            row = connection.execute(
                """
                SELECT id FROM workspaces
                WHERE owner_id = ? AND kind = 'personal'
                ORDER BY id LIMIT 1
                """,
                (user_id,),
            ).fetchone()
            if row is not None:
                return row["id"]
            now = _now()
            name = f"{(full_name or email or 'User').strip()}'s Workspace"
            cursor = connection.execute(
                """
                INSERT INTO workspaces (name, owner_id, kind, created_at, updated_at)
                VALUES (?, ?, 'personal', ?, ?)
                """,
                (name, user_id, now, now),
            )
            workspace_id = cursor.lastrowid
            connection.execute(
                """
                INSERT OR IGNORE INTO workspace_members (workspace_id, user_id, role, created_at)
                VALUES (?, ?, 'owner', ?)
                """,
                (workspace_id, user_id, now),
            )
            return workspace_id


def get_personal_workspace_id(user_id):
    with closing(_connect()) as connection:
        row = connection.execute(
            """
            SELECT id FROM workspaces
            WHERE owner_id = ? AND kind = 'personal'
            ORDER BY id LIMIT 1
            """,
            (user_id,),
        ).fetchone()
    return row["id"] if row else None


def _metadata(row):
    data = {
        "id": row["id"],
        "created_at": row["created_at"],
        "kind": row["kind"],
        "filename": row["filename"],
        "dataset_hash": row["dataset_hash"],
        "record_count": row["record_count"],
    }
    # Ownership details are included when the query selected them.
    keys = row.keys()
    for key in ("owner_id", "workspace_id", "owner_email", "owner_name"):
        if key in keys:
            data[key] = row[key]
    return data


def log_activity(workspace_id, actor_id, action, resource_type=None, resource_id=None, metadata=None):
    if workspace_id is None:
        return None
    with closing(_connect()) as connection:
        with connection:
            cursor = connection.execute(
                """
                INSERT INTO workspace_activity
                    (workspace_id, actor_id, action, resource_type, resource_id, metadata, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    workspace_id,
                    actor_id,
                    action,
                    resource_type,
                    resource_id,
                    json.dumps(metadata, default=str) if metadata is not None else None,
                    _now(),
                ),
            )
            return cursor.lastrowid


def save_insight(filename, payload, kind="business_insights",
                 dataset_hash=None, record_count=None, owner_id=None,
                 workspace_id=None):
    created_at = datetime.now(timezone.utc).isoformat()
    if workspace_id is None and owner_id is not None:
        workspace_id = get_personal_workspace_id(owner_id)

    with closing(_connect()) as connection:
        with connection:
            cursor = connection.execute(
                """
                INSERT INTO insight_history
                    (created_at, kind, filename, dataset_hash,
                     record_count, payload, owner_id, workspace_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    created_at,
                    kind,
                    filename,
                    dataset_hash,
                    record_count,
                    json.dumps(payload, default=str),
                    owner_id,
                    workspace_id,
                ),
            )
            insight_id = cursor.lastrowid

    return {
        "id": insight_id,
        "created_at": created_at,
        "kind": kind,
        "filename": filename,
        "dataset_hash": dataset_hash,
        "record_count": record_count,
        "owner_id": owner_id,
        "workspace_id": workspace_id,
    }


def _where_clause(kind, owner_id, workspace_id=None):
    conditions = []
    parameters = []

    if kind is not None:
        conditions.append("kind = ?")
        parameters.append(kind)
    if workspace_id is not None:
        conditions.append("workspace_id = ?")
        parameters.append(workspace_id)
    elif owner_id is not None:
        conditions.append("owner_id = ?")
        parameters.append(owner_id)

    if not conditions:
        return "", parameters
    return " WHERE " + " AND ".join(conditions), parameters


def list_insights(limit=50, offset=0, kind=None, owner_id=None, workspace_id=None):
    where, parameters = _where_clause(kind, owner_id, workspace_id=workspace_id)

    with closing(_connect()) as connection:
        with connection:
            rows = connection.execute(
                f"""
                SELECT ih.id, ih.created_at, ih.kind, ih.filename,
                       ih.dataset_hash, ih.record_count,
                       ih.owner_id, ih.workspace_id,
                       u.email AS owner_email, u.full_name AS owner_name
                FROM insight_history ih
                LEFT JOIN users u ON u.id = ih.owner_id
                {where}
                ORDER BY ih.id DESC
                LIMIT ? OFFSET ?
                """,
                (*parameters, limit, offset),
            ).fetchall()

            total = connection.execute(
                f"SELECT COUNT(*) AS total FROM insight_history{where}",
                parameters,
            ).fetchone()["total"]

    return {
        "items": [_metadata(row) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def get_insight(insight_id, owner_id=None, workspace_id=None):
    conditions = ["id = ?"]
    parameters = [insight_id]
    if workspace_id is not None:
        conditions.append("workspace_id = ?")
        parameters.append(workspace_id)
    elif owner_id is not None:
        conditions.append("owner_id = ?")
        parameters.append(owner_id)
    where = " AND ".join(conditions)

    with closing(_connect()) as connection:
        with connection:
            row = connection.execute(
                f"SELECT * FROM insight_history WHERE {where}",
                parameters,
            ).fetchone()

    if row is None:
        return None

    result = _metadata(row)
    result["owner_id"] = row["owner_id"]
    result["workspace_id"] = row["workspace_id"]
    result["payload"] = json.loads(row["payload"])
    return result


def delete_insight(insight_id, owner_id=None, workspace_id=None):
    conditions = ["id = ?"]
    parameters = [insight_id]
    if workspace_id is not None:
        conditions.append("workspace_id = ?")
        parameters.append(workspace_id)
    elif owner_id is not None:
        conditions.append("owner_id = ?")
        parameters.append(owner_id)
    where = " AND ".join(conditions)

    with closing(_connect()) as connection:
        with connection:
            cursor = connection.execute(
                f"DELETE FROM insight_history WHERE {where}",
                parameters,
            )
    return cursor.rowcount > 0

def update_insight_payload(insight_id, payload):
    with closing(_connect()) as connection:
        with connection:
            connection.execute(
                "UPDATE insight_history SET payload = ? WHERE id = ?",
                (json.dumps(payload, default=str), insight_id),
            )
    return get_insight(insight_id)



def claim_orphan_insights(owner_id):
    workspace_id = get_personal_workspace_id(owner_id)
    with closing(_connect()) as connection:
        with connection:
            if workspace_id is None:
                cursor = connection.execute(
                    "UPDATE insight_history SET owner_id = ? WHERE owner_id IS NULL",
                    (owner_id,),
                )
            else:
                cursor = connection.execute(
                    """
                    UPDATE insight_history
                    SET owner_id = ?, workspace_id = COALESCE(workspace_id, ?)
                    WHERE owner_id IS NULL
                    """,
                    (owner_id, workspace_id),
                )
    return cursor.rowcount


def get_workspace(workspace_id):
    with closing(_connect()) as connection:
        row = connection.execute(
            "SELECT * FROM workspaces WHERE id = ?", (workspace_id,)
        ).fetchone()
    return dict(row) if row else None


def is_workspace_member(workspace_id, user_id):
    with closing(_connect()) as connection:
        row = connection.execute(
            "SELECT 1 FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
            (workspace_id, user_id),
        ).fetchone()
    return row is not None


def list_workspaces_for_user(user_id):
    with closing(_connect()) as connection:
        rows = connection.execute(
            """
            SELECT w.*, wm.role AS membership_role
            FROM workspaces w
            JOIN workspace_members wm ON wm.workspace_id = w.id
            WHERE wm.user_id = ?
            ORDER BY w.id DESC
            """,
            (user_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def list_all_workspaces():
    with closing(_connect()) as connection:
        rows = connection.execute(
            """
            SELECT w.*, u.email AS owner_email, u.full_name AS owner_name
            FROM workspaces w
            JOIN users u ON u.id = w.owner_id
            ORDER BY w.id DESC
            """
        ).fetchall()
    return [dict(row) for row in rows]


def create_report_share(report_id, workspace_id, shared_by, shared_with_user_id, permission="view"):
    created_at = _now()
    with closing(_connect()) as connection:
        with connection:
            connection.execute(
                """
                INSERT INTO report_shares
                    (report_id, workspace_id, shared_by, shared_with_user_id, permission, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(report_id, shared_with_user_id)
                DO UPDATE SET permission=excluded.permission, shared_by=excluded.shared_by, created_at=excluded.created_at
                """,
                (report_id, workspace_id, shared_by, shared_with_user_id, permission, created_at),
            )
            row = connection.execute(
                """
                SELECT rs.*, u.email AS shared_with_email, u.full_name AS shared_with_name
                FROM report_shares rs
                JOIN users u ON u.id = rs.shared_with_user_id
                WHERE rs.report_id = ? AND rs.shared_with_user_id = ?
                """,
                (report_id, shared_with_user_id),
            ).fetchone()
    return dict(row) if row else None


def list_report_shares(report_id):
    with closing(_connect()) as connection:
        rows = connection.execute(
            """
            SELECT rs.*, u.email AS shared_with_email, u.full_name AS shared_with_name
            FROM report_shares rs
            JOIN users u ON u.id = rs.shared_with_user_id
            WHERE rs.report_id = ?
            ORDER BY rs.id DESC
            """,
            (report_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def delete_report_share(report_id, shared_with_user_id):
    with closing(_connect()) as connection:
        with connection:
            cursor = connection.execute(
                "DELETE FROM report_shares WHERE report_id = ? AND shared_with_user_id = ?",
                (report_id, shared_with_user_id),
            )
    return cursor.rowcount > 0


def delete_report_shares(report_id):
    with closing(_connect()) as connection:
        with connection:
            connection.execute("DELETE FROM report_shares WHERE report_id = ?", (report_id,))


def has_report_share(report_id, user_id):
    with closing(_connect()) as connection:
        row = connection.execute(
            "SELECT 1 FROM report_shares WHERE report_id = ? AND shared_with_user_id = ?",
            (report_id, user_id),
        ).fetchone()
    return row is not None


def list_shared_reports_for_user(user_id, limit=50, offset=0):
    with closing(_connect()) as connection:
        rows = connection.execute(
            """
            SELECT ih.id, ih.created_at, ih.kind, ih.filename, ih.dataset_hash,
                   ih.record_count, ih.owner_id, ih.workspace_id,
                   u.email AS owner_email, u.full_name AS owner_name,
                   rs.permission, rs.created_at AS shared_at
            FROM report_shares rs
            JOIN insight_history ih ON ih.id = rs.report_id
            LEFT JOIN users u ON u.id = ih.owner_id
            WHERE rs.shared_with_user_id = ? AND ih.kind = 'business_report'
            ORDER BY ih.id DESC
            LIMIT ? OFFSET ?
            """,
            (user_id, limit, offset),
        ).fetchall()
        total = connection.execute(
            """
            SELECT COUNT(*) AS total
            FROM report_shares rs
            JOIN insight_history ih ON ih.id = rs.report_id
            WHERE rs.shared_with_user_id = ? AND ih.kind = 'business_report'
            """,
            (user_id,),
        ).fetchone()["total"]
    return {
        "items": [dict(row) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def create_dataset_share(dataset_id, workspace_id, shared_by, shared_with_user_id, permission="view"):
    created_at = _now()
    with closing(_connect()) as connection:
        with connection:
            connection.execute(
                """
                INSERT INTO dataset_shares
                    (dataset_id, workspace_id, shared_by, shared_with_user_id, permission, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(dataset_id, shared_with_user_id)
                DO UPDATE SET permission=excluded.permission, shared_by=excluded.shared_by, created_at=excluded.created_at
                """,
                (dataset_id, workspace_id, shared_by, shared_with_user_id, permission, created_at),
            )
            row = connection.execute(
                """
                SELECT ds.*, u.email AS shared_with_email, u.full_name AS shared_with_name
                FROM dataset_shares ds
                JOIN users u ON u.id = ds.shared_with_user_id
                WHERE ds.dataset_id = ? AND ds.shared_with_user_id = ?
                """,
                (dataset_id, shared_with_user_id),
            ).fetchone()
    return dict(row) if row else None


def list_dataset_shares(dataset_id):
    with closing(_connect()) as connection:
        rows = connection.execute(
            """
            SELECT ds.*, u.email AS shared_with_email, u.full_name AS shared_with_name
            FROM dataset_shares ds
            JOIN users u ON u.id = ds.shared_with_user_id
            WHERE ds.dataset_id = ?
            ORDER BY ds.id DESC
            """,
            (dataset_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def delete_dataset_share(dataset_id, shared_with_user_id):
    with closing(_connect()) as connection:
        with connection:
            cursor = connection.execute(
                "DELETE FROM dataset_shares WHERE dataset_id = ? AND shared_with_user_id = ?",
                (dataset_id, shared_with_user_id),
            )
    return cursor.rowcount > 0


def delete_dataset_shares(dataset_id):
    with closing(_connect()) as connection:
        with connection:
            connection.execute(
                "DELETE FROM dataset_shares WHERE dataset_id = ?", (dataset_id,)
            )


def get_dataset_share(dataset_id, user_id):
    with closing(_connect()) as connection:
        row = connection.execute(
            "SELECT * FROM dataset_shares WHERE dataset_id = ? AND shared_with_user_id = ?",
            (dataset_id, user_id),
        ).fetchone()
    return dict(row) if row else None


def has_dataset_share(dataset_id, user_id):
    return get_dataset_share(dataset_id, user_id) is not None


def list_shared_datasets_for_user(user_id, limit=50, offset=0):
    with closing(_connect()) as connection:
        rows = connection.execute(
            """
            SELECT ih.id, ih.created_at, ih.kind, ih.filename, ih.dataset_hash,
                   ih.record_count, ih.owner_id, ih.workspace_id,
                   u.email AS owner_email, u.full_name AS owner_name,
                   ds.permission, ds.created_at AS shared_at
            FROM dataset_shares ds
            JOIN insight_history ih ON ih.id = ds.dataset_id
            LEFT JOIN users u ON u.id = ih.owner_id
            WHERE ds.shared_with_user_id = ? AND ih.kind = 'upload_analysis'
            ORDER BY ih.id DESC
            LIMIT ? OFFSET ?
            """,
            (user_id, limit, offset),
        ).fetchall()
        total = connection.execute(
            """
            SELECT COUNT(*) AS total
            FROM dataset_shares ds
            JOIN insight_history ih ON ih.id = ds.dataset_id
            WHERE ds.shared_with_user_id = ? AND ih.kind = 'upload_analysis'
            """,
            (user_id,),
        ).fetchone()["total"]
    return {
        "items": [dict(row) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def list_workspace_activity(workspace_id, limit=50, offset=0):
    with closing(_connect()) as connection:
        rows = connection.execute(
            """
            SELECT wa.*, u.full_name AS actor_name, u.email AS actor_email
            FROM workspace_activity wa
            LEFT JOIN users u ON u.id = wa.actor_id
            WHERE wa.workspace_id = ?
            ORDER BY wa.id DESC
            LIMIT ? OFFSET ?
            """,
            (workspace_id, limit, offset),
        ).fetchall()
        total = connection.execute(
            "SELECT COUNT(*) AS total FROM workspace_activity WHERE workspace_id = ?",
            (workspace_id,),
        ).fetchone()["total"]
    items = []
    for row in rows:
        item = dict(row)
        if item.get("metadata"):
            try:
                item["metadata"] = json.loads(item["metadata"])
            except Exception:
                pass
        items.append(item)
    return {"items": items, "total": total, "limit": limit, "offset": offset}


def create_dashboard_share(dashboard_id, workspace_id, shared_by, shared_with_user_id, permission="view"):
    created_at = _now()
    with closing(_connect()) as connection:
        with connection:
            connection.execute(
                """
                INSERT INTO dashboard_shares
                    (dashboard_id, workspace_id, shared_by, shared_with_user_id, permission, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(dashboard_id, shared_with_user_id)
                DO UPDATE SET permission=excluded.permission, shared_by=excluded.shared_by, created_at=excluded.created_at
                """,
                (dashboard_id, workspace_id, shared_by, shared_with_user_id, permission, created_at),
            )
            row = connection.execute(
                """
                SELECT ds.*, u.email AS shared_with_email, u.full_name AS shared_with_name
                FROM dashboard_shares ds
                JOIN users u ON u.id = ds.shared_with_user_id
                WHERE ds.dashboard_id = ? AND ds.shared_with_user_id = ?
                """,
                (dashboard_id, shared_with_user_id),
            ).fetchone()
    return dict(row) if row else None


def list_dashboard_shares(dashboard_id):
    with closing(_connect()) as connection:
        rows = connection.execute(
            """
            SELECT ds.*, u.email AS shared_with_email, u.full_name AS shared_with_name
            FROM dashboard_shares ds
            JOIN users u ON u.id = ds.shared_with_user_id
            WHERE ds.dashboard_id = ?
            ORDER BY ds.id DESC
            """,
            (dashboard_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def get_dashboard_share(dashboard_id, user_id):
    with closing(_connect()) as connection:
        row = connection.execute(
            "SELECT * FROM dashboard_shares WHERE dashboard_id = ? AND shared_with_user_id = ?",
            (dashboard_id, user_id),
        ).fetchone()
    return dict(row) if row else None


def delete_dashboard_share(dashboard_id, shared_with_user_id):
    with closing(_connect()) as connection:
        with connection:
            cursor = connection.execute(
                "DELETE FROM dashboard_shares WHERE dashboard_id = ? AND shared_with_user_id = ?",
                (dashboard_id, shared_with_user_id),
            )
    return cursor.rowcount > 0


def delete_dashboard_shares(dashboard_id):
    with closing(_connect()) as connection:
        with connection:
            connection.execute(
                "DELETE FROM dashboard_shares WHERE dashboard_id = ?", (dashboard_id,)
            )


def has_dashboard_share(dashboard_id, user_id):
    return get_dashboard_share(dashboard_id, user_id) is not None


def list_shared_dashboards_for_user(user_id, limit=50, offset=0):
    with closing(_connect()) as connection:
        rows = connection.execute(
            """
            SELECT d.id, d.workspace_id, d.owner_id, d.name, d.description,
                   d.dataset_id, d.created_at, d.updated_at,
                   u.email AS owner_email, u.full_name AS owner_name,
                   ds.permission, ds.created_at AS shared_at
            FROM dashboard_shares ds
            JOIN dashboards d ON d.id = ds.dashboard_id
            LEFT JOIN users u ON u.id = d.owner_id
            WHERE ds.shared_with_user_id = ?
            ORDER BY d.id DESC
            LIMIT ? OFFSET ?
            """,
            (user_id, limit, offset),
        ).fetchall()
        total = connection.execute(
            "SELECT COUNT(*) AS total FROM dashboard_shares WHERE shared_with_user_id = ?",
            (user_id,),
        ).fetchone()["total"]
    return {
        "items": [dict(row) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }
