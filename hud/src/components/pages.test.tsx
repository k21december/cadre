import { act, fireEvent, render, screen } from "@testing-library/react";
import { Pager } from "./Pager";
import { TopNeed } from "./pages";

const none = new Set<never>();
const run = async () => "Sent";

describe("Pager", () => {
  const pages = ["a", "b", "c"].map((id) => ({ id, label: id.toUpperCase(), body: <input aria-label={`in-${id}`} /> }));

  it("Left/Right keys move between pages, clamped at the ends, and dots jump", () => {
    render(<Pager pages={pages} />);
    const label = screen.getByTestId("page-label");
    fireEvent.keyDown(window, { key: "ArrowLeft" });
    expect(label).toHaveTextContent("A");
    fireEvent.keyDown(window, { key: "ArrowRight" });
    fireEvent.keyDown(window, { key: "ArrowRight" });
    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(label).toHaveTextContent("C");
    fireEvent.click(screen.getByRole("button", { name: "A" }));
    expect(label).toHaveTextContent("A");
    expect(screen.getByRole("button", { name: "A" })).toHaveAttribute("aria-current", "page");
  });

  it("ignores arrows while typing or with a modifier", () => {
    render(<Pager pages={pages} />);
    fireEvent.keyDown(screen.getByLabelText("in-a"), { key: "ArrowRight" });
    fireEvent.keyDown(window, { key: "ArrowRight", metaKey: true });
    expect(screen.getByTestId("page-label")).toHaveTextContent("A");
  });
});

it("TopNeed shows one need and jumps to a newly arrived one", () => {
  const q = (qid: string) => ({ qid, question: `Question ${qid}?` });
  const { rerender } = render(<TopNeed needs={[q("q1"), q("q2")]} pulsing={none} open={() => {}} run={run} />);
  expect(screen.getByTestId("need-q1")).toBeInTheDocument();
  expect(screen.queryByTestId("need-q2")).toBeNull();
  expect(screen.getByTestId("need-pos")).toHaveTextContent("1 of 2");
  act(() => rerender(<TopNeed needs={[q("q1"), q("q2"), q("q3")]} pulsing={none} open={() => {}} run={run} />));
  expect(screen.getByTestId("need-q3")).toBeInTheDocument();
  fireEvent.click(screen.getByTestId("need-prev"));
  expect(screen.getByTestId("need-q2")).toBeInTheDocument();
});
