import { createGate, type Mode } from "./conversation";
import type { RealtimeSession } from "./realtime";

const fakeSession = (): RealtimeSession => ({ close: vi.fn(), notify: vi.fn(), setMuted: vi.fn() });

function setup(startSession: () => Promise<RealtimeSession> = async () => fakeSession()) {
  const modes: Mode[] = [];
  const d = {
    startSession: vi.fn(startSession),
    wakeStart: vi.fn(async () => {}),
    wakeStop: vi.fn(async () => {}),
    onMode: (m: Mode) => modes.push(m),
    onError: vi.fn(),
  };
  return { gate: createGate(d), d, modes };
}
const flush = async () => { for (let i = 0; i < 5; i++) await Promise.resolve(); };

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

it("standby only runs the wake listener and never starts a session", async () => {
  const { gate, d } = setup();
  gate.start();
  expect(gate.mode).toBe("standby");
  expect(d.wakeStart).toHaveBeenCalledTimes(1);
  gate.activity();
  await vi.advanceTimersByTimeAsync(120_000);
  expect(d.startSession).not.toHaveBeenCalled();
  expect(gate.mode).toBe("standby");
});

it("wake stops the wake listener before starting the session", async () => {
  const order: string[] = [];
  const { gate, d } = setup(async () => { order.push("start"); return fakeSession(); });
  d.wakeStop.mockImplementation(async () => { order.push("stop"); });
  gate.start();
  gate.wake();
  expect(gate.mode).toBe("connecting");
  await flush();
  expect(order).toEqual(["stop", "start"]);
  expect(gate.mode).toBe("conversation");
  expect(gate.session).not.toBeNull();
});

it("wake from off does nothing", async () => {
  const { gate, d } = setup();
  gate.wake();
  await flush();
  expect(d.startSession).not.toHaveBeenCalled();
  expect(gate.mode).toBe("off");
});

it("19.9 s of silence stays; 20 s closes the session, restarts the wake listener and returns to standby", async () => {
  const { gate, d } = setup();
  gate.start();
  gate.wake();
  await flush();
  const s = gate.session!;
  await vi.advanceTimersByTimeAsync(19_900);
  expect(gate.mode).toBe("conversation");
  expect(s.close).not.toHaveBeenCalled();
  await vi.advanceTimersByTimeAsync(100);
  expect(gate.mode).toBe("standby");
  expect(s.close).toHaveBeenCalledTimes(1);
  expect(d.wakeStart).toHaveBeenCalledTimes(2);
  expect(gate.session).toBeNull();
});

it("activity resets the timer, so follow-ups need no wake word", async () => {
  const { gate, d } = setup();
  gate.start();
  gate.wake();
  await flush();
  for (let i = 0; i < 5; i++) {
    await vi.advanceTimersByTimeAsync(15_000);
    gate.activity();
  }
  expect(gate.mode).toBe("conversation");
  expect(d.startSession).toHaveBeenCalledTimes(1);
  await vi.advanceTimersByTimeAsync(19_999);
  expect(gate.mode).toBe("conversation");
  await vi.advanceTimersByTimeAsync(1);
  expect(gate.mode).toBe("standby");
});

it("talkNow skips the wake word from standby", async () => {
  const { gate, d } = setup();
  gate.start();
  gate.talkNow();
  await flush();
  expect(d.startSession).toHaveBeenCalledTimes(1);
  expect(gate.mode).toBe("conversation");
});

it("double wake and wake while connecting start one session", async () => {
  let resolve!: (s: RealtimeSession) => void;
  const { gate, d } = setup(() => new Promise((r) => { resolve = r; }));
  gate.start();
  gate.wake();
  gate.wake();
  await flush();
  gate.wake();
  resolve(fakeSession());
  await flush();
  gate.wake();
  await flush();
  expect(d.startSession).toHaveBeenCalledTimes(1);
  expect(gate.mode).toBe("conversation");
});

describe("mic off", () => {
  it("from standby stops the wake listener", () => {
    const { gate, d } = setup();
    gate.start();
    gate.setMicOff(true);
    expect(gate.mode).toBe("off");
    expect(d.wakeStop).toHaveBeenCalledTimes(1);
    gate.setMicOff(false);
    expect(gate.mode).toBe("standby");
    expect(d.wakeStart).toHaveBeenCalledTimes(2);
  });

  it("from off stays off", () => {
    const { gate, d, modes } = setup();
    gate.setMicOff(true);
    expect(gate.mode).toBe("off");
    expect(modes).toEqual([]);
    expect(d.wakeStop).not.toHaveBeenCalled();
  });

  it("from conversation closes the session and the silence timer", async () => {
    const { gate, d } = setup();
    gate.start();
    gate.wake();
    await flush();
    const s = gate.session!;
    gate.setMicOff(true);
    expect(s.close).toHaveBeenCalledTimes(1);
    expect(gate.mode).toBe("off");
    await vi.advanceTimersByTimeAsync(30_000);
    expect(gate.mode).toBe("off");
    expect(d.wakeStart).toHaveBeenCalledTimes(1);
  });

  it("during connecting closes the session when it arrives", async () => {
    let resolve!: (s: RealtimeSession) => void;
    const { gate } = setup(() => new Promise((r) => { resolve = r; }));
    gate.start();
    gate.wake();
    await flush();
    expect(gate.mode).toBe("connecting");
    gate.setMicOff(true);
    const s = fakeSession();
    resolve(s);
    await flush();
    expect(s.close).toHaveBeenCalledTimes(1);
    expect(gate.mode).toBe("off");
    expect(gate.session).toBeNull();
  });
});

it("a failed startSession returns to standby with an error", async () => {
  const { gate, d } = setup(async () => { throw new Error("mic permission denied"); });
  gate.start();
  gate.wake();
  await flush();
  expect(gate.mode).toBe("standby");
  expect(d.onError).toHaveBeenCalledWith("mic permission denied");
  expect(d.wakeStart).toHaveBeenCalledTimes(2);
});

it("hangUp from a server close returns to standby", async () => {
  const { gate } = setup();
  gate.start();
  gate.wake();
  await flush();
  gate.hangUp();
  expect(gate.mode).toBe("standby");
});
