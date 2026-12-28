import { vi } from "vitest";
import { ipc, setPassword } from "./ipc.web";

afterEach(() => { delete window.__CAMI_NATIVE__; });

it("realtime voice and cami_act use the Mac shell bridge when present", async () => {
  const sess = { client_secret: "ek_x", expires_at: 1, model: "m" };
  const realtimeSession = vi.fn().mockResolvedValue(sess);
  const camiAct = vi.fn().mockResolvedValue({ say: "hi", show: "hi", action: null, task_id: null });
  window.__CAMI_NATIVE__ = { platform: "mac", boxStatus: vi.fn(), tailscaleConnect: vi.fn(), realtimeSession, camiAct, saveSettings: vi.fn() };
  await expect(ipc.realtimeSession("m", "nova")).resolves.toEqual(sess);
  expect(realtimeSession).toHaveBeenCalledWith("m", "nova");
  await expect(ipc.camiAct("open mail")).resolves.toMatchObject({ say: "hi" });
  expect(camiAct).toHaveBeenCalledWith("open mail");
  await expect(ipc.wakeStart()).rejects.toThrow("wake word needs the Mac app");
});

it("a newly typed password and the box URL are mirrored to the Mac Keychain settings, once", async () => {
  const saveSettings = vi.fn().mockResolvedValue(null);
  window.__CAMI_NATIVE__ = { platform: "mac", boxStatus: vi.fn(), tailscaleConnect: vi.fn(), realtimeSession: vi.fn(), camiAct: vi.fn(), saveSettings };
  localStorage.clear();
  setPassword("pw-1", true);
  setPassword("pw-1", true); // same value again (e.g. the bridge-seeded one): no second Keychain write
  expect(saveSettings).toHaveBeenCalledTimes(1);
  expect(saveSettings).toHaveBeenCalledWith({ password: "pw-1" });
  await ipc.saveSettings({ cami_api_url: "https://box.example.ts.net" });
  expect(saveSettings).toHaveBeenLastCalledWith({ cami_api_url: "https://box.example.ts.net" });
});
