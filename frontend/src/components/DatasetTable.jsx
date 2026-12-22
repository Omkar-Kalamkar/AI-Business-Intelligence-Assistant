import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { getApiError, getDatasetTable } from "../api";
import { number } from "../format";

const AGGREGATIONS = ["sum", "average", "count", "min", "max"];

function cellText(value) {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "number" && Number.isFinite(value)) {
    return number(value);
  }
  return String(value);
}

function mergeFilters(baseFilters, categoryFilters, dateColumn, dateFrom, dateTo) {
  const categories = new Map();
  for (const entry of baseFilters?.categories || []) {
    if (entry?.column) categories.set(entry.column, entry.values || []);
  }
  for (const [column, values] of Object.entries(categoryFilters || {})) {
    if (Array.isArray(values) && values.length > 0) {
      categories.set(column, values);
    } else {
      categories.delete(column);
    }
  }
  const result = {
    ...(baseFilters || {}),
    categories: Array.from(categories.entries()).map(([column, values]) => ({ column, values })),
  };
  if (dateColumn) result.date_column = dateColumn;
  if (dateFrom) result.date_from = dateFrom;
  if (dateTo) result.date_to = dateTo;
  if (!dateFrom && !dateTo && !baseFilters?.date_from && !baseFilters?.date_to) {
    result.date_from = null;
    result.date_to = null;
  }
  return result;
}

