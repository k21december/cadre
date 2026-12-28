import { ringDash } from "../math";

/** SVG progress ring; the arc length comes from ringDash so the math is unit-tested. */
export function Ring({ value, total, size = 72, label, sub }: { value: number; total: number; size?: number; label: string; sub?: string }) {
  const r = 30;
  const { circumference, offset } = ringDash(value, total, r);
  return (
    <svg className="ring" width={size} height={size} viewBox="0 0 72 72" aria-hidden="true">
      <circle cx="36" cy="36" r={r} className="ring-track" />
      <circle cx="36" cy="36" r={r} className="ring-fill" strokeDasharray={circumference} strokeDashoffset={offset} transform="rotate(-90 36 36)" />
      <text x="36" y={sub ? 36 : 40} textAnchor="middle" className="ring-label">{label}</text>
      {sub && <text x="36" y="48" textAnchor="middle" className="ring-sub">{sub}</text>}
    </svg>
  );
}
