import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";

import App from "./App";
import { DatasetProvider } from "./dataset/DatasetContext";

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  delete: vi.fn(),
  downloadReport: vi.fn(),
  generateReport: vi.fn(),
  listReports: vi.fn(),
  getReport: vi.fn(),
  deleteReport: vi.fn(),
  downloadCurrentReport: vi.fn(),
  downloadReportFile: vi.fn(),
  listDatasets: vi.fn(),
}));

vi.mock("./api", () => ({
  api: {
    get: mocks.get,
    post: mocks.post,
    delete: mocks.delete,
  },
  downloadReport: mocks.downloadReport,
  generateReport: mocks.generateReport,
  listReports: mocks.listReports,
  getReport: mocks.getReport,
  deleteReport: mocks.deleteReport,
  downloadCurrentReport: mocks.downloadCurrentReport,
  downloadReportFile: mocks.downloadReportFile,
  listDatasets: mocks.listDatasets,
  getApiError: (error, fallback) => error?.response?.data?.detail || fallback,
}));

vi.mock("./auth/authContext", () => ({
  canWrite: (user) => ["admin", "analyst"].includes(user?.role),
  useAuth: () => ({
    user: { id: 1, email: "admin@example.com", full_name: "Admin User", role: "admin" },
    logout: vi.fn(),
  }),
}));

vi.mock("recharts", () => {
  const passthrough = ({ children }) => children;
  return {
    Bar: passthrough,
    BarChart: passthrough,
    CartesianGrid: passthrough,
    Cell: passthrough,
    Line: passthrough,
    LineChart: passthrough,
    Pie: passthrough,
    PieChart: passthrough,
    ReferenceLine: passthrough,
    ResponsiveContainer: passthrough,
    Tooltip: passthrough,
    XAxis: passthrough,
    YAxis: passthrough,
  };
});

const datasetItems = [
  { id: 7, filename: "sales.csv" },
  { id: 12, filename: "employees.csv" },
];

const profileResponse = {
  dataset_id: 7,
  filename: "sales.csv",
  profile: {
    row_count: 6,
    column_count: 4,
    numeric_columns: ["Revenue"],
    categorical_columns: ["Product", "Region"],
    date_columns: ["Order Date"],
  },
  suggestions: ["Which Product has the highest Revenue?"],
};

const answerResponse = {
  question: "Which Product generated the highest Revenue?",
  answer: "Laptop leads with 5,500.",
  intent: "group_comparison",
  meta: {
    columns_used: ["Product", "Revenue"],
    calculation: "group by Product sum Revenue",
    record_count: 6,
  },
  table: {
    columns: ["Product", "Revenue"],
    rows: [{ Product: "Laptop", Revenue: 5500 }],
  },
  chart: {
    type: "bar",
    title: "Revenue by Product",
    data: [{ label: "Laptop", value: 5500 }],
  },
  suggestions: ["Compare North and South by Revenue"],
  dataset_id: 7,
  filename: "sales.csv",
  error: null,
};

function renderApp() {
  return render(
    <DatasetProvider>
      <App />
    </DatasetProvider>
  );
}

function getByUrl(url) {
  if (url === "/chatbot/profile") return Promise.resolve({ data: profileResponse });
  if (url === "/insights") return Promise.resolve({ data: { items: [] } });
  if (url === "/reports") return Promise.resolve({ data: { items: [] } });
  return Promise.resolve({ data: { items: [] } });
}

async function askQuestion(text) {
  fireEvent.change(screen.getByLabelText(/Ask a question about your data/i), {
    target: { value: text },
  });
  fireEvent.click(screen.getByRole("button", { name: /^Send$/i }));
}

