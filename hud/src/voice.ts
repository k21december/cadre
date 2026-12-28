import { ipc } from "@ipc";

export const VOICE_UNAVAILABLE = "Voice capture unavailable; type with Cmd/Ctrl+K.";

let active = false;

/**
 * Capture voice through ipc.listenVoice (in a Mac shell: AVAudioRecorder -> OpenAI Whisper when an OpenAI key
 * is set in Settings, otherwise native macOS SFSpeechRecognizer).
 * Never uses WKWebView's broken webkitSpeechRecognition ("Voice error: aborted").
 */
export function listenOnce(opts: {
  onFinal: (text: string) => void;
  onError: (msg: string) => void;
  onEnd?: () => void;
}): boolean {
  if (active) {
    void ipc.stopListening();
    return false;
  }
  active = true;
  void ipc
    .listenVoice()
    .then((text) => {
      const clean = text.trim();
      if (clean) {
        opts.onFinal(clean);
      } else {
        opts.onError("No speech detected.");
      }
    })
    .catch((err) => {
      const msg = String(err instanceof Error ? err.message : err).replace(/^Error:\s*/i, "");
      opts.onError(msg || VOICE_UNAVAILABLE);
    })
    .finally(() => {
      active = false;
      opts.onEnd?.();
    });
  return true;
}

export function stopListening(): void {
  active = false;
  void ipc.stopListening().catch(() => {});
}

// The wake word lives in conversation.ts + components/VoicePanel.tsx (native "wake" event).
