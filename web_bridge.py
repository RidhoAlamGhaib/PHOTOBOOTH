"""Talk to the NEO PHOTO website through a hidden browser (QtWebEngine).

The hosting's anti-bot check (Imunify360 "One moment, please...") only lets
real browsers through. So instead of plain HTTP requests the booth keeps one
invisible browser page open on <site>/booth/bridge (a Laravel page). That page
passes the check like any visitor, and every call runs fetch() inside it, with
the page's cookies and CSRF token. Cookies are stored on disk, so a pass
survives restarts.

Backup site: given more than one bridge URL (main site first, then backups on other
domains), the bridge moves to the next one when the current one can't be reached (the
page doesn't load, never gets ready, shows a 5xx / Cloudflare origin error, or a call
fails with a network or 5xx error) and the call is sent again there. try_primary()
goes back to the main site (the booth calls it while nobody is using it).

call(..., site=i) sends one call to site i only (no moving on when it is down): e.g. a
coupon code the main site does not know is looked up on the backup site. The next call
without site= goes back to the site in use before.

All of this runs on the Qt main thread; results come back via callbacks.
"""

import itertools
import json
import logging
import re
import time

from PyQt5.QtCore import QObject, QTimer, QUrl

LOG = logging.getLogger("web_bridge")
STEP = None          # NeoPhoto's start-up [STEP] logger (set by the app)


def _step(msg):
    if STEP is not None:
        try:
            STEP(msg)
        except Exception:
            pass

try:
    from PyQt5.QtCore import Qt
    from PyQt5.QtWebEngineWidgets import QWebEnginePage, QWebEngineProfile, QWebEngineView
    AVAILABLE = True
except Exception as _e:          # PyQtWebEngine not installed / not bundled
    AVAILABLE = False
    _IMPORT_ERROR = _e


if AVAILABLE:
    class _BridgePage(QWebEnginePage):
        """Logs certificate problems instead of failing silently."""
        def certificateError(self, error):
            LOG.warning(f"[WEB] certificate error for {error.url().toString()}: "
                        f"{error.errorDescription()}")
            return False

        def javaScriptConsoleMessage(self, level, message, line, source):
            if level >= QWebEnginePage.ErrorMessageLevel:
                LOG.info(f"[WEB] page console: {message}")


# Page titles of a site that is down: Cloudflare "521: Web server is down", "502 Bad
# Gateway", a host's "Service Unavailable"... (the anti-bot "One moment, please" is not).
_DOWN_TITLE = re.compile(r"\b5\d\d\b|web server is down|bad gateway|gateway time-?out|"
                         r"service unavailable|origin is unreachable|connection timed out", re.I)
# Answers that mean "this site is down", not "this request is wrong".
_DOWN_STATUS = {0, 502, 503, 504, 520, 521, 522, 523, 524, 525, 526, 530}


