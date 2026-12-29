
## 2026-12-29: shared browser, post-click settle, drag (t1229)
- One async Playwright driver and browser per process on its own thread; `BrowserWorker` keeps
  blocking code through a small proxy. Reason: the sync API is tied to one thread, which forced one
  driver and one Chrome per session.
- Clicks no longer wait for `networkidle` (3 s on any polling page). They wait for the requests they
  started plus 40 ms without DOM changes. Trade-off: content drawn by a bare timer later than that
  shows on the next `read`. `open`, `back` and `submit` are unchanged.
- `drag` has the same scopes as `click`: non-GET requests stay blocked, and purchase, login and
  submit controls are refused. In learned workflows every drag needs the owner's yes (default-deny).


## Token minimisation on the task bus
- Token counts are estimated at 4 characters per token: no tokenizer dependency, and every provider can be compared the same way.
- The savings baseline is one call with all tool schemas and every named file in full. It does not assume any overhead for other clients, so it can be checked from the code.
- Escalation is gated on deterministic checks only. They catch unusable answers, not wrong ones.
- Tool schemas are chosen once per task, not per step, so the prompt prefix stays cacheable.
- Claude Code is used text-only (tools, MCP and settings off) so nothing bypasses Karen.
- Offline placeholder replies and time-sensitive requests are never cached.
