import { useEffect, useState } from "react";

import { Database } from "lucide-react";

import { listDatasets } from "../../api";
import { useAuth } from "../../auth/authContext";
import { useSelectedDataset } from "../../dataset/useSelectedDataset";

export default function DatasetSelector({ compact = false }) {
  const auth = useAuth();
  const userId = auth?.user?.id ?? null;
  const hasUser = Boolean(auth?.user);
  const { selectedDataset, setSelectedDataset } = useSelectedDataset() || {};
  const [items, setItems] = useState([]);

  useEffect(() => {
    if (typeof listDatasets !== "function" || !hasUser) return undefined;
    let active = true;
    Promise.resolve(listDatasets())
      .then((response) => {
        if (!active) return;
        const list = response?.data?.items;
        setItems(Array.isArray(list) ? list : []);
      })
      .catch(() => {
        if (active) setItems([]);
      });
    return () => {
      active = false;
    };
  }, [userId, hasUser]);

  const options = items.filter((item) => item?.id != null);
  const byId = new Map(options.map((item) => [String(item.id), item]));
  if (selectedDataset?.id != null && !byId.has(String(selectedDataset.id))) {
    options.unshift({
      id: selectedDataset.id,
      filename: selectedDataset.filename || "Selected dataset",
    });
  }
  if (options.length <= 1) return null;

  const handleChange = (event) => {
    const match = options.find((item) => String(item.id) === event.target.value);
    if (!match || typeof setSelectedDataset !== "function") return;
    setSelectedDataset({
      id: match.id,
      filename: match.filename || "",
      datasetKey: match.id,
    });
  };

  return (
    <label className={compact ? "chat-dataset-selector is-compact" : "chat-dataset-selector"}>
      {!compact && <Database size={14} aria-hidden="true" />}
      <span className="sr-only">Select dataset</span>
      <select
        aria-label="Select dataset"
        value={selectedDataset?.id != null ? String(selectedDataset.id) : ""}
        onChange={handleChange}
      >
        {selectedDataset?.id == null && <option value="">Select dataset</option>}
        {options.map((item) => (
          <option key={item.id} value={String(item.id)}>
            {item.filename || `Dataset ${item.id}`}
          </option>
        ))}
      </select>
    </label>
  );
}
