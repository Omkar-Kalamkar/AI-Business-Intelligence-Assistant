import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";

import FloatingChatbot from "./FloatingChatbot";

const mocks = vi.hoisted(() => ({
  getChatbotProfile: vi.fn(),
  askChatbot: vi.fn(),
  listDatasets: vi.fn(),
  createConversation: vi.fn(),
  getApiError: vi.fn((error, fallback) => error?.response?.data?.detail || fallback),
}));

vi.mock("../api", () => ({
  getChatbotProfile: mocks.getChatbotProfile,
  askChatbot: mocks.askChatbot,
  listDatasets: mocks.listDatasets,
  createConversation: mocks.createConversation,
  getApiError: mocks.getApiError,
}));

vi.mock("../auth/authContext", () => ({
  useAuth: () => ({ user: { id: 1, email: "a@b.com", role: "viewer" } }),
}));

const datasetContext = vi.hoisted(() => ({
  selectedDataset: null,
  setSelectedDataset: vi.fn(),
}));
vi.mock("../dataset/useSelectedDataset", () => ({
  useSelectedDataset: () => ({
    selectedDataset: datasetContext.selectedDataset,
    setSelectedDataset: datasetContext.setSelectedDataset,
  }),
}));

const profileResponse = {
  dataset_id: 7,
  filename: "sales.csv",
  profile: {
    row_count: 6,
    column_count: 4,
    numeric_columns: ["Revenue"],
    categorical_columns: ["Product", "Region"],
    date_columns: ["Order Date"],
    suggestions: [
      "Give me a complete summary of this dataset.",
      "Which Product has the highest Revenue?",
      "Show monthly trends for Revenue.",
    ],
  },
  suggestions: [
    "Give me a complete summary of this dataset.",
    "Which Product has the highest Revenue?",
    "Show monthly trends for Revenue.",
  ],
};

const answerResponse = {
  question: "Which Product generated the highest Revenue?",
  answer: "Laptop leads with 5,500.",
  intent: "group_comparison",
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
};

