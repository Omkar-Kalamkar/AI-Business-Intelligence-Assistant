import { Navigate, Outlet, Route, Routes } from "react-router-dom";

import App from "./App";
import FloatingChatbot from "./components/FloatingChatbot";
import ProtectedRoute from "./auth/ProtectedRoute";
import { ROLES } from "./auth/authContext";
import AdminUsersPage from "./pages/AdminUsersPage";
import AiInsightsPage from "./pages/AiInsightsPage";
import LoginPage from "./pages/LoginPage";
import ProfilePage from "./pages/ProfilePage";
import RegisterPage from "./pages/RegisterPage";
import WorkspacePage from "./pages/WorkspacePage";
import DashboardsPage from "./pages/DashboardsPage";
import NotificationsPage from "./pages/NotificationsPage";
import SchedulesPage from "./pages/SchedulesPage";

function ProtectedLayout() {
  return (
    <>
      <Outlet />
      <FloatingChatbot />
    </>
  );
}

export default function AppRoutes() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/register" element={<RegisterPage />} />

      <Route element={<ProtectedRoute />}>
        <Route element={<ProtectedLayout />}>
          <Route path="/" element={<App />} />
          <Route path="/ai-insights" element={<AiInsightsPage />} />
          <Route path="/profile" element={<ProfilePage />} />
          <Route path="/workspace" element={<WorkspacePage />} />
          <Route path="/workspace/:section" element={<WorkspacePage />} />
          <Route path="/dashboards" element={<DashboardsPage />} />
          <Route path="/notifications" element={<NotificationsPage />} />
          <Route path="/schedules" element={<SchedulesPage />} />
        </Route>
      </Route>

      <Route element={<ProtectedRoute allowedRoles={[ROLES.ADMIN]} />}>
        <Route path="/admin/users" element={<AdminUsersPage />} />
      </Route>

      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
