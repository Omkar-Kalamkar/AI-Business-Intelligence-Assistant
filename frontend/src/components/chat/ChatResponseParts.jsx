import "./ChatResponseParts.css";

export function ChatMeta({ meta, className = "chat-meta" }) {
  if (!meta) return null;
  const cols = Array.isArray(meta.columns_used) ? meta.columns_used : [];
  const filters = Array.isArray(meta.filters) ? meta.filters : [];
  return (
    <div className={className}>
      <div><strong>Columns:</strong> {cols.length ? cols.join(", ") : "—"}</div>
      <div><strong>Filters:</strong> {filters.length ? filters.map((f) => `${f.column} ${f.op} ${Array.isArray(f.value) ? f.value.join("|") : f.value}`).join("; ") : "none"}</div>
      <div><strong>Calculation:</strong> {meta.calculation || "—"}</div>
      <div><strong>Records:</strong> {meta.record_count ?? "—"}</div>
    </div>
  );
}

export function ChatTable({ table }) {
  if (!table || !Array.isArray(table.rows) || !table.rows.length) {
    return null;
  }
  const columns = Array.isArray(table.columns) && table.columns.length
    ? table.columns
    : Object.keys(table.rows[0] || {});
  if (!columns.length) return null;
  const cellValue = (row, col, index) => {
    if (row[col] !== undefined) return row[col];
    if (index === 0 && row.label !== undefined) return row.label;
    if (index === 1 && row.value !== undefined) return row.value;
    return "—";
  };
  return (
    <div className="mini-table-wrap">
      <table className="mini-table">
        <thead>
          <tr>
            {columns.map((col) => (
              <th key={col}>{col}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {table.rows.map((row, index) => (
            <tr key={index}>
              {columns.map((col, colIndex) => (
                <td key={col}>{cellValue(row, col, colIndex)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function ChatChart({ chart }) {
  if (!chart || !Array.isArray(chart.data) || chart.data.length === 0) return null;
  const values = chart.data.map((row) => Number(row.value) || 0);
  const max = Math.max(...values, 1);
  const min = Math.min(...values, 0);
  const span = max - min || 1;
  return (
    <div className="mini-chart" aria-label={chart.title || "Chart"}>
      <span className="mini-chart-title">{chart.title}</span>
      <div className="mini-chart-bars">
        {chart.data.map((row, index) => {
          const pct = Math.max(6, ((Number(row.value) || 0) - min) / span * 100);
          return (
            <div key={`${row.label}-${index}`} className="mini-chart-col" title={`${row.label}: ${row.value}`}>
              <div className="mini-chart-bar" style={{ height: `${pct}%` }} />
              <span className="mini-chart-label">{String(row.label).slice(0, 8)}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function ChatFollowups({ suggestions, onSelect, className = "chat-followups" }) {
  const items = Array.isArray(suggestions) ? suggestions.slice(0, 3) : [];
  if (!items.length || typeof onSelect !== "function") return null;
  return (
    <div className={className}>
      {items.map((item, index) => (
        <button
          key={`${item}-${index}`}
          type="button"
          className="chat-followup"
          onClick={() => onSelect(item)}
        >
          {item}
        </button>
      ))}
    </div>
  );
}
