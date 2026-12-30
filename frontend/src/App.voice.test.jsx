import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import App from "./App";

// Minimal mocks so App can render the chat section without backend.
vi.mock("./api", () => ({
  api: { get: vi.fn(() => Promise.reject(new Error("no"))), post: vi.fn() },
  downloadReport: vi.fn(),
  getApiError: (_e, f) => f,
  generateReport: vi.fn(),
  listReports: vi.fn(() => Promise.resolve({ data: { items: [] } })),
  getReport: vi.fn(),
  deleteReport: vi.fn(),
  downloadCurrentReport: vi.fn(),
  downloadReportFile: vi.fn(),
  listDatasets: vi.fn(() => Promise.resolve({ data: { items: [] } })),
}));

vi.mock("./auth/authContext", () => ({
  canWrite: () => false,
  useAuth: () => ({ user: { id: 1, email: "a@b.com", full_name: "Test", role: "viewer" }, logout: vi.fn() }),
}));

vi.mock("recharts", () => {
  const P = ({ children }) => children;
  return { BarChart: P, Bar: P, XAxis: P, YAxis: P, CartesianGrid: P, Tooltip: P, ResponsiveContainer: P, PieChart: P, Pie: P, Cell: P, LineChart: P, Line: P, ReferenceLine: P };
});

describe("Voice chat UI", () => {
  beforeEach(() => {
    // no speech support by default
    window.SpeechRecognition = undefined;
    window.webkitSpeechRecognition = undefined;
    window.speechSynthesis = undefined;
    window.SpeechSynthesisUtterance = undefined;
  });

  it("shows mic button and typed chat still works", async () => {
    render(<App />);
    expect(await screen.findByLabelText(/Start voice input/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/Ask a question about your data/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Send/i })).toBeInTheDocument();
    expect(screen.getByText(/Voice input unavailable in this browser/i)).toBeInTheDocument();
  });

  it("shows voice settings toggle and privacy note", async () => {
    render(<App />);
    expect(await screen.findByRole("button", { name: /Voice settings/i })).toBeInTheDocument();
    expect(screen.getByText(/Microphone activates only when you press the mic/i)).toBeInTheDocument();
  });
});
