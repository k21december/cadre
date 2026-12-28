import type { Activity } from "./types";

const MAX_HEADLINE_WORDS = 12;

function capWords(text: string, maxWords = MAX_HEADLINE_WORDS): string {
  const words = text.trim().split(/\s+/).filter(Boolean);
  if (words.length <= maxWords) return words.join(" ");
  return words.slice(0, maxWords).join(" ").replace(/[,;:\-]+$/, "") + "…";
}

function titleCase(s: string): string {
  return s ? s[0].toUpperCase() + s.slice(1) : s;
}

export function summarizeNeed(question?: string, ref?: string): string {
  const raw = (question ?? "").trim();
  if (!raw) return ref ? titleCase(ref.replace(/[:_]+/g, " ").trim()) : "Needs your decision";

  const deployMatch = raw.match(/^([a-z0-9_-]+):\s*(?:\1\s+)?is ready to deploy/i);
  if (deployMatch) {
    const name = titleCase(deployMatch[1]);
    return capWords(name + " is ready to deploy — needs keys & approval");
  }

  let clean = raw
    .replace(/Screenshot:\s*\S+/gi, "")
    .replace(/(?:\/[A-Za-z0-9._-]+){2,}/g, "")
    .replace(/\b[A-Z][A-Z0-9_]{3,}\b/g, "")
    .replace(/\b\d+\)\s*/g, "")
    .replace(/\s+/g, " ")
    .trim();

  const dupPrefix = clean.match(/^([A-Za-z0-9_-]+):\s*\1\b/i);
  if (dupPrefix) {
    clean = clean.slice(dupPrefix[1].length + 1).trim();
  }

  const firstSentence = clean.split(/(?<=[.?!])\s+/)[0] ?? clean;
  const trimmed = firstSentence.replace(/[,;:\s]+$/, "");
  return capWords(trimmed || raw);
}

function resolveItemLabel(id: string): string {
  return id.replace(/_-_/g, " — ").replace(/_/g, " ").replace(/\s+/g, " ").trim();
}

export function formatActivity(
  a: Activity,
  nowMs = Date.now(),
): { title: string; summary: string; relTime: string; rawText: string } {
  const raw = (a.text ?? "").trim();
  const id = (a.id ?? "").trim();

  let title = resolveItemLabel(id);
  let body = raw.replace(/^\[[^\]]+\]\s*/, "");

  const prefixMatch = body.match(/^([^:]{1,90}):\s*(.*)$/);
  if (prefixMatch) {
    const maybePrefix = prefixMatch[1].trim();
    const rest = prefixMatch[2].trim();
    if (maybePrefix === id || maybePrefix === title) {
      body = rest;
    } else if (!title && !/^(?:karen|council|claude)$/i.test(maybePrefix)) {
      title = maybePrefix.replace(/_-_/g, " — ").replace(/_/g, " ").trim();
      body = rest;
    }
  }

  body = body.replace(/^(?:karen|council|claude):\s*/i, "");

  let summary: string;
  const asked = /^asked [^(:]+\(q\d+\):\s*/i;   // "asked <owner> (q12): question"
  if (asked.test(body)) {
    const inner = body.replace(asked, "");
    summary = "Needs you: " + summarizeNeed(inner);
  } else if (/^approve:/i.test(body)) {
    const reason = body.replace(/^approve:\s*/i, "");
    summary = capWords("Approved — " + reason, 14);
  } else {
    const cleaned = body
      .replace(/Screenshot:\s*\S+/gi, "")
      .replace(/(?:\/[A-Za-z0-9._-]+){2,}/g, "")
      .replace(/\s+/g, " ")
      .trim();
    summary = capWords(cleaned || "Updated", 14);
  }

  if (!title) title = "Activity";
  if (/^(?:activity-\d+|a\d+)$/i.test(title)) {
    title = "";
  }

  return {
    title,
    summary,
    relTime: relativeTime(a.ts, nowMs),
    rawText: raw,
  };
}

export function relativeTime(ts?: string, nowMs = Date.now()): string {
  if (!ts) return "";
  const trimmed = ts.trim();
  if (!trimmed) return "";
  const normalized = /^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}/.test(trimmed)
    ? trimmed.replace(/\s+/, "T")
    : trimmed;
  const parsed = Date.parse(normalized);
  if (Number.isNaN(parsed)) return trimmed;
  const diffSec = Math.max(0, Math.floor((nowMs - parsed) / 1000));
  if (diffSec < 60) return "just now";
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return diffMin + "m ago";
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return diffHr + "h ago";
  const diffDay = Math.floor(diffHr / 24);
  if (diffDay < 30) return diffDay + "d ago";
  return new Date(parsed).toLocaleDateString([], { month: "short", day: "numeric" });
}

export const STALE_MS = 30 * 60 * 1000;

/** status.json older than 30 min (or missing/unparseable) means the publisher has probably stopped. */
export const OFFLINE_MS = 10 * 60 * 1000; // the box republishes status.json every 5 min

export function isStale(ts?: string, nowMs = Date.now(), maxMs = STALE_MS): boolean {
  const t = (ts || "").trim();
  const parsed = Date.parse(/^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}/.test(t) ? t.replace(/\s+/, "T") : t);
  return Number.isNaN(parsed) || nowMs - parsed > maxMs;
}
