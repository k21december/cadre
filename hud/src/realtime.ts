// OpenAI Realtime (GA) voice client over WebRTC. The desktop shell mints the ephemeral secret with the full
// session config (instructions, tools, voice, VAD, transcription), so the browser only connects,
// plays audio, runs tool calls and handles barge-in. No session.update is sent from here.
import { ipc as defaultIpc } from "@ipc";
import { isOpenAction } from "./cami";
import type { Ipc } from "./types";

export type VoiceState = "connecting" | "listening" | "thinking" | "speaking" | "closed";
export type ToolRunner = (name: string, args: Record<string, unknown>) => Promise<string>;
export interface RealtimeOptions {
  model: string; voice: string;
  tools?: ToolRunner;
  onState?(s: VoiceState): void;
  onTranscript?(role: "user" | "cami", text: string): void;
  onActivity?(): void;
  onLatency?(ms: number): void;
  onModel?(effective: string): void;
  onError?(msg: string): void;
}
export interface RealtimeSession { close(): void; notify(text: string): void; setMuted(muted: boolean): void; }
export interface RealtimeDeps {
  ipc?: Ipc; fetch?: typeof fetch; createPeer?: () => RTCPeerConnection;
  getUserMedia?: (c: MediaStreamConstraints) => Promise<MediaStream>; createAudio?: () => HTMLAudioElement;
}

const CALLS_URL = "https://api.openai.com/v1/realtime/calls";
const MAX_TOOL_OUT = 4000;

const cap = (s: string) => (s.length > MAX_TOOL_OUT ? s.slice(0, MAX_TOOL_OUT) + "...(cut)" : s);
const errText = (e: unknown) => (e instanceof Error ? e.message : typeof e === "string" ? e : "unknown error");

export function makeToolRunner(ipc: Ipc): ToolRunner {
  return async (name, args) => {
    if (name === "status") {
      const p = await ipc.getStatus();
      if (!p) return "Status is not loaded yet.";
      const s = p.status;
      const panel = typeof args.panel === "string" ? args.panel : "all";
      const pick: Record<string, unknown> = {
        today: s.today,
        needs: s.needs, ready: s.ready, builds: s.builds, activity: s.activity?.slice(0, 15),
      };
      const body = panel in pick
        ? { counts: p.counts, [panel]: pick[panel] }
        : { generated_at: s.generated_at, counts: p.counts, ...pick, builds: s.builds?.map(({ phases: _p, ...b }) => b) };
      return cap(JSON.stringify(body));
    }
    if (name === "act") {
      const text = typeof args.text === "string" ? args.text.trim() : "";
      if (!text) return "Error: act needs a text command.";
      const r = await ipc.camiAct(text);
      if (isOpenAction(r.action)) await ipc.openTarget(r.action);
      return cap(JSON.stringify({ say: r.say, needs_approval: r.needs_approval, task_id: r.task_id }));
    }
    if (name === "task_status") {
      const t = await ipc.camiTasks();
      const id = typeof args.id === "string" && args.id ? args.id : null;
      const keep = <T extends { id: string }>(xs: T[]) => (id ? xs.filter((x) => x.id === id) : xs);
      return cap(JSON.stringify({
        running: keep(t.running).map((x) => ({ id: x.id, goal: x.goal, step: x.step, tool: x.tool, cost: x.cost, status: x.status, needs_approval: x.needs_approval })),
        history: keep(t.history).slice(0, 3).map((x) => ({ id: x.id, goal: x.goal, status: x.status, cost: x.cost })),
      }));
    }
    return `Error: unknown tool ${name}.`;
  };
}

