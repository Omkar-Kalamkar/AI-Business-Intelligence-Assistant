
import { useCallback, useEffect, useRef, useState } from "react";

import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  PieChart,
  Pie,
  Cell
} from "recharts";

import {
  LayoutDashboard,
  TrendingUp,
  ShoppingCart,
  DollarSign,
  FileBarChart,
  Users,
  Upload,
  Database,
  Share2,
  BrainCircuit,
  Send,
  MessageCircle,
  Lightbulb,
  History,
  Bell,
  Menu,
  X,
  Mic,
  MicOff,
  Square,
  Volume2,
  Pause,
  Play,
  Trash2
} from "lucide-react";

import { api, downloadReport, getApiError, listDatasets } from "./api";
import { canWrite as canWriteRole, useAuth } from "./auth/authContext";
import { useSelectedDataset } from "./dataset/useSelectedDataset";
import { money } from "./format";
import DatasetSelector from "./components/chat/DatasetSelector";
import { ChatChart, ChatFollowups, ChatMeta, ChatTable } from "./components/chat/ChatResponseParts";
import BusinessInsights from "./components/BusinessInsights";
import HistoryPanel from "./components/HistoryPanel";
import ReportsPanel from "./components/ReportsPanel";
import {
  createSpeechRecognizer,
  isSpeechRecognitionSupported
} from "./voice/speechRecognition";
import {
  createSpeaker,
  getVoicesSafe,
  isSpeechSynthesisSupported,
  waitForVoices
} from "./voice/speechSynthesis";

import "./App.css";

const COLORS = [
  "#6366f1",
  "#06b6d4",
  "#f59e0b",
  "#10b981",
  "#ec4899"
];

const DEFAULT_CHAT_SUGGESTIONS = [
  "Which product generated the highest sales?",
  "What is the total profit?",
  "Summarize the key trends in this dataset."
];

