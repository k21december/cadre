/** value/total clamped to 0..1. A zero or missing total counts as full if anything is there. */
export function fraction(value: number | undefined, total: number | undefined): number {
  const v = Math.max(0, Number(value) || 0);
  const t = Number(total) || 0;
  if (t <= 0) return v > 0 ? 1 : 0;
  return Math.min(v / t, 1);
}

/** stroke-dasharray / stroke-dashoffset for an SVG progress ring of radius r. */
export function ringDash(value: number | undefined, total: number | undefined, r: number) {
  const circumference = 2 * Math.PI * r;
  return { circumference, offset: circumference * (1 - fraction(value, total)) };
}

export const money = (n: number | undefined) => `$${(Number(n) || 0).toFixed(2)}`;