export default function DatasetTable({ datasetId, title = "Dataset Table", filters: baseFilters = null }) {
  const [table, setTable] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const requestId = useRef(0);

  const [search, setSearch] = useState("");
  const [sortBy, setSortBy] = useState("");
  const [sortDir, setSortDir] = useState("asc");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [selectedColumns, setSelectedColumns] = useState(null);
  const [categoryFilters, setCategoryFilters] = useState({});
  const [dateColumn, setDateColumn] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [groupBy, setGroupBy] = useState("");
  const [aggregation, setAggregation] = useState("");
  const [valueColumn, setValueColumn] = useState("");

  const columns = table?.columns || [];
  const allColumnNames = columns.map((col) => col.name);
  const filterOptions = table?.filter_options || [];
  const dateOptions = filterOptions.filter((opt) => opt.type === "date");
  const categoryOptions = filterOptions.filter((opt) => opt.type === "category");
  const effectiveColumns = selectedColumns?.length ? selectedColumns : allColumnNames;

  const effectiveFilters = useMemo(
    () => mergeFilters(baseFilters, categoryFilters, dateColumn, dateFrom, dateTo),
    [baseFilters, categoryFilters, dateColumn, dateFrom, dateTo]
  );

  const loadTable = useCallback(async () => {
    if (!datasetId) return;
    const current = ++requestId.current;
    setLoading(true);
    setError("");
    try {
      const payload = {
        search,
        sort_by: sortBy || undefined,
        sort_dir: sortDir,
        page,
        page_size: pageSize,
        columns: selectedColumns?.length ? selectedColumns : undefined,
        filters: effectiveFilters,
        group_by: groupBy || undefined,
        value_column: valueColumn || undefined,
        aggregation: aggregation || undefined,
      };
      const response = await getDatasetTable(datasetId, payload);
      if (current === requestId.current) setTable(response.data);
    } catch (err) {
      if (current === requestId.current) {
        setError(getApiError(err, "Unable to load the dataset table."));
      }
    } finally {
      if (current === requestId.current) setLoading(false);
    }
  }, [
    datasetId,
    search,
    sortBy,
    sortDir,
    page,
    pageSize,
    selectedColumns,
    effectiveFilters,
    groupBy,
    valueColumn,
    aggregation,
  ]);

  useEffect(() => {
    let active = true;
    (async () => {
      await Promise.resolve();
      if (active) await loadTable();
    })();
    return () => {
      active = false;
    };
  }, [loadTable]);

  const update = (patch) => {
    setPage(1);
    Object.entries(patch).forEach(([key, value]) => {
      if (key === "search") setSearch(value);
      if (key === "sortBy") setSortBy(value);
      if (key === "sortDir") setSortDir(value);
      if (key === "pageSize") setPageSize(value);
      if (key === "selectedColumns") setSelectedColumns(value);
      if (key === "categoryFilters") setCategoryFilters(value);
      if (key === "dateColumn") setDateColumn(value);
      if (key === "dateFrom") setDateFrom(value);
      if (key === "dateTo") setDateTo(value);
      if (key === "groupBy") setGroupBy(value);
      if (key === "aggregation") setAggregation(value);
      if (key === "valueColumn") setValueColumn(value);
    });
  };

  const toggleColumn = (name) => {
    const current = effectiveColumns;
    const next = current.includes(name)
      ? current.filter((item) => item !== name)
      : allColumnNames.filter((item) => current.includes(item) || item === name);
    update({ selectedColumns: next.length ? next : null });
  };

  const onSortClick = (column) => {
    if (groupBy || aggregation) return;
    if (sortBy === column) {
      update({ sortDir: sortDir === "asc" ? "desc" : "asc" });
    } else {
      update({ sortBy: column, sortDir: "asc" });
    }
  };

  const clearLocalFilters = () => {
    update({
      categoryFilters: {},
      dateColumn: "",
      dateFrom: "",
      dateTo: "",
      search: "",
    });
  };

  const displayColumns = table?.display_columns || [];
  const rows = table?.rows || [];

  return (
    <div className="chart-card">
      <div style={{ display: "flex", justifyContent: "space-between", gap: 12, flexWrap: "wrap", alignItems: "baseline" }}>
        <h3>{title}</h3>
        {table && (
          <span className="muted-note">
            {number(table.row_count)} rows · {number(table.column_count)} columns
            {table.filtered_row_count !== table.row_count
              ? ` · ${number(table.filtered_row_count)} matching rows`
              : ""}
          </span>
        )}
      </div>

      {error && <div className="status-banner status-banner-error" role="alert"><p>{error}</p></div>}
      {loading && <p className="muted-note">Loading table...</p>}

      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(160px, 1fr))", gap: 10, marginTop: 12 }}>
        <label className="field-group">
          <span className="field-label">Search</span>
          <input
            className="field-input"
            aria-label="Search table"
            placeholder="Search rows..."
            value={search}
            onChange={(e) => update({ search: e.target.value })}
          />
        </label>
        <label className="field-group">
          <span className="field-label">Sort by</span>
          <select
            className="field-input"
            aria-label="Sort by column"
            value={sortBy}
            onChange={(e) => update({ sortBy: e.target.value })}
            disabled={Boolean(groupBy || aggregation)}
          >
            <option value="">(default order)</option>
            {allColumnNames.map((name) => <option key={name} value={name}>{name}</option>)}
          </select>
        </label>
        <label className="field-group">
          <span className="field-label">Sort direction</span>
          <select
            className="field-input"
            aria-label="Sort direction"
            value={sortDir}
            onChange={(e) => update({ sortDir: e.target.value })}
            disabled={Boolean(groupBy || aggregation)}
          >
            <option value="asc">Ascending</option>
            <option value="desc">Descending</option>
          </select>
        </label>
        <label className="field-group">
          <span className="field-label">Group by</span>
          <select
            className="field-input"
            aria-label="Group by column"
            value={groupBy}
            onChange={(e) => update({ groupBy: e.target.value, aggregation: e.target.value ? (aggregation || "count") : "" })}
          >
            <option value="">(no grouping)</option>
            {allColumnNames.map((name) => <option key={name} value={name}>{name}</option>)}
          </select>
        </label>
        <label className="field-group">
          <span className="field-label">Aggregation</span>
          <select
            className="field-input"
            aria-label="Table aggregation"
            value={aggregation}
            onChange={(e) => update({ aggregation: e.target.value })}
          >
            <option value="">(none)</option>
            {AGGREGATIONS.map((agg) => <option key={agg} value={agg}>{agg}</option>)}
          </select>
        </label>
        <label className="field-group">
          <span className="field-label">Value column</span>
          <select
            className="field-input"
            aria-label="Aggregation value column"
            value={valueColumn}
            onChange={(e) => update({ valueColumn: e.target.value })}
            disabled={!aggregation || aggregation === "count"}
          >
            <option value="">(none)</option>
            {columns.filter((col) => col.type === "number").map((col) => (
              <option key={col.name} value={col.name}>{col.name}</option>
            ))}
          </select>
        </label>
      </div>

      <div style={{ display: "flex", gap: 12, flexWrap: "wrap", alignItems: "center", marginTop: 12 }}>
        <details>
          <summary style={{ cursor: "pointer" }}>Columns ({effectiveColumns.length}/{allColumnNames.length})</summary>
          <div style={{ display: "flex", gap: 10, flexWrap: "wrap", marginTop: 8 }}>
            {columns.map((col) => (
              <label key={col.name} className="muted-note" style={{ display: "flex", gap: 4, alignItems: "center" }}>
                <input
                  type="checkbox"
                  checked={effectiveColumns.includes(col.name)}
                  onChange={() => toggleColumn(col.name)}
                />
                {col.name} <span style={{ opacity: 0.7 }}>({col.type})</span>
              </label>
            ))}
          </div>
        </details>

        {dateOptions.length > 0 && (
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
            <select
              className="field-input"
              aria-label="Filter date column"
              style={{ maxWidth: 160 }}
              value={dateColumn}
              onChange={(e) => update({ dateColumn: e.target.value, dateFrom: "", dateTo: "" })}
            >
              <option value="">(date filter)</option>
              {dateOptions.map((opt) => <option key={opt.column} value={opt.column}>{opt.column}</option>)}
            </select>
            <input className="field-input" aria-label="Filter date from" type="date" style={{ maxWidth: 150 }} value={dateFrom} onChange={(e) => update({ dateFrom: e.target.value })} />
            <input className="field-input" aria-label="Filter date to" type="date" style={{ maxWidth: 150 }} value={dateTo} onChange={(e) => update({ dateTo: e.target.value })} />
          </div>
        )}

        {categoryOptions.slice(0, 4).map((opt) => (
          <label className="field-group" key={opt.column}>
            <span className="field-label">{opt.column}</span>
            <select
              className="field-input"
              aria-label={`Filter ${opt.column}`}
              multiple
              size={Math.min(4, Math.max(2, (opt.values || []).length))}
              value={categoryFilters[opt.column] || []}
              onChange={(e) => update({
                categoryFilters: {
                  ...categoryFilters,
                  [opt.column]: Array.from(e.target.selectedOptions).map((o) => o.value),
                },
              })}
            >
              {(opt.values || []).map((value) => <option key={value} value={value}>{value}</option>)}
            </select>
          </label>
        ))}

        <button type="button" className="secondary-button" onClick={clearLocalFilters}>Clear table filters</button>
      </div>

      {table && (
        <>
          <div className="table-wrapper" style={{ marginTop: 12 }}>
            <table className="preview-table">
              <thead>
                <tr>
                  {displayColumns.map((name) => (
                    <th key={name}>
                      {!groupBy && !aggregation ? (
                        <button
                          type="button"
                          className="secondary-button"
                          style={{ padding: "2px 6px" }}
                          onClick={() => onSortClick(name)}
                          aria-label={`Sort by ${name}`}
                        >
                          {name} {sortBy === name ? (sortDir === "asc" ? "▲" : "▼") : ""}
                        </button>
                      ) : name}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.length === 0 ? (
                  <tr><td colSpan={Math.max(1, displayColumns.length)}>No rows for current filters.</td></tr>
                ) : rows.map((row, index) => (
                  <tr key={index}>
                    {displayColumns.map((name) => <td key={name}>{cellText(row[name])}</td>)}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, flexWrap: "wrap", marginTop: 10 }}>
            <label className="muted-note">
              Rows per page:{" "}
              <select className="field-input" style={{ maxWidth: 80 }} aria-label="Rows per page" value={pageSize} onChange={(e) => update({ pageSize: Number(e.target.value) })}>
                {[10, 25, 50, 100].map((size) => <option key={size} value={size}>{size}</option>)}
              </select>
            </label>
            <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
              <span className="muted-note">Page {table.page} of {table.total_pages}</span>
              <button type="button" className="secondary-button" disabled={page <= 1} onClick={() => setPage((cur) => Math.max(1, cur - 1))}>Previous</button>
              <button type="button" className="secondary-button" disabled={page >= table.total_pages} onClick={() => setPage((cur) => cur + 1)}>Next</button>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
