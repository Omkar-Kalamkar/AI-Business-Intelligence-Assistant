import { useCallback, useMemo, useState } from "react";

import { DatasetContext } from "./useSelectedDataset";

const STORAGE_KEY = "insightai_selected_dataset";

const readStored = () => {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (parsed && (parsed.id || parsed.filename)) return parsed;
  } catch {
    return null;
  }
  return null;
};

export function DatasetProvider({ children }) {
  const [selectedDataset, setSelectedDatasetState] = useState(readStored);

  const setSelectedDataset = useCallback((dataset) => {
    const next = dataset
      ? {
          id: dataset.id ?? null,
          filename: dataset.filename || "",
          datasetKey: dataset.datasetKey || dataset.filename || "",
        }
      : null;
    setSelectedDatasetState(next);
    try {
      if (next) window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
      else window.localStorage.removeItem(STORAGE_KEY);
    } catch (err) {
      void err;
    }
  }, []);

  const clearSelectedDataset = useCallback(() => setSelectedDataset(null), [setSelectedDataset]);

  const value = useMemo(
    () => ({ selectedDataset, setSelectedDataset, clearSelectedDataset }),
    [selectedDataset, setSelectedDataset, clearSelectedDataset]
  );

  return <DatasetContext.Provider value={value}>{children}</DatasetContext.Provider>;
}
