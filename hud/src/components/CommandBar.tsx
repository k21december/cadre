import { useEffect, useRef, useState } from "react";

/** Cmd+K / Ctrl+K overlay. Enter runs the text through runCommand (the one parser). */
export function CommandBar({ hint, result, onSubmit, onClose }: {
  hint?: string; result?: string; onSubmit: (text: string) => void; onClose: () => void;
}) {
  const [text, setText] = useState("");
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => { input.current?.focus(); }, []);
  return (
    <div className="overlay" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="command-bar" data-testid="command-bar" role="dialog" aria-label="Command bar">
        <input ref={input} data-testid="command-input" aria-label="Command" value={text}
          placeholder="approve all · answer q1 yes · or ask anything"
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Escape") { e.preventDefault(); onClose(); }
            else if (e.key === "Enter" && text.trim()) { e.preventDefault(); onSubmit(text); setText(""); }
          }} />
        {hint && <p className="hint" data-testid="command-hint">{hint}</p>}
        {result && <p className="result" data-testid="command-result">{result}</p>}
      </div>
    </div>
  );
}
