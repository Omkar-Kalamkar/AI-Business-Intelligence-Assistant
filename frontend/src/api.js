import axios from "axios";

export const API_URL = import.meta.env?.VITE_API_URL || "http://127.0.0.1:8000";
export const TOKEN_KEY = "insightai_token";
export const UNAUTHORIZED_EVENT = "insightai:unauthorized";

export const api = axios.create({
  baseURL: API_URL
});

const storage = () => {
  try {
    return typeof window === "undefined" ? null : window.localStorage;
  } catch {
    return null;
  }
};

export const getToken = () => storage()?.getItem(TOKEN_KEY) || null;

export const setToken = (token) => {
  try {
    storage()?.setItem(TOKEN_KEY, token);
  } catch {
    return;
  }
};

export const clearToken = () => {
  try {
    storage()?.removeItem(TOKEN_KEY);
  } catch {
    return;
  }
};

api.interceptors.request.use((config) => {
  const token = getToken();
  if (token) {
    config.headers = config.headers || {};
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

const isAuthEndpoint = (url) =>
  typeof url === "string" && /^\/auth\/(login|register)(\?|$)/.test(url);

api.interceptors.response.use(
  (response) => response,
  (error) => {
    if (
      error?.response?.status === 401 &&
      getToken() &&
      !isAuthEndpoint(error?.config?.url)
    ) {
      clearToken();
      if (typeof window !== "undefined") {
        window.dispatchEvent(new CustomEvent(UNAUTHORIZED_EVENT));
      }
    }
    return Promise.reject(error);
  }
);

export const getApiError = (error, fallback) => {
  const data = error?.response?.data;
  const detail = data?.detail;
  if (typeof detail === "string" && detail.trim()) return detail;
  if (typeof data === "string" && data.trim()) return data;
  return fallback;
};

export const downloadReport = async (insightId) => {
  const path = insightId ? `/report/${insightId}` : "/report";
  const response = await api.get(path, { responseType: "blob" });

  const disposition = response.headers?.["content-disposition"] || "";
  const match = disposition.match(/filename="?([^";]+)"?/i);
  const filename = match
    ? match[1]
    : insightId
      ? `insight-${insightId}.pdf`
      : "business-insights.pdf";

  const objectUrl = URL.createObjectURL(
    new Blob([response.data], { type: "application/pdf" })
  );
  const link = document.createElement("a");
  link.href = objectUrl;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(objectUrl);

  return filename;
};

const extensionFor = (format) => (format === "excel" ? "xlsx" : "pdf");

const mediaTypeFor = (format) => (
  format === "excel"
    ? "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    : "application/pdf"
);

const saveBlobResponse = async (request, fallbackFilename, format) => {
  const response = await request;
  const disposition = response.headers?.["content-disposition"] || "";
  const match = disposition.match(/filename="?([^";]+)"?/i);
  const filename = match ? match[1] : fallbackFilename;

  const objectUrl = URL.createObjectURL(
    new Blob([response.data], { type: mediaTypeFor(format) })
  );
  const link = document.createElement("a");
  link.href = objectUrl;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(objectUrl);

  return filename;
};

export const generateReport = (payload = {}) => api.post("/reports", payload);

export const listReports = (params) => api.get("/reports", { params });

export const getReport = (reportId) => api.get(`/reports/${reportId}`);

export const deleteReport = (reportId) => api.delete(`/reports/${reportId}`);

export const shareReport = (reportId, payload) =>
  api.post(`/reports/${reportId}/share`, payload);

export const listReportShares = (reportId) =>
  api.get(`/reports/${reportId}/shares`);

export const revokeReportShare = (reportId, userId) =>
  api.delete(`/reports/${reportId}/shares/${userId}`);

export const listDatasets = (params) => api.get("/datasets", { params });

export const getDataset = (datasetId) => api.get(`/datasets/${datasetId}`);

export const deleteDataset = (datasetId) =>
  api.delete(`/datasets/${datasetId}`);

export const shareDataset = (datasetId, payload) =>
  api.post(`/datasets/${datasetId}/share`, payload);

export const listDatasetShares = (datasetId) =>
  api.get(`/datasets/${datasetId}/shares`);

export const revokeDatasetShare = (datasetId, userId) =>
  api.delete(`/datasets/${datasetId}/shares/${userId}`);

export const listSharedWithMe = (params) =>
  api.get("/shared", { params });

export const listWorkspaces = () => api.get("/workspaces");

export const listWorkspaceActivity = (workspaceId, params) =>
  api.get(`/workspaces/${workspaceId}/activity`, { params });

export const downloadCurrentReport = (format) =>
  saveBlobResponse(
    api.get(`/reports/current/${format}`, { responseType: "blob" }),
    `business-report.${extensionFor(format)}`,
    format
  );

export const downloadReportFile = (reportId, format) =>
  saveBlobResponse(
    api.get(`/reports/${reportId}/${format}`, { responseType: "blob" }),
    `report-${reportId}.${extensionFor(format)}`,
    format
  );

export const login = (email, password) =>
  api.post("/auth/login", { email, password });

export const register = (payload) => api.post("/auth/register", payload);

export const fetchCurrentUser = () => api.get("/auth/me");

export const updateProfile = (payload) => api.patch("/auth/profile", payload);

export const changePassword = (payload) =>
  api.post("/auth/change-password", payload);

export const logout = () => api.post("/auth/logout");
