import { act, render, screen } from "@testing-library/react";
import { startRealtime, type RealtimeSession } from "../realtime";
import { VoicePanel } from "./VoicePanel";

vi.mock("../realtime", () => ({ startRealtime: vi.fn() }));
const start = vi.mocked(startRealtime);
const flush = () => act(async () => { for (let i = 0; i < 5; i++) await Promise.resolve(); });

it("window cami:talk (Mac Option+Space / wake word) starts the Talk session; removed on unmount", async () => {
  localStorage.clear();
  window.__hudMock!.reset();
  start.mockReset();
  start.mockResolvedValue({ close: vi.fn(), notify: vi.fn(), setMuted: vi.fn() } as RealtimeSession);
  const r = render(<VoicePanel />);
  await flush();
  expect(start).not.toHaveBeenCalled();
  await act(async () => { window.dispatchEvent(new CustomEvent("cami:talk")); });
  await flush();
  expect(start).toHaveBeenCalledTimes(1);
  expect(screen.getByTestId("voice-indicator")).toHaveAttribute("data-mode", "listening");
  r.unmount();
  window.dispatchEvent(new CustomEvent("cami:talk"));
  await flush();
  expect(start).toHaveBeenCalledTimes(1);
});

it("a Talk that fails at once still paints 'connecting' before standby", async () => {
  localStorage.clear();
  window.__hudMock!.reset();
  start.mockReset();
  start.mockRejectedValue(new Error("no key"));
  const r = render(<VoicePanel />);
  await flush();
  const seen: (string | null)[] = [];
  const mode = () => screen.getByTestId("voice-indicator").getAttribute("data-mode");
  const mo = new MutationObserver(() => seen.push(mode()));
  mo.observe(document.body, { subtree: true, childList: true, attributes: true });
  await act(async () => { window.dispatchEvent(new CustomEvent("cami:talk")); for (let i = 0; i < 5; i++) await Promise.resolve(); });
  mo.disconnect();
  expect(seen).toContain("connecting");
  expect(mode()).toBe("standby");
  r.unmount();
});
