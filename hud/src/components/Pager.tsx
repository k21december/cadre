import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

const editable = (t: EventTarget | null) =>
  t instanceof HTMLElement && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName));

/** Full-width pages in a native scroll-snap row: touch swipe (phone) and trackpad/horizontal wheel
 *  (Mac) come from the browser, Left/Right keys and the dots scroll it in code. */
export function Pager({ pages, goto }: {
  pages: { id: string; label: string; hot?: boolean; body: ReactNode }[];
  /** Jump to a page by id; bump n to jump again to the same one. */
  goto?: { id: string; n: number };
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [cur, setCur] = useState(0);
  const n = pages.length;

  const go = useCallback((i: number) => {
    const k = Math.max(0, Math.min(n - 1, i));
    setCur(k);
    const el = ref.current;
    el?.scrollTo?.({ left: k * el.clientWidth, behavior: "smooth" }); // jsdom has no scrollTo
  }, [n]);

  useEffect(() => {
    if (goto) go(pages.findIndex((p) => p.id === goto.id));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [goto?.n]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.altKey || editable(e.target)) return;
      if (document.querySelector(".overlay, .drawer")) return; // a dialog owns the keys
      if (e.key === "ArrowRight") { e.preventDefault(); go(cur + 1); }
      if (e.key === "ArrowLeft") { e.preventDefault(); go(cur - 1); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [cur, go]);

  const onScroll = () => {
    const el = ref.current;
    if (el && el.clientWidth) setCur(Math.round(el.scrollLeft / el.clientWidth));
  };

  return (
    <>
      <div className="pager" ref={ref} onScroll={onScroll} data-testid="pager">
        {pages.map((p, i) => (
          <section key={p.id} className={`page page-${p.id}`} data-testid={`page-${p.id}`} aria-label={p.label}
            aria-roledescription="page" data-active={i === cur}>
            <div className="page-inner">{p.body}</div>
          </section>
        ))}
      </div>
      <nav className="dots" aria-label="Pages" data-testid="dots">
        {pages.map((p, i) => (
          <button key={p.id} type="button" className={`dot-btn${i === cur ? " on" : ""}${p.hot ? " hot" : ""}`}
            data-page-btn={p.id} aria-label={p.label} aria-current={i === cur ? "page" : undefined} title={p.label}
            onClick={() => go(i)} />
        ))}
        <span className="dots-label" data-testid="page-label">{pages[cur]?.label}</span>
      </nav>
    </>
  );
}
