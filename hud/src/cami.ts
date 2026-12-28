/** Cami daemon replies arrive on the same reply topic as council replies, but as JSON:
 *  {"cami":1,"say","show","action","task_id","needs_approval"}. Council replies stay plain text. */
export interface CamiReply {
  say: string;
  show: string;
  action: Record<string, unknown> | null;
  task_id: string | null;
  needs_approval: boolean;
}

const str = (v: unknown) => (typeof v === "string" ? v : "");

/** The Cami reply inside a reply text, or null when it is a plain council reply. */
export function parseCamiReply(text: string): CamiReply | null {
  let v: unknown;
  try {
    v = JSON.parse(text);
  } catch {
    return null;
  }
  if (!v || typeof v !== "object" || Array.isArray(v) || (v as { cami?: unknown }).cami !== 1) return null;
  const o = v as Record<string, unknown>;
  const action = o.action && typeof o.action === "object" && !Array.isArray(o.action) ? (o.action as Record<string, unknown>) : null;
  return { say: str(o.say), show: str(o.show), action, task_id: str(o.task_id) || null, needs_approval: o.needs_approval === true };
}

/** Actions the HUD performs itself; ipc.openTarget still validates them. */
export const isOpenAction = (a: Record<string, unknown> | null): a is Record<string, unknown> =>
  !!a && ("open" in a || "open_app" in a);
