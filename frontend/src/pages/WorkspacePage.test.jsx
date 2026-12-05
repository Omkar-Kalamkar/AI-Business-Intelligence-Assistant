import { MemoryRouter, Route, Routes } from "react-router-dom";
import { render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import WorkspacePage from "./WorkspacePage";

const mocks = vi.hoisted(() => ({
  deleteDataset: vi.fn(),
  deleteReport: vi.fn(),
  downloadReportFile: vi.fn(),
  getDataset: vi.fn(),
  listDatasetShares: vi.fn(),
  listDatasets: vi.fn(),
  listReports: vi.fn(),
  listSharedWithMe: vi.fn(),
  listWorkspaceActivity: vi.fn(),
  listWorkspaces: vi.fn(),
  shareDataset: vi.fn(),
  shareReport: vi.fn()
}));

vi.mock("../api", () => ({
  deleteDataset: mocks.deleteDataset,
  deleteReport: mocks.deleteReport,
  downloadReportFile: mocks.downloadReportFile,
  getApiError: (error, fallback) => error?.response?.data?.detail || fallback,
  getDataset: mocks.getDataset,
  listDatasetShares: mocks.listDatasetShares,
  listDatasets: mocks.listDatasets,
  listReports: mocks.listReports,
  listSharedWithMe: mocks.listSharedWithMe,
  listWorkspaceActivity: mocks.listWorkspaceActivity,
  listWorkspaces: mocks.listWorkspaces,
  shareDataset: mocks.shareDataset,
  shareReport: mocks.shareReport
}));

vi.mock("../auth/authContext", () => ({
  canWrite: (user) => ["admin", "analyst"].includes(user?.role),
  useAuth: () => ({
    user: {
      id: 2,
      email: "analyst@example.com",
      full_name: "Analyst User",
      role: "analyst",
      created_at: "2026-01-01T00:00:00+00:00"
    }
  })
}));

const workspace = {
  id: 4,
  name: "Analyst User's Workspace",
  owner_id: 2,
  kind: "personal",
  owner_email: "analyst@example.com",
  created_at: "2026-01-01T00:00:00+00:00"
};

const renderWorkspace = (path = "/workspace") =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/workspace" element={<WorkspacePage />} />
        <Route path="/workspace/:section" element={<WorkspacePage />} />
      </Routes>
    </MemoryRouter>
  );

describe("workspace navigation and resource visibility", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.listWorkspaces.mockResolvedValue({
      data: { items: [workspace] }
    });
    mocks.listSharedWithMe.mockResolvedValue({
      data: { datasets: [], reports: [] }
    });
    mocks.listDatasets.mockResolvedValue({
      data: {
        items: [
          {
            id: 11,
            filename: "sales.csv",
            owner_id: 2,
            owner_email: "analyst@example.com",
            workspace_id: 4,
            record_count: 2,
            created_at: "2026-01-01T00:00:00+00:00"
          }
        ]
      }
    });
    mocks.listReports.mockResolvedValue({
      data: {
        items: [
          {
            id: 7,
            filename: "sales.csv",
            owner_id: 2,
            owner_email: "analyst@example.com",
            workspace_id: 4,
            created_at: "2026-01-02T00:00:00+00:00"
          }
        ]
      }
    });
    mocks.listWorkspaceActivity.mockResolvedValue({
      data: {
        items: [
          {
            id: 1,
            action: "dataset.uploaded",
            resource_type: "dataset",
            resource_id: 11,
            actor_name: "Analyst User",
            metadata: { filename: "sales.csv" },
            created_at: "2026-01-01T00:00:00+00:00"
          }
        ]
      }
    });
    mocks.getDataset.mockResolvedValue({ data: { id: 11, payload: {} } });
    mocks.listDatasetShares.mockResolvedValue({ data: { items: [] } });
  });

  it("renders the workspace navigation and user information", async () => {
    renderWorkspace();

    expect(
      screen.getByRole("heading", { name: "My Workspace" })
    ).toBeInTheDocument();
    expect(screen.getAllByText("analyst@example.com").length).toBeGreaterThan(0);
    expect(
      screen.getByRole("button", { name: "My Datasets" })
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "My Reports" })
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Shared With Me" })
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Activity" })
    ).toBeInTheDocument();

    expect(await screen.findByText("Datasets")).toBeInTheDocument();
  });

  it("shows owned datasets with sharing and delete controls for analysts", async () => {
    renderWorkspace("/workspace/datasets");

    expect(await screen.findByText("sales.csv")).toBeInTheDocument();
    expect(screen.getByText("You")).toBeInTheDocument();
    expect(screen.getByText("Private")).toBeInTheDocument();
    expect(screen.getByTitle("Share dataset")).toBeInTheDocument();
    expect(screen.getByTitle("Delete dataset")).toBeInTheDocument();
  });

  it("hides management controls for read-only shared datasets", async () => {
    mocks.listDatasets.mockResolvedValue({
      data: {
        items: [
          {
            id: 21,
            filename: "shared.csv",
            owner_id: 9,
            owner_email: "owner@example.com",
            workspace_id: 6,
            record_count: 5,
            shared: true,
            permission: "view",
            created_at: "2026-01-01T00:00:00+00:00"
          }
        ]
      }
    });

    renderWorkspace("/workspace/datasets");

    expect(await screen.findByText("shared.csv")).toBeInTheDocument();
    expect(screen.getByText("owner@example.com")).toBeInTheDocument();
    expect(screen.getByText("view")).toBeInTheDocument();
    expect(screen.queryByTitle("Delete dataset")).not.toBeInTheDocument();
    expect(screen.queryByTitle("Share dataset")).not.toBeInTheDocument();
  });

  it("lists resources shared with the current user", async () => {
    mocks.listSharedWithMe.mockResolvedValue({
      data: {
        datasets: [
          {
            id: 31,
            filename: "team-data.csv",
            owner_name: "Team Owner",
            permission: "view",
            record_count: 12
          }
        ],
        reports: [
          {
            id: 41,
            filename: "team-report.csv",
            owner_name: "Team Owner",
            permission: "view",
            shared_at: "2026-01-03T00:00:00+00:00"
          }
        ]
      }
    });

    renderWorkspace("/workspace/shared");

    expect(await screen.findByText("team-data.csv")).toBeInTheDocument();
    expect(screen.getByText(/team-report\.csv/)).toBeInTheDocument();
    expect(screen.getAllByText(/Team Owner/).length).toBeGreaterThan(0);
    expect(screen.getAllByText("view").length).toBeGreaterThan(0);
  });

  it("renders the activity history with human-readable actions", async () => {
    renderWorkspace("/workspace/activity");

    expect(await screen.findByText("Dataset uploaded")).toBeInTheDocument();
    expect(screen.getByText(/sales\.csv/)).toBeInTheDocument();
  });

  it("shows dataset and report counts in the workspace summary", async () => {
    renderWorkspace("/workspace/overview");

    const datasetsCard = (
      await screen.findByText("Datasets")
    ).closest(".workspace-stat-card");
    await waitFor(() => {
      expect(within(datasetsCard).getByText("1")).toBeInTheDocument();
    });
  });
});
