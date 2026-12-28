import { render } from "@testing-library/react";
import { Markdown } from "./markdown";

it("renders headings, lists, tables, code, bold and safe links", () => {
  const text = [
    "# Plan", "Some **bold** and `code` text.", "", "- one", "- two", "", "1. first", "2. second", "",
    "| Task | Status |", "|---|---|", "| Docs | ready |", "| Search | done |", "",
    "```", "<b>raw</b>", "```", "See [the board](https://example.com/b) or https://example.com/x.",
  ].join("\n");
  const { container } = render(<Markdown text={text} />);
  expect(container.querySelector("h2")!.textContent).toBe("Plan");
  expect(container.querySelector("strong")!.textContent).toBe("bold");
  expect(container.querySelectorAll("ul li")).toHaveLength(2);
  expect(container.querySelectorAll("ol li")).toHaveLength(2);
  expect(container.querySelectorAll("tbody tr")).toHaveLength(2);
  expect(container.querySelector("th")!.textContent).toBe("Task");
  expect(container.querySelector("pre code")!.textContent).toBe("<b>raw</b>"); // text, not markup
  expect(container.querySelector("pre b")).toBeNull();
  const links = [...container.querySelectorAll("a")];
  expect(links.map((a) => a.getAttribute("href"))).toEqual(["https://example.com/b", "https://example.com/x"]);
  links.forEach((a) => { expect(a.target).toBe("_blank"); expect(a.rel).toContain("noopener"); });
});

it("never makes javascript: or other non-http links, and never injects HTML", () => {
  const { container } = render(<Markdown text={'[click](javascript:alert(1)) <img src=x onerror="alert(1)">'} />);
  expect(container.querySelector("a")).toBeNull();
  expect(container.querySelector("img")).toBeNull();
  expect(container.textContent).toContain("click");
});
