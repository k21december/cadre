import { useCallback, useEffect, useRef, useState } from "react";
import type { Panel } from "./types";

export const PULSE_MS = 1200;

/** Panels named in a status event's `changed` list pulse for PULSE_MS. */
export function usePulse() {
  const [pulsing, setPulsing] = useState<ReadonlySet<Panel>>(new Set());
  const timers = useRef(new Map<Panel, ReturnType<typeof setTimeout>>());

  const pulse = useCallback((panels: Panel[]) => {
    if (!panels.length) return;
    setPulsing((prev) => new Set([...prev, ...panels]));
    for (const p of panels) {
      clearTimeout(timers.current.get(p));
      timers.current.set(p, setTimeout(() => {
        timers.current.delete(p);
        setPulsing((prev) => { const next = new Set(prev); next.delete(p); return next; });
      }, PULSE_MS));
    }
  }, []);

  useEffect(() => () => timers.current.forEach(clearTimeout), []);
  return { pulsing, pulse };
}
