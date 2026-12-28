import { act, fireEvent, render, screen } from "@testing-library/react";
import { vi } from "vitest";
import { ipc } from "@ipc";
import { App } from "../App";
import type { NowData } from "../types";
import { agentStale, dueWords, NOW_POLL_MS, NowPage, span } from "./NowPage";

const at = (minAgo: number) => new Date(Date.now() - minAgo * 60_000).toISOString();
const data = (over: Partial<NowData> = {}): NowData => ({
  generated_at: at(0),
  agents: [
    { id: "edith", name: "Edith", step: "Running the tests", state: "running", at: at(14), stale: true },
    { id: "browser", name: "Browser", step: "Reading a page", state: "running", at: at(1), link: "https://box.ts.net:8443/vnc.html?a=1" },
    { id: "email", name: "Email watcher", step: "Checked email", state: "idle", at: at(2), next_at: at(-3) },
  ],
  needs: [
    { id: "l1", kind: "login", what: "Sign in to the calendar", deadline: "2020-01-02", link: "https://calendar.example.com/login", link_label: "Open" },
    { id: "q1", kind: "question", what: "2 questions", link: "" },
    { id: "bad", kind: "login", what: "x", link: "javascript:alert(1)" },
  ],
  tasks: [{ id: "a", name: "Finished thing", state: "done", next: "" }, { id: "b", name: "Live thing", state: "running", next: "Step two" }],
  box: { state: "awake", services_up: 10, services_total: 10, heartbeat: at(0), keep_awake: { on: true, note: "" } },
  ...over,
});
const show = async (props: Partial<Parameters<typeof NowPage>[0]> = {}) => {
  const goPage = vi.fn();
  render(<NowPage run={async () => "Sent"} open={() => {}} goPage={goPage}
    needs={[{ qid: "q1", ref: "h", question: "First?" }, { qid: "q2", ref: "h", question: "Second?" }]} {...props} />);
  await act(async () => {});
  return goPage;
};
afterEach(() => { vi.restoreAllMocks(); vi.useRealTimers(); });

it("is the first page, and opens by default", async () => {
  ipc.camiNow = vi.fn(async () => data());
  render(<App />);
  await act(async () => {});
  expect(screen.getByTestId("page-now")).toHaveAttribute("data-active", "true");
  expect(screen.getByTestId("now-agents")).toBeInTheDocument();
});

it("shows all four sections, needs first, stale rows in words, finished tasks last", async () => {
  ipc.camiNow = vi.fn(async () => data());
  await show();
  const ids = ["now-needs", "now-agents", "now-tasks", "now-box"].map((t) => screen.getByTestId(t));
  ids.slice(1).forEach((el, i) => expect(ids[i].compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy());
  expect(screen.getByTestId("now-agent-edith")).toHaveClass("now-stale");
  expect(screen.getByTestId("now-agent-edith")).toHaveTextContent("No update for 14 min");
  expect(screen.getByTestId("now-agent-browser")).toHaveTextContent("Reading a page");
  expect(screen.getByTestId("now-agent-browser")).not.toHaveClass("now-stale");
  expect(screen.getByTestId("now-agent-email")).toHaveTextContent("Next run in 3 min");
  expect(screen.getByTestId("now-tasks").textContent).toMatch(/Live thing.*Finished thing/);
  expect(screen.getByTestId("now-box")).toHaveTextContent("10/10 running");
});

it("needs: a link opens, a question opens every question of that item, a script link does nothing", async () => {
  ipc.camiNow = vi.fn(async () => data());
  const goPage = await show();
  const login = screen.getByTestId("now-need-l1");
  expect(login.querySelector("a")).toHaveAttribute("href", "https://calendar.example.com/login");
  expect(login).toHaveTextContent("Was due Jan 2");
  fireEvent.click(screen.getByTestId("now-need-q1").querySelector("button")!);
  expect(screen.getByTestId("answer-q1")).toBeInTheDocument();
  expect(screen.getByTestId("answer-q2")).toBeInTheDocument();
  expect(screen.getByTestId("now-need-bad").querySelector("a")).toBeNull();
  fireEvent.click(screen.getByTestId("now-need-bad").querySelector("button")!);
  expect(goPage).toHaveBeenCalledWith("approve");
});

it("browser links get the noVNC password only on the box's own page", async () => {
  ipc.camiNow = vi.fn(async () => data({ needs: [{ id: "x", kind: "login", what: "y", link: "https://evil.com/vnc.html" }] }));
  ipc.camiLiveUrl = vi.fn(async () => "https://box.ts.net:8443/vnc.html?autoconnect=1#password=p");
  await show();
  delete ipc.camiLiveUrl;
  expect(screen.getByRole("link", { name: "Watch Browser" })).toHaveAttribute("href", "https://box.ts.net:8443/vnc.html?a=1#password=p");
  expect(screen.getByTestId("now-need-x").querySelector("a")).toHaveAttribute("href", "https://evil.com/vnc.html");
});

it("polls every 30 s and falls back to the published copy when the box is gone", async () => {
  vi.useFakeTimers();
  const now = vi.fn(async () => data());
  ipc.camiNow = now;
  await show({ published: data({ generated_at: new Date(2026, 0, 5, 16, 20).toISOString(), needs: [] }) });
  expect(screen.queryByTestId("now-note")).toBeNull();
  now.mockRejectedValue(new TypeError("Failed to fetch"));
  await act(async () => { await vi.advanceTimersByTimeAsync(NOW_POLL_MS); });
  expect(now).toHaveBeenCalledTimes(2);
  expect(screen.getByTestId("now-note")).toHaveTextContent("Box not reachable. Showing data from");
  expect(screen.getByTestId("now-box")).toHaveTextContent("Paused or not reachable");
});

it("uses the published copy when the box never answered", async () => {
  ipc.camiNow = vi.fn(async () => { throw new TypeError("Failed to fetch"); });
  const d = new Date(); d.setHours(0, 5, 0, 0);
  await show({ published: data({ generated_at: d.toISOString(), needs: [] }) });
  expect(screen.getByTestId("now-note")).toHaveTextContent("Box not reachable. Showing data from 00:05.");
  expect(screen.getByText("Nothing is waiting on you.")).toBeInTheDocument();
});

it("spans, deadlines and the stale rule", () => {
  const t = new Date(2027, 0, 1, 15, 0).getTime();
  expect([span(14 * 60_000), span(125 * 60_000), span(26 * 3_600_000)]).toEqual(["14 min", "2 h 5 min", "1 day"]);
  expect(dueWords("2027-01-01", t)).toEqual({ text: "Due today", soon: true });
  expect(dueWords("2027-01-02", t).text).toBe("Due tomorrow");
  expect(dueWords("2027-01-09", t)).toEqual({ text: "Due Jan 9", soon: false });
  const a = { id: "x", name: "X", step: "", at: new Date(t - 11 * 60_000).toISOString() };
  expect(agentStale({ ...a, state: "running" }, t)).toBe(true);
  expect(agentStale({ ...a, state: "paused" }, t)).toBe(false);
  expect(agentStale({ ...a, state: "idle", next_at: a.at }, t)).toBe(true);
});
