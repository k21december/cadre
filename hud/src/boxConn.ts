export const BOX_PROBE_MS = 4000;

/** True when the box answers. The Mac shell checks natively; the web does an opaque no-cors fetch (any response = reachable). */
export async function probeBox(apiUrl: string | undefined, timeoutMs = BOX_PROBE_MS): Promise<boolean> {
  const native = window.__CAMI_NATIVE__;
  if (native?.boxStatus) {
    try { return (await native.boxStatus()).reachable === true; } catch { return false; }
  }
  const base = (apiUrl || "").trim().replace(/\/+$/, "");
  if (!/^https?:\/\//i.test(base)) return false;
  const ac = new AbortController();
  const t = setTimeout(() => ac.abort(), timeoutMs);
  try {
    await fetch(`${base}/api/health`, { mode: "no-cors", cache: "no-store", signal: ac.signal });
    return true;
  } catch {
    return false;
  } finally {
    clearTimeout(t);
  }
}
