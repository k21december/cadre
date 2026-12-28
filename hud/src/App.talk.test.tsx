import { act, render } from "@testing-library/react";
import { App } from "./App";

const listens = () => window.__hudMock!.calls.filter((c) => c.cmd === "listen_voice").length;

it("window cami:talk (Mac Option+Space / wake word) starts voice; removed on unmount", async () => {
  window.__hudMock!.reset({ settings: { has_password: true, has_ntfy_topic: true, status_url: "http://127.0.0.1/s.json" } });
  const r = render(<App />);
  await act(async () => {});
  expect(listens()).toBe(0);
  await act(async () => { window.dispatchEvent(new CustomEvent("cami:talk")); });
  expect(listens()).toBe(1);
  r.unmount();
  window.dispatchEvent(new CustomEvent("cami:talk"));
  expect(listens()).toBe(1);
});
