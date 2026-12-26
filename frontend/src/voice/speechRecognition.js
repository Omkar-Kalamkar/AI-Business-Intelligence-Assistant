const getSpeechRecognitionApi = () =>
  typeof window !== "undefined"
    ? window.SpeechRecognition || window.webkitSpeechRecognition
    : undefined;

export const isSpeechRecognitionSupported = () => Boolean(getSpeechRecognitionApi());

export function createSpeechRecognizer({
  lang = "en-US",
  interimResults = true,
  continuous = false,
  onStart,
  onResult,
  onEnd,
  onError,
} = {}) {
  const SpeechRecognitionApi = getSpeechRecognitionApi();
  if (!SpeechRecognitionApi) return null;

  const recognition = new SpeechRecognitionApi();
  recognition.lang = lang;
  recognition.interimResults = interimResults;
  recognition.continuous = continuous;
  recognition.maxAlternatives = 1;

  recognition.onstart = () => onStart?.();
  recognition.onresult = (event) => {
    let transcript = "";
    let isFinal = false;
    for (let i = event.resultIndex; i < event.results.length; i += 1) {
      const result = event.results[i];
      transcript += result[0]?.transcript || "";
      if (result.isFinal) isFinal = true;
    }
    onResult?.({ transcript: transcript.trim(), isFinal });
  };
  recognition.onerror = (event) => {
    const code = event?.error || "unknown";
    const messages = {
      "not-allowed": "Microphone permission was denied.",
      "service-not-allowed": "Microphone permission was denied.",
      "audio-capture": "No microphone was found.",
      "no-speech": "No speech was detected. Please try again.",
      network: "Network error during speech recognition.",
      aborted: "Speech recognition was stopped.",
    };
    onError?.(messages[code] || "Speech recognition failed. Please try again.");
  };
  recognition.onend = () => onEnd?.();

  return recognition;
}
