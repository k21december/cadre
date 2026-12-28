import { act, render, screen } from "@testing-library/react";
import sample from "../fixtures/status.sample.json";
import { App } from "./App";

afterEach(() => vi.useRealTimers());

it("pulses only the changed panel for exactly 1200 ms", async () => {
  window.__hudMock!.reset({ settings: { has_password: true, has_ntfy_topic: true, status_url: "http://127.0.0.1/status.json" } });
  vi.useFakeTimers();
  render(<App />);
  await act(async () => {}); // flush the mount-time getStatus/getSettings promises
  // The initial load uses setData (no pulse), so nothing pulses yet.
  expect(screen.getByTestId("panel-needs")).not.toHaveClass("pulse");

  act(() => window.__hudMock!.push(sample, ["needs"]));
  expect(screen.getByTestId("panel-needs")).toHaveClass("pulse");
  expect(screen.getByTestId("panel-ready")).not.toHaveClass("pulse");

  act(() => vi.advanceTimersByTime(1199));
  expect(screen.getByTestId("panel-needs")).toHaveClass("pulse");
  act(() => vi.advanceTimersByTime(1));
  expect(screen.getByTestId("panel-needs")).not.toHaveClass("pulse");
});
