import { useEffect, useRef, useState } from "react";
import {
  MessageCircle,
  X,
  Minus,
  Send,
  Mic,
  MicOff,
  Volume2,
  Square,
  Trash2,
  Database,
  Sparkles,
} from "lucide-react";

import { askChatbot, getApiError, getChatbotProfile } from "../api";
import { useAuth } from "../auth/authContext";
import { useSelectedDataset } from "../dataset/useSelectedDataset";
import {
  createSpeechRecognizer,
  isSpeechRecognitionSupported,
} from "../voice/speechRecognition";
import {
  createSpeaker,
  isSpeechSynthesisSupported,
} from "../voice/speechSynthesis";
import "./FloatingChatbot.css";

const SUGGESTION_FALLBACK = ["Give me a complete summary of this dataset."];

function MiniMeta({ meta }) {
  if (!meta) return null;
  const cols = Array.isArray(meta.columns_used) ? meta.columns_used : [];
  const filters = Array.isArray(meta.filters) ? meta.filters : [];
  return (
    <div className="mini-meta">
      <div><strong>Columns:</strong> {cols.length ? cols.join(", ") : "—"}</div>
      <div><strong>Filters:</strong> {filters.length ? filters.map((f) => `${f.column} ${f.op} ${Array.isArray(f.value) ? f.value.join("|") : f.value}`).join("; ") : "none"}</div>
      <div><strong>Calculation:</strong> {meta.calculation || "—"}</div>
      <div><strong>Records:</strong> {meta.record_count ?? "—"}</div>
    </div>
  );
}