function App() {
  const auth = useAuth();
  const { selectedDataset, setSelectedDataset } = useSelectedDataset() || {};
  const canWriteAction = auth?.user ? canWriteRole(auth.user) : false;

  const handleLogout = async () => {
    if (auth?.logout) await auth.logout();
    window.location.assign("/login");
  };

  // Dashboard states
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const fileInput = useRef(null);
  const uploadRequest = useRef(false);
  const insightsRequest = useRef(false);
  const chatRequest = useRef(false);
  const compareRequest = useRef(false);
  const chatEndRef = useRef(null);

  const [insights, setInsights] = useState(null);
  const [insightsLoading, setInsightsLoading] = useState(false);
  const [insightsError, setInsightsError] = useState("");
  const [reportLoading, setReportLoading] = useState(false);
  const [reportError, setReportError] = useState("");
  const [activeNav, setActiveNav] = useState("dashboard");
  const [sidebarOpen, setSidebarOpen] = useState(false);

  // Chatbot states
  const [question, setQuestion] = useState("");
  const [chatHistory, setChatHistory] = useState([]);
  const [chatLoading, setChatLoading] = useState(false);
  const [chatError, setChatError] = useState("");
  const [chatProfile, setChatProfile] = useState(null);
  const [chatSuggestions, setChatSuggestions] = useState(DEFAULT_CHAT_SUGGESTIONS);
  const [conversationId, setConversationId] = useState(null);
  const previousDatasetRef = useRef(selectedDataset?.id ?? null);

  // Voice states
  const [isListening, setIsListening] = useState(false);
  const [voiceStatus, setVoiceStatus] = useState("idle");
  const [voiceError, setVoiceError] = useState("");
  const [interimTranscript, setInterimTranscript] = useState("");
  const [speechSupported] = useState(() => isSpeechRecognitionSupported());
  const [ttsSupported] = useState(() => isSpeechSynthesisSupported());
  const [voices, setVoices] = useState([]);
  const [selectedVoiceURI, setSelectedVoiceURI] = useState("");
  const [speechRate, setSpeechRate] = useState(1);
  const [autoSpeak, setAutoSpeak] = useState(false);
  const [speakingIndex, setSpeakingIndex] = useState(null);
  const [speechPaused, setSpeechPaused] = useState(false);
  const [voiceSettingsOpen, setVoiceSettingsOpen] = useState(false);
  const recognitionRef = useRef(null);
  const speakerRef = useRef(null);
  const questionBeforeVoiceRef = useRef("");
  const lastSpokenIndexRef = useRef(-1);

  // Dataset comparison states
  const [dimension, setDimension] = useState("product");
  const [item1, setItem1] = useState("Mobile");
  const [item2, setItem2] = useState("Laptop");
  const [comparison, setComparison] = useState(null);
  const [compareLoading, setCompareLoading] = useState(false);
  const [compareError, setCompareError] = useState("");

  useEffect(() => {
    if (typeof chatEndRef.current?.scrollIntoView === "function") {
      chatEndRef.current.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }, [chatHistory, chatLoading]);

  useEffect(() => {
    let active = true;
    const options = selectedDataset?.id
      ? { params: { dataset_id: selectedDataset.id } }
      : {};
    api.get("/chatbot/profile", options)
      .then((response) => {
        if (!active) return;
        const profile = response?.data?.profile || null;
        const suggestions = response?.data?.suggestions;
        setChatProfile(profile);
        setChatSuggestions(
          Array.isArray(suggestions) && suggestions.length
            ? suggestions
            : DEFAULT_CHAT_SUGGESTIONS
        );
      })
      .catch(() => {
        if (!active) return;
        setChatProfile(null);
        setChatSuggestions(DEFAULT_CHAT_SUGGESTIONS);
      });
    return () => {
      active = false;
    };
  }, [selectedDataset?.id]);

  useEffect(() => {
    const currentId = selectedDataset?.id ?? null;
    if (previousDatasetRef.current === currentId) return;
    previousDatasetRef.current = currentId;
    setChatHistory([]);
    setQuestion("");
    setChatError("");
    setConversationId(null);
  }, [selectedDataset?.id]);

  useEffect(() => {
    speakerRef.current = createSpeaker();
    return () => {
      try {
        recognitionRef.current?.stop?.();
      } catch {
        // ignore
      }
      speakerRef.current?.stop?.();
    };
  }, []);

  useEffect(() => {
    if (!ttsSupported) return undefined;
    let mounted = true;
    const load = async () => {
      const list = await waitForVoices();
      if (!mounted) return;
      setVoices(list);
      if (!selectedVoiceURI && list.length) {
        const def = list.find((v) => v.default) || list[0];
        setSelectedVoiceURI(def.voiceURI);
      }
    };
    load();
    const handler = () => {
      const list = getVoicesSafe();
      setVoices(list);
      if (!selectedVoiceURI && list.length) {
        const def = list.find((v) => v.default) || list[0];
        setSelectedVoiceURI(def.voiceURI);
      }
    };
    window.speechSynthesis?.addEventListener?.("voiceschanged", handler);
    return () => {
      mounted = false;
      window.speechSynthesis?.removeEventListener?.("voiceschanged", handler);
    };
  }, [ttsSupported, selectedVoiceURI]);

  const stopSpeaking = useCallback(() => {
    speakerRef.current?.stop?.();
    setSpeakingIndex(null);
    setSpeechPaused(false);
  }, []);

  function clearConversation() {
    setChatHistory([]);
    setQuestion("");
    setChatError("");
    stopSpeaking();
  }

  function startNewChat() {
    setConversationId(null);
    clearConversation();
  }

  const speakText = useCallback((text, index) => {
    if (!speakerRef.current?.supported) {
      setVoiceError("Text-to-speech is not supported in this browser.");
      return;
    }
    const content = String(text || "").trim();
    if (!content) return;
    setVoiceError("");
    setSpeakingIndex(index);
    setSpeechPaused(false);
    speakerRef.current.speak(content, {
      voiceURI: selectedVoiceURI,
      rate: speechRate,
      onStart: () => {
        setSpeakingIndex(index);
        setSpeechPaused(false);
      },
      onEnd: () => {
        setSpeakingIndex((cur) => (cur === index ? null : cur));
        setSpeechPaused(false);
      },
      onError: (msg) => {
        setVoiceError(msg);
        setSpeakingIndex((cur) => (cur === index ? null : cur));
        setSpeechPaused(false);
      },
    });
  }, [selectedVoiceURI, speechRate]);

  useEffect(() => {
    if (!autoSpeak) return;
    if (chatLoading) return;
    if (!chatHistory.length) return;
    const lastIndex = chatHistory.length - 1;
    const last = chatHistory[lastIndex];
    if (!last?.answer) return;
    if (lastSpokenIndexRef.current === lastIndex) return;
    // Skip auto-speaking error-looking assistant messages? keep simple: speak any assistant answer.
    lastSpokenIndexRef.current = lastIndex;
    speakText(last.answer, lastIndex);
  }, [chatHistory, chatLoading, autoSpeak, speakText]);

  const scrollToSection = (id, navKey) => {
    setActiveNav(navKey);
    setSidebarOpen(false);

    if (id === "top") {
      window.scrollTo({ top: 0, behavior: "smooth" });
      return;
    }

    document
      .getElementById(id)
      ?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  const fetchInsights = useCallback(async () => {
    if (insightsRequest.current) return;

    insightsRequest.current = true;
    setInsightsLoading(true);
    setInsightsError("");

    try {
      const path = canWriteAction ? "/insights" : "/insights?save=false";
      const response = await api.get(path);
      setInsights(response.data);
    } catch (err) {
      setInsightsError(
        getApiError(err, "Unable to generate business insights.")
      );
    } finally {
      insightsRequest.current = false;
      setInsightsLoading(false);
    }
  }, [canWriteAction]);

  // Upload dataset
  const handleUpload = async (event) => {
    const file = event.target.files[0];

    if (!file || uploadRequest.current) return;

    uploadRequest.current = true;
    setLoading(true);
    setError("");
    setInsightsError("");
    setReportError("");

    const formData = new FormData();
    formData.append("file", file);

    try {
      const response = await api.post(
        "/upload",
        formData
      );

      setData(response.data);

      if (setSelectedDataset) {
        const datasetKey = response.data.dataset_id || response.data.filename;
        setSelectedDataset({
          id: null,
          filename: response.data.filename,
          datasetKey,
        });
        if (typeof listDatasets === "function") {
          listDatasets()
            .then((res) => {
              const match = (res?.data?.items || []).find(
                (item) => item.filename === response.data.filename
              );
              if (match) {
                setSelectedDataset({
                  id: match.id,
                  filename: match.filename,
                  datasetKey,
                });
              }
            })
            .catch(() => {});
        }
      }

      // Reset chatbot and comparison after uploading new data
      setChatHistory([]);
      setQuestion("");
      setComparison(null);
      setInsights(null);

      await fetchInsights();

    } catch (err) {
      setError(getApiError(err, "Unable to upload dataset."));

    } finally {
      uploadRequest.current = false;
      setLoading(false);
      event.target.value = "";
    }
  };

  const stopListening = useCallback(() => {
    const recognition = recognitionRef.current;
    if (recognition) {
      try {
        recognition.stop();
      } catch {
        // ignore
      }
    }
  }, []);

  const startListening = useCallback(() => {
    setVoiceError("");
    if (!speechSupported) {
      setVoiceError("Speech recognition is not supported in this browser. Please type your question.");
      return;
    }
    if (chatLoading) return;
    if (isListening) {
      stopListening();
      return;
    }

    // Stop any speaking to avoid feedback/confusion.
    stopSpeaking();

    const recognition = createSpeechRecognizer({
      lang: "en-IN",
      interimResults: true,
      continuous: false,
      onStart: () => {
        questionBeforeVoiceRef.current = question;
        setInterimTranscript("");
        setIsListening(true);
        setVoiceStatus("listening");
      },
      onResult: ({ transcript, isFinal }) => {
        setInterimTranscript(transcript);
        if (transcript) {
          const base = questionBeforeVoiceRef.current;
          const joined = base ? `${base} ${transcript}`.trim() : transcript;
          setQuestion(joined);
        }
        if (isFinal) {
          setVoiceStatus("processing");
        }
      },
      onError: (msg) => {
        setVoiceError(msg);
        setIsListening(false);
        setVoiceStatus("idle");
        setInterimTranscript("");
        recognitionRef.current = null;
      },
      onEnd: () => {
        setIsListening(false);
        setVoiceStatus("idle");
        setInterimTranscript("");
        recognitionRef.current = null;
      },
    });

    if (!recognition) {
      setVoiceError("Speech recognition is not available in this browser.");
      return;
    }

    recognitionRef.current = recognition;
    try {
      recognition.start();
      // status set by onstart; but set a hint in case of delay
      setVoiceStatus("starting");
    } catch {
      recognitionRef.current = null;
      setIsListening(false);
      setVoiceStatus("idle");
      setVoiceError("Unable to start microphone. Please check browser permissions.");
    }
  }, [speechSupported, chatLoading, isListening, stopListening, stopSpeaking, question]);

  // Chatbot API connection
  const handleAsk = async () => {
    if (isListening) stopListening();
    const userQuestion = question.trim();

    if (!userQuestion || chatLoading || chatRequest.current) return;

    if (!data && !selectedDataset?.id) {
      setError("Please upload or select a dataset first.");
      return;
    }

    setError("");
    setChatError("");
    chatRequest.current = true;
    setChatLoading(true);
    setQuestion("");

    try {
      const response = await api.post(
        "/ask",
        {
          question: userQuestion,
          dataset_id: selectedDataset?.id || null,
          conversation_id: conversationId,
          history: chatHistory.slice(-8).flatMap((c) => ([
            { role: "user", content: c.question },
            { role: "assistant", content: c.answer }
          ]))
        }
      );
      const payload = response.data || {};
      if (payload.conversation_id) setConversationId(payload.conversation_id);

      setChatHistory((prev) => [
        ...prev,
        {
          question: userQuestion,
          answer: payload.answer || "No answer was returned.",
          meta: payload.meta || payload.explanation || null,
          table: payload.table || null,
          chart: payload.chart || null,
          suggestions: payload.suggestions || [],
          intent: payload.intent || null,
          error: payload.error || null
        }
      ]);
      if (payload.suggestions?.length) setChatSuggestions(payload.suggestions);
      if (payload.error) setChatError(payload.error);

    } catch (err) {
      const message = getApiError(err, "Unable to get an answer.");

      setChatHistory((prev) => [
        ...prev,
        {
          question: userQuestion,
          answer: message,
          error: message
        }
      ]);
      setChatError(message);

    } finally {
      chatRequest.current = false;
      setChatLoading(false);
    }
  };

  // Compare two products or regions
  const handleCompare = async () => {
    if (compareLoading || compareRequest.current) return;

    if (!data) {
      setCompareError("Please upload a dataset first.");
      return;
    }

    const left = item1.trim();
    const right = item2.trim();

    if (!left || !right) {
      setCompareError("Please enter both items to compare.");
      return;
    }

    if (left.toLowerCase() === right.toLowerCase()) {
      setCompareError("Please select two different items.");
      return;
    }

    compareRequest.current = true;
    setCompareLoading(true);
    setCompareError("");
    setComparison(null);

    try {
      const response = await api.post(
        "/compare",
        {
          dimension: dimension,
          item1: left,
          item2: right
        }
      );

      setComparison(response.data);
    } catch (err) {
      setCompareError(
        getApiError(err, "Unable to compare the selected items.")
      );
    } finally {
      compareRequest.current = false;
      setCompareLoading(false);
    }
  };

  const handleDownloadReport = async () => {
    if (!data || reportLoading) return;

    setReportLoading(true);
    setReportError("");

    try {
      await downloadReport(insights?.insight_id);
    } catch (err) {
      setReportError(
        getApiError(err, "Unable to download the PDF report.")
      );
    } finally {
      setReportLoading(false);
    }
  };

  // Dashboard data
  const summary = data?.analysis?.summary;

  const recommendations =
    data?.analysis?.recommendations || [];

  const productData =
    data?.analysis?.product_data || [];

  const regionData =
    data?.analysis?.region_data || [];

  
// Dataset preview
  const previewData = data?.preview || [];

  const previewColumns =
    previewData.length > 0
      ? Object.keys(previewData[0])
      : [];

  const alertCount = insights?.kpi_alerts?.alerts?.length || 0;

  return (
    <div className="dashboard">
      <button
        type="button"
        className="mobile-sidebar-toggle"
        aria-label={sidebarOpen ? "Close navigation menu" : "Open navigation menu"}
        aria-expanded={sidebarOpen}
        aria-controls="app-sidebar"
        onClick={() => setSidebarOpen((open) => !open)}
      >
        {sidebarOpen ? <X size={20} /> : <Menu size={20} />}
        <span>Menu</span>
      </button>

      {sidebarOpen && (
        <button
          type="button"
          className="sidebar-overlay"
          aria-label="Close navigation menu"
          onClick={() => setSidebarOpen(false)}
        />
      )}

      {/* SIDEBAR */}
      <aside id="app-sidebar" className={`sidebar ${sidebarOpen ? "is-open" : ""}`}>
        <div className="sidebar-brand">
          <span className="sidebar-brand-icon">
            <BrainCircuit size={22} />
          </span>
          <div>
            <h2>InsightAI</h2>
            <p>Business Intelligence</p>
          </div>
        </div>

        <nav className="sidebar-nav" aria-label="Main navigation">
          <span className="nav-section-label">Workspace</span>
          <button
            type="button"
            className={`nav-item ${activeNav === "dashboard" ? "active" : ""}`}
            onClick={() => scrollToSection("top", "dashboard")}
          >
            <LayoutDashboard size={18} />
            <span>Dashboard</span>
          </button>

          <a className="nav-item nav-link" href="/workspace" onClick={() => setSidebarOpen(false)}>
            <LayoutDashboard size={18} />
            <span>My Workspace</span>
          </a>

          <a className="nav-item nav-link" href="/workspace/datasets" onClick={() => setSidebarOpen(false)}>
            <Database size={18} />
            <span>My Datasets</span>
          </a>

          <a className="nav-item nav-link" href="/workspace/reports" onClick={() => setSidebarOpen(false)}>
            <FileBarChart size={18} />
            <span>My Reports</span>
          </a>

          <a className="nav-item nav-link" href="/workspace/shared" onClick={() => setSidebarOpen(false)}>
            <Share2 size={18} />
            <span>Shared With Me</span>
          </a>

          <a className="nav-item nav-link" href="/dashboards" onClick={() => setSidebarOpen(false)}>
            <LayoutDashboard size={18} />
            <span>Dashboards</span>
          </a>

          <span className="nav-section-label">Analytics</span>
          <button
            type="button"
            className={`nav-item ${activeNav === "insights" ? "active" : ""}`}
            onClick={() => scrollToSection("business-insights", "insights")}
          >
            <Lightbulb size={18} />
            <span>Business Insights</span>
          </button>

          <a className="nav-item nav-link" href="/ai-insights" onClick={() => setSidebarOpen(false)}>
            <BrainCircuit size={18} />
            <span>AI Insights</span>
          </a>

          <button
            type="button"
            className={`nav-item ${activeNav === "history" ? "active" : ""}`}
            onClick={() => scrollToSection("insight-history", "history")}
          >
            <History size={18} />
            <span>Insight History</span>
          </button>

          <button
            type="button"
            className={`nav-item ${activeNav === "analytics" ? "active" : ""}`}
            onClick={() => scrollToSection("analytics-overview", "analytics")}
          >
            <TrendingUp size={18} />
            <span>Analytics</span>
          </button>

          <button
            type="button"
            className={`nav-item ${activeNav === "reports" ? "active" : ""}`}
            onClick={() => scrollToSection("reports", "reports")}
          >
            <FileBarChart size={18} />
            <span>Reports</span>
          </button>

          {canWriteAction && (
            <button
              type="button"
              className="nav-item"
              onClick={() => {
                setSidebarOpen(false);
                fileInput.current?.click();
              }}
            >
              <Upload size={18} />
              <span>Upload Data</span>
            </button>
          )}

          {auth?.user?.role === "admin" && (
            <>
              <span className="nav-section-label">Administration</span>
              <a className="nav-item nav-link" href="/admin/users" onClick={() => setSidebarOpen(false)}>
                <Users size={18} />
                <span>Manage Users</span>
              </a>
            </>
          )}
        </nav>

        <div className="sidebar-footer">
          {auth?.user ? (
            <>
              <div className="sidebar-user">
                <span className="sidebar-user-name">{auth.user.full_name || "User"}</span>
                <span className="sidebar-email">{auth.user.email}</span>
              </div>
              <div className="sidebar-footer-row">
                <span className="role-badge">{auth.user.role}</span>
                <a className="sidebar-profile-link" href="/profile" onClick={() => setSidebarOpen(false)}>Profile</a>
              </div>
            </>
          ) : (
            <span className="sidebar-email">AI Business Intelligence</span>
          )}
        </div>
      </aside>

      {/* MAIN CONTENT */}
      <main className="main-content">

        {/* NAVBAR */}
        <header className="navbar">
          <div className="navbar-title">
            <p className="eyebrow">InsightAI Platform</p>
            <h1>Business Dashboard</h1>
            <p className="navbar-subtitle">
              Monitor performance, detect anomalies, and turn data into decisions.
            </p>
            {data && (
              <p className="dataset-pill" title={data.filename}>
                <Database size={14} />
                <span>Dataset: {data.filename}</span>
              </p>
            )}
          </div>

          <div className="navbar-actions">
            <input
              type="file"
              accept=".csv,.xlsx,.xls"
              ref={fileInput}
              onChange={handleUpload}
              hidden
              aria-label="Upload dataset file"
            />

            {alertCount > 0 && (
              <button
                type="button"
                className="alert-bell"
                aria-label={`${alertCount} KPI alert${alertCount === 1 ? "" : "s"}. Open alerts.`}
                title={`${alertCount} KPI alert(s) - click to review`}
                onClick={() => scrollToSection("kpi-alerts", "insights")}
              >
                <Bell size={20} />
                <span className="alert-bell-count" aria-hidden="true">
                  {alertCount}
                </span>
              </button>
            )}

            {canWriteAction && (
              <button
                type="button"
                className="upload-button"
                onClick={() => fileInput.current?.click()}
                disabled={loading}
              >
                <Upload size={18} />
                {loading ? "Analyzing..." : "Upload Dataset"}
              </button>
            )}

            {auth?.user && (
              <div className="user-chip">
                <div className="user-chip-meta">
                  <span className="user-chip-name">{auth.user.full_name || auth.user.email}</span>
                  <span className="role-badge" title={`Role: ${String(auth.user.role || "").toUpperCase()}`}>
                    {String(auth.user.role || "").toUpperCase()}
                  </span>
                </div>
                <button type="button" className="secondary-button" onClick={handleLogout}>
                  Log out
                </button>
              </div>
            )}
          </div>
        </header>

        {(error || insightsError || reportError) && (
          <div className="status-banner status-banner-error" role="alert">
            {[error, insightsError, reportError].filter(Boolean).map((message, index) => (
              <p key={index}>{message}</p>
            ))}
          </div>
        )}

        {loading && (
          <div className="status-banner status-banner-info" role="status" aria-live="polite">
            <span className="spinner" aria-hidden="true" />
            <span>Uploading and analyzing your dataset...</span>
          </div>
        )}

        {!data && !loading && (
          <div className="chart-card empty-state-card">
            <div className="empty-state-icon">
              <Upload size={28} />
            </div>
            <h3>Welcome to InsightAI</h3>
            <p className="muted-note">
              Upload a CSV or Excel dataset to generate your business analytics dashboard,
              KPIs, comparisons, and AI-powered recommendations.
            </p>
            {canWriteAction && (
              <button
                type="button"
                className="upload-button"
                onClick={() => fileInput.current?.click()}
              >
                <Upload size={18} />
                Upload your first dataset
              </button>
            )}
          </div>
        )}

        {/* DASHBOARD */}
        {summary && (
          <>
            {/* KPI CARDS */}
            <section id="analytics-overview" className="stats-grid" aria-label="Key performance indicators">

              <Stat
                title="Total Revenue"
                value={money(summary.total_sales)}
                icon={<DollarSign />}
              />

              <Stat
                title="Total Profit"
                value={money(summary.total_profit)}
                icon={<TrendingUp />}
              />

              <Stat
                title="Total Orders"
                value={summary.total_records}
                icon={<ShoppingCart />}
              />

              <Stat
                title="Total Quantity"
                value={summary.total_quantity}
                icon={<Users />}
              />

            </section>

            {/* CHARTS */}
            <section className="charts-grid">

              {/* PRODUCT SALES CHART */}
              <div className="chart-card">

                <h3>Sales by Product</h3>

                {productData.length > 0 ? (
                  <ResponsiveContainer
                    width="100%"
                    height={300}
                  >
                    <BarChart data={productData}>
                      <CartesianGrid strokeDasharray="3 3" />

                      <XAxis dataKey="name" />
                      <YAxis />

                      <Tooltip
                        formatter={(value) => money(value)}
                      />

                      <Bar
                        dataKey="sales"
                        fill="#6366f1"
                        radius={[6, 6, 0, 0]}
                      />
                    </BarChart>
                  </ResponsiveContainer>
                ) : (
                  <p>No product information available.</p>
                )}

              </div>

              {/* REGION SALES CHART */}
              <div className="chart-card">

                <h3>Sales by Region</h3>

                {regionData.length > 0 ? (
                  <ResponsiveContainer
                    width="100%"
                    height={300}
                  >
                    <PieChart>
                      <Pie
                        data={regionData}
                        dataKey="value"
                        nameKey="name"
                        outerRadius={100}
                        label
                      >
                        {regionData.map((entry, index) => (
                          <Cell
                            key={entry.name}
                            fill={COLORS[index % COLORS.length]}
                          />
                        ))}
                      </Pie>

                      <Tooltip
                        formatter={(value) => money(value)}
                      />
                    </PieChart>
                  </ResponsiveContainer>
                ) : (
                  <p>No region information available.</p>
                )}

              </div>

            </section>

            {/* BUSINESS INSIGHTS */}
            <section className="chart-card insights-card">

              <h3>Business Insights</h3>

              <p>
                Total Records: {summary.total_records}
              </p>

              <p>
                Missing Values: {summary.missing_values}
              </p>

              <p>
                Duplicate Records: {summary.duplicate_records}
              </p>

              {(data.analysis.insights || []).map(
                (insight, index) => (
                  <p key={index}>
                    • {insight}
                  </p>
                )
              )}

            </section>

            {/* AI BUSINESS RECOMMENDATIONS */}
            <section className="recommendations-container">

              <h2>AI Business Recommendations</h2>

              {recommendations.length > 0 ? (
                <ul>
                  {recommendations.map((item, index) => (
                    <li key={index}>
                      {item}
                    </li>
                  ))}
                </ul>
              ) : (
                <p>No recommendations available.</p>
              )}

            </section>

            {/* ADVANCED BUSINESS INSIGHTS */}
            {insightsLoading && (
              <div className="status-banner status-banner-info" role="status" aria-live="polite">
                <span className="spinner" aria-hidden="true" />
                <span>Detecting anomalies and generating insights...</span>
              </div>
            )}

            {!insightsLoading && !insights && (
              <div className="chart-card">
                <p className="muted-note">
                  Advanced insights are not available for this dataset yet.
                </p>
              </div>
            )}

            <BusinessInsights
              insights={insights}
              onRefresh={fetchInsights}
              refreshing={insightsLoading}
              showRefresh={canWriteAction}
              onDownloadReport={handleDownloadReport}
              reportLoading={reportLoading}
            />
          </>
        )}


{/* DATASET PREVIEW */}
{data && (
<section className="chart-card dataset-preview">
  <h2>Dataset Preview</h2>
  <p>
    Showing the first {previewData.length} records from {data.filename}.
    {data.row_count != null ? ` ${data.row_count} rows · ${data.column_count} columns.` : ""}
  </p>

  {previewData.length > 0 ? (
    <div className="table-wrapper">
      <table className="preview-table">
        <thead>
          <tr>
            {previewColumns.map((column) => (
              <th key={column}>{column}</th>
            ))}
          </tr>
        </thead>

        <tbody>
          {previewData.map((row, rowIndex) => (
            <tr key={rowIndex}>
              {previewColumns.map((column) => (
                <td key={column}>{row[column] ?? "—"}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  ) : (
    <p>No preview data available.</p>
  )}
</section>
)}


        {/* DATASET COMPARISON SECTION */}
        <section className="comparison-container chart-card">
          <div className="section-block-header">
            <div>
              <p className="eyebrow">Performance analysis</p>
              <h2>Compare Business Performance</h2>
              <p className="muted-note">Compare two products or regions side by side.</p>
            </div>
          </div>

          <div className="comparison-controls">
            <label className="field-group">
              <span className="field-label">Dimension</span>
              <select
                className="field-input"
                value={dimension}
                onChange={(e) => {
                  setDimension(e.target.value);
                  setComparison(null);
                  setCompareError("");
                  if (e.target.value === "product") {
                    setItem1("Mobile");
                    setItem2("Laptop");
                  } else {
                    setItem1("North");
                    setItem2("South");
                  }
                }}
              >
                <option value="product">Products</option>
                <option value="region">Regions</option>
              </select>
            </label>

            <label className="field-group">
              <span className="field-label">First {dimension}</span>
              <input
                className="field-input"
                type="text"
                placeholder={dimension === "product" ? "e.g. Mobile" : "e.g. North"}
                value={item1}
                onChange={(e) => {
                  setItem1(e.target.value);
                  if (compareError) setCompareError("");
                }}
              />
            </label>

            <label className="field-group">
              <span className="field-label">Second {dimension}</span>
              <input
                className="field-input"
                type="text"
                placeholder={dimension === "product" ? "e.g. Laptop" : "e.g. South"}
                value={item2}
                onChange={(e) => {
                  setItem2(e.target.value);
                  if (compareError) setCompareError("");
                }}
              />
            </label>

            <div className="field-group field-group-action">
              <span className="field-label" aria-hidden="true">&nbsp;</span>
              <button
                type="button"
                className="upload-button compare-button"
                onClick={handleCompare}
                disabled={compareLoading || !data}
              >
                {compareLoading ? (
                  <>
                    <span className="spinner spinner-light" aria-hidden="true" />
                    Comparing...
                  </>
                ) : (
                  "Compare"
                )}
              </button>
            </div>
          </div>

          {compareError && (
            <p className="inline-error" role="alert">{compareError}</p>
          )}

          {!data && (
            <p className="muted-note">Upload a dataset to enable comparisons.</p>
          )}

          {comparison && (
            <div className="comparison-result" aria-live="polite">
              <h3>Comparison result</h3>
              <div className="comparison-metrics">
                {(comparison.comparison || []).map((item) => (
                  <div className="comparison-metric" key={item.name}>
                    <span className="comparison-metric-label">{item.name}</span>
                    <strong className="comparison-metric-value">{money(item.sales)}</strong>
                  </div>
                ))}
                <div className="comparison-metric">
                  <span className="comparison-metric-label">Difference</span>
                  <strong className="comparison-metric-value">{money(comparison.difference)}</strong>
                </div>
              </div>
              <p className="comparison-winner">
                <span className="comparison-winner-label">Higher performer</span>
                <span className="comparison-winner-name">{comparison.higher_performer}</span>
              </p>
            </div>
          )}
        </section>

        {/* AI CHATBOT */}
        <section className="chatbot-container chart-card">
          <div className="section-block-header">
            <div>
              <p className="eyebrow">AI assistant</p>
              <h2 className="chatbot-title">
                <MessageCircle size={22} />
                AI Business Assistant
              </h2>
              <p className="muted-note">
                {selectedDataset?.filename || data?.filename
                  ? `Analyzing ${selectedDataset?.filename || data?.filename} · `
                  : ""}
                {chatProfile
                  ? `${chatProfile.row_count?.toLocaleString()} rows · ${chatProfile.column_count} columns`
                  : "Ask questions about the selected dataset in plain language."}
              </p>
            </div>
            <div className="chat-controls">
              <DatasetSelector />
              <button
                type="button"
                className="voice-settings-toggle"
                onClick={startNewChat}
                aria-label="Start new chat"
                title="New chat"
              >
                <MessageCircle size={14} /> New chat
              </button>
              <button
                type="button"
                className="voice-settings-toggle"
                onClick={clearConversation}
                disabled={!chatHistory.length && !question}
                aria-label="Clear conversation"
                title="Clear conversation"
              >
                <Trash2 size={14} /> Clear
              </button>
            </div>
          </div>

          <div className="chat-history" aria-live="polite" aria-label="Conversation history">
            {chatHistory.length === 0 && !chatLoading && (
              <div className="chat-empty-state">
                <p className="chat-empty-title">Try asking a question</p>
                <div className="chat-suggestions">
                  {chatSuggestions.map((suggestion) => (
                    <button
                      key={suggestion}
                      type="button"
                      className="chat-suggestion"
                      onClick={() => setQuestion(suggestion)}
                    >
                      {suggestion}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {chatHistory.map((chat, index) => {
              const isSpeakingThis = speakingIndex === index;
              const isPausedThis = isSpeakingThis && speechPaused;
              return (
                <div key={index} className="chat-exchange">
                  <div className="chat-message chat-message-user">
                    <span className="chat-message-label">You</span>
                    <p>{chat.question}</p>
                  </div>
                  <div className="chat-message chat-message-ai">
                    <div className="chat-message-header">
                      <span className="chat-message-label">InsightAI</span>
                      {ttsSupported && (
                        <div className="chat-tts-controls">
                          {!isSpeakingThis && (
                            <button
                              type="button"
                              className="tts-icon-button"
                              onClick={() => speakText(chat.answer, index)}
                              aria-label="Read this response aloud"
                              title="Read aloud"
                            >
                              <Volume2 size={14} />
                            </button>
                          )}
                          {isSpeakingThis && !isPausedThis && (
                            <button
                              type="button"
                              className="tts-icon-button"
                              onClick={() => { speakerRef.current?.pause?.(); setSpeechPaused(true); }}
                              aria-label="Pause speech"
                              title="Pause"
                            >
                              <Pause size={14} />
                            </button>
                          )}
                          {isPausedThis && (
                            <button
                              type="button"
                              className="tts-icon-button"
                              onClick={() => { speakerRef.current?.resume?.(); setSpeechPaused(false); }}
                              aria-label="Resume speech"
                              title="Resume"
                            >
                              <Play size={14} />
                            </button>
                          )}
                          {isSpeakingThis && (
                            <button
                              type="button"
                              className="tts-icon-button"
                              onClick={stopSpeaking}
                              aria-label="Stop speech"
                              title="Stop"
                            >
                              <Square size={12} />
                            </button>
                          )}
                        </div>
                      )}
                    </div>
                    <p>{chat.answer}</p>
                    <ChatTable table={chat.table} />
                    <ChatChart chart={chat.chart} />
                    <ChatMeta meta={chat.meta} />
                    <ChatFollowups suggestions={chat.suggestions} onSelect={(text) => setQuestion(text)} />
                  </div>
                </div>
              );
            })}

            {chatLoading && (
              <div className="chat-message chat-message-ai chat-message-loading">
                <span className="chat-message-label">InsightAI</span>
                <p className="chat-typing">
                  <span className="spinner" aria-hidden="true" />
                  Analyzing your question...
                </p>
              </div>
            )}
            <div ref={chatEndRef} />
          </div>

          {/* VOICE STATUS / SETTINGS */}
          <div className="voice-controls" aria-label="Voice controls">
            <div className="voice-controls-left">
              <span className="voice-status" role="status" aria-live="polite">
                {isListening ? (
                  <>
                    <span className="voice-wave" aria-hidden="true">
                      <span />
                      <span />
                      <span />
                    </span>
                    {voiceStatus === "processing" ? "Processing speech..." : "Listening... speak now"}
                  </>
                ) : (
                  !speechSupported ? "Voice input unavailable in this browser (typed chat still works)." : "Voice ready."
                )}
              </span>
              {isListening && (
                <button
                  type="button"
                  className="voice-stop-button"
                  onClick={stopListening}
                  aria-label="Stop recording"
                >
                  <Square size={14} />
                  Stop recording
                </button>
              )}
            </div>

            <div className="voice-controls-right">
              <button
                type="button"
                className="voice-settings-toggle"
                onClick={() => setVoiceSettingsOpen((v) => !v)}
                aria-expanded={voiceSettingsOpen}
                aria-controls="voice-settings-panel"
              >
                Voice settings
              </button>
            </div>
          </div>

          {chatError && (
            <p className="inline-error" role="alert">{chatError}</p>
          )}

          {(interimTranscript || voiceError) && (
            <div className="voice-feedback">
              {interimTranscript && isListening && (
                <p className="voice-interim">
                  <span className="voice-interim-label">Recognized (live):</span> {interimTranscript}
                </p>
              )}
              {voiceError && (
                <p className="inline-error" role="alert">{voiceError}</p>
              )}
            </div>
          )}

          {voiceSettingsOpen && (
            <div id="voice-settings-panel" className="voice-settings-panel">
              <label className="voice-setting">
                <span>Voice output</span>
                <select
                  className="field-input voice-select"
                  value={selectedVoiceURI}
                  onChange={(e) => setSelectedVoiceURI(e.target.value)}
                  disabled={!ttsSupported || voices.length === 0}
                >
                  {voices.length === 0 ? (
                    <option value="">{ttsSupported ? "Default voice" : "Not supported"}</option>
                  ) : (
                    voices.map((v) => (
                      <option key={v.voiceURI} value={v.voiceURI}>
                        {v.name} {v.lang ? `(${v.lang})` : ""}{v.default ? " - Default" : ""}
                      </option>
                    ))
                  )}
                </select>
              </label>

              <label className="voice-setting">
                <span>Speech speed: {speechRate.toFixed(1)}x</span>
                <input
                  type="range"
                  min="0.75"
                  max="1.5"
                  step="0.1"
                  value={speechRate}
                  onChange={(e) => setSpeechRate(Number(e.target.value))}
                  disabled={!ttsSupported}
                />
              </label>

              <label className="voice-setting voice-setting-toggle">
                <input
                  type="checkbox"
                  checked={autoSpeak}
                  onChange={(e) => setAutoSpeak(e.target.checked)}
                  disabled={!ttsSupported}
                />
                <span>Auto-speak new responses</span>
              </label>

              {!ttsSupported && (
                <p className="muted-note">Text-to-speech is not supported in this browser.</p>
              )}
            </div>
          )}

          {/* CHAT INPUT */}
          <div className="chat-input">
            <label className="sr-only" htmlFor="chat-question">Ask a question about your data</label>
            <button
              type="button"
              className={`voice-mic-button ${isListening ? "is-listening" : ""}`}
              onClick={startListening}
              disabled={chatLoading}
              aria-pressed={isListening}
              aria-label={isListening ? "Stop voice recording" : "Start voice input"}
              title={speechSupported ? (isListening ? "Stop recording" : "Voice input") : "Speech recognition not supported"}
            >
              {isListening ? <MicOff size={18} /> : <Mic size={18} />}
            </button>
            <input
              id="chat-question"
              className="field-input"
              type="text"
              placeholder={isListening ? "Listening... your words will appear here" : "Ask a question about your data..."}
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  handleAsk();
                }
              }}
            />
            <button
              type="button"
              className="upload-button chat-send-button"
              onClick={handleAsk}
              disabled={!question.trim() || chatLoading}
            >
              <Send size={16} />
              {chatLoading ? "Thinking..." : "Send"}
            </button>
          </div>
          <p className="voice-privacy-note">Microphone activates only when you press the mic and stops when you stop recording. Audio is not stored by this app.</p>
        </section>

        <ReportsPanel
          key={data?.dataset_id || "no-dataset"}
          dataset={data}
          canWrite={canWriteAction}
        />

        {/* INSIGHT HISTORY */}
        <HistoryPanel canWrite={canWriteAction} />

      </main>
    </div>
  );
}

// KPI CARD COMPONENT
function Stat({ title, value, icon }) {
  return (
    <div className="stat-card">
      <div className="stat-icon">
        {icon}
      </div>

      <p>{title}</p>

      <h2>{value}</h2>
    </div>
  );
}

export default App;
