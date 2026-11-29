import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import AdminUsersPage from "./AdminUsersPage";

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  patch: vi.fn()
}));

vi.mock("../api", () => ({
  api: {
    get: mocks.get,
    post: mocks.post,
    patch: mocks.patch
  },
  getApiError: (error, fallback) => error?.response?.data?.detail || fallback
}));

describe("admin user management", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.get.mockResolvedValue({
      data: {
        items: [
          {
            id: 1,
            email: "viewer@example.com",
            full_name: "Viewer User",
            role: "viewer",
            is_active: true
          }
        ]
      }
    });
    mocks.post.mockResolvedValue({ data: { message: "created" } });
    mocks.patch.mockResolvedValue({ data: { message: "updated" } });
  });

  it("creates a user with an authorized role selection", async () => {
    const ui = userEvent.setup();
    render(<AdminUsersPage />);

    await screen.findByText("viewer@example.com");
    await ui.type(screen.getByLabelText("Full name"), "Analyst User");
    await ui.type(screen.getByLabelText("Email"), "analyst@example.com");
    await ui.type(screen.getByLabelText("Password"), "StrongPass123!");
    await ui.selectOptions(screen.getByLabelText("Role"), "analyst");
    await ui.click(screen.getByRole("button", { name: /create user/i }));

    await waitFor(() => {
      expect(mocks.post).toHaveBeenCalledWith("/admin/users", {
        email: "analyst@example.com",
        full_name: "Analyst User",
        password: "StrongPass123!",
        role: "analyst"
      });
    });
  });

  it("promotes a viewer and toggles account access", async () => {
    const ui = userEvent.setup();
    render(<AdminUsersPage />);

    await screen.findByText("viewer@example.com");
    await ui.selectOptions(
      screen.getByLabelText("Role for viewer@example.com"),
      "analyst"
    );
    await waitFor(() => {
      expect(mocks.patch).toHaveBeenCalledWith("/admin/users/1", {
        role: "analyst"
      });
    });

    await ui.click(screen.getByRole("button", { name: /deactivate/i }));
    await waitFor(() => {
      expect(mocks.patch).toHaveBeenCalledWith("/admin/users/1", {
        is_active: false
      });
    });
  });

  it("performs confirmed administrator-assisted password recovery", async () => {
    const ui = userEvent.setup();
    render(<AdminUsersPage />);

    await screen.findByText("viewer@example.com");
    await ui.click(screen.getByRole("button", { name: /reset password/i }));
    await ui.type(
      screen.getByLabelText("New password"),
      "RecoveryPass123!"
    );
    await ui.type(screen.getByLabelText("Your admin password"), "StrongPass123!");
    await ui.click(
      screen.getByRole("button", { name: /confirm password reset/i })
    );

    await waitFor(() => {
      expect(mocks.post).toHaveBeenCalledWith(
        "/admin/users/1/reset-password",
        {
          new_password: "RecoveryPass123!",
          admin_password: "StrongPass123!",
          confirm_reset: true
        }
      );
    });
  });

  it("shows the server error for an unauthorized request", async () => {
    mocks.get.mockRejectedValue({
      response: { data: { detail: "Your role does not allow this action." } }
    });
    render(<AdminUsersPage />);

    expect(
      await screen.findByRole("alert")
    ).toHaveTextContent("Your role does not allow this action.");
  });
});