function MiniChart({ chart }) {
  if (!chart || !Array.isArray(chart.data) || chart.data.length === 0) return null;
  const values = chart.data.map((row) => Number(row.value) || 0);
  const max = Math.max(...values, 1);
  const min = Math.min(...values, 0);
  const span = max - min || 1;
  return (
    <div className="mini-chart" aria-label={chart.title || "Chart"}>
      <span className="mini-chart-title">{chart.title}</span>
      <div className="mini-chart-bars">
        {chart.data.map((row, index) => {
          const pct = Math.max(6, ((Number(row.value) || 0) - min) / span * 100);
          return (
            <div key={`${row.label}-${index}`} className="mini-chart-col" title={`${row.label}: ${row.value}`}>
              <div className="mini-chart-bar" style={{ height: `${pct}%` }} />
              <span className="mini-chart-label">{String(row.label).slice(0, 8)}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function MiniTable({ table }) {
  if (!table || !Array.isArray(table.columns) || !Array.isArray(table.rows) || !table.rows.length) {
    return null;
  }
  return (
    <div className="mini-table-wrap">
      <table className="mini-table">
        <thead>
          <tr>
            {table.columns.map((col) => (
              <th key={col}>{col}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {table.rows.map((row, index) => (
            <tr key={index}>
              {table.columns.map((col) => (
                <td key={col}>{row[col] ?? "—"}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function FloatingChatbotPanel({ dataset, open, minimized, setOpen, setMinimized }) {
  const [input, setInput] = useState("");
  const [messages, setMessages] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [profile, setProfile] = useState(null);
  const [suggestions, setSuggestions] = useState(SUGGESTION_FALLBACK);
  const [activeDataset, setActiveDataset] = useState(null);

  const [speechSupported] = useState(() => isSpeechRecognitionSupported());
  const [ttsSupported] = useState(() => isSpeechSynthesisSupported());
  const [isListening, setIsListening] = useState(false);
  const [voiceError, setVoiceError] = useState("");
  const [speakingKey, setSpeakingKey] = useState(null);

  const recognitionRef = useRef(null);
  const speakerRef = useRef(null);
  const scrollRef = useRef(null);
  const requestRef = useRef(false);

  function stopSpeaking() {
    speakerRef.current?.stop?.();
    setSpeakingKey(null);
  }

  function stopListening() {
    try {
      recognitionRef.current?.stop?.();
      } catch (err) {
        void err;
      }
    setIsListening(false);
    recognitionRef.current = null;
  }

  useEffect(() => {
    speakerRef.current = createSpeaker();
    return () => {
      try {
        recognitionRef.current?.stop?.();
    } catch (err) {
      void err;
    }
      speakerRef.current?.stop?.();
    };
  }, []);

  useEffect(() => {
    if (!open || minimized) return undefined;
    let active = true;
    getChatbotProfile(dataset?.id || null)
      .then((response) => {
        if (!active) return;
        setProfile(response.data?.profile || null);
        setActiveDataset(response.data || null);
        const list = response.data?.suggestions || [];
        if (list.length) setSuggestions(list);
      })
      .catch(() => {
        if (!active) return;
        setProfile(null);
        setActiveDataset(null);
      });
    return () => {
      active = false;
    };
  }, [open, minimized, dataset?.id]);

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [messages, loading]);

  function toggleSpeech(text, key) {
    if (!ttsSupported || !speakerRef.current?.supported) return;
    if (speakingKey === key) {
      stopSpeaking();
      return;
    }
    stopSpeaking();
    setSpeakingKey(key);
    speakerRef.current.speak(String(text || ""), {
      onEnd: () => setSpeakingKey((cur) => (cur === key ? null : cur)),
      onError: (msg) => {
        setVoiceError(msg);
        setSpeakingKey(null);
      },
    });
  }

  function toggleListening() {
    setVoiceError("");
    if (!speechSupported) {
      setVoiceError("Voice input is not supported in this browser. You can type instead.");
      return;
    }
    if (isListening) {
      stopListening();
      return;
    }
    stopSpeaking();
    const recognition = createSpeechRecognizer({
      lang: "en-IN",
      interimResults: false,
      continuous: false,
      onStart: () => setIsListening(true),
      onResult: ({ transcript }) => {
        if (transcript) setInput((prev) => (prev ? `${prev} ${transcript}` : transcript).trim());
      },
      onError: (msg) => setVoiceError(msg),
      onEnd: () => {
        setIsListening(false);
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
    } catch {
      recognitionRef.current = null;
      setIsListening(false);
      setVoiceError("Unable to start the microphone. Please check browser permissions.");
    }
  }

  async function sendQuestion(text) {
    const question = String(text ?? input).trim();
    if (!question || loading || requestRef.current) return;
    if (isListening) stopListening();
    stopSpeaking();

    setError("");
    setVoiceError("");
    setInput("");
    requestRef.current = true;
    setLoading(true);

    const history = messages.slice(-6).flatMap((msg) => [
      { role: "user", content: msg.question },
      { role: "assistant", content: msg.answer },
    ]);

    try {
      const response = await askChatbot({
        question,
        dataset_id: dataset?.id || null,
        history,
      });
      const data = response.data || {};
      setMessages((prev) => [
        ...prev,
        {
          question,
          answer: data.answer || "No answer was returned.",
          table: data.table || null,
          chart: data.chart || null,
          suggestions: data.suggestions || [],
          meta: data.meta || data.explanation || null,
        },
      ]);
      if (data.suggestions?.length) setSuggestions(data.suggestions);
    } catch (err) {
      setError(getApiError(err, "Unable to get an answer right now."));
    } finally {
      requestRef.current = false;
      setLoading(false);
    }
  }

  function clearConversation() {
    setMessages([]);
    setError("");
    setVoiceError("");
    stopSpeaking();
  }

  const datasetLabel =
    activeDataset?.filename ||
    dataset?.filename ||
    "No dataset selected";

  return (
    <div className="floating-chatbot-root">
      {open && !minimized && (
        <section className="floating-chatbot-window" aria-label="InsightAI Assistant chat">
          <header className="floating-chatbot-header">
            <div className="floating-chatbot-title">
              <span className="floating-chatbot-avatar">
                <Sparkles size={16} />
              </span>
              <div>
                <h3>InsightAI Assistant</h3>
                <p title={datasetLabel}>
                  <Database size={11} />
                  <span>{datasetLabel}</span>
                </p>
              </div>
            </div>
            <div className="floating-chatbot-actions">
              <button
                type="button"
                className="floating-chatbot-icon"
                onClick={clearConversation}
                aria-label="Clear conversation"
                title="Clear conversation"
              >
                <Trash2 size={15} />
              </button>
              <button
                type="button"
                className="floating-chatbot-icon"
                onClick={() => setMinimized(true)}
                aria-label="Minimize assistant"
                title="Minimize"
              >
                <Minus size={16} />
              </button>
              <button
                type="button"
                className="floating-chatbot-icon"
                onClick={() => {
                  setOpen(false);
                  setMinimized(false);
                  stopSpeaking();
                  if (isListening) stopListening();
                }}
                aria-label="Close assistant"
                title="Close"
              >
                <X size={16} />
              </button>
            </div>
          </header>

          {profile && (
            <div className="floating-chatbot-context">
              {profile.row_count?.toLocaleString()} rows · {profile.column_count} columns ·{" "}
              {profile.numeric_columns?.length || 0} numeric ·{" "}
              {profile.categorical_columns?.length || 0} categorical ·{" "}
              {profile.date_columns?.length || 0} date
            </div>
          )}

          <div className="floating-chatbot-messages" ref={scrollRef} aria-live="polite">
            {messages.length === 0 && (
              <div className="floating-chatbot-empty">
                <p className="floating-chatbot-empty-title">
                  Ask about your uploaded dataset
                </p>
                <p className="floating-chatbot-empty-note">
                  Answers are calculated from the actual data.
                </p>
                <div className="floating-chatbot-suggestions">
                  {suggestions.map((item, index) => (
                    <button
                      key={`${item}-${index}`}
                      type="button"
                      className="floating-chatbot-suggestion"
                      onClick={() => sendQuestion(item)}
                      disabled={loading}
                    >
                      {item}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {messages.map((msg, index) => {
              const key = `msg-${index}`;
              return (
                <div key={key} className="floating-chatbot-exchange">
                  <div className="floating-chatbot-bubble floating-chatbot-bubble-user">
                    {msg.question}
                  </div>
                  <div className="floating-chatbot-bubble floating-chatbot-bubble-ai">
                    <div className="floating-chatbot-bubble-head">
                      <span>InsightAI</span>
                      {ttsSupported && (
                        <button
                          type="button"
                          className="floating-chatbot-tts"
                          onClick={() => toggleSpeech(msg.answer, key)}
                          aria-label={speakingKey === key ? "Stop speech" : "Read response aloud"}
                          title={speakingKey === key ? "Stop" : "Read aloud"}
                        >
                          {speakingKey === key ? <Square size={11} /> : <Volume2 size={12} />}
                        </button>
                      )}
                    </div>
                    <p>{msg.answer}</p>
                    <MiniTable table={msg.table} />
                    <MiniChart chart={msg.chart} />
                    <MiniMeta meta={msg.meta} />
                  </div>
                </div>
              );
            })}

            {loading && (
              <div className="floating-chatbot-bubble floating-chatbot-bubble-ai">
                <span className="spinner" aria-hidden="true" /> Analyzing dataset...
              </div>
            )}
          </div>

          {(error || voiceError) && (
            <div className="floating-chatbot-error" role="alert">
              {error || voiceError}
            </div>
          )}

          <form
            className="floating-chatbot-input"
            onSubmit={(event) => {
              event.preventDefault();
              sendQuestion();
            }}
          >
            <button
              type="button"
              className={`floating-chatbot-mic ${isListening ? "is-listening" : ""}`}
              onClick={toggleListening}
              disabled={loading}
              aria-label={isListening ? "Stop voice input" : "Start voice input"}
              aria-pressed={isListening}
              title={speechSupported ? (isListening ? "Stop listening" : "Voice input") : "Voice input not supported"}
            >
              {isListening ? <MicOff size={15} /> : <Mic size={15} />}
            </button>
            <label className="sr-only" htmlFor="floating-chatbot-question">
              Ask InsightAI Assistant a question
            </label>
            <input
              id="floating-chatbot-question"
              type="text"
              placeholder={isListening ? "Listening..." : "Ask about your data..."}
              value={input}
              onChange={(event) => setInput(event.target.value)}
            />
            <button
              type="submit"
              className="floating-chatbot-send"
              disabled={!input.trim() || loading}
              aria-label="Send message"
            >
              <Send size={14} />
            </button>
          </form>
        </section>
      )}

      <button
        type="button"
        className={`floating-chatbot-launcher ${open && !minimized ? "is-open" : ""}`}
        onClick={() => {
          if (open && !minimized) {
            setMinimized(true);
          } else {
            setOpen(true);
            setMinimized(false);
          }
        }}
        aria-label={open && !minimized ? "Minimize InsightAI Assistant" : "Open InsightAI Assistant"}
        aria-expanded={open && !minimized}
        title="InsightAI Assistant"
      >
        {open && !minimized ? <Minus size={22} /> : <MessageCircle size={22} />}
      </button>
    </div>
  );
}

export default function FloatingChatbot() {
  const auth = useAuth();
  const { selectedDataset } = useSelectedDataset() || {};
  const [open, setOpen] = useState(false);
  const [minimized, setMinimized] = useState(false);
  const signature = selectedDataset?.id
    ? `id:${selectedDataset.id}`
    : `name:${selectedDataset?.filename || ""}`;

  if (!auth?.user) return null;
  return (
    <FloatingChatbotPanel
      key={signature}
      dataset={selectedDataset}
      open={open}
      minimized={minimized}
      setOpen={setOpen}
      setMinimized={setMinimized}
    />
  );
}
