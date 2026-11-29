import { useCallback, useEffect, useState } from "react";

import { api, getApiError } from "../api";

const ROLE_OPTIONS = ["admin", "analyst", "viewer"];
const EMPTY_FORM = {
  email: "",
  full_name: "",
  password: "",
  role: "viewer"
};
const EMPTY_RESET = {
  user_id: null,
  email: "",
  new_password: "",
  admin_password: ""
};

export default function AdminUsersPage() {
  const [users, setUsers] = useState([]);
  const [form, setForm] = useState(EMPTY_FORM);
  const [resetForm, setResetForm] = useState(EMPTY_RESET);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [loading, setLoading] = useState(false);

  const loadUsers = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const response = await api.get("/admin/users?limit=200");
      setUsers(response.data.items || []);
    } catch (err) {
      setError(getApiError(err, "Unable to load users."));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    queueMicrotask(loadUsers);
  }, [loadUsers]);

  const handleCreate = async (event) => {
    event.preventDefault();
    setError("");
    setMessage("");
    setLoading(true);
    try {
      await api.post("/admin/users", {
        email: form.email.trim(),
        full_name: form.full_name.trim(),
        password: form.password,
        role: form.role
      });
      setForm(EMPTY_FORM);
      setMessage("User created successfully.");
      await loadUsers();
    } catch (err) {
      setError(getApiError(err, "Unable to create the user."));
    } finally {
      setLoading(false);
    }
  };

  const handleRoleChange = async (user, role) => {
    setError("");
    setMessage("");
    try {
      await api.patch(`/admin/users/${user.id}`, { role });
      setMessage(`${user.email} is now ${role}.`);
      await loadUsers();
    } catch (err) {
      setError(getApiError(err, "Unable to change the role."));
    }
  };

  const handleActiveChange = async (user) => {
    setError("");
    setMessage("");
    try {
      await api.patch(`/admin/users/${user.id}`, {
        is_active: !user.is_active
      });
      setMessage(
        `${user.email} is now ${user.is_active ? "inactive" : "active"}.`
      );
      await loadUsers();
    } catch (err) {
      setError(getApiError(err, "Unable to update the account."));
    }
  };

  const handleResetSubmit = async (event) => {
    event.preventDefault();
    setError("");
    setMessage("");
    try {
      await api.post(`/admin/users/${resetForm.user_id}/reset-password`, {
        new_password: resetForm.new_password,
        admin_password: resetForm.admin_password,
        confirm_reset: true
      });
      setMessage(`Password reset for ${resetForm.email}.`);
      setResetForm(EMPTY_RESET);
    } catch (err) {
      setError(getApiError(err, "Unable to reset the password."));
    }
  };

  const updateForm = (field) => (event) =>
    setForm((current) => ({ ...current, [field]: event.target.value }));

  const updateResetForm = (field) => (event) =>
    setResetForm((current) => ({ ...current, [field]: event.target.value }));

  return (
    <div className="auth-page">
      <div className="admin-page">
        <div className="admin-page-header">
          <h1>User management</h1>
          <a href="/">Back to dashboard</a>
        </div>

        <p className="muted-note">
          Analysts can upload datasets, generate insights and reports. Viewers
          have read-only access to permitted dashboards and reports.
        </p>

        {error && (
          <div className="error-message" role="alert">
            {error}
          </div>
        )}
        {message && <div className="success-message">{message}</div>}

        <form onSubmit={handleCreate} className="auth-form admin-create-form">
          <label htmlFor="new-user-name">Full name</label>
          <input
            id="new-user-name"
            type="text"
            required
            maxLength={100}
            value={form.full_name}
            onChange={updateForm("full_name")}
          />

          <label htmlFor="new-user-email">Email</label>
          <input
            id="new-user-email"
            type="email"
            required
            maxLength={254}
            value={form.email}
            onChange={updateForm("email")}
          />

          <label htmlFor="new-user-password">Password</label>
          <input
            id="new-user-password"
            type="password"
            required
            minLength={8}
            maxLength={128}
            value={form.password}
            onChange={updateForm("password")}
          />

          <label htmlFor="new-user-role">Role</label>
          <select
            id="new-user-role"
            value={form.role}
            onChange={updateForm("role")}
          >
            {ROLE_OPTIONS.map((role) => (
              <option key={role} value={role}>
                {role}
              </option>
            ))}
          </select>

          <button
            className="upload-button auth-submit"
            type="submit"
            disabled={loading}
          >
            Create user
          </button>
        </form>

        {resetForm.user_id !== null && (
          <form
            onSubmit={handleResetSubmit}
            className="auth-form admin-create-form"
          >
            <h3>Reset password for {resetForm.email}</h3>
            <label htmlFor="reset-new-password">New password</label>
            <input
              id="reset-new-password"
              type="password"
              required
              minLength={8}
              maxLength={128}
              value={resetForm.new_password}
              onChange={updateResetForm("new_password")}
            />
            <label htmlFor="reset-admin-password">Your admin password</label>
            <input
              id="reset-admin-password"
              type="password"
              required
              value={resetForm.admin_password}
              onChange={updateResetForm("admin_password")}
            />
            <button className="upload-button auth-submit" type="submit">
              Confirm password reset
            </button>
            <button
              className="secondary-button"
              type="button"
              onClick={() => setResetForm(EMPTY_RESET)}
            >
              Cancel
            </button>
          </form>
        )}

        <h2>Accounts</h2>
        {loading && <p className="muted-note">Loading users...</p>}

        <div className="admin-users">
          {users.map((user) => (
            <div className="admin-user-row" key={user.id}>
              <div>
                <strong>{user.full_name}</strong>
                <span>{user.email}</span>
              </div>
              <select
                aria-label={`Role for ${user.email}`}
                value={user.role}
                onChange={(event) => handleRoleChange(user, event.target.value)}
              >
                {ROLE_OPTIONS.map((role) => (
                  <option key={role} value={role}>
                    {role}
                  </option>
                ))}
              </select>
              <button
                className="secondary-button"
                onClick={() => handleActiveChange(user)}
              >
                {user.is_active ? "Deactivate" : "Activate"}
              </button>
              <button
                className="secondary-button"
                onClick={() =>
                  setResetForm({
                    user_id: user.id,
                    email: user.email,
                    new_password: "",
                    admin_password: ""
                  })
                }
              >
                Reset password
              </button>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
