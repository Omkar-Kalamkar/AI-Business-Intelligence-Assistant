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
  Maximize2,
  Minimize2,
} from "lucide-react";

import { askChatbot, createConversation, getApiError, getChatbotProfile } from "../api";
import { useAuth } from "../auth/authContext";
import { useSelectedDataset } from "../dataset/useSelectedDataset";
import DatasetSelector from "./chat/DatasetSelector";
import { ChatChart, ChatFollowups, ChatMeta, ChatTable } from "./chat/ChatResponseParts";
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

function FloatingChatbotPanel({ dataset, open, minimized, expanded, setOpen, setMinimized, setExpanded }) {
  const [input, setInput] = useState("");
  const [messages, setMessages] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [profile, setProfile] = useState(null);
  const [suggestions, setSuggestions] = useState(SUGGESTION_FALLBACK);
  const [activeDataset, setActiveDataset] = useState(null);
  const [conversationId, setConversationId] = useState(null);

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
    // Dataset change starts a fresh conversation context for this widget instance.
    // Defer state reset to avoid synchronous setState-in-effect lint rule.
    const t = setTimeout(() => {
      setConversationId(null);
      setMessages([]);
      setError("");
      setVoiceError("");
    }, 0);
    return () => clearTimeout(t);
  }, [dataset?.id]);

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
      let activeConversationId = conversationId;
      if (!activeConversationId) {
        try {
          const created = await createConversation(dataset?.id || null);
          activeConversationId = created?.data?.id || null;
          if (activeConversationId) setConversationId(activeConversationId);
        } catch {
          // fallback: backend will create on /chatbot/ask when conversation_id is missing
        }
      }

      const response = await askChatbot({
        question,
        dataset_id: dataset?.id || null,
        conversation_id: activeConversationId,
        history,
      });
      const data = response.data || {};
      if (data.conversation_id && !conversationId) setConversationId(data.conversation_id);
      if (data.conversation_id && conversationId && data.conversation_id !== conversationId) {
        setConversationId(data.conversation_id);
      }
      setMessages((prev) => [
        ...prev,
        {
          question,
          answer: data.answer || "No answer was returned.",
          table: data.table || null,
          chart: data.chart || null,
          suggestions: data.suggestions || [],
          meta: data.meta || data.explanation || null,
          error: data.error || null,
        },
      ]);
      if (data.suggestions?.length) setSuggestions(data.suggestions);
      if (data.error) setError(data.error);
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

  function startNewChat() {
    setConversationId(null);
    clearConversation();
  }

  const datasetLabel =
    activeDataset?.filename ||
    dataset?.filename ||
    "No dataset selected";

  return (
    <div className="floating-chatbot-root">
      {open && !minimized && (
        <section
          className={`floating-chatbot-window${expanded ? " is-expanded" : ""}`}
          aria-label="InsightAI Assistant chat"
        >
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
                onClick={startNewChat}
                aria-label="New chat"
                title="New chat"
              >
                <MessageCircle size={15} />
              </button>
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
                onClick={() => setExpanded((prev) => !prev)}
                aria-label={expanded ? "Collapse assistant" : "Expand assistant"}
                title={expanded ? "Collapse" : "Expand"}
              >
                {expanded ? <Minimize2 size={15} /> : <Maximize2 size={15} />}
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
                  setExpanded(false);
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

          <div className="floating-chatbot-context">
            <DatasetSelector compact />
            {profile && (
              <span>
                {profile.row_count?.toLocaleString()} rows · {profile.column_count} columns ·{" "}
                {profile.numeric_columns?.length || 0} numeric ·{" "}
                {profile.categorical_columns?.length || 0} categorical ·{" "}
                {profile.date_columns?.length || 0} date
              </span>
            )}
          </div>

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
                    <ChatTable table={msg.table} />
                    <ChatChart chart={msg.chart} />
                    <ChatMeta meta={msg.meta} className="mini-meta" />
                    <ChatFollowups
                      suggestions={msg.suggestions}
                      onSelect={sendQuestion}
                      className="floating-chatbot-suggestions"
                    />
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
  const [expanded, setExpanded] = useState(false);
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
      expanded={expanded}
      setOpen={setOpen}
      setMinimized={setMinimized}
      setExpanded={setExpanded}
    />
  );
}
