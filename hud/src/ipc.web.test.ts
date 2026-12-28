import { ipc } from "./ipc.web";

it("Mac-only calls fail closed with a clear message", async () => {
  const errs: string[] = [];
  const off = await ipc.on("wake-error", (p) => errs.push(p.message));
  await expect(ipc.realtimeSession("m", "v")).rejects.toThrow("realtime voice needs the Mac app");
  await expect(ipc.camiAct("hi")).rejects.toThrow("needs the Mac app");
  await expect(ipc.wakeStart()).rejects.toThrow("wake word needs the Mac app");
  expect(errs).toEqual(["wake word needs the Mac app"]);
  await expect(ipc.wakeStop()).resolves.toBeUndefined();
  off();
});
