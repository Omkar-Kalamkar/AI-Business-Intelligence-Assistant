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

export const getChatbotProfile = (datasetId = null) =>
  api.get("/chatbot/profile", { params: datasetId ? { dataset_id: datasetId } : {} });

export const askChatbot = (payload) => api.post("/chatbot/ask", payload);

export const createConversation = (datasetId = null) =>
  api.post("/conversations", null, { params: datasetId ? { dataset_id: datasetId } : {} });

export const listConversations = (params = {}) => api.get("/conversations", { params });

export const getConversation = (conversationId) => api.get(`/conversations/${conversationId}`);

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

export const listDashboards = (params) => api.get('/dashboards', { params });
export const createDashboard = (payload, params) => api.post('/dashboards', payload, { params });
export const getDashboard = (id) => api.get(`/dashboards/${id}`);
export const updateDashboard = (id, payload) => api.patch(`/dashboards/${id}`, payload);
export const deleteDashboardApi = (id) => api.delete(`/dashboards/${id}`);
export const addDashboardChart = (dashboardId, payload) => api.post(`/dashboards/${dashboardId}/charts`, payload);
export const updateDashboardChart = (dashboardId, chartId, payload) => api.patch(`/dashboards/${dashboardId}/charts/${chartId}`, payload);
export const deleteDashboardChart = (dashboardId, chartId) => api.delete(`/dashboards/${dashboardId}/charts/${chartId}`);
export const getDashboardData = (dashboardId) => api.get(`/dashboards/${dashboardId}/data`);
export const saveDashboardLayout = (dashboardId, payload) => api.put(`/dashboards/${dashboardId}/layout`, payload);
export const previewDashboardChart = (payload, params) => api.post('/dashboards/chart-preview', payload, { params });
export const getDatasetColumns = (datasetId, params) => api.get(`/datasets/${datasetId}/columns`, { params });
export const getDatasetTable = (datasetId, payload = {}) => api.post(`/datasets/${datasetId}/table`, payload);
export const shareDashboard = (dashboardId, payload) => api.post(`/dashboards/${dashboardId}/share`, payload);
export const listDashboardShares = (dashboardId) => api.get(`/dashboards/${dashboardId}/shares`);
export const revokeDashboardShare = (dashboardId, userId) => api.delete(`/dashboards/${dashboardId}/shares/${userId}`);
export const exportDashboard = async (dashboardId, format = 'pdf') => {
  const response = await api.get(`/dashboards/${dashboardId}/export`, { params: { format }, responseType: 'blob' });
  const disposition = response.headers?.['content-disposition'] || '';
  const match = disposition.match(/filename="?([^";]+)"?/i);
  const fallback = `dashboard-${dashboardId}.${format === 'csv' ? 'csv' : 'pdf'}`;
  const filename = match ? match[1] : fallback;
  const mime = format === 'csv' ? 'text/csv' : 'application/pdf';
  const objectUrl = URL.createObjectURL(new Blob([response.data], { type: mime }));
  const link = document.createElement('a');
  link.href = objectUrl;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(objectUrl);
  return filename;
};

export const login = (email, password) =>
  api.post("/auth/login", { email, password });

export const register = (payload) => api.post("/auth/register", payload);

export const fetchCurrentUser = () => api.get("/auth/me");

export const updateProfile = (payload) => api.patch("/auth/profile", payload);

export const changePassword = (payload) =>
  api.post("/auth/change-password", payload);

export const logout = () => api.post("/auth/logout");

const withToken = (token, config = {}) => (
  token
    ? { ...config, headers: { ...(config.headers || {}), Authorization: `Bearer ${token}` } }
    : config
);

export const listNotifications = (token, params) =>
  api.get("/notifications", withToken(token, { params }));

export const markNotificationRead = (token, id, isRead) =>
  api.patch(`/notifications/${id}`, { is_read: isRead }, withToken(token));

export const markAllNotificationsRead = (token) =>
  api.post("/notifications/read-all", null, withToken(token));

export const clearReadNotifications = (token) =>
  api.delete("/notifications/read", withToken(token));

export const listReportSchedules = (token) =>
  api.get("/report-schedules", withToken(token));

export const createReportSchedule = (token, payload) =>
  api.post("/report-schedules", payload, withToken(token));

export const updateReportSchedule = (token, id, payload) =>
  api.patch(`/report-schedules/${id}`, payload, withToken(token));

export const deleteReportSchedule = (token, id) =>
  api.delete(`/report-schedules/${id}`, withToken(token));

export const runReportScheduleNow = (token, id) =>
  api.post(`/report-schedules/${id}/run`, null, withToken(token));

export const listAlertRules = (token) =>
  api.get("/alert-rules", withToken(token));

export const createAlertRule = (token, payload) =>
  api.post("/alert-rules", payload, withToken(token));

export const updateAlertRule = (token, id, payload) =>
  api.patch(`/alert-rules/${id}`, payload, withToken(token));

export const deleteAlertRule = (token, id) =>
  api.delete(`/alert-rules/${id}`, withToken(token));

export const evaluateAlertRules = (token) =>
  api.post("/alert-rules/evaluate", null, withToken(token));