class WebBridge(QObject):
    READY_TIMEOUT_S = 45      # page load + anti-bot check
    CALL_TIMEOUT_S = 25

    def __init__(self, bridge_url, api_key, storage_dir, parent=None, on_site_change=None):
        super().__init__(parent)
        if not AVAILABLE:
            raise RuntimeError(f"PyQtWebEngine unavailable: {_IMPORT_ERROR}")
        urls = [bridge_url] if isinstance(bridge_url, str) else list(bridge_url or [])
        self.urls = [u for i, u in enumerate(urls) if u and u not in urls[:i]]
        self.idx = 0                      # which site the page is on (0 = main)
        self._home = None                 # site to go back to after calls with site=
        self._pin = None                  # site= of the call running now
        self.last_idx = 0                 # site that answered the last finished call
        self.switched_at = 0.0
        self._tried = set()               # sites tried while getting ready this time
        self._ready_done = None
        self.on_site_change = on_site_change
        self.api_key = api_key
        self._ids = itertools.count(1)
        self._queue = []          # [(path, payload, callback)]
        self._busy = False
        self._ready = False
        self._loading = False
        self._ready_waiters = []
        self.profile = QWebEngineProfile("neobooth", self)
        self.profile.setPersistentStoragePath(str(storage_dir))
        self.profile.setCachePath(str(storage_dir / "cache"))
        self.profile.setPersistentCookiesPolicy(QWebEngineProfile.ForcePersistentCookies)
        self.page = _BridgePage(self.profile, self)
        self.page.loadFinished.connect(self._on_load_finished)
        self._load_failures = 0
        # The anti-bot script rejects a page without a window (outerWidth/Height = 0,
        # "zeroOuterDimensions"). Give it a real 1280x800 window that is never drawn.
        _step("web: creating the hidden QWebEngineView")
        self.view = QWebEngineView()
        self.view.setPage(self.page)
        self.view.setAttribute(Qt.WA_DontShowOnScreen, True)
        self.view.resize(1280, 800)
        self.view.show()
        _step("web: hidden view shown")

    @property
    def bridge_url(self):
        return self.urls[self.idx]

    @property
    def site(self):
        """Base URL of the site in use, e.g. "https://neophotoindonesia.my.id"."""
        url = self.bridge_url
        return url[:-len("/booth/bridge")] if url.endswith("/booth/bridge") else url.rsplit("/", 2)[0]

    @property
    def default_site(self):
        """Base URL of the site calls without site= go to (links shown to customers)."""
        i = self._home if self._home is not None else self.idx
        url = self.urls[i]
        return url[:-len("/booth/bridge")] if url.endswith("/booth/bridge") else url.rsplit("/", 2)[0]

    def on_backup(self):
        return (self._home if self._home is not None else self.idx) != 0

    def try_primary(self):
        """Back to the main site when nothing is waiting (it is tried on the next call
        and the bridge moves on again if it is still down)."""
        if not self.on_backup() or self._busy or self._loading or self._queue:
            return False
        LOG.info(f"[WEB] trying the main site again: {self.urls[0]}")
        self._home = None
        self._use(0)
        return True

    # ---- public -------------------------------------------------------------
    def call(self, path, payload, callback, site=None):
        """POST payload (dict) to path (e.g. "/booth/promo") from inside the
        bridge page. callback(status:int, data:dict|None, error:str|None).
        site: index in urls to send this call to only that site (None = as usual)."""
        if site is not None and not 0 <= int(site) < len(self.urls):
            callback(0, None, f"no site #{site}")
            return
        self._queue.append((path, payload, callback, False, None if site is None else int(site)))
        self._pump()

    def shutdown(self):
        """Close the hidden window. It counts as an open top-level window, so while
        it exists Qt never quits when the main window closes."""
        self._queue = []
        self._ready_waiters = []
        try:
            self.page.triggerAction(QWebEnginePage.Stop)
            self.view.close()
            self.page.deleteLater()           # page before view / profile
            self.view.deleteLater()
        except Exception as e:
            LOG.warning(f"[WEB] shutdown: {e}")

    # ---- internals ----------------------------------------------------------
    def _use(self, idx, quiet=False):
        if idx == self.idx:
            return
        self.idx = idx
        self._ready = False
        self.switched_at = time.time()
        if quiet:                         # one call on another site (site=), not a switch
            LOG.info(f"[WEB] one call on {self.site}")
            return
        LOG.warning(f"[WEB] now using {'the main site' if idx == 0 else 'backup site'}: {self.site}")
        if self.on_site_change:
            try:
                self.on_site_change(self.site)
            except Exception as e:
                LOG.warning(f"[WEB] on_site_change: {e}")

    def _next_site(self):
        """Index of a site not tried yet in this round, or None."""
        for step in range(1, len(self.urls)):
            i = (self.idx + step) % len(self.urls)
            if i not in self._tried:
                return i
        return None

    def _on_load_finished(self, ok):
        url = self.page.url().toString()
        LOG.info(f"[WEB] bridge page loaded ok={ok} ({url})")
        _step(f"web: page loaded ok={ok}")
        # A failed load (no internet, timeout, DNS) shows Chromium's error page and never
        # becomes ready: retry a few times while someone is waiting for the bridge (fewer
        # when a backup site can take over).
        tries = 4 if len(self.urls) == 1 else 2
        if not ok and self._loading and url != "about:blank":
            if self._load_failures < tries:
                self._load_failures += 1
                LOG.warning(f"[WEB] bridge page failed to load, retry {self._load_failures}/{tries} in 3 s")
                QTimer.singleShot(3000, lambda: self._loading and self.page.load(QUrl(self.bridge_url)))
            elif self._ready_done:
                self._ready_done(False, f"bridge page does not load ({self.bridge_url})")

    def _pump(self):
        if self._busy or not self._queue:
            return
        self._busy = True
        path, payload, cb, retried, pin = self._queue.pop(0)
        if pin is not None:
            if pin != self.idx:
                if self._home is None:
                    self._home = self.idx
                self._use(pin, quiet=True)
        elif self._home is not None:          # back to the site in use before site= calls
            home, self._home = self._home, None
            self._use(home, quiet=True)
        self._pin = pin
        self._when_ready(lambda ok, why: self._run(path, payload, cb, retried, pin) if ok
                         else self._finish(cb, 0, None, why))

    def _finish(self, cb, status, data, err):
        self._busy = False
        self._pin = None
        self.last_idx = self.idx
        try:
            cb(status, data, err)
        except Exception as e:
            LOG.error(f"[WEB] callback failed: {e}")
        QTimer.singleShot(0, self._pump)

    def _when_ready(self, fn):
        if self._ready:
            fn(True, None)
            return
        self._ready_waiters.append(fn)
        if self._loading:
            return
        self._start_loading()

    def _start_loading(self):
        self._loading = True
        self._load_failures = 0
        LOG.info(f"[WEB] opening {self.bridge_url}")
        _step(f"web: hidden browser opens {self.bridge_url}")
        self.page.load(QUrl(self.bridge_url))
        deadline = time.monotonic() + self.READY_TIMEOUT_S + 15

        def check():
            self.page.runJavaScript(
                "typeof window.neoCall === 'function' ? 'ready' : document.title",
                lambda res: on_result(res))

        def on_result(res):
            if finished[0]:
                return
            if res == "ready":
                done(True, None)
            elif isinstance(res, str) and _DOWN_TITLE.search(res) and len(self.urls) > 1:
                done(False, f"site is down (title: {res!r})")
            elif time.monotonic() > deadline:
                done(False, f"bridge page not ready (title: {res!r})")
            else:
                QTimer.singleShot(500, check)

        finished = [False]

        def done(ok, why):
            if finished[0]:
                return
            finished[0] = True
            self._ready_done = None
            self._loading = False
            self._ready = ok
            if ok:
                self._tried = set()
            else:
                LOG.warning(f"[WEB] {why}")
                self.page.load(QUrl("about:blank"))     # stop a challenge page reloading forever
                self._tried.add(self.idx)
                nxt = None if self._pin is not None else self._next_site()
                if nxt is not None:                     # another site: the waiters go there
                    self._use(nxt)
                    QTimer.singleShot(0, self._start_loading)
                    return
                self._tried = set()
            waiters, self._ready_waiters = self._ready_waiters, []
            for w in waiters:
                w(ok, why)

        self._ready_done = done
        QTimer.singleShot(800, check)

    def _run(self, path, payload, cb, retried, pin=None):
        cid = f"c{next(self._ids)}"
        js = "window.neoCall(%s, %s, %s, %s);" % (
            json.dumps(cid), json.dumps(path), json.dumps(payload), json.dumps(self.api_key))
        self.page.runJavaScript(js)
        deadline = time.monotonic() + self.CALL_TIMEOUT_S

        def poll():
            self.page.runJavaScript(
                "(function(){var r=window.__neo&&window.__neo[%s];"
                "if(r){delete window.__neo[%s];return JSON.stringify(r);}"
                "return typeof window.neoCall==='function'?'':'gone';})()" % (json.dumps(cid), json.dumps(cid)),
                got)

        def got(res):
            if res in ("gone", None) or (res == "" and time.monotonic() > deadline):
                # Page navigated away (anti-bot reload, session expiry) or hung: reopen once.
                self._ready = False
                if not retried:
                    self._busy = False
                    self._queue.insert(0, (path, payload, cb, True, pin))
                    QTimer.singleShot(0, self._pump)
                else:
                    self._finish(cb, 0, None, "bridge page lost / timed out")
                return
            if res == "":
                QTimer.singleShot(200, poll)
                return
            try:
                r = json.loads(res)
            except ValueError:
                self._finish(cb, 0, None, f"bad bridge result: {res[:100]}")
                return
            status = int(r.get("status") or 0)
            if status in _DOWN_STATUS and not retried and len(self.urls) > 1 and pin is None:
                nxt = self._next_site()
                if nxt is not None:                 # this site is down: same call on the next one
                    LOG.warning(f"[WEB] {path} answered {status} on {self.site}, trying the next site")
                    self._tried.add(self.idx)
                    self._use(nxt)
                    self._busy = False
                    self._queue.insert(0, (path, payload, cb, True, None))
                    QTimer.singleShot(0, self._pump)
                    return
            if status == 419 and not retried:       # CSRF / session expired: reload, retry
                self._ready = False
                self._busy = False
                self._queue.insert(0, (path, payload, cb, True, pin))
                QTimer.singleShot(0, self._pump)
                return
            self._finish(cb, status, r.get("data"), r.get("error") or r.get("text"))

        QTimer.singleShot(150, poll)
