import { isStale, STALE_MS } from "./humanize";

it("isStale: 29 min fresh, 31 min stale, missing/garbage stale", () => {
  const now = Date.parse("2026-12-22T18:00:00Z");
  expect(STALE_MS).toBe(30 * 60 * 1000);
  expect(isStale("2026-12-22T17:31:00Z", now)).toBe(false);
  expect(isStale("2026-12-22T17:29:00Z", now)).toBe(true);
  expect(isStale(undefined, now)).toBe(true);
  expect(isStale("", now)).toBe(true);
  expect(isStale("not a date", now)).toBe(true);
});

it("box offline after 10 min", () => {
  const now = Date.parse("2026-12-22T18:00:00Z");
  expect(isStale("2026-12-22T17:51:00Z", now, 10 * 60 * 1000)).toBe(false);
  expect(isStale("2026-12-22T17:49:00Z", now, 10 * 60 * 1000)).toBe(true);
});
