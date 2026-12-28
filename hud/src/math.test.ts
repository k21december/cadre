import { fraction, ringDash } from "./math";

describe("fraction", () => {
  it("handles zero, partial, goal, over and missing totals", () => {
    expect(fraction(0, 3)).toBe(0);
    expect(fraction(2, 3)).toBeCloseTo(2 / 3);
    expect(fraction(3, 3)).toBe(1);
    expect(fraction(4, 3)).toBe(1);
    expect(fraction(0, 0)).toBe(0);
    expect(fraction(2, 0)).toBe(1);
    expect(fraction(undefined, undefined)).toBe(0);
    expect(fraction(-5, 3)).toBe(0);
  });
});

describe("ringDash", () => {
  const c = 2 * Math.PI * 30;
  it("maps fraction to dash offset", () => {
    expect(ringDash(0, 3, 30)).toEqual({ circumference: c, offset: c });
    expect(ringDash(2, 3, 30).offset).toBeCloseTo(c / 3);
    expect(ringDash(3, 3, 30).offset).toBeCloseTo(0);
    expect(ringDash(9, 3, 30).offset).toBeCloseTo(0);
    expect(ringDash(0, 0, 30).offset).toBe(c);
    expect(ringDash(undefined, undefined, 30).offset).toBe(c);
  });
});
