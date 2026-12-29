"""One shared Chromium per process: each session gets its own context (tab).

Playwright's sync API ties a browser to the thread that started it, so one browser
per worker meant one driver process and one Chrome per session, and ~20 sessions
reached the box's thread limit. Here a single event-loop thread owns one async
Playwright driver and one browser. :class:`_Proxy` lets ``BrowserWorker`` keep its
plain blocking code: each call runs on that loop, so slow tabs do not block others.

Contexts share no cookies or storage, and each one has its own network guard.
The browser starts with the first tab and stops when the last one closes.
The pool is per process: separate processes still get one browser each.
"""

from __future__ import annotations

import asyncio
import inspect
import threading
from typing import Any, Callable


class _Proxy:
    """Blocking view of an async Playwright object."""

    def __init__(self, obj: Any, loop: asyncio.AbstractEventLoop) -> None:
        self._obj, self._loop = obj, loop

    def __getattr__(self, name: str) -> Any:
        value = getattr(self._obj, name)
        if not inspect.ismethod(value):
            return _wrap(value, self._loop)

        def call(*args: Any, **kwargs: Any) -> Any:
            args = tuple(a._obj if isinstance(a, _Proxy) else a for a in args)

            async def run():
                result = value(*args, **kwargs)
                return await result if inspect.isawaitable(result) else result

            return _wrap(asyncio.run_coroutine_threadsafe(run(), self._loop).result(), self._loop)

        return call


def _wrap(value: Any, loop: asyncio.AbstractEventLoop) -> Any:
    if isinstance(value, list):
        return [_wrap(v, loop) for v in value]
    if type(value).__module__.startswith("playwright.async_api"):
        return _Proxy(value, loop)
    return value


class TabManager:
    """Hands out isolated contexts on one shared browser; thread safe."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._pw = None
        self._browsers: dict[str | None, Any] = {}  # by channel
        self._tabs: set[Any] = set()

    @property
    def tab_count(self) -> int:
        return len(self._tabs)

    def _run(self, coro: Any) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result()

    def _browser(self, channel: str | None) -> Any:
        """The live browser for ``channel``, (re)started if needed. Caller holds the lock."""
        from playwright.async_api import async_playwright

        if self._loop is None:
            self._loop = asyncio.new_event_loop()
            self._thread = threading.Thread(target=self._loop.run_forever,
                                            name="klaus-browser", daemon=True)
            self._thread.start()
        if self._pw is None:
            self._pw = self._run(async_playwright().start())
        browser = self._browsers.get(channel)
        if browser is None or not browser.is_connected():
            browser = self._run(self._pw.chromium.launch(headless=True, channel=channel))
            self._browsers[channel] = browser
        return browser

    def open_tab(self, guard: Callable[[Any], Any], channel: str | None = None,
                 **context_options: Any) -> tuple[Any, Any]:
        """A new context and page. ``guard(route)`` sees every request the context makes
        and must return the route call that answers it."""
        async def handle(route):
            await guard(route)

        async def create(browser):
            context = await browser.new_context(**context_options)
            try:
                await context.route("**/*", handle)
                return context, await context.new_page()
            except BaseException:
                await context.close()
                raise

        with self._lock:
            try:
                context, page = self._run(create(self._browser(channel)))
                self._tabs.add(context)
            finally:
                if not self._tabs:
                    self._shutdown()
        return _Proxy(context, self._loop), _Proxy(page, self._loop)

    def close_tab(self, context: Any) -> None:
        with self._lock:
            raw = context._obj
            if raw not in self._tabs:
                return
            self._tabs.discard(raw)
            try:
                self._run(raw.close())
            finally:
                if not self._tabs:
                    self._shutdown()

    def _shutdown(self) -> None:
        """Stop the browsers, driver and loop so nothing is left running."""
        if self._loop is None:
            return
        try:
            for browser in self._browsers.values():
                self._run(browser.close())
            if self._pw is not None:
                self._run(self._pw.stop())
        finally:
            self._browsers, self._pw = {}, None
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(10)
            self._loop.close()
            self._loop = self._thread = None


tabs = TabManager()
