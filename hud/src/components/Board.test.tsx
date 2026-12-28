import { fireEvent, render, screen } from "@testing-library/react";
import { BoardDrawer, BoardPanel, NowFeed, statusLine } from "./Board";
import type { Board } from "../types";

const board: Board = {
  tasks: [{ id: "b1", title: "fix noVNC", owner: "edith", status: "running", step: "step 2/4", cost_usd: 0.4,
    updated: "2026-12-26T12:01:00", events: [{ at: "2026-12-26T12:00:00", who: "cami", what: "handed to edith" },
    { at: "2026-12-26T12:01:00", who: "karen", what: "approve push: gitleaks: 0 leaks" }] }],
  summary: ["Edith: fix noVNC (running, step 2/4)", "Jarvis: idle"],
};

it("lists board tasks and opens the who-did-what history", () => {
  const open = vi.fn();
  render(<BoardPanel board={board} error="" open={open} />);
  const row = screen.getByTestId("board-row");
  expect(row).toHaveTextContent("Edith");
  expect(row).toHaveTextContent("step 2/4");
  fireEvent.click(row);
  expect(open).toHaveBeenCalledWith("b1");
  render(<BoardDrawer task={board.tasks[0]} onClose={() => {}} />);
  expect(screen.getByTestId("board-events")).toHaveTextContent("Karen approve push");
});

it("Now feed shows one line per bot, and status lines read naturally", () => {
  render(<NowFeed board={board} />);
  expect(screen.getByTestId("now-feed").querySelectorAll("li")).toHaveLength(2);
  expect(statusLine(board.tasks[0])).toBe("Edith: fix noVNC, step 2/4 (running)");
});
