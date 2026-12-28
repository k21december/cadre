import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { vi } from "vitest";
import userEvent from "@testing-library/user-event";
import { App } from "./App";
import { ipc } from "@ipc";

const mock = () => window.__hudMock!;
const SET = { has_password: true, has_ntfy_topic: true, status_url: "http://127.0.0.1/status.json" };
const runs = () => mock().calls.filter((c) => c.cmd === "run_command").map((c) => c.args.text);

async function renderApp() {
  const r = render(<App />);
  await act(async () => {}); // flush mount-time IPC promises
  return r;
}

beforeEach(() => mock().reset({ settings: SET }));

describe("command bar", () => {
  it.each([["metaKey"], ["ctrlKey"]])("%s+K opens it, Escape closes it", async (mod) => {
    await renderApp();
    expect(screen.queryByTestId("command-bar")).toBeNull();
    fireEvent.keyDown(window, { key: "k", [mod]: true });
    expect(screen.getByTestId("command-bar")).toBeInTheDocument();
    fireEvent.keyDown(screen.getByTestId("command-input"), { key: "Escape" });
    expect(screen.queryByTestId("command-bar")).toBeNull();
  });

  it("Enter runs the text and shows the result", async () => {
    const user = userEvent.setup();
    await renderApp();
    fireEvent.keyDown(window, { key: "k", metaKey: true });
    await user.type(screen.getByTestId("command-input"), "what is due today{Enter}");
    expect(mock().calls).toContainEqual({ cmd: "run_command", args: { text: "what is due today" } });
    expect(await screen.findByTestId("command-result")).toHaveTextContent("Asked Cami: what is due today");
  });
});

it("empty status renders empty states", async () => {
  mock().reset({ status: {}, settings: SET });
  await renderApp();
  expect(screen.getByText("Nothing needs you right now.")).toBeInTheDocument();
  expect(screen.getByText("No builds.")).toBeInTheDocument();
  expect(screen.getByText("Nothing waiting for approval.")).toBeInTheDocument();
});

describe("approve all", () => {
  it("needs a confirm before running", async () => {
    const user = userEvent.setup();
    await renderApp();
    await user.click(screen.getByTestId("approve-all"));
    expect(runs()).not.toContain("approve all");
    await user.click(screen.getByTestId("approve-confirm"));
    await waitFor(() => expect(runs()).toContain("approve all"));
  });

  it("cancel hides the confirm without running", async () => {
    const user = userEvent.setup();
    await renderApp();
    await user.click(screen.getByTestId("approve-all"));
    await user.click(screen.getByTestId("approve-cancel"));
    expect(screen.queryByTestId("approve-confirm")).toBeNull();
    expect(screen.getByTestId("approve-all")).toBeInTheDocument();
    expect(runs()).toEqual([]);
  });
});

it("no status and missing settings opens settings first", async () => {
  mock().reset({ status: null, settings: { has_password: false } });
  await renderApp();
  expect(screen.getByTestId("settings")).toBeInTheDocument();
});

it("settings save sends fields, says saved, clears secrets", async () => {
  const user = userEvent.setup();
  await renderApp();
  await user.click(screen.getByTestId("open-settings"));
  await user.type(screen.getByTestId("set-password"), "pw-invented");
  await user.type(screen.getByTestId("set-ntfy-topic"), "topic-invented");
  await user.click(screen.getByTestId("settings-save"));
  expect(await screen.findByText("saved")).toBeInTheDocument();
  const save = mock().calls.find((c) => c.cmd === "save_settings");
  expect(save?.args.fields).toEqual(expect.arrayContaining(["password", "ntfy_topic"]));
  expect(screen.getByTestId("set-password")).toHaveValue("");
  expect(screen.getByTestId("set-ntfy-topic")).toHaveValue("");
});

it("reply shows and tries OpenAI TTS then falls back to local speak", async () => {
  await renderApp();
  act(() => mock().reply("hi"));
  expect(screen.getByTestId("reply-text")).toHaveTextContent("hi");
  await waitFor(() =>
    expect(mock().calls).toContainEqual({ cmd: "tts_audio", args: { text: "hi", voice: "nova" } })
  );
  await waitFor(() =>
    expect(mock().calls).toContainEqual({ cmd: "speak", args: { text: "hi" } })
  );
});

