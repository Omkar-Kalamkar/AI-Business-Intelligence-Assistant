export const isSpeechSynthesisSupported = () =>
  typeof window !== "undefined" &&
  typeof window.speechSynthesis !== "undefined" &&
  typeof window.SpeechSynthesisUtterance !== "undefined";

export function getVoicesSafe() {
  if (!isSpeechSynthesisSupported()) return [];
  if (typeof window.speechSynthesis.getVoices !== "function") return [];
  return window.speechSynthesis.getVoices() || [];
}

export function waitForVoices(timeoutMs = 1500) {
  if (!isSpeechSynthesisSupported()) return Promise.resolve([]);
  const existing = getVoicesSafe();
  if (existing.length) return Promise.resolve(existing);
  return new Promise((resolve) => {
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      window.speechSynthesis.removeEventListener?.("voiceschanged", finish);
      resolve(getVoicesSafe());
    };
    window.speechSynthesis.addEventListener?.("voiceschanged", finish);
    setTimeout(finish, timeoutMs);
  });
}

export function createSpeaker() {
  let currentUtterance = null;

  const stop = () => {
    if (!isSpeechSynthesisSupported()) return;
    window.speechSynthesis.cancel();
    currentUtterance = null;
  };

  const speak = (text, { voiceURI, rate = 1, pitch = 1, onStart, onEnd, onError } = {}) => {
    if (!isSpeechSynthesisSupported()) {
      onError?.("Text-to-speech is not supported in this browser.");
      return false;
    }
    const content = String(text || "").trim();
    if (!content) return false;
    window.speechSynthesis.cancel();
    const utterance = new window.SpeechSynthesisUtterance(content);
    const voices = getVoicesSafe();
    const selected = voiceURI ? voices.find((v) => v.voiceURI === voiceURI) : null;
    if (selected) utterance.voice = selected;
    utterance.rate = rate;
    utterance.pitch = pitch;
    utterance.onstart = () => onStart?.();
    utterance.onend = () => {
      if (currentUtterance === utterance) currentUtterance = null;
      onEnd?.();
    };
    utterance.onerror = (e) => {
      if (e?.error === "canceled" || e?.error === "interrupted") {
        if (currentUtterance === utterance) currentUtterance = null;
        onEnd?.();
        return;
      }
      if (currentUtterance === utterance) currentUtterance = null;
      onError?.("Unable to play speech for this response.");
    };
    currentUtterance = utterance;
    window.speechSynthesis.speak(utterance);
    return true;
  };

  const pause = () => {
    if (!isSpeechSynthesisSupported()) return;
    if (window.speechSynthesis.speaking && !window.speechSynthesis.paused) {
      window.speechSynthesis.pause();
    }
  };

  const resume = () => {
    if (!isSpeechSynthesisSupported()) return;
    if (window.speechSynthesis.paused) {
      window.speechSynthesis.resume();
    }
  };

  const status = () => {
    if (!isSpeechSynthesisSupported()) return { supported: false, speaking: false, paused: false };
    return {
      supported: true,
      speaking: window.speechSynthesis.speaking,
      paused: window.speechSynthesis.paused,
    };
  };

  return { speak, stop, pause, resume, status, supported: isSpeechSynthesisSupported() };
}