describe("FloatingChatbot", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    datasetContext.selectedDataset = { id: 7, filename: "sales.csv", datasetKey: 7 };
    datasetContext.setSelectedDataset = vi.fn((next) => {
      datasetContext.selectedDataset = next;
    });
    mocks.getChatbotProfile.mockResolvedValue({ data: profileResponse });
    mocks.askChatbot.mockResolvedValue({ data: answerResponse });
    mocks.listDatasets.mockResolvedValue({ data: { items: [] } });
    mocks.createConversation.mockResolvedValue({ data: { id: 501 } });
    window.SpeechRecognition = undefined;
    window.webkitSpeechRecognition = undefined;
    window.speechSynthesis = undefined;
    window.SpeechSynthesisUtterance = undefined;
  });

  it("opens a compact window with assistant name, dataset and dynamic suggestions", async () => {
    render(<FloatingChatbot />);
    fireEvent.click(screen.getByLabelText(/Open InsightAI Assistant/i));

    expect(await screen.findByText("InsightAI Assistant")).toBeInTheDocument();
    expect(screen.getByText("sales.csv")).toBeInTheDocument();
    expect(await screen.findByText("Which Product has the highest Revenue?")).toBeInTheDocument();
    expect(screen.getByText(/6 rows · 4 columns/i)).toBeInTheDocument();
    expect(mocks.getChatbotProfile).toHaveBeenCalledWith(7);
  });

  it("sends a question through the existing chatbot API and renders results", async () => {
    render(<FloatingChatbot />);
    fireEvent.click(screen.getByLabelText(/Open InsightAI Assistant/i));
    await screen.findByText("Which Product has the highest Revenue?");

    fireEvent.change(screen.getByLabelText(/Ask InsightAI Assistant a question/i), {
      target: { value: "Which Product generated the highest Revenue?" },
    });
    fireEvent.click(screen.getByLabelText(/Send message/i));

    expect(await screen.findByText("Laptop leads with 5,500.")).toBeInTheDocument();
    expect(screen.getByText("Revenue by Product")).toBeInTheDocument();
    expect(screen.getByText("5500")).toBeInTheDocument();
    expect(mocks.askChatbot).toHaveBeenCalledWith({
      question: "Which Product generated the highest Revenue?",
      dataset_id: 7,
      conversation_id: 501,
      history: [],
    });
  });

  it("minimizes, closes and clears the conversation", async () => {
    render(<FloatingChatbot />);
    fireEvent.click(screen.getByLabelText(/Open InsightAI Assistant/i));
    await screen.findByText("InsightAI Assistant");

    fireEvent.click(screen.getByLabelText(/Minimize assistant/i));
    expect(screen.queryByText("InsightAI Assistant")).not.toBeInTheDocument();

    fireEvent.click(screen.getByLabelText(/Open InsightAI Assistant/i));
    expect(screen.getByText("InsightAI Assistant")).toBeInTheDocument();

    fireEvent.click(screen.getByLabelText(/Clear conversation/i));
    fireEvent.click(screen.getByLabelText(/Close assistant/i));
    expect(screen.queryByText("InsightAI Assistant")).not.toBeInTheDocument();
  });

  it("keeps text chat functional when voice APIs are unsupported", async () => {
    render(<FloatingChatbot />);
    fireEvent.click(screen.getByLabelText(/Open InsightAI Assistant/i));
    await screen.findByText("InsightAI Assistant");

    fireEvent.click(screen.getByLabelText(/Start voice input/i));
    expect(await screen.findByRole("alert")).toHaveTextContent(/not supported/i);

    fireEvent.change(screen.getByLabelText(/Ask InsightAI Assistant a question/i), {
      target: { value: "Give me a complete summary of this dataset." },
    });
    fireEvent.click(screen.getByLabelText(/Send message/i));
    await waitFor(() => expect(mocks.askChatbot).toHaveBeenCalledTimes(1));
  });

  it("populates editable input from speech recognition", async () => {
    let recognition;
    class MockRecognition {
      constructor() {
        this.onresult = null;
        this.onstart = null;
        this.onend = null;
        recognition = this;
      }
      start() {
        this.onstart?.();
      }
      stop() {
        this.onend?.();
      }
    }
    window.SpeechRecognition = MockRecognition;

    render(<FloatingChatbot />);
    fireEvent.click(screen.getByLabelText(/Open InsightAI Assistant/i));
    await screen.findByText("InsightAI Assistant");

    fireEvent.click(screen.getByLabelText(/Start voice input/i));
    expect(screen.getByLabelText(/Stop voice input/i)).toBeInTheDocument();
    act(() => {
      recognition.onresult?.({
        resultIndex: 0,
        results: [{ 0: { transcript: "total revenue" }, isFinal: true }],
      });
    });

    const input = screen.getByLabelText(/Ask InsightAI Assistant a question/i);
    expect(input.value).toBe("total revenue");
    fireEvent.change(input, { target: { value: "total Revenue" } });
    expect(input.value).toBe("total Revenue");
  });

  it("resets conversation and profile when the dataset changes", async () => {
    const { rerender } = render(<FloatingChatbot />);
    fireEvent.click(screen.getByLabelText(/Open InsightAI Assistant/i));
    await screen.findByText("Which Product has the highest Revenue?");

    fireEvent.change(screen.getByLabelText(/Ask InsightAI Assistant a question/i), {
      target: { value: "Which Product generated the highest Revenue?" },
    });
    fireEvent.click(screen.getByLabelText(/Send message/i));
    expect(await screen.findByText("Laptop leads with 5,500.")).toBeInTheDocument();

    datasetContext.selectedDataset = { id: 12, filename: "employees.csv" };
    mocks.getChatbotProfile.mockResolvedValue({
      data: {
        dataset_id: 12,
        filename: "employees.csv",
        profile: {
          row_count: 6,
          column_count: 3,
          numeric_columns: ["Salary"],
          categorical_columns: ["Department"],
          date_columns: [],
        },
        suggestions: ["What is the average and total of Salary?"],
      },
    });
    rerender(<FloatingChatbot />);

    expect(await screen.findByText("employees.csv")).toBeInTheDocument();
    expect(screen.queryByText("Laptop leads with 5,500.")).not.toBeInTheDocument();
    expect(screen.getByText("What is the average and total of Salary?")).toBeInTheDocument();
    expect(mocks.getChatbotProfile).toHaveBeenLastCalledWith(12);
  });

  it("shows microphone permission errors without blocking text chat", async () => {
    class DeniedRecognition {
      constructor() {}
      start() {
        this.onerror?.({ error: "not-allowed" });
      }
      stop() {}
    }
    window.SpeechRecognition = DeniedRecognition;

    render(<FloatingChatbot />);
    fireEvent.click(screen.getByLabelText(/Open InsightAI Assistant/i));
    await screen.findByText("InsightAI Assistant");
    fireEvent.click(screen.getByLabelText(/Start voice input/i));

    expect(await screen.findByRole("alert")).toHaveTextContent(/permission was denied/i);
    fireEvent.change(screen.getByLabelText(/Ask InsightAI Assistant a question/i), {
      target: { value: "summarize this dataset" },
    });
    fireEvent.click(screen.getByLabelText(/Send message/i));
    await waitFor(() => expect(mocks.askChatbot).toHaveBeenCalledTimes(1));
  });

  it("supports speech output controls when speech synthesis is available", async () => {
    const utterance = { onend: null, onerror: null };
    const speak = vi.fn();
    const cancel = vi.fn();
    window.speechSynthesis = { speak, cancel, speaking: false, paused: false };
    window.SpeechSynthesisUtterance = class {
      constructor(text) {
        this.text = text;
        return utterance;
      }
    };

    render(<FloatingChatbot />);
    fireEvent.click(screen.getByLabelText(/Open InsightAI Assistant/i));
    await screen.findByText("Which Product has the highest Revenue?");

    fireEvent.change(screen.getByLabelText(/Ask InsightAI Assistant a question/i), {
      target: { value: "Which Product generated the highest Revenue?" },
    });
    fireEvent.click(screen.getByLabelText(/Send message/i));
    const speaker = await screen.findByLabelText(/Read response aloud/i);
    fireEvent.click(speaker);
    expect(speak).toHaveBeenCalled();
    expect(cancel).toHaveBeenCalled();
  });

  it("expands and collapses the mini assistant window", async () => {
    render(<FloatingChatbot />);
    fireEvent.click(screen.getByLabelText(/Open InsightAI Assistant/i));
    await screen.findByText("InsightAI Assistant");

    const expand = screen.getByLabelText(/Expand assistant/i);
    fireEvent.click(expand);

    const collapse = screen.getByLabelText(/Collapse assistant/i);
    expect(collapse.closest(".floating-chatbot-window")).toHaveClass("is-expanded");

    fireEvent.click(collapse);
    expect(screen.getByLabelText(/Expand assistant/i).closest(".floating-chatbot-window"))
      .not.toHaveClass("is-expanded");
  });

  it("switches datasets through the shared selector and scopes subsequent questions", async () => {
    mocks.createConversation.mockResolvedValue({ data: { id: 777 } });
    mocks.listDatasets.mockResolvedValue({
      data: { items: [{ id: 7, filename: "sales.csv" }, { id: 12, filename: "employees.csv" }] },
    });
    mocks.getChatbotProfile.mockResolvedValue({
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

    const { rerender } = render(<FloatingChatbot />);
    fireEvent.click(screen.getByLabelText(/Open InsightAI Assistant/i));
    const selector = await screen.findByLabelText("Select dataset");
    expect(mocks.listDatasets).toHaveBeenCalled();

    fireEvent.change(selector, { target: { value: "12" } });
    expect(datasetContext.setSelectedDataset).toHaveBeenCalledWith({
      id: 12,
      filename: "employees.csv",
      datasetKey: 12,
    });
    rerender(<FloatingChatbot />);

    expect(await screen.findByText("What is the average of Salary?")).toBeInTheDocument();
    expect(mocks.getChatbotProfile).toHaveBeenLastCalledWith(12);
    expect(screen.queryByText("Laptop leads with 5,500.")).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Ask InsightAI Assistant a question/i), {
      target: { value: "What is the average of Salary?" },
    });
    fireEvent.click(screen.getByLabelText(/Send message/i));
    await waitFor(() => expect(mocks.askChatbot).toHaveBeenCalledWith({
      question: "What is the average of Salary?",
      dataset_id: 12,
      conversation_id: 777,
      history: [],
    }));
  });
});
