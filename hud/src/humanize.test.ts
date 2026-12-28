import { describe, expect, it } from "vitest";
import { formatActivity, relativeTime, summarizeNeed } from "./humanize";

describe("summarizeNeed", () => {
  it("produces <= 12 words with no file paths or env keys", () => {
    const q = "notes: Notes is ready to deploy, but I need 3 things from you. 1) Fill the 6 empty slots in /srv/projects/notes/.env.deploy.local: SUPABASE_ACCESS_TOKEN, VERCEL_TOKEN.";
    const s = summarizeNeed(q);
    expect(s.split(/\s+/).length).toBeLessThanOrEqual(12);
    expect(s).not.toContain("/srv");
    expect(s).not.toContain("SUPABASE_ACCESS_TOKEN");
    expect(s.toLowerCase()).toContain("notes");
  });
});

describe("formatActivity", () => {
  it("formats screenshot lines and relative times cleanly", () => {
    const now = Date.parse("2026-12-22T18:00:00");
    const row = formatActivity({
      id: "docs_site",
      ts: "2026-12-22 16:00",
      text: "docs_site: Page checked. Screenshot: /srv/shots/docs_site.png",
    }, now);
    expect(row.title).toBe("docs site");
    expect(row.summary).toBe("Page checked.");
    expect(row.relTime).toBe("2h ago");
  });

  it("turns an asked question into a needs-you line, whatever the owner is called", () => {
    expect(formatActivity({ id: "b1", text: "b1: asked Sam (q12): Deploy now?" }).summary).toBe("Needs you: Deploy now?");
  });

  it("formats relativeTime across ranges", () => {
    const now = Date.parse("2026-12-22T18:00:00Z");
    expect(relativeTime("2026-12-22T17:59:30Z", now)).toBe("just now");
    expect(relativeTime("2026-12-22T17:45:00Z", now)).toBe("15m ago");
    expect(relativeTime("2026-12-22T16:00:00Z", now)).toBe("2h ago");
    expect(relativeTime("2026-12-20T18:00:00Z", now)).toBe("2d ago");
  });
});
