import type { ReactNode } from "react";

/** Small, safe Markdown -> React renderer for Cami's long answers. Builds React elements only (no innerHTML),
 *  so reply text can never inject markup. Supports: # headings, - / 1. lists, | tables |, ``` code ```,
 *  **bold**, `code`, [links](https://...) (http/https only, new tab) and bare https:// URLs.
 *  shortcut: no nested lists or block quotes; add them if Cami's answers start using them. */

const SAFE_URL = /^https?:\/\/[^\s<>"']+$/i;
const INLINE = /(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\([^)\s]+\)|https?:\/\/[^\s<>()"']+)/g;

const link = (href: string, text: string, key: number) =>
  SAFE_URL.test(href)
    ? <a key={key} href={href} target="_blank" rel="noopener noreferrer">{text}</a>
    : <span key={key}>{text}</span>;

export function inline(text: string): ReactNode[] {
  return text.split(INLINE).filter(Boolean).map((p, i) => {
    if (p.startsWith("**") && p.endsWith("**") && p.length > 4) return <strong key={i}>{p.slice(2, -2)}</strong>;
    if (p.startsWith("`") && p.endsWith("`") && p.length > 2) return <code key={i}>{p.slice(1, -1)}</code>;
    const m = /^\[([^\]]+)\]\(([^)\s]+)\)$/.exec(p);
    if (m) return link(m[2], m[1], i);
    if (/^https?:\/\//i.test(p)) {
      const url = p.replace(/[.,;:!?]+$/, "");  // trailing sentence punctuation is not part of the link
      return [link(url, url, i), p.slice(url.length)];
    }
    return p;
  }).flat();
}

const cells = (row: string) => row.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
const isSep = (row: string) => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(row);

export function Markdown({ text }: { text: string }) {
  const lines = text.replace(/\r\n?/g, "\n").split("\n");
  const out: ReactNode[] = [];
  let i = 0;
  while (i < lines.length) {
    const l = lines[i];
    const k = out.length;
    if (/^\s*```/.test(l)) {
      const body: string[] = [];
      for (i++; i < lines.length && !/^\s*```/.test(lines[i]); i++) body.push(lines[i]);
      i++;
      out.push(<pre key={k} className="md-code"><code>{body.join("\n")}</code></pre>);
    } else if (/^#{1,6}\s/.test(l)) {
      const n = Math.min(4, l.match(/^#+/)![0].length + 1);  // # -> h2: the page already has the h1
      const H = `h${n}` as "h2" | "h3" | "h4";
      out.push(<H key={k} className="md-h">{inline(l.replace(/^#+\s*/, ""))}</H>);
      i++;
    } else if (/^\s*([-*•])\s+/.test(l) || /^\s*\d+[.)]\s+/.test(l)) {
      const ordered = /^\s*\d+[.)]\s+/.test(l);
      const re = ordered ? /^\s*\d+[.)]\s+/ : /^\s*[-*•]\s+/;
      const items: ReactNode[] = [];
      for (; i < lines.length && re.test(lines[i]); i++) items.push(<li key={i}>{inline(lines[i].replace(re, ""))}</li>);
      out.push(ordered ? <ol key={k}>{items}</ol> : <ul key={k}>{items}</ul>);
    } else if (l.includes("|") && i + 1 < lines.length && isSep(lines[i + 1])) {
      const head = cells(l);
      const rows: string[][] = [];
      for (i += 2; i < lines.length && lines[i].includes("|") && lines[i].trim(); i++) rows.push(cells(lines[i]));
      out.push(
        <div key={k} className="md-table-wrap"><table className="md-table">
          <thead><tr>{head.map((c, j) => <th key={j}>{inline(c)}</th>)}</tr></thead>
          <tbody>{rows.map((r, ri) => <tr key={ri}>{r.map((c, j) => <td key={j}>{inline(c)}</td>)}</tr>)}</tbody>
        </table></div>);
    } else if (!l.trim()) {
      i++;
    } else {
      const para: string[] = [];
      for (; i < lines.length && lines[i].trim() && !/^(#{1,6}\s|\s*```|\s*[-*•]\s+|\s*\d+[.)]\s+)/.test(lines[i])
        && !(lines[i].includes("|") && i + 1 < lines.length && isSep(lines[i + 1])); i++) para.push(lines[i]);
      out.push(<p key={k}>{inline(para.join(" "))}</p>);
    }
  }
  return <div className="md">{out}</div>;
}