it("mute toggle stops audio and persists muted setting", async () => {
  const user = userEvent.setup();
  await renderApp();
  await user.click(screen.getByTestId("mute-toggle"));
  await waitFor(() =>
    expect(mock().calls).toContainEqual({ cmd: "save_settings", args: { fields: ["muted"] } })
  );
  expect(mock().calls).toContainEqual({ cmd: "stop_speaking", args: {} });
});

it("settings defaults: nova voice, wake word off, reduce motion off", async () => {
  const user = userEvent.setup();
  await renderApp();
  await user.click(screen.getByTestId("open-settings"));
  expect(screen.getByTestId("set-voice")).toHaveValue("nova");
  expect(screen.getByTestId("set-wake-word")).not.toBeChecked();
  expect(screen.getByTestId("set-reduce-motion")).not.toBeChecked();
});

it("Enter in an answer box runs answer <qid> <text>", async () => {
  const user = userEvent.setup();
  await renderApp();
  await user.type(screen.getByTestId("answer-q1"), "yes please{Enter}");
  await waitFor(() => expect(runs()).toContain("answer q1 yes please"));
  await waitFor(() => expect(screen.getByTestId("answer-q1")).toHaveValue(""));
});

describe("Cami reply timeout", () => {
  it("shows the offline message 20 s after an ask with no reply", async () => {
    await renderApp();
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      fireEvent.keyDown(window, { key: "k", metaKey: true });
      fireEvent.change(screen.getByTestId("command-input"), { target: { value: "how are you" } });
      fireEvent.keyDown(screen.getByTestId("command-input"), { key: "Enter" });
      await act(async () => { await vi.advanceTimersByTimeAsync(10); });
      await act(async () => { await vi.advanceTimersByTimeAsync(19900); });
      expect(screen.queryByText("Cami didn't answer: box offline?")).toBeNull();
      await act(async () => { await vi.advanceTimersByTimeAsync(200); });
      expect(screen.getByTestId("reply-text")).toHaveTextContent("Cami didn't answer: box offline?");
    } finally {
      vi.useRealTimers();
    }
  });

  it("a reply before 20 s cancels the timeout", async () => {
    await renderApp();
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      fireEvent.keyDown(window, { key: "k", metaKey: true });
      fireEvent.change(screen.getByTestId("command-input"), { target: { value: "how are you" } });
      fireEvent.keyDown(screen.getByTestId("command-input"), { key: "Enter" });
      await act(async () => { await vi.advanceTimersByTimeAsync(10); });
      act(() => mock().reply("Doing well, thanks."));
      await act(async () => { await vi.advanceTimersByTimeAsync(25000); });
      expect(screen.getByTestId("reply-text")).toHaveTextContent("Doing well, thanks.");
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("update banner", () => {
  const available = () => vi.spyOn(ipc, "checkUpdate").mockResolvedValue({ available: true, version: "9.9.9" });
  afterEach(() => vi.restoreAllMocks());

  it("shows the version; one click installs, once", async () => {
    const check = available();
    const install = vi.spyOn(ipc, "installUpdate").mockReturnValue(new Promise(() => {}));
    await renderApp();
    expect(screen.getByTestId("update-banner")).toHaveTextContent("v9.9.9 is ready");
    const button = screen.getByRole("button", { name: "Update available — Install & Restart" });
    await userEvent.click(button);
    expect(button).toBeDisabled();
    expect(screen.getByTestId("update-banner-msg")).toHaveTextContent("Downloading and installing");
    expect(install).toHaveBeenCalledTimes(1);
    expect(check).toHaveBeenCalledTimes(1);
  });

  it("shows why an install failed and lets you retry", async () => {
    available();
    vi.spyOn(ipc, "installUpdate").mockRejectedValue("bad signature");
    await renderApp();
    await userEvent.click(screen.getByTestId("update-banner-install"));
    expect(screen.getByTestId("update-banner-msg")).toHaveTextContent("Install failed: bad signature");
    expect(screen.getByTestId("update-banner-install")).toBeEnabled();
  });

  it("is absent when up to date", async () => {
    await renderApp();
    expect(screen.queryByTestId("update-banner")).toBeNull();
  });

  it("is absent, and the HUD still renders, when the check fails", async () => {
    vi.spyOn(ipc, "checkUpdate").mockRejectedValue("404");
    vi.spyOn(console, "warn").mockImplementation(() => {});
    await renderApp();
    expect(screen.queryByTestId("update-banner")).toBeNull();
    expect(screen.getByTestId("home-stats")).toBeInTheDocument();
  });
});
