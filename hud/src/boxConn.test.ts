import { vi } from "vitest";
import { probeBox } from "./boxConn";

afterEach(() => { vi.unstubAllGlobals(); delete window.__CAMI_NATIVE__; vi.useRealTimers(); });

it("reachable when the no-cors fetch resolves", async () => {
  const f = vi.fn().mockResolvedValue(new Response(null));
  vi.stubGlobal("fetch", f);
  expect(await probeBox("http://box.ts.net:8787/")).toBe(true);
  expect(f.mock.calls[0][0]).toBe("http://box.ts.net:8787/api/health");
  expect(f.mock.calls[0][1]).toMatchObject({ mode: "no-cors", cache: "no-store" });
});

it("not reachable on timeout", async () => {
  vi.useFakeTimers();
  vi.stubGlobal("fetch", (_u: string, o: RequestInit) => new Promise((_r, rej) => o.signal!.addEventListener("abort", () => rej(new Error("aborted")))));
  const p = probeBox("http://localhost:8787");
  await vi.advanceTimersByTimeAsync(4000);
  expect(await p).toBe(false);
});

it("not reachable with no URL configured (no fetch)", async () => {
  const f = vi.fn();
  vi.stubGlobal("fetch", f);
  expect(await probeBox(undefined)).toBe(false);
  expect(await probeBox("")).toBe(false);
  expect(f).not.toHaveBeenCalled();
});

it("uses the Mac shell's boxStatus when present", async () => {
  const f = vi.fn();
  vi.stubGlobal("fetch", f);
  window.__CAMI_NATIVE__ = { platform: "mac", boxStatus: async () => ({ reachable: true }), tailscaleConnect: async () => "", realtimeSession: vi.fn(), camiAct: vi.fn(), saveSettings: vi.fn() };
  expect(await probeBox(undefined)).toBe(true);
  window.__CAMI_NATIVE__!.boxStatus = async () => ({ reachable: false });
  expect(await probeBox("http://localhost:1")).toBe(false);
  expect(f).not.toHaveBeenCalled();
});
