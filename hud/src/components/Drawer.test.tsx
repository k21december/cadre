import { render, screen, within } from "@testing-library/react";
import sample from "../../fixtures/status.sample.json";
import type { Build } from "../types";
import { ThreadDrawer } from "./Drawer";

it("renders thread text as text, not HTML (xss)", () => {
  const payload = "<img src=x onerror=alert(1)>";
  const { container } = render(<ThreadDrawer sel={{ id: "x", title: "t" }} thread={payload} onClose={() => {}} />);
  expect(screen.getByTestId("thread-text").textContent).toBe(payload);
  expect(container.querySelector("img")).toBeNull();
});

it("shows phases and total cost for a build", () => {
  const b1 = sample.builds.find((b) => b.id === "b1") as Build;
  render(<ThreadDrawer sel={{ id: "b1", title: "docs-site", build: b1 }} thread={sample.threads.b1} onClose={() => {}} />);
  const rows = within(screen.getByTestId("phases-table")).getAllByRole("row").slice(1);
  expect(rows.map((r) => r.textContent)).toEqual([
    "Scaffoldclaudedone$0.50",
    "Parserclauderunning$0.75",
    "UIclaudepending$0.00",
    "Shipclaudepending$0.00",
  ]);
  expect(screen.getByTestId("total-cost")).toHaveTextContent("Total cost: $1.25");
});

it("shows a placeholder when there is no thread", () => {
  render(<ThreadDrawer sel={{ id: "x", title: "t" }} onClose={() => {}} />);
  expect(screen.getByTestId("thread-text")).toHaveTextContent("No thread for this item yet.");
});
