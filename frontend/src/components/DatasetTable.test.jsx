import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import DatasetTable from "./DatasetTable";

const mocks = vi.hoisted(() => ({
  getDatasetTable: vi.fn(),
}));

vi.mock("../api", () => ({
  getApiError: (error, fallback) => error?.response?.data?.detail || fallback,
  getDatasetTable: mocks.getDatasetTable,
}));

const columns = [
  { name: "Ship Date", type: "date", unique_count: 3, missing_count: 0 },
  { name: "Depot", type: "category", unique_count: 2, missing_count: 0 },
  { name: "Units", type: "number", unique_count: 3, missing_count: 1 },
  { name: "Note", type: "text", unique_count: 3, missing_count: 0 },
];

const baseResponse = {
  dataset_id: 5,
  filename: "logistics.csv",
  columns,
  column_count: 4,
  row_count: 3,
  filtered_row_count: 3,
  display_columns: ["Ship Date", "Depot", "Units", "Note"],
  rows: [
    { "Ship Date": "2025-01-01", Depot: "Depot A", Units: 12, Note: "first" },
    { "Ship Date": "2025-01-02", Depot: "Depot B", Units: null, Note: "second" },
    { "Ship Date": "2025-01-03", Depot: "Depot A", Units: 30, Note: "third" },
  ],
  page: 1,
  page_size: 10,
  total_pages: 1,
  missing_values: { "Ship Date": 0, Depot: 0, Units: 1, Note: 0 },
  filter_options: [
    { column: "Ship Date", type: "date", min: "2025-01-01", max: "2025-01-03" },
    { column: "Depot", type: "category", values: ["Depot A", "Depot B"] },
  ],
};

const groupedResponse = {
  ...baseResponse,
  display_columns: ["Depot", "sum_Units"],
  rows: [
    { Depot: "Depot A", sum_Units: 42 },
    { Depot: "Depot B", sum_Units: 0 },
  ],
  total_pages: 1,
};

describe("DatasetTable", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.getDatasetTable.mockResolvedValue({ data: baseResponse });
  });

  it("renders dynamic columns, counts and missing values", async () => {
    render(<DatasetTable datasetId={5} />);

    expect(await screen.findByText("3 rows · 4 columns")).toBeInTheDocument();
    const table = screen.getByRole("table");
    expect(within(table).getByText("Ship Date")).toBeInTheDocument();
    expect(within(table).getByText("Units")).toBeInTheDocument();
    expect(within(table).getByText("Note")).toBeInTheDocument();
    expect(within(table).getByText("12")).toBeInTheDocument();
    expect(within(table).getByText("—")).toBeInTheDocument();
    expect(mocks.getDatasetTable).toHaveBeenCalledWith(5, expect.objectContaining({ page: 1 }));
  });

  it("searches, sorts, paginates and selects columns dynamically", async () => {
    const user = userEvent.setup();
    mocks.getDatasetTable.mockImplementation(async (_id, payload) => ({
      data: { ...baseResponse, total_pages: 3, page: payload.page },
    }));
    render(<DatasetTable datasetId={5} />);
    await screen.findByText("3 rows · 4 columns");

    await user.type(screen.getByLabelText("Search table"), "Depot A");
    await waitFor(() => {
      expect(mocks.getDatasetTable).toHaveBeenCalledWith(
        5,
        expect.objectContaining({ search: "Depot A" })
      );
    });

    await user.selectOptions(screen.getByLabelText("Sort by column"), "Units");
    await user.selectOptions(screen.getByLabelText("Sort direction"), "desc");
    await waitFor(() => {
      expect(mocks.getDatasetTable).toHaveBeenCalledWith(
        5,
        expect.objectContaining({ sort_by: "Units", sort_dir: "desc" })
      );
    });

    await user.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => {
      expect(mocks.getDatasetTable).toHaveBeenCalledWith(
        5,
        expect.objectContaining({ page: 2 })
      );
    });

    await user.click(screen.getByText(/Columns \(4\/4\)/));
    await user.click(screen.getByRole("checkbox", { name: /Note/ }));
    await waitFor(() => {
      expect(mocks.getDatasetTable).toHaveBeenCalledWith(
        5,
        expect.objectContaining({ columns: ["Ship Date", "Depot", "Units"] })
      );
    });
  });

  it("groups, aggregates and applies category filters", async () => {
    const user = userEvent.setup();
    mocks.getDatasetTable.mockImplementation(async (_id, payload) => ({
      data: payload.group_by ? groupedResponse : baseResponse,
    }));

    render(
      <DatasetTable
        datasetId={5}
        filters={{ categories: [{ column: "Depot", values: ["Depot A"] }] }}
      />
    );
    await screen.findByText("3 rows · 4 columns");
    expect(mocks.getDatasetTable).toHaveBeenCalledWith(
      5,
      expect.objectContaining({
        filters: expect.objectContaining({
          categories: [{ column: "Depot", values: ["Depot A"] }],
        }),
      })
    );

    await user.selectOptions(screen.getByLabelText("Group by column"), "Depot");
    await user.selectOptions(screen.getByLabelText("Table aggregation"), "sum");
    await user.selectOptions(screen.getByLabelText("Aggregation value column"), "Units");

    expect(await screen.findByText("sum_Units")).toBeInTheDocument();
    expect(screen.getByText("42")).toBeInTheDocument();
    await waitFor(() => {
      expect(mocks.getDatasetTable).toHaveBeenCalledWith(
        5,
        expect.objectContaining({
          group_by: "Depot",
          aggregation: "sum",
          value_column: "Units",
        })
      );
    });
  });
});
