import { useEffect, useRef, useState } from "react";

const reduced = () => typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;

/** Counts from the old value to the new one over ~600 ms (instant with reduced motion). */
export function AnimatedNumber({ value, testId }: { value: number; testId?: string }) {
  const [shown, setShown] = useState(value);
  const from = useRef(value);
  useEffect(() => {
    const start = from.current;
    from.current = value;
    if (start === value || reduced() || typeof requestAnimationFrame !== "function") { setShown(value); return; }
    let raf = 0;
    const t0 = performance.now();
    const step = (t: number) => {
      const k = Math.min((t - t0) / 600, 1);
      setShown(Math.round(start + (value - start) * k));
      if (k < 1) raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => { cancelAnimationFrame(raf); setShown(value); };
  }, [value]);
  return <span data-testid={testId} data-value={value}>{shown}</span>;
}