describe("Phase 20B unified full-page assistant", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.clear();
    mocks.get.mockImplementation(getByUrl);
    mocks.listReports.mockResolvedValue({ data: { items: [] } });
    mocks.listDatasets.mockResolvedValue({ data: { items: datasetItems } });
    mocks.post.mockImplementation((url) => {
      if (url === "/ask") return Promise.resolve({ data: answerResponse });
      return Promise.resolve({ data: { items: [] } });
    });
    window.SpeechRecognition = undefined;
    window.webkitSpeechRecognition = undefined;
    window.speechSynthesis = undefined;
    window.SpeechSynthesisUtterance = undefined;
  });

  it("loads the selected dataset profile, dynamic suggestions, and renders shared response parts", async () => {
    window.localStorage.setItem(
      "insightai_selected_dataset",
      JSON.stringify({ id: 7, filename: "sales.csv", datasetKey: 7 })
    );
    renderApp();

    expect(await screen.findByText(/Analyzing sales.csv/i)).toBeInTheDocument();
    expect(await screen.findByText("Which Product has the highest Revenue?")).toBeInTheDocument();
    expect(screen.getByText(/6 rows · 4 columns/)).toBeInTheDocument();
    expect(mocks.get).toHaveBeenCalledWith("/chatbot/profile", {
      params: { dataset_id: 7 },
    });

    await askQuestion("Which Product generated the highest Revenue?");

    expect(await screen.findByText("Laptop leads with 5,500.")).toBeInTheDocument();
    expect(screen.getByText("Revenue by Product")).toBeInTheDocument();
    expect(screen.getByText("5500")).toBeInTheDocument();
    expect(screen.getByText(/group by Product sum Revenue/i)).toBeInTheDocument();
    expect(mocks.post).toHaveBeenCalledWith(
      "/ask",
      expect.objectContaining({
        question: "Which Product generated the highest Revenue?",
        dataset_id: 7,
      })
    );
  });

  it("shows dataset selector when multiple datasets exist and resets conversation on switch", async () => {
    window.localStorage.setItem(
      "insightai_selected_dataset",
      JSON.stringify({ id: 7, filename: "sales.csv", datasetKey: 7 })
    );
    renderApp();

    const selector = await screen.findByLabelText("Select dataset");
    await askQuestion("Which Product generated the highest Revenue?");
    expect(await screen.findByText("Laptop leads with 5,500.")).toBeInTheDocument();

    mocks.get.mockImplementation((url) => {
      if (url === "/chatbot/profile") {
        return Promise.resolve({
          data: {
            dataset_id: 12,
            filename: "employees.csv",
            profile: {
              row_count: 10,
              column_count: 3,
              numeric_columns: ["Salary"],
              categorical_columns: ["Department"],
              date_columns: [],
            },
            suggestions: ["What is the average of Salary?"],
          },
        });
      }
      return getByUrl(url);
    });

    fireEvent.change(selector, { target: { value: "12" } });

    expect(await screen.findByText("What is the average of Salary?")).toBeInTheDocument();
    expect(screen.queryByText("Laptop leads with 5,500.")).not.toBeInTheDocument();
    expect(mocks.get).toHaveBeenLastCalledWith("/chatbot/profile", {
      params: { dataset_id: 12 },
    });
  });

  it("supports follow-up suggestions, clear conversation, and inline error display", async () => {
    window.localStorage.setItem(
      "insightai_selected_dataset",
      JSON.stringify({ id: 7, filename: "sales.csv", datasetKey: 7 })
    );
    renderApp();
    await screen.findByText("Which Product has the highest Revenue?");

    await askQuestion("Which Product generated the highest Revenue?");
    expect(await screen.findByText("Laptop leads with 5,500.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Compare North and South by Revenue" }));
    expect(screen.getByLabelText(/Ask a question about your data/i).value).toBe(
      "Compare North and South by Revenue"
    );

    mocks.post.mockImplementationOnce(() => Promise.resolve({
      data: { ...answerResponse, error: "Unsupported question for this dataset." },
    }));
    fireEvent.click(screen.getByRole("button", { name: /^Send$/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Unsupported question for this dataset."
    );

    fireEvent.click(screen.getByRole("button", { name: /Clear conversation/i }));
    expect(screen.queryByText("Laptop leads with 5,500.")).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("renders grouped label/value tables with their column headers", async () => {
    window.localStorage.setItem(
      "insightai_selected_dataset",
      JSON.stringify({ id: 7, filename: "sales.csv", datasetKey: 7 })
    );
    mocks.post.mockImplementationOnce(() => Promise.resolve({
      data: {
        ...answerResponse,
        answer: "West leads with 1,200.",
        table: {
          columns: ["Region", "Sales"],
          rows: [{ label: "West", value: 1200 }],
        },
        chart: null,
        suggestions: [],
      },
    }));
    renderApp();
    await screen.findByText("Which Product has the highest Revenue?");

    await askQuestion("Which Region has the highest Sales?");
    expect(await screen.findByText("West leads with 1,200.")).toBeInTheDocument();
    const table = screen.getByRole("table");
    expect(within(table).getByText("Region")).toBeInTheDocument();
    expect(within(table).getByText("Sales")).toBeInTheDocument();
    expect(within(table).getByText("West")).toBeInTheDocument();
    expect(within(table).getByText("1200")).toBeInTheDocument();
  });
});
