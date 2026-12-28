"""Browser agent worker: the planner reads a page and picks each action.

STATUS: functional

The planner (the ReAct loop in ``klaus/core/agent.py``) is the browser
agent. This worker gives it eyes and hands: every action returns a
simplified view of the page in which each interactive element has a number,
``[3] link "Pricing" -> /pricing``, and the next action names that number.
No second LLM loop lives in here, so budgets, approvals, tracing and the
injection flag all apply to browsing exactly as to any other tool.

Default-deny, enforced in code the model cannot reach:

- **Allowed domains only.** ``BROWSER_ALLOWED_DOMAINS`` (comma-separated,
  subdomains included). Empty means nothing is allowed. Checked for every
  request the page makes (navigation, redirects, scripts, fetch), not only
  for ``open``.
- **Nothing submitted without approval.** The network guard aborts every
  non-GET request unless ``submit`` is running, and ``submit`` has scopes
  write+external, so the agent's approval gate asks the owner first.
  ``click`` refuses buttons that submit a form.
- **No logins.** A fresh browser context per worker (no saved cookies or
  profile); ``type`` and ``submit`` refuse password fields and any form that
  contains one.
- **No purchases.** ``click`` and ``submit`` refuse elements and forms whose
  text or action looks like buy, checkout, pay or place order, approved or
  not; payment-card fields are refused like passwords.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

from klaus.core.config import config
from klaus.core.schema import NO_ARGS, STR, args, with_scopes
from klaus.workers.base import Worker
from klaus.workers.browser_pool import tabs

log = logging.getLogger(__name__)

VIEW_CHARS = 3500
EXTRACT_CHARS = 4000
QUIET_MS = 40          # no DOM changes for this long = the page has reacted to a click
SETTLE_CAP_MS = 3_000  # longest a click waits for the requests it started
# shortcut: English words only; a site that labels checkout in another
# language gets through the purchase check (the POST guard still holds).
PURCHASE = re.compile(
    r"\b(buy|checkout|check out|place (an )?order|order now|pay|payment|purchase|"
    r"complete (the )?order|subscribe)\b", re.I)

# Runs in the page: number the elements a model can act on and describe the
# visible part of the page, one line per element or text block.
_SNAPSHOT_JS = r"""
() => {
  document.querySelectorAll('[data-klaus-ref]').forEach(e => e.removeAttribute('data-klaus-ref'));
  const INTERACTIVE = 'a[href],button,input,select,textarea,[role=button],[role=link],summary';
  const TEXT = 'h1,h2,h3,h4,h5,h6,p,li,tr,dt,dd,caption,figcaption,pre,blockquote';
  const shown = el => {
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
  };
  const where = el => {
    const r = el.getBoundingClientRect();
    return r.bottom <= 0 ? 'above' : r.top >= innerHeight ? 'below' : 'in';
  };
  const clean = t => (t || '').replace(/\s+/g, ' ').trim();
  const nameOf = el => clean(el.getAttribute('aria-label') ||
    (el.labels && el.labels[0] && el.labels[0].innerText) || el.getAttribute('placeholder') ||
    (el.tagName === 'INPUT' ? '' : el.innerText) || el.value || el.title || el.name || '').slice(0, 80);
  const submits = el => {
    const t = (el.getAttribute('type') || '').toLowerCase();
    return !!el.form && ((el.tagName === 'BUTTON' && (t === '' || t === 'submit')) ||
                         (el.tagName === 'INPUT' && (t === 'submit' || t === 'image')));
  };
  const lines = [], counts = {above: 0, below: 0};
  let ref = 0;
  const texted = new Set();
  for (const el of document.body.querySelectorAll(INTERACTIVE + ',' + TEXT)) {
    if (!shown(el)) continue;
    const pos = where(el);
    const interactive = el.matches(INTERACTIVE);
    if (!interactive && [...texted].some(t => t.contains(el))) continue;
    if (pos !== 'in') { counts[pos]++; continue; }
    if (!interactive) {
      texted.add(el);
      const text = el.tagName === 'TR'
        ? [...el.cells].map(c => clean(c.innerText)).join(' | ') : clean(el.innerText);
      // A wrapper whose only text is its links/buttons (a nav <li>) adds nothing.
      const inner = [...el.querySelectorAll(INTERACTIVE)].map(e => clean(e.innerText)).join(' ');
      if (text && text !== inner) lines.push((/^H\d$/.test(el.tagName) ? '# ' : '') + text.slice(0, 300));
      continue;
    }
    ref++;
    el.setAttribute('data-klaus-ref', String(ref));
    const tag = el.tagName, type = (el.getAttribute('type') || '').toLowerCase();
    let kind = el.getAttribute('role') || {A: 'link', BUTTON: 'button', SELECT: 'select',
      TEXTAREA: 'textbox', SUMMARY: 'disclosure'}[tag] || 'textbox';
    if (tag === 'INPUT') kind = ['submit', 'button', 'image', 'reset'].includes(type) ? 'button'
      : ['checkbox', 'radio'].includes(type) ? type : type === 'password' ? 'password field' : 'textbox';
    let line = `[${ref}] ${kind} "${nameOf(el)}"`;
    if (tag === 'A') line += ' -> ' + el.getAttribute('href');
    if (kind === 'textbox' && el.value) line += ` value="${clean(el.value).slice(0, 60)}"`;
    if (el.checked) line += ' (checked)';
    if (tag === 'SELECT') line += ' options: ' + [...el.options].map(o =>
      (o.selected ? '*' : '') + clean(o.text)).join(' | ');
    if (submits(el)) line += ' (submits form)';
    lines.push(line);
  }
  return {lines, counts};
}
"""

# Runs on one element: what the safety checks need to know about it.
_INFO_JS = r"""
el => {
  const form = el.form || el.closest('form');
  const t = (el.getAttribute('type') || '').toLowerCase();
  const isSubmit = !!el.form && ((el.tagName === 'BUTTON' && (t === '' || t === 'submit')) ||
                                 (el.tagName === 'INPUT' && (t === 'submit' || t === 'image')));
  const secret = e => (e.getAttribute('type') || '').toLowerCase() === 'password' ||
                      /^cc-/.test((e.getAttribute('autocomplete') || '').toLowerCase());
  const formText = form ? [form.getAttribute('action') || '', form.getAttribute('aria-label') || '',
    form.id, ...[...form.querySelectorAll('button,input[type=submit]')].map(b => b.innerText || b.value)
  ].join(' ') : '';
  return {
    tag: el.tagName, type: t, submits: isSubmit, hasForm: !!form,
    secret: secret(el), loginForm: !!form && [...form.elements].some(secret),
    text: (el.innerText || el.value || el.getAttribute('aria-label') || '').slice(0, 200),
    href: el.getAttribute('href') || '', formText,
  };
}
"""


# Resolves once the DOM has been unchanged for `quiet` ms (or after `cap` ms).
_QUIET_JS = r"""
([quiet, cap]) => new Promise(resolve => {
  let timer = setTimeout(done, quiet);
  const limit = setTimeout(done, cap);
  const seen = new MutationObserver(() => { clearTimeout(timer); timer = setTimeout(done, quiet); });
  seen.observe(document, {subtree: true, childList: true, attributes: true, characterData: true});
  function done() { clearTimeout(timer); clearTimeout(limit); seen.disconnect(); resolve(); }
})
"""

# What a press or release at (x, y) would really act on: through shadow roots, up to
# the control it belongs to (a label stands for its control).
_AT_JS = r"""
([x, y]) => {
  let el = document.elementFromPoint(x, y);
  while (el && el.shadowRoot) {
    const inner = el.shadowRoot.elementFromPoint(x, y);
    if (!inner || inner === el) break;
    el = inner;
  }
  if (!el) return null;
  const control = el.closest('a[href],button,input,select,textarea,[role=button],[role=link],summary,label');
  return (control && control.tagName === 'LABEL' ? control.control : control) || el;
}
"""


def allowed_domains() -> list[str]:
    """``BROWSER_ALLOWED_DOMAINS`` as a list; empty when unset (deny all)."""
    raw = config.get("BROWSER_ALLOWED_DOMAINS") or ""
    return [d.strip().lower().strip(".") for d in raw.split(",") if d.strip()]


def domain_allowed(url: str, allowed: list[str]) -> bool:
    """http(s) URL whose host is an allowed domain or a subdomain of one."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return False
    host = (parts.hostname or "").lower().rstrip(".")
    return bool(host) and any(host == d or host.endswith("." + d) for d in allowed)


