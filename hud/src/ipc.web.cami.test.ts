import { vi } from "vitest";
import { ipc } from "./ipc.web";

it("web Cami calls log in with the saved password, send Bearer, and re-login once on 401", async () => {
  const calls: { url: string; auth?: string }[] = [];
  let tasksSeen = 0;
  const f = vi.fn(async (url: string, init?: RequestInit) => {
    const auth = (init?.headers as Record<string, string> | undefined)?.Authorization;
    calls.push({ url, auth });
    if (url.endsWith("/api/login")) return new Response(JSON.stringify({ ok: true, token: `t${calls.length}` }));
    if (url.endsWith("/api/tasks") && tasksSeen++ === 0) return new Response("{}", { status: 401 });
    return new Response(JSON.stringify({ running: [], history: [], browser: null, live_url: "" }));
  });
  vi.stubGlobal("fetch", f);
  await ipc.saveSettings({ cami_api_password: "pw-fixture" });
  await expect(ipc.camiBoard!()).rejects.toThrow("set the Cami address");
  expect(f).not.toHaveBeenCalled(); // no address: the password is not posted anywhere
  await ipc.saveSettings({ cami_api_url: "https://your-box.your-tailnet.ts.net" });
  expect((await ipc.getSettings()).has_cami_password).toBe(true);
  expect((await ipc.camiTasks()).running).toEqual([]);
  expect(calls.map((c) => c.url)).toEqual([
    "https://your-box.your-tailnet.ts.net/api/login",
    "https://your-box.your-tailnet.ts.net/api/tasks",
    "https://your-box.your-tailnet.ts.net/api/login",
    "https://your-box.your-tailnet.ts.net/api/tasks",
  ]);
  expect(calls[1].auth).toBe("Bearer t1");
  expect(calls[3].auth).toBe("Bearer t3");
  vi.unstubAllGlobals();
  localStorage.clear();
});