export async function startRealtime(opts: RealtimeOptions, deps: RealtimeDeps = {}): Promise<RealtimeSession> {
  const ipc = deps.ipc ?? defaultIpc;
  const doFetch = deps.fetch ?? fetch.bind(globalThis);
  const tools = opts.tools ?? makeToolRunner(ipc);
  let secret = "";
  // The ephemeral key must never reach a log or the UI, even inside a library error message.
  const clean = (m: string) => (secret ? m.split(secret).join("[key]") : m).slice(0, 200);

  let state: VoiceState = "connecting";
  const setState = (s: VoiceState) => { if (s !== state) { state = s; opts.onState?.(s); } };
  opts.onState?.(state);

  let mic: MediaStream | null = null;
  let pc: RTCPeerConnection | null = null;
  let dc: RTCDataChannel | null = null;
  let audio: HTMLAudioElement | null = null;
  let closed = false;
  let responseActive = false;
  let speaking = false;
  let stoppedAt: number | null = null;

  const send = (ev: Record<string, unknown>) => { if (dc?.readyState === "open") dc.send(JSON.stringify(ev)); };

  const close = () => {
    if (closed) return;
    closed = true;
    mic?.getTracks().forEach((t) => t.stop());
    try { dc?.close(); } catch { /* already closed */ }
    try { pc?.close(); } catch { /* already closed */ }
    if (audio) audio.srcObject = null;
    setState("closed");
  };

  const reportLatency = () => {
    if (stoppedAt === null) return;
    opts.onLatency?.(Math.max(0, Math.round(performance.now() - stoppedAt)));
    stoppedAt = null;
  };

  const runTool = async (callId: string, name: string, rawArgs: string) => {
    let output: string;
    let args: unknown;
    try { args = rawArgs ? JSON.parse(rawArgs) : {}; } catch { args = undefined; }
    if (!args || typeof args !== "object" || Array.isArray(args)) {
      output = `Error: arguments for ${name} were not valid JSON.`;
    } else {
      try { output = await tools(name, args as Record<string, unknown>); }
      catch (e) { output = `Error: ${name} failed: ${clean(errText(e))}`; }
    }
    if (closed) return;
    send({ type: "conversation.item.create", item: { type: "function_call_output", call_id: callId, output } });
    send({ type: "response.create" });
  };

  const onEvent = (raw: string) => {
    let ev: Record<string, unknown>;
    try { ev = JSON.parse(raw); } catch { return; }
    switch (ev.type) {
      case "input_audio_buffer.speech_started":
        opts.onActivity?.();
        if (responseActive) send({ type: "response.cancel" });
        if (responseActive || speaking) send({ type: "output_audio_buffer.clear" });
        responseActive = speaking = false;
        stoppedAt = null;
        setState("listening");
        break;
      case "input_audio_buffer.speech_stopped":
        opts.onActivity?.();
        stoppedAt = performance.now();
        setState("thinking");
        break;
      case "response.created":
        responseActive = true;
        if (!speaking) setState("thinking");
        break;
      case "output_audio_buffer.started":
        opts.onActivity?.();
        speaking = true;
        reportLatency();
        setState("speaking");
        break;
      case "output_audio_buffer.stopped":
      case "output_audio_buffer.cleared":
        opts.onActivity?.();
        speaking = false;
        if (!responseActive) setState("listening");
        break;
      case "response.output_audio_transcript.delta":
        reportLatency(); // fallback if output_audio_buffer.started never arrives
        break;
      case "response.output_audio_transcript.done":
        if (typeof ev.transcript === "string" && ev.transcript.trim()) opts.onTranscript?.("cami", ev.transcript.trim());
        break;
      case "conversation.item.input_audio_transcription.completed":
        if (typeof ev.transcript === "string" && ev.transcript.trim()) opts.onTranscript?.("user", ev.transcript.trim());
        break;
      case "response.function_call_arguments.done":
        void runTool(String(ev.call_id ?? ""), String(ev.name ?? ""), typeof ev.arguments === "string" ? ev.arguments : "");
        break;
      case "response.done":
        responseActive = false;
        if (!speaking) setState("listening");
        break;
      case "error": {
        const e = ev.error as { message?: unknown; code?: unknown } | undefined;
        // Cancelling a response that already finished is harmless; don't surface it.
        if (e?.code === "response_cancel_not_active") break;
        opts.onError?.(clean(typeof e?.message === "string" ? e.message : "Voice error."));
        break;
      }
    }
  };

  try {
    const sess = await ipc.realtimeSession(opts.model, opts.voice);
    secret = sess.client_secret;
    opts.onModel?.(sess.model);

    const gum = deps.getUserMedia ?? ((c) => navigator.mediaDevices.getUserMedia(c));
    try {
      mic = await gum({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    } catch {
      throw new Error("I can't use the microphone. Check mic permission.");
    }

    pc = (deps.createPeer ?? (() => new RTCPeerConnection()))();
    audio = (deps.createAudio ?? (() => document.createElement("audio")))();
    audio.autoplay = true;
    const a = audio;
    pc.ontrack = (e) => { a.srcObject = e.streams[0] ?? new MediaStream([e.track]); };
    for (const t of mic.getAudioTracks()) pc.addTrack(t, mic);

    dc = pc.createDataChannel("oai-events");
    dc.onmessage = (e) => onEvent(typeof e.data === "string" ? e.data : "");
    dc.onclose = () => { if (!closed) { opts.onError?.("Voice connection closed."); close(); } };

    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);
    const res = await doFetch(CALLS_URL, {
      method: "POST",
      body: offer.sdp,
      headers: { Authorization: `Bearer ${secret}`, "Content-Type": "application/sdp" },
    });
    if (!res.ok) throw new Error(`OpenAI refused the voice call (HTTP ${res.status}).`);
    await pc.setRemoteDescription({ type: "answer", sdp: await res.text() });
    setState("listening");
  } catch (e) {
    const msg = clean(`Voice didn't start: ${errText(e)}`);
    close();
    opts.onError?.(msg);
    throw new Error(msg);
  }

  return {
    close,
    notify(text: string) {
      send({
        type: "conversation.item.create",
        item: { type: "message", role: "system", content: [{ type: "input_text", text: `Task update: ${text}. Tell the owner briefly.` }] },
      });
      send({ type: "response.create" });
    },
    setMuted(muted: boolean) { mic?.getAudioTracks().forEach((t) => { t.enabled = !muted; }); },
  };
}
