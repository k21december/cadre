import { ipc, hudMock } from "./ipc.mock";
import { makeToolRunner, startRealtime, type RealtimeOptions, type VoiceState } from "./realtime";
import type { Ipc } from "./types";

class FakeTrack { enabled = true; stopped = false; stop() { this.stopped = true; } }
class FakeDC {
  readyState = "open";
  sent: Record<string, unknown>[] = [];
  onmessage: ((e: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  send(s: string) { this.sent.push(JSON.parse(s)); }
  close() { this.readyState = "closed"; }
  emit(ev: Record<string, unknown>) { this.onmessage?.({ data: JSON.stringify(ev) }); }
  types() { return this.sent.map((e) => e.type); }
}
class FakePeer {
  dc = new FakeDC();
  tracks: unknown[] = [];
  closed = 0;
  remote: unknown = null;
  ontrack: unknown = null;
  addTrack(t: unknown) { this.tracks.push(t); }
  createDataChannel(name: string) { expect(name).toBe("oai-events"); return this.dc; }
  async createOffer() { return { type: "offer", sdp: "v=0 offer" }; }
  async setLocalDescription() {}
  async setRemoteDescription(d: unknown) { this.remote = d; }
  close() { this.closed++; }
}

function setup(over: { fetch?: typeof fetch; ipc?: Ipc; gumFail?: boolean; opts?: Partial<RealtimeOptions> } = {}) {
  const peer = new FakePeer();
  const track = new FakeTrack();
  const stream = { getTracks: () => [track], getAudioTracks: () => [track] } as unknown as MediaStream;
  const fetchMock = vi.fn(over.fetch ?? (async () => new Response("v=0 answer", { status: 201 })));
  const states: VoiceState[] = [];
  const errors: string[] = [];
  const latency: number[] = [];
  const transcripts: [string, string][] = [];
  const opts: RealtimeOptions = {
    model: "gpt-4o-mini-realtime-preview", voice: "marin",
    onState: (s) => states.push(s), onError: (m) => errors.push(m), onLatency: (ms) => latency.push(ms),
    onTranscript: (r, t) => transcripts.push([r, t]),
    ...over.opts,
  };
  const start = () => startRealtime(opts, {
    ipc: over.ipc ?? ipc,
    fetch: fetchMock as unknown as typeof fetch,
    createPeer: () => peer as unknown as RTCPeerConnection,
    getUserMedia: async () => { if (over.gumFail) throw new Error("NotAllowedError"); return stream; },
    createAudio: () => document.createElement("audio"),
  });
  return { peer, dc: peer.dc, track, fetchMock, states, errors, latency, transcripts, start };
}

const flush = () => new Promise((r) => setTimeout(r, 0));

beforeEach(() => hudMock.reset());

describe("startRealtime", () => {
  it("connects: posts the SDP offer to /v1/realtime/calls with the ephemeral key", async () => {
    const models: string[] = [];
    const t = setup({ opts: { onModel: (m) => models.push(m) } });
    await t.start();
    const [url, init] = t.fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("https://api.openai.com/v1/realtime/calls");
    expect(init.method).toBe("POST");
    expect(init.body).toBe("v=0 offer");
    expect(init.headers).toEqual({ Authorization: "Bearer ek_mock", "Content-Type": "application/sdp" });
    expect(t.peer.remote).toEqual({ type: "answer", sdp: "v=0 answer" });
    expect(t.peer.tracks).toEqual([t.track]);
    expect(models).toEqual(["gpt-realtime-mini"]);
    expect(t.states).toEqual(["connecting", "listening"]);
    expect(hudMock.calls[0]).toEqual({ cmd: "realtime_session", args: { model: "gpt-4o-mini-realtime-preview", voice: "marin" } });
  });

  it("barge-in cancels only when a response is active", async () => {
    const t = setup();
    await t.start();
    t.dc.emit({ type: "input_audio_buffer.speech_started" });
    expect(t.dc.sent).toEqual([]);

    t.dc.emit({ type: "response.created" });
    t.dc.emit({ type: "output_audio_buffer.started" });
    expect(t.states.at(-1)).toBe("speaking");
    t.dc.emit({ type: "input_audio_buffer.speech_started" });
    expect(t.dc.types()).toEqual(["response.cancel", "output_audio_buffer.clear"]);
    expect(t.states.at(-1)).toBe("listening");

    // Audio still playing after response.done: clear only, no cancel.
    t.dc.sent.length = 0;
    t.dc.emit({ type: "response.created" });
    t.dc.emit({ type: "output_audio_buffer.started" });
    t.dc.emit({ type: "response.done" });
    t.dc.emit({ type: "input_audio_buffer.speech_started" });
    expect(t.dc.types()).toEqual(["output_audio_buffer.clear"]);
  });

  it("tool call round trip sends function_call_output then response.create", async () => {
    const tools = vi.fn(async () => "ok-result");
    const t = setup({ opts: { tools } });
    await t.start();
    t.dc.emit({ type: "response.function_call_arguments.done", call_id: "c1", name: "status", arguments: '{"panel":"needs"}' });
    await flush();
    expect(tools).toHaveBeenCalledWith("status", { panel: "needs" });
    expect(t.dc.sent).toEqual([
      { type: "conversation.item.create", item: { type: "function_call_output", call_id: "c1", output: "ok-result" } },
      { type: "response.create" },
    ]);
  });

  it("bad tool JSON and tool exceptions become output strings", async () => {
    const tools = vi.fn(async () => { throw new Error("boom"); });
    const t = setup({ opts: { tools } });
    await t.start();
    t.dc.emit({ type: "response.function_call_arguments.done", call_id: "c2", name: "act", arguments: "{nope" });
    t.dc.emit({ type: "response.function_call_arguments.done", call_id: "c3", name: "act", arguments: '{"text":"x"}' });
    await flush();
    const outs = t.dc.sent.filter((e) => e.type === "conversation.item.create").map((e) => (e.item as { call_id: string; output: string }));
    expect(outs[0]).toEqual({ type: "function_call_output", call_id: "c2", output: "Error: arguments for act were not valid JSON." });
    expect(outs[1].output).toContain("boom");
    expect(tools).toHaveBeenCalledTimes(1);
    expect(t.dc.types().filter((x) => x === "response.create")).toHaveLength(2);
  });

  it("reports latency from speech_stopped to first audio, once per turn", async () => {
    const t = setup();
    await t.start();
    const now = vi.spyOn(performance, "now");
    now.mockReturnValue(1000);
    t.dc.emit({ type: "input_audio_buffer.speech_stopped" });
    now.mockReturnValue(1450);
    t.dc.emit({ type: "response.output_audio_transcript.delta", delta: "Hi" });
    t.dc.emit({ type: "output_audio_buffer.started" });
    expect(t.latency).toEqual([450]);
    now.mockRestore();
  });

  it("passes final transcripts for both sides", async () => {
    const t = setup();
    await t.start();
    t.dc.emit({ type: "conversation.item.input_audio_transcription.completed", transcript: " open canvas " });
    t.dc.emit({ type: "response.output_audio_transcript.done", transcript: "Opening Canvas." });
    expect(t.transcripts).toEqual([["user", "open canvas"], ["cami", "Opening Canvas."]]);
  });

  it("notify sends a system message and response.create", async () => {
    const t = setup();
    const s = await t.start();
    s.notify("LBO lesson is ready");
    expect(t.dc.sent).toEqual([
      { type: "conversation.item.create", item: { type: "message", role: "system", content: [{ type: "input_text", text: "Task update: LBO lesson is ready. Tell the owner briefly." }] } },
      { type: "response.create" },
    ]);
  });

  it("setMuted toggles the mic track; close is idempotent", async () => {
    const t = setup();
    const s = await t.start();
    s.setMuted(true);
    expect(t.track.enabled).toBe(false);
    s.setMuted(false);
    expect(t.track.enabled).toBe(true);
    s.close();
    s.close();
    expect(t.peer.closed).toBe(1);
    expect(t.track.stopped).toBe(true);
    expect(t.states.filter((x) => x === "closed")).toHaveLength(1);
  });

  it("failure stops the mic and closes the peer, and never leaks the key", async () => {
    const t = setup({ fetch: async () => { throw new Error("network down for Bearer ek_mock"); } });
    await expect(t.start()).rejects.toThrow(/Voice didn't start/);
    expect(t.track.stopped).toBe(true);
    expect(t.peer.closed).toBe(1);
    expect(t.errors).toHaveLength(1);
    expect(t.errors[0]).not.toContain("ek_mock");
    expect(t.states.at(-1)).toBe("closed");
  });

  it("HTTP error gives a short message without the key", async () => {
    const t = setup({ fetch: async () => new Response("bad ek_mock", { status: 401 }) });
    await expect(t.start()).rejects.toThrow("HTTP 401");
    expect(t.errors[0]).not.toContain("ek_mock");
    expect(t.track.stopped).toBe(true);
  });

  it("mic denied: plain message, peer never created", async () => {
    const t = setup({ gumFail: true });
    await expect(t.start()).rejects.toThrow(/microphone/);
    expect(t.fetchMock).not.toHaveBeenCalled();
  });

  it("server error events are redacted; cancel-not-active is ignored", async () => {
    const t = setup();
    await t.start();
    t.dc.emit({ type: "error", error: { code: "response_cancel_not_active", message: "no active response" } });
    t.dc.emit({ type: "error", error: { code: "x", message: "bad key ek_mock" } });
    expect(t.errors).toEqual(["bad key [key]"]);
  });
});

describe("makeToolRunner", () => {
  const run = makeToolRunner(ipc);
  beforeEach(() => hudMock.reset());

  it("act with an open action calls openTarget", async () => {
    const fake = { ...ipc, camiAct: async () => ({ say: "Opening Canvas.", show: "", action: { open: "https://canvas.example.edu" }, task_id: null, needs_approval: false }) };
    const out = JSON.parse(await makeToolRunner(fake)("act", { text: "open canvas" }));
    expect(out).toEqual({ say: "Opening Canvas.", needs_approval: false, task_id: null });
    expect(hudMock.calls).toContainEqual({ cmd: "open_target", args: { action: { open: "https://canvas.example.edu" } } });
  });

  it("act passes needs_approval through and does not open non-open actions", async () => {
    const out = JSON.parse(await run("act", { text: "approve all" }));
    expect(out.needs_approval).toBe(true);
    await run("act", { text: "teach me LBOs" });
    expect(hudMock.calls.some((c) => c.cmd === "open_target")).toBe(false);
  });

  it("status trims to the panel and stays under the cap", async () => {
    const out = await run("status", { panel: "needs" });
    const o = JSON.parse(out);
    expect(Object.keys(o).sort()).toEqual(["counts", "needs"]);
    expect((await run("status", {})).length).toBeLessThanOrEqual(4100);
  });

  it("task_status compacts running + last 3 history, with id filter", async () => {
    const all = JSON.parse(await run("task_status", {}));
    expect(all.running).toHaveLength(2);
    expect(all.running[0]).not.toHaveProperty("log");
    expect(all.history).toHaveLength(3);
    const one = JSON.parse(await run("task_status", { id: "t-rover-v2" }));
    expect(one.running.map((x: { id: string }) => x.id)).toEqual(["t-rover-v2"]);
  });

  it("unknown tool returns an error string", async () => {
    expect(await run("nope", {})).toMatch(/^Error: unknown tool/);
  });
});