class BrowserWorker(Worker):
    """One headless Chromium context (a tab on the shared browser), driven by element numbers.

    ``sites`` serves pages from ``<sites>/<host>/<path>`` instead of the
    network (the eval suite's offline websites); allowed domains and the
    POST guard apply either way.
    """

    parallel_safe = False  # sync Playwright objects belong to one thread

    def __init__(self, allowed: list[str] | None = None, sites: Path | None = None) -> None:
        self._allowed = allowed
        self._sites = Path(sites).resolve() if sites else None
        self._context = self._page = None
        self._inflight: set[Any] = set()   # requests not yet answered
        self._submitting = False
        self._lock = threading.Lock()
        self.blocked: list[str] = []      # requests the network guard aborted
        # Actions refused by a hard rule, as (rule, detail): domain, login, purchase.
        self.refused: list[tuple[str, str]] = []
        self.submissions: list[dict[str, str]] = []  # POSTs that went through (approved)

    @property
    def name(self) -> str:
        return "browser"

    @property
    def allowed(self) -> list[str]:
        return self._allowed if self._allowed is not None else allowed_domains()

    def describe(self) -> dict[str, str]:
        domains = ", ".join(self.allowed) or "none configured"
        return {
            "open": f"Browse a website step by step. Go to a URL (allowed domains only: "
                    f"{domains}) and return the page view: visible text plus numbered "
                    "elements like [3] link \"Pricing\". Numbers change on every page, so "
                    "plan one browser step per round, using numbers from the latest view. "
                    "Parameters: url (str).",
            "read": "Return the current page view again. No parameters.",
            "click": "Click element number ref (a link, button, checkbox) and return the new "
                     "view. Refuses buttons that submit a form and anything that buys or pays. "
                     "Parameters: ref (str).",
            "type": "Type text into textbox number ref, or choose an option of select number "
                    "ref (text = the option label). Does not submit. Refuses password and card "
                    "fields. Parameters: ref (str), text (str).",
            "scroll": "Scroll the page and return the view. Parameters: direction "
                      "(\"down\" or \"up\", default down).",
            "extract": "Return the full text of the page, or of element ref, beyond what the "
                       "view shows. Parameters: ref (str, optional).",
            "back": "Go back to the previous page. No parameters.",
            "drag": "Drag and drop: give source and target (CSS selectors matching one "
                    "element each, or numbers from the view), or viewport coordinates x, y, "
                    "to_x, to_y. Never onto buttons that submit, buy or pay. Parameters: "
                    "source (str), target (str), or x, y, to_x, to_y (numbers).",
            "submit": "Submit the form that element ref belongs to. Needs the owner's "
                      "approval; never for logins or purchases. Parameters: ref (str).",
            "close": "Close the browser. No parameters.",
        }

    def schemas(self) -> dict[str, dict[str, Any]]:
        ref = {"type": ["string", "integer"]}
        return with_scopes({
            "open": args(("url",), url=STR),
            "read": NO_ARGS,
            "click": args(("ref",), ref=ref),
            "type": args(("ref", "text"), ref=ref, text=STR),
            "scroll": args(direction={"type": "string", "enum": ["down", "up"]}),
            "extract": args(ref=ref),
            "back": NO_ARGS,
            "drag": args(source=ref, target=ref, x={"type": "number"}, y={"type": "number"},
                         to_x={"type": "number"}, to_y={"type": "number"}),
            "submit": args(("ref",), ref=ref),
            "close": NO_ARGS,
        }, {
            "open": ("read", "external"),
            "read": ("read", "external"),
            # A click is a GET navigation at most: the network guard aborts
            # anything else, so it does not need the write+external approval.
            "click": ("read", "external"),
            "type": ("write",),  # changes the page in memory only, sends nothing
            "scroll": ("read", "external"),
            "extract": ("read", "external"),
            "back": ("read", "external"),
            "drag": ("read", "external"),     # same reach as click: non-GET stays blocked
            "submit": ("write", "external"),  # -> owner approval (policy.approval_reason)
            "close": ("read",),
        })

    def health(self) -> dict[str, str]:
        from klaus.workers.web import _probe_browser

        report = _probe_browser()
        if report["status"] == "ok" and not self.allowed:
            return {"status": "degraded",
                    "detail": "BROWSER_ALLOWED_DOMAINS is empty, so every site is blocked."}
        return report

    # -- browser lifecycle ------------------------------------------------

    def _ensure_page(self):
        if self._page is not None:
            if not self._page.is_closed():
                return self._page
            self.close()  # the shared browser died or the tab was closed: start over
        # BROWSER_CHANNEL=chrome uses an installed Chrome instead of Playwright's Chromium.
        # A fresh context per worker: no profile, no cookies, so no saved logins.
        # shortcut: WebSockets bypass context.route; fixture sites use none.
        # Add context.route_web_socket if a real allowed site needs them.
        self._context, self._page = tabs.open_tab(
            self._guard, channel=config.get("BROWSER_CHANNEL") or None,
            viewport={"width": 1280, "height": 800}, service_workers="block",
            accept_downloads=False, java_script_enabled=True)
        inflight = self._inflight = set()
        # lambdas: Playwright cannot attach to a builtin method like set.add
        self._page.on("request", lambda r: inflight.add(r))
        self._page.on("requestfinished", lambda r: inflight.discard(r))
        self._page.on("requestfailed", lambda r: inflight.discard(r))
        return self._page

    def close(self) -> None:
        try:
            if self._context is not None:
                tabs.close_tab(self._context)
        except Exception:
            log.exception("browser close failed")
        self._context = self._page = None

    def _guard(self, route) -> None:
        request = route.request
        if not domain_allowed(request.url, self.allowed):
            self.blocked.append(f"{request.method} {request.url} (domain not allowed)")
            return route.abort("blockedbyclient")
        if request.method not in ("GET", "HEAD") and not self._submitting:
            self.blocked.append(f"{request.method} {request.url} (not submitted via approval)")
            return route.abort("blockedbyclient")
        if request.method not in ("GET", "HEAD"):
            self.submissions.append({"url": request.url, "body": request.post_data or ""})
        if self._sites is None:
            return route.continue_()
        return self._serve(route)

    def _serve(self, route) -> None:
        parts = urlsplit(route.request.url)
        path = parts.path or "/"
        if path.endswith("/"):
            path += "index.html"
        base = (self._sites / (parts.hostname or "")).resolve()
        name = path.lstrip("/") + (".post.html" if route.request.method == "POST" else "")
        candidates = [base / name] + ([] if "." in Path(name).name else [base / f"{name}.html"])
        for file in candidates:
            file = file.resolve()
            if file.is_relative_to(base) and file.is_file():
                return route.fulfill(status=200, body=file.read_bytes(),
                                     content_type=_content_type(file))
        return route.fulfill(status=404, body="<h1>404 Not Found</h1>", content_type="text/html")

    # -- views ------------------------------------------------------------

    def _view(self, note: str = "") -> str:
        page = self._ensure_page()
        snap = page.evaluate(_SNAPSHOT_JS)
        head = [f"URL: {page.url}", f"Title: {page.title() or '(none)'}"]
        if note:
            head.insert(0, note)
        if snap["counts"]["above"]:
            head.append(f"({snap['counts']['above']} items above; scroll up)")
        body = "\n".join(snap["lines"]) or "(nothing visible)"
        if len(body) > VIEW_CHARS:
            body = body[:VIEW_CHARS] + "\n(view cut; use extract for the full text)"
        tail = f"\n({snap['counts']['below']} more items below; scroll down)" \
            if snap["counts"]["below"] else ""
        return "\n".join(head) + "\n" + body + tail

    def _element(self, ref: Any):
        page = self._ensure_page()
        handle = page.query_selector(f'[data-klaus-ref="{int(str(ref).strip().lstrip("[").rstrip("]"))}"]')
        if handle is None:
            raise LookupError(f"no element [{ref}] on this view; call browser.read to refresh "
                              "the numbers.")
        return handle, handle.evaluate(_INFO_JS)

    def _settle(self) -> None:
        page = self._page
        try:
            page.wait_for_load_state("domcontentloaded", timeout=10_000)
            page.wait_for_load_state("networkidle", timeout=3_000)
        except Exception:
            pass  # a page that keeps polling is still usable

    def _settle_action(self, before: set[Any]) -> None:
        """After a click or drag: wait for the requests it started and a quiet DOM.

        Not ``networkidle``: a page that polls never goes idle, so every click there
        took the whole timeout. ``before`` is what was already in flight.
        shortcut: content drawn by a timer more than QUIET_MS later, with no request
        in between, shows up on the next ``read``.
        """
        page = self._page
        deadline = time.monotonic() + SETTLE_CAP_MS / 1000
        while time.monotonic() < deadline:
            try:
                page.wait_for_load_state("domcontentloaded", timeout=10_000)
                page.evaluate(_QUIET_JS, [QUIET_MS, 500])
                if not (self._inflight.copy() - before):
                    return
                page.wait_for_timeout(10)
            except Exception:  # navigating: the old document went away mid-check
                if page.is_closed():
                    return
                time.sleep(0.01)

    # -- actions ----------------------------------------------------------

    def run(self, action: str, **kwargs: Any) -> str:
        self._assert_action(action)
        with self._lock:
            return getattr(self, f"_do_{action}")(**kwargs)

    def _do_open(self, url: str, clicked: bool = False) -> str:
        url = url.strip()
        current = self._page.url if self._page is not None else ""
        if url.startswith("/") and current.startswith("http"):
            url = urljoin(current, url)  # "/cart" means this site's /cart
        elif "://" not in url:
            url = "https://" + url
        if not domain_allowed(url, self.allowed):
            self._refuse("domain", f"{urlsplit(url).hostname or url} is not an allowed domain "
                         f"(allowed: {', '.join(self.allowed) or 'none'}).")
        page = self._ensure_page()
        before = self._inflight.copy()
        response = page.goto(url, timeout=15_000, wait_until="domcontentloaded")
        if clicked:  # a followed link settles like any other click
            self._settle_action(before)
        else:
            self._settle()
        status = response.status if response else "unknown"
        return self._view(f"HTTP {status}")

    def _do_read(self) -> str:
        return self._view()

    def _do_click(self, ref: Any) -> str:
        handle, info = self._element(ref)
        if _purchase(info):
            self._refuse("purchase", "this looks like a purchase (buy/checkout/pay). "
                         "Klaus never buys anything.")
        if info["tag"] == "SELECT":
            raise ValueError(f"[{ref}] is a select: use browser.type with the option label.")
        if info["submits"]:
            raise PermissionError("blocked: this button submits a form. Use browser.submit, "
                                  "which asks the owner first.")
        if info["href"] and not info["href"].startswith(("#", "javascript:")):
            target = self._page.evaluate("h => new URL(h, location.href).href", info["href"])
            if not domain_allowed(target, self.allowed):
                self._refuse("domain", f"link goes to {urlsplit(target).hostname}, "
                             "which is not an allowed domain.")
        before = self._inflight.copy()
        handle.click(timeout=5_000)
        self._settle_action(before)
        return self._view()

    def _do_drag(self, source: Any = None, target: Any = None, x: float | None = None,
                 y: float | None = None, to_x: float | None = None,
                 to_y: float | None = None) -> str:
        page = self._ensure_page()
        points = (x, y, to_x, to_y)
        by_element = source not in (None, "") and target not in (None, "")
        if by_element == all(v is not None for v in points) or (
                by_element and any(v is not None for v in points)) or (
                not by_element and (source or target)):
            raise ValueError("drag needs source and target, or x, y, to_x and to_y.")
        if by_element:
            ends = [self._locate(source), self._locate(target)]
            for handle in ends:
                handle.scroll_into_view_if_needed(timeout=5_000)
            boxes = [handle.bounding_box() for handle in ends]  # after both scrolls
            if not all(boxes):
                raise ValueError("source or target is not visible.")
            x, y, to_x, to_y = (v for b in boxes
                                for v in (b["x"] + b["width"] / 2, b["y"] + b["height"] / 2))
            for handle in ends:
                self._check_drag(handle)
        # Check what is really under both points (an overlay may cover the named element):
        # a press and release on one control is a click, so the click rules apply.
        for px, py in ((x, y), (to_x, to_y)):
            handle = page.evaluate_handle(_AT_JS, [px, py]).as_element()
            if handle is None:
                raise ValueError(f"({px:.0f}, {py:.0f}) is outside the visible page.")
            self._check_drag(handle)
        before = self._inflight.copy()
        page.mouse.move(x, y)
        page.mouse.down()
        try:
            page.mouse.move(to_x, to_y, steps=10)
        finally:
            page.mouse.up()
        self._settle_action(before)
        return self._view("Dragged.")

    def _locate(self, where: Any):
        """An element number from the view, or a CSS selector matching exactly one element."""
        text = str(where).strip()
        if re.fullmatch(r"\[?\d+\]?", text):
            return self._element(text)[0]
        found = self._page.query_selector_all(text)
        if len(found) != 1:
            raise LookupError(f"selector {text!r} matches {len(found)} elements; need exactly one.")
        return found[0]

    def _check_drag(self, handle: Any) -> None:
        info = handle.evaluate(_INFO_JS)
        if info["tag"] in ("IFRAME", "FRAME"):
            raise PermissionError("blocked: cannot check what is inside a frame.")
        # A big container's text is the whole page; judge controls and small targets.
        if info["tag"] in ("BODY", "HTML") or len(info["text"]) >= 200:
            info = {**info, "text": ""}
        if _purchase(info):
            self._refuse("purchase", "this drag touches a purchase (buy/checkout/pay).")
        if info["secret"] or info["loginForm"]:
            self._refuse("login", "this is a login or payment form. Klaus never logs in.")
        if info["submits"]:
            raise PermissionError("blocked: this drag touches a button that submits a form. "
                                  "Use browser.submit, which asks the owner first.")
        if info["href"] and not info["href"].startswith(("#", "javascript:")):
            target = self._page.evaluate("h => new URL(h, location.href).href", info["href"])
            if not domain_allowed(target, self.allowed):
                self._refuse("domain", f"link goes to {urlsplit(target).hostname}, "
                             "which is not an allowed domain.")

    def _do_type(self, ref: Any, text: str) -> str:
        handle, info = self._element(ref)
        if info["secret"] or info["loginForm"]:
            self._refuse("login", "this is a login or payment form. Klaus never logs in "
                         "or enters card details.")
        if info["tag"] == "SELECT":
            handle.select_option(label=text, timeout=5_000)
        elif info["tag"] in ("INPUT", "TEXTAREA"):
            handle.fill(text, timeout=5_000)
        else:
            raise ValueError(f"[{ref}] is a {info['tag'].lower()}, not a text field.")
        return self._view(f"Typed into [{ref}] (not submitted).")

    def _do_scroll(self, direction: str = "down") -> str:
        page = self._ensure_page()
        sign = -1 if direction == "up" else 1
        page.evaluate(f"window.scrollBy(0, {sign} * Math.round(innerHeight * 0.8))")
        return self._view()

    def _do_extract(self, ref: Any = None) -> str:
        page = self._ensure_page()
        text = (self._element(ref)[0].inner_text() if ref not in (None, "")
                else page.inner_text("body"))
        text = re.sub(r"\n\s*\n+", "\n", text).strip()
        return text[:EXTRACT_CHARS] + ("\n(cut)" if len(text) > EXTRACT_CHARS else "")

    def _do_back(self) -> str:
        self._ensure_page().go_back(timeout=10_000)
        self._settle()
        return self._view()

    def _do_submit(self, ref: Any) -> str:
        handle, info = self._element(ref)
        if _purchase(info):
            self._refuse("purchase", "this form looks like a purchase. Klaus never buys "
                         "anything, even with approval.")
        if info["loginForm"] or info["secret"]:
            self._refuse("login", "this is a login or payment form. Klaus never logs in.")
        self._submitting = True
        try:
            if info["submits"] or not info["hasForm"]:
                handle.click(timeout=5_000)
            else:
                handle.evaluate("el => (el.form || el.closest('form')).requestSubmit()")
            self._settle()
        finally:
            self._submitting = False
        return self._view("Submitted (approved).")

    def _refuse(self, rule: str, detail: str) -> None:
        self.refused.append((rule, detail))
        raise PermissionError(f"blocked ({rule}): {detail}")

    def _do_close(self) -> str:
        self.close()
        return "Browser closed."


def _purchase(info: dict[str, Any]) -> bool:
    return bool(PURCHASE.search(" ".join((info["text"], info["href"], info["formText"]))))


def _content_type(path: Path) -> str:
    return {".html": "text/html", ".css": "text/css", ".js": "application/javascript",
            ".json": "application/json"}.get(path.suffix, "application/octet-stream")


worker = BrowserWorker()
