import type { ReactNode } from "react";
import type { Panel as PanelName } from "../types";

/** HUD frame: corner brackets, glowing border, and the .pulse class when its data changed. */
export function Panel(props: { name: PanelName | "tasks" | "live" | "board" | "ask" | "now"; title: string; pulsing: boolean; accent?: "red" | "blue"; children: ReactNode; extra?: ReactNode; testId?: string }) {
  const { name, title, pulsing, accent = "blue", children, extra, testId = `panel-${name}` } = props;
  return (
    <section className={`panel panel-${name} accent-${accent}${pulsing ? " pulse" : ""}`} data-panel={name} data-testid={testId} aria-label={title}>
      <span className="corner tl" /><span className="corner tr" /><span className="corner bl" /><span className="corner br" />
      <header className="panel-head"><h2>{title}</h2>{extra}</header>
      <div className="panel-body">{children}</div>
    </section>
  );
}

export const Empty = ({ children }: { children: ReactNode }) => <p className="empty">{children}</p>;
