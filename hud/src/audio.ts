import type { CamiVoice, Ipc } from "./types";

function base64ToArrayBuffer(b64: string): ArrayBuffer {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return bytes.buffer;
}

/**
 * Plays Cami's OpenAI TTS audio through a Web Audio API AnalyserNode so CamiFace
 * can animate lip vertices and glow intensity in real time. Falls back to macOS
 * Ava (Enhanced) via ipc.speak() when offline or when no API key is configured.
 */
export class CamiAudioPlayer {
  private ctx: AudioContext | null = null;
  private source: AudioBufferSourceNode | null = null;
  private analyser: AnalyserNode | null = null;
  private rafId: number | null = null;
  private fallbackTimer: number | null = null;
  private seq = 0;
  private levelRef: { current: number };
  private onState: (speaking: boolean) => void;
  private ipc: Ipc;

  constructor(ipc: Ipc, levelRef: { current: number }, onState: (speaking: boolean) => void) {
    this.ipc = ipc;
    this.levelRef = levelRef;
    this.onState = onState;
  }

  stop(): void {
    this.seq++;
    if (this.rafId !== null) {
      cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
    if (this.fallbackTimer !== null) {
      window.clearInterval(this.fallbackTimer);
      this.fallbackTimer = null;
    }
    if (this.source) {
      try {
        this.source.onended = null;
        this.source.stop();
        this.source.disconnect();
      } catch {}
      this.source = null;
    }
    this.levelRef.current = 0;
    this.onState(false);
    void this.ipc.stopSpeaking().catch(() => {});
  }

  async playReply(text: string, opts: { muted: boolean; voice: CamiVoice }): Promise<void> {
    this.stop();
    const mySeq = this.seq;
    if (opts.muted || !text.trim()) return;

    let b64: string | null = null;
    try {
      b64 = await this.ipc.ttsAudio(text, opts.voice);
    } catch {
      b64 = null;
    }
    if (mySeq !== this.seq) return;

    const AudioCtx = (window.AudioContext || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext);
    if (b64 && AudioCtx) {
      try {
        if (!this.ctx) this.ctx = new AudioCtx();
        if (this.ctx.state === "suspended") {
          await this.ctx.resume().catch(() => {});
        }
        const buf = await this.ctx.decodeAudioData(base64ToArrayBuffer(b64));
        if (mySeq !== this.seq) return;

        const analyser = this.ctx.createAnalyser();
        analyser.fftSize = 256;
        analyser.smoothingTimeConstant = 0.65;

        const source = this.ctx.createBufferSource();
        source.buffer = buf;
        source.connect(analyser);
        analyser.connect(this.ctx.destination);

        this.source = source;
        this.analyser = analyser;
        this.onState(true);

        const timeData = new Uint8Array(analyser.fftSize);
        const tick = () => {
          if (mySeq !== this.seq || !this.analyser) return;
          this.analyser.getByteTimeDomainData(timeData);
          let sumSq = 0;
          for (let i = 0; i < timeData.length; i++) {
            const v = (timeData[i] - 128) / 128;
            sumSq += v * v;
          }
          const rms = Math.sqrt(sumSq / timeData.length);
          // Scale speech RMS into 0..1 lip amplitude with gentle smoothing
          const target = Math.min(1, rms * 5.2);
          this.levelRef.current = this.levelRef.current * 0.35 + target * 0.65;
          this.rafId = requestAnimationFrame(tick);
        };
        this.rafId = requestAnimationFrame(tick);

        await new Promise<void>((resolve) => {
          source.onended = () => resolve();
          source.start(0);
        });
        if (mySeq === this.seq) {
          if (this.rafId !== null) cancelAnimationFrame(this.rafId);
          this.rafId = null;
          this.source = null;
          this.levelRef.current = 0;
          this.onState(false);
        }
        return;
      } catch {
        // Fall through to local macOS Ava (Enhanced) voice
      }
    }

    if (mySeq !== this.seq) return;
    // Offline fallback: macOS "Ava (Enhanced)" via the shell's speak call + gentle synthetic mouth envelope
    this.onState(true);
    let phase = 0;
    this.fallbackTimer = window.setInterval(() => {
      if (mySeq !== this.seq) return;
      phase += 0.35;
      this.levelRef.current = 0.28 + 0.32 * Math.abs(Math.sin(phase) * Math.cos(phase * 0.43));
    }, 50);
    try {
      await this.ipc.speak(text);
    } catch {
      // ignore local speech errors
    } finally {
      if (mySeq === this.seq) {
        if (this.fallbackTimer !== null) {
          window.clearInterval(this.fallbackTimer);
          this.fallbackTimer = null;
        }
        this.levelRef.current = 0;
        this.onState(false);
      }
    }
  }
}
