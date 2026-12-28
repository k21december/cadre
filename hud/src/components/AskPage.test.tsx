import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { App } from "../App";
import { AskPage, type AskMsg } from "./AskPage";
import type { Board } from "../types";

const mock = () => window.__hudMock!;
const SET = { has_password: true, has_ntfy_topic: true, status_url: "http://127.0.0.1/status.json" };
beforeEach(() => { localStorage.clear(); mock().reset({ settings: SET }); });

async function renderApp() {
  const r = render(<App />);
  await act(async () => {});
  return r;
}

it("Enter sends to Cami and the reply lands in a saved thread; Shift+Enter does not send", async () => {
  await renderApp();
  const input = screen.getByTestId("ask-input");
  fireEvent.change(input, { target: { value: "open the calendar" } });
  fireEvent.keyDown(input, { key: "Enter", shiftKey: true });
  expect(mock().calls.filter((c) => c.cmd === "cami_act")).toHaveLength(0);
  await act(async () => { fireEvent.keyDown(input, { key: "Enter" }); });
  expect(mock().calls).toContainEqual({ cmd: "cami_act", args: { text: "open the calendar" } });
  const t = screen.getByTestId("ask-thread");
  expect(within(t).getByTestId("ask-msg-me")).toHaveTextContent("open the calendar");
  expect(within(t).getByTestId("ask-msg-cami")).toHaveTextContent("On it");
  expect(JSON.parse(localStorage.getItem("cami_ask_thread_v1")!)).toHaveLength(2);
});

it("Mac wake word (cami:talk) opens the Ask page and starts the mic", async () => {
  await renderApp();
  await act(async () => { window.dispatchEvent(new CustomEvent("cami:talk")); });
  expect(screen.getByTestId("page-ask")).toHaveAttribute("data-active", "true");
  expect(mock().calls.some((c) => c.cmd === "listen_voice")).toBe(true);
});

it("quick ask sends short commands and opens the Ask page for long ones", async () => {
  await renderApp();
  const q = screen.getByTestId("quick-ask-input");
  fireEvent.change(q, { target: { value: "status" } });
  await act(async () => { fireEvent.submit(screen.getByTestId("quick-ask")); });
  expect(mock().calls).toContainEqual({ cmd: "cami_act", args: { text: "status" } });
  const long = "please look at why the noVNC view keeps dropping and tell me what you would change first";
  fireEvent.change(q, { target: { value: long } });
  await act(async () => { fireEvent.submit(screen.getByTestId("quick-ask")); });
  expect(screen.getByTestId("ask-input")).toHaveValue(long);
  expect(screen.getByTestId("page-ask")).toHaveAttribute("data-active", "true");
});

it("Now feed on Home shows one line per bot from the board", async () => {
  await renderApp();
  expect(await screen.findByTestId("now-feed")).toHaveTextContent("Edith: fix the noVNC connection");
});

const board: Board = { summary: [], tasks: [{ id: "b9", title: "fix noVNC", owner: "edith", status: "waiting-you", step: "step 2/4",
  events: [{ at: "2026-12-26T12:00:00", who: "edith", what: "ASK: Restart x11vnc now?" }] }] };

it("replies carry action buttons, a live status card and Edith's question with a reply box", () => {
  const msgs: AskMsg[] = [{ id: "1", who: "cami", text: "Queued for Edith.", show: "## Plan\n- step one", ts: 1,
    action: { board: "b9", browser: { url: "https://calendar.example.com/a" } }, task_id: "t1", needs_approval: true }];
  const h = { onSend: vi.fn(), onApprove: vi.fn(), onSkip: vi.fn(), onOpenLive: vi.fn(), onViewTask: vi.fn(), onAnswer: vi.fn() };
  render(<AskPage msgs={msgs} board={board} busy={false} listening={false} speakOn={false} draft="" setDraft={() => {}}
    onMic={() => {}} onToggleSpeak={() => {}} onClear={() => {}} {...h} />);
  expect(screen.getByRole("heading", { name: "Plan" })).toBeInTheDocument();
  expect(screen.getByTestId("ask-status")).toHaveTextContent("Edith: fix noVNC, step 2/4 (waiting-you)");
  fireEvent.click(screen.getByTestId("ask-approve"));
  expect(h.onApprove).toHaveBeenCalled();
  fireEvent.click(screen.getByTestId("ask-open-live"));
  expect(h.onOpenLive).toHaveBeenCalled();
  fireEvent.click(screen.getByTestId("ask-view-task"));
  expect(h.onViewTask).toHaveBeenCalledWith("b9");
  expect(screen.getByText("Open page")).toHaveAttribute("href", "https://calendar.example.com/a");
  expect(screen.getByTestId("ask-speak")).not.toBeChecked();
  fireEvent.change(screen.getByTestId("ask-answer-input"), { target: { value: "yes" } });
  fireEvent.click(screen.getByText("Reply"));
  expect(h.onAnswer).toHaveBeenCalledWith("b9", "yes");
});
