import { act, fireEvent, render, screen } from "@testing-library/react";
import { vi } from "vitest";
import { ReadyPanel } from "./panels";

const READY = [
  { id: "a1", kind: "deploy", title: "Deploy docs-site" },
  { kind: "email", title: "No id here" },
];

function setup(run = vi.fn(async (t: string) => `Sent: ${t}`)) {
  render(<ReadyPanel ready={READY} pulsing={new Set()} open={vi.fn()} run={run} />);
  return run;
}

describe("ReadyPanel per-item buttons", () => {
  it("Approve and Skip post approve_item / skip_item with the id", async () => {
    const run = setup();
    await act(async () => { fireEvent.click(screen.getByTestId("approve-item-a1")); });
    expect(run).toHaveBeenLastCalledWith("approve_item a1");
    expect(screen.getByTestId("ready-result")).toHaveTextContent("Sent: approve_item a1");
    expect(screen.getByTestId("item-a1").closest("li")).toHaveClass("sent");
    await act(async () => { fireEvent.click(screen.getByTestId("skip-item-a1")); });
    expect(run).toHaveBeenLastCalledWith("skip_item a1");
  });

  it("disables the row's buttons while in flight and does not mark sent on Error", async () => {
    let finish!: (v: string) => void;
    const run = setup(vi.fn(() => new Promise<string>((r) => { finish = r; })));
    fireEvent.click(screen.getByTestId("approve-item-a1"));
    expect(screen.getByTestId("approve-item-a1")).toBeDisabled();
    expect(screen.getByTestId("skip-item-a1")).toBeDisabled();
    await act(async () => { finish("Error: offline"); });
    expect(screen.getByTestId("approve-item-a1")).toBeEnabled();
    expect(screen.getByTestId("item-a1").closest("li")).not.toHaveClass("sent");
    expect(run).toHaveBeenCalledTimes(1);
  });

  it("gives an item with no id no per-item buttons", () => {
    setup();
    expect(screen.getAllByTestId(/^approve-item-/)).toHaveLength(1);
    expect(screen.getAllByTestId(/^skip-item-/)).toHaveLength(1);
  });

  it("Approve all still needs the confirm click", async () => {
    const run = setup();
    fireEvent.click(screen.getByTestId("approve-all"));
    expect(run).not.toHaveBeenCalled();
    await act(async () => { fireEvent.click(screen.getByTestId("approve-confirm")); });
    expect(run).toHaveBeenCalledWith("approve all");
  });
});
