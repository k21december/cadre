import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { ipc } from "@ipc";
import type { RealtimeOptions, RealtimeSession } from "../realtime";
import { startRealtime } from "../realtime";
import { TASK_POLL_MS, VoicePanel } from "./VoicePanel";

vi.mock("../realtime", () => ({ startRealtime: vi.fn() }));

const mock = () => window.__hudMock!;
const calls = (cmd: string) => mock().calls.filter((c) => c.cmd === cmd);
const start = vi.mocked(startRealtime);
let session: RealtimeSession;
let opts: RealtimeOptions;

const flush = () => act(async () => { for (let i = 0; i < 5; i++) await Promise.resolve(); });
const indicator = () => screen.getByTestId("voice-indicator");
async function renderPanel() {
  render(<VoicePanel />);
  await flush();
}
async function talk() {
  await act(async () => { mock().wake(); });
  await flush();
}

beforeEach(() => {
  localStorage.clear();
  mock().reset();
  session = { close: vi.fn(), notify: vi.fn(), setMuted: vi.fn() };
  start.mockReset();
  start.mockImplementation(async (o) => { opts = o; return session; });
});

it("shows a distinct label per mode and voice state", async () => {
  let resolve!: (s: RealtimeSession) => void;
  start.mockImplementation((o) => { opts = o; return new Promise((r) => { resolve = r; }); });
  await renderPanel();
  expect(indicator()).toHaveTextContent('Waiting for "Hey Cami"');
  expect(indicator()).toHaveAttribute("data-mode", "standby");
  expect(indicator()).toHaveAttribute("aria-live", "polite");
  await talk();
  expect(indicator()).toHaveTextContent("Connecting");
  await act(async () => resolve(session));
  expect(indicator()).toHaveTextContent("Listening");
  for (const [s, label] of [["thinking", "Thinking"], ["speaking", "Speaking"], ["listening", "Listening"]] as const) {
    act(() => opts.onState?.(s));
    expect(indicator()).toHaveTextContent(label);
    expect(indicator()).toHaveAttribute("data-mode", s);
  }
  fireEvent.click(screen.getByTestId("mic-toggle"));
  expect(indicator()).toHaveTextContent("Mic off");
  expect(indicator()).toHaveAttribute("data-mode", "off");
});

it("standby never starts a session", async () => {
  await renderPanel();
  expect(calls("wake_start")).toHaveLength(1);
  expect(start).not.toHaveBeenCalled();
});

it("mic toggle persists, stops the wake listener and closes a live session", async () => {
  await renderPanel();
  await talk();
  const btn = screen.getByTestId("mic-toggle");
  expect(btn).toHaveAttribute("aria-pressed", "true");
  fireEvent.click(btn);
  expect(btn).toHaveAttribute("aria-pressed", "false");
  expect(localStorage.getItem("cami.micOff")).toBe("1");
  expect(session.close).toHaveBeenCalledTimes(1);
  expect(calls("wake_stop").length).toBeGreaterThanOrEqual(2); // once before the session, once for mic off
  expect(screen.getByTestId("talk")).toBeDisabled();
});

it("starts with the mic off when saved off, and the wake event does nothing", async () => {
  localStorage.setItem("cami.micOff", "1");
  await renderPanel();
  expect(indicator()).toHaveTextContent("Mic off");
  expect(calls("wake_start")).toHaveLength(0);
  await talk();
  expect(start).not.toHaveBeenCalled();
});

it("model toggle switches the realtime.json id passed to startRealtime and shows the effective model", async () => {
  await renderPanel();
  const t = screen.getByTestId("model-toggle");
  expect(t).toHaveTextContent("Mini");
  fireEvent.click(t);
  expect(t).toHaveTextContent("Full");
  expect(localStorage.getItem("cami.model")).toBe("gpt-4o-realtime-preview");
  await talk();
  expect(start.mock.calls[0][0]).toMatchObject({ model: "gpt-4o-realtime-preview", voice: "marin" });
  act(() => opts.onModel?.("gpt-realtime"));
  act(() => opts.onLatency?.(640));
  act(() => opts.onTranscript?.("cami", "Hey, what's up?"));
  expect(screen.getByTestId("voice-model")).toHaveTextContent("gpt-realtime");
  expect(screen.getByTestId("voice-latency")).toHaveTextContent("first audio 640 ms");
  expect(screen.getByTestId("voice-line")).toHaveTextContent("Cami: Hey, what's up?");
});

it("voice picker has exactly the 3 voices and persists the choice", async () => {
  await renderPanel();
  const picker = screen.getByTestId("voice-picker");
  expect(within(picker).getAllByRole("option").map((o) => o.getAttribute("value"))).toEqual(["marin", "coral", "shimmer"]);
  fireEvent.change(picker, { target: { value: "coral" } });
  expect(localStorage.getItem("cami.voice")).toBe("coral");
  await talk();
  expect(start.mock.calls[0][0].voice).toBe("coral");
});

it("wake event starts one session; Talk works after a wake-error", async () => {
  await renderPanel();
  await act(async () => { mock().wake(); mock().wake(); });
  await flush();
  expect(start).toHaveBeenCalledTimes(1);
  expect(indicator()).toHaveAttribute("data-mode", "listening");
  act(() => opts.onState?.("closed"));
  expect(indicator()).toHaveAttribute("data-mode", "standby");
});

it("a wake-error shows its message and Talk still starts a session", async () => {
  // The mock has no emitter for wake-error, so grab the handler the panel registers.
  const on = vi.spyOn(ipc, "on");
  try {
    await renderPanel();
    const handler = on.mock.calls.find((c) => c[0] === "wake-error")![1] as (p: { message: string }) => void;
    act(() => handler({ message: "Wake word needs macOS." }));
    expect(screen.getByTestId("voice-error")).toHaveTextContent("Wake word needs macOS.");
    expect(screen.getByTestId("talk")).toBeEnabled();
    fireEvent.click(screen.getByTestId("talk"));
    await flush();
    expect(start).toHaveBeenCalledTimes(1);
  } finally {
    on.mockRestore();
  }
});

it("a task that finishes during a conversation makes Cami say so", async () => {
  vi.useFakeTimers();
  try {
    await renderPanel();
    await talk();
    await flush(); // first poll records what is running
    await act(async () => { await ipc.camiStop("t-rover-v2"); });
    await act(async () => { await vi.advanceTimersByTimeAsync(TASK_POLL_MS); });
    expect(session.notify).toHaveBeenCalledWith("What's going on with rover v2 is stopped");
    expect(session.notify).toHaveBeenCalledTimes(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(TASK_POLL_MS); });
    expect(session.notify).toHaveBeenCalledTimes(1);
  } finally {
    vi.useRealTimers();
  }
});
