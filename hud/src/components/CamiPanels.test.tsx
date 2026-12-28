import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { App } from "../App";

const mock = () => window.__hudMock!;
const SET = { has_password: true, has_ntfy_topic: true, status_url: "http://127.0.0.1/status.json" };
const calls = (cmd: string) => mock().calls.filter((c) => c.cmd === cmd);

async function renderApp() {
  const r = render(<App />);
  await act(async () => {});
  await act(async () => {});
  return r;
}

beforeEach(() => mock().reset({ settings: SET }));

describe("Tasks panel", () => {
  it("shows each running task's goal, step, tool, cost and last 3 log lines, plus history", async () => {
    await renderApp();
    const panel = screen.getByTestId("cami-tasks-panel");
    const cards = within(panel).getAllByTestId("cami-task-card");
    expect(cards).toHaveLength(2);
    const c = cards[0];
    expect(c).toHaveTextContent("What's going on with rover v2");
    expect(c).toHaveTextContent("Reading the build log");
    expect(c).toHaveTextContent("Read");
    expect(c).toHaveTextContent("$0.42");
    const log = within(c).getAllByRole("listitem").map((li) => li.textContent);
    expect(log).toEqual(["Ran council.py thread rover-v2", "Found phase 3 of 5", "Reading the build log"]);
    expect(cards[1]).toHaveTextContent("waiting for you");
    for (const h of ["Teach me LBOs in 5 minutes", "failed", "$1.90"]) expect(panel).toHaveTextContent(h);
  });

  it("never repeats a label inside a card", async () => {
    await renderApp();
    for (const card of screen.getAllByTestId("cami-task-card")) {
      const labels = [...card.querySelectorAll("[data-label]")].map((e) => e.getAttribute("data-label"));
      expect(labels).toEqual(["Step", "Tool", "Cost", "Log"]);
      expect(new Set(labels).size).toBe(labels.length);
    }
  });

  it("Stop calls camiStop with that task's id", async () => {
    await renderApp();
    const card = screen.getAllByTestId("cami-task-card")[0];
    await act(async () => { fireEvent.click(within(card).getByTestId("cami-stop")); });
    expect(calls("cami_stop")).toEqual([{ cmd: "cami_stop", args: { id: "t-rover-v2" } }]);
    expect(screen.getAllByTestId("cami-task-card")).toHaveLength(1);
  });
});

describe("Live browser panel", () => {
  it("shows the owning task and mode, and takes over / hands back", async () => {
    mock().reset({ settings: { ...SET, cami_api_url: "http://127.0.0.1:8765" } });
    await renderApp();
    const panel = screen.getByTestId("cami-live-panel");
    expect(within(panel).getByTestId("cami-owner")).toHaveTextContent("Browser: Check Canvas for this week's homework");
    expect(within(panel).getByTestId("cami-mode")).toHaveTextContent("you're driving");
    expect(within(panel).getByTestId("cami-live-frame")).toHaveAttribute("src", "http://127.0.0.1:8765/live");
    await act(async () => { fireEvent.click(within(panel).getByTestId("cami-handback")); });
    expect(calls("cami_handback")).toHaveLength(1);
    expect(within(panel).getByTestId("cami-mode")).toHaveTextContent("Cami is driving");
    await act(async () => { fireEvent.click(within(panel).getByTestId("cami-takeover")); });
    expect(calls("cami_takeover")).toHaveLength(1);
    expect(within(panel).getByTestId("cami-mode")).toHaveTextContent("you're driving");
  });

  it("asks for the Cami address when none is set", async () => {
    await renderApp();
    expect(screen.queryByTestId("cami-live-frame")).toBeNull();
    expect(screen.getByTestId("cami-live-panel")).toHaveTextContent("Set the Cami address in Settings");
  });
});

describe("Cami commands and replies", () => {
  const send = async (text: string) => {
    fireEvent.keyDown(window, { key: "k", metaKey: true });
    fireEvent.change(screen.getByTestId("command-input"), { target: { value: text } });
    await act(async () => { fireEvent.keyDown(screen.getByTestId("command-input"), { key: "Enter" }); });
  };
  const reply = (o: unknown) => act(() => mock().reply(typeof o === "string" ? o : JSON.stringify({ cami: 1, ...(o as object) })));

  it("free text goes to cami; explicit verbs keep their form", async () => {
    await renderApp();
    await send("open Canvas");
    expect(screen.getByTestId("command-result")).toHaveTextContent("Asked Cami: open Canvas");
    await send("approve all");
    expect(screen.getByTestId("command-result")).toHaveTextContent("Sent: approve all");
  });

  it("delivers every reply of a long job, speaks say, shows show, and opens safe actions", async () => {
    vi.useFakeTimers();
    try {
      await renderApp();
      await send("draft a schematic for a 2-channel motor driver");
      reply({ say: "On it." });
      expect(screen.getByTestId("reply-text")).toHaveTextContent("On it.");
      await act(async () => { vi.advanceTimersByTime(25000); });
      reply({ say: "Placed the H-bridges.", show: "" });
      expect(screen.getByTestId("reply-text")).toHaveTextContent("Placed the H-bridges.");
      reply({ say: "Done. It's in KiCad.", show: "Schematic: motor2ch.kicad_sch (ERC clean)", action: { open_app: "KiCad" } });
      expect(screen.getByTestId("reply-text")).toHaveTextContent("Schematic: motor2ch.kicad_sch");
      expect(screen.getByTestId("reply-text")).not.toHaveTextContent("didn't answer");
      expect(calls("open_target")).toEqual([{ cmd: "open_target", args: { action: { open_app: "KiCad" } } }]);
      expect(calls("tts_audio").map((c) => c.args.text)).toEqual(["On it.", "Placed the H-bridges.", "Done. It's in KiCad."]);
    } finally {
      vi.useRealTimers();
    }
  });

  it("keeps plain council replies as before and ignores non-open actions", async () => {
    await renderApp();
    reply("Rover v2 is in phase 3 of 5.");
    expect(screen.getByTestId("reply-text")).toHaveTextContent("Rover v2 is in phase 3 of 5.");
    reply({ say: "Asking Jarvis.", action: { grok: "how are the trading bots doing?" } });
    expect(screen.getByTestId("reply-text")).toHaveTextContent("Asking Jarvis.");
    expect(calls("open_target")).toHaveLength(0);
  });
});
