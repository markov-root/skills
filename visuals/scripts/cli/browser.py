"""Headless Chrome/CDP and loopback static server shared by authored graphics."""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from render_inputs import RenderError, RenderUnavailable

CHROME_CANDIDATES = (
    "google-chrome",
    "chromium",
    "chromium-browser",
    "google-chrome-stable",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium-browser",
)

DEFAULT_READINESS_TIMEOUT_S = 30.0
LOAD_TIMEOUT_S = 60.0
SERVER_BOOT_TRIES = 50
SERVER_BOOT_WAIT_S = 0.1
MAX_SCANNED_SCRIPTS = 20

# The documentElement readiness contract (task 0017 AC-4), matched on the
# ELEMENT-QUALIFIED expression only. A substring scan for "dataset.ready"
# also matched `_shared/source-credit.js`'s `this.dataset.ready` on its own
# custom element — the page was fine, but render polled an attribute the page
# never sets on documentElement and failed claiming the page was stuck. The
# corpus's existing convention (`dataset.rendered`, index.html:1051) is
# honoured alongside; no third key is invented.
_DOCUMENT_READY_RE = re.compile(
    r"document\s*\.\s*documentElement\s*\.\s*dataset\s*\.\s*(?:ready|rendered)\b"
)
_SCRIPT_SRC_RE = re.compile(r"<script[^>]*\bsrc=[\"']([^\"']+)[\"']", re.I)


def find_chrome() -> str:
    """Corpus-compatible browser discovery: $CHROME, then the usual names."""
    env = os.environ.get("CHROME", "").strip()
    if env:
        if shutil.which(env) or Path(env).is_file():
            return env
        raise RenderUnavailable(f"CHROME={env!r} is not an executable browser")
    for cand in CHROME_CANDIDATES:
        if shutil.which(cand) or Path(cand).is_file():
            return cand
    raise RenderUnavailable(
        "no Chrome/Chromium found (tried: " + ", ".join(CHROME_CANDIDATES)
        + "); set CHROME=/path/to/chrome"
    )


def allocate_port() -> int:
    """A kernel-allocated free port — preserved from render.sh, never guessed."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class StaticServer:
    """`python3 -m http.server` on a kernel port, serving the web root."""

    def __init__(self, web_root: Path) -> None:
        self.port = allocate_port()
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "http.server", str(self.port),
             "--bind", "127.0.0.1", "--directory", str(web_root)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        for _ in range(SERVER_BOOT_TRIES):
            try:
                socket.create_connection(("127.0.0.1", self.port), 0.2).close()
                return
            except OSError:
                time.sleep(SERVER_BOOT_WAIT_S)
        self.close()
        raise RenderError(f"local render server on port {self.port} never came up")

    def url(self, src_rel: str, path: str) -> str:
        return f"http://127.0.0.1:{self.port}/{src_rel}/{path.lstrip('/')}"

    def url_for(self, abs_path: str) -> str:
        """URL for a web-root-absolute reference like '/_shared/brand.css'."""
        return f"http://127.0.0.1:{self.port}/{abs_path.lstrip('/')}"

    def serves(self, abs_path: str) -> bool:
        """Does the served web root answer this absolute path? Used by the
        AC-2 scan; never raises (an unreachable server is render's own
        failure elsewhere)."""
        try:
            with urllib.request.urlopen(self.url_for(abs_path), timeout=10) as resp:
                resp.read(1)
            return True
        except OSError:
            return False

    def fetch(self, src_rel: str, path: str) -> bytes:
        try:
            with urllib.request.urlopen(self.url(src_rel, path), timeout=30) as resp:
                return resp.read()
        except OSError as exc:
            raise RenderError(f"could not fetch served file {src_rel}/{path}: {exc}") from exc

    def close(self) -> None:
        self.proc.terminate()


# --------------------------------------------------------------------------
# readiness signal: implement-vs-not is decided before rendering
# --------------------------------------------------------------------------


def _scan_for_markers(text: str) -> bool:
    """The documentElement readiness contract, element-qualified (AC-4).
    Deliberately NOT a substring scan: `this.dataset.ready` on a custom
    element is not this contract."""
    return bool(_DOCUMENT_READY_RE.search(text))


def page_implements_signal(server: StaticServer, src_rel: str, frame_url: str) -> bool:
    """Does this frame's page implement the documentElement readiness signal
    at all?

    Static scan of the served master plus its bounded same-origin scripts.
    Decided BEFORE rendering so 'implements the signal but never fires it'
    (loud failure naming the frame) is distinguishable from 'does not
    implement it' (bounded-budget fallback, recorded in the receipt).
    """
    html = server.fetch(src_rel, frame_url).decode("utf-8", "replace")
    if _scan_for_markers(html):
        return True
    for count, src in enumerate(_SCRIPT_SRC_RE.findall(html)):
        if count >= MAX_SCANNED_SCRIPTS:
            break
        if src.startswith("data:"):
            continue
        if src.startswith(("http://", "https://", "//")) \
                and "127.0.0.1" not in src and "localhost" not in src:
            continue  # external scripts are outside the render's contract
        try:
            js = server.fetch(src_rel, src).decode("utf-8", "replace")
        except OSError:
            continue
        if _scan_for_markers(js):
            return True
    return False


class Chrome:
    """One headless Chrome process, driven over `--remote-debugging-pipe`.

    Chrome reads commands from fd 3 and writes events to fd 4, NUL-delimited
    JSON — stdlib-only, no websocket. One browser connection serves the whole
    render; each FRAME gets its own target created at its final URL and torn
    down after capture.

    Per-frame targets are load-bearing: navigating a tab across processes
    (about:blank -> http) makes Chrome replace the page target mid-flight, and
    the old CDP session dies nondeterministically ("Session with given id not
    found"). A target created at its final URL never crosses that boundary.
    Session-scoped overrides give the exact canvas viewport — headless=new's
    window includes browser UI, so `--window-size` alone does not yield the
    declared canvas (verified in the task spike).
    """

    def __init__(self, chrome: str) -> None:
        self.binary = chrome  # kept for the budget-fallback invocation
        self._pending: dict[int, dict] = {}
        self._events: list[dict] = []
        self._buf = b""
        self._msg_id = 0
        self._proc: subprocess.Popen | None = None
        self._profile = Path(tempfile.mkdtemp(prefix="visuals-render-"))
        self._launch(chrome)
        self._browser_setup()

    # ---- transport ---------------------------------------------------------

    def _launch(self, chrome: str) -> None:
        to_chrome_r, to_chrome_w = os.pipe()
        from_chrome_r, from_chrome_w = os.pipe()

        def child_setup() -> None:  # renumber so chrome finds its pipe at fds 3/4
            if to_chrome_r != 3:
                os.dup2(to_chrome_r, 3)
                os.close(to_chrome_r)
            if from_chrome_w != 4:
                os.dup2(from_chrome_w, 4)
                os.close(from_chrome_w)

        try:
            self._proc = subprocess.Popen(
                [chrome, "--headless=new", "--no-sandbox", "--disable-gpu",
                 "--hide-scrollbars", "--default-background-color=FFFFFFFF",
                 "--no-first-run", "--disable-extensions",
                 "--disable-component-extensions-with-background-pages",
                 "--disable-background-networking", "--disable-sync",
                 f"--user-data-dir={self._profile}", "--remote-debugging-pipe"],
                pass_fds=(3, 4), preexec_fn=child_setup,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True,  # own process group: close() can reap
            )  # stderr must NOT be an undrained PIPE: chrome's noise fills the
            # 64K pipe buffer and blocks the whole browser.
        except OSError as exc:
            raise RenderError(f"chrome could not be launched: {exc}") from exc
        os.close(to_chrome_r)
        os.close(from_chrome_w)
        self._to_chrome_w, self._from_chrome_r = to_chrome_w, from_chrome_r
        os.set_blocking(self._from_chrome_r, False)
        # fresh transport state: a relaunched chrome must not see stale bytes
        self._buf = b""
        self._pending.clear()
        self._events.clear()

    def _pump(self) -> None:
        try:
            chunk = os.read(self._from_chrome_r, 1 << 20)
        except BlockingIOError:
            return
        if not chunk:
            raise RenderError("chrome terminated during the CDP session")
        self._buf += chunk
        while b"\x00" in self._buf:
            raw, self._buf = self._buf.split(b"\x00", 1)
            msg = json.loads(raw)
            if "id" in msg:
                self._pending[msg["id"]] = msg
            else:
                self._events.append(msg)

    def _send(self, method: str, params: dict | None = None,
              session_id: str | None = None) -> int:
        self._msg_id += 1
        msg: dict = {"id": self._msg_id, "method": method, "params": params or {}}
        if session_id:
            msg["sessionId"] = session_id
        os.write(self._to_chrome_w, json.dumps(msg).encode() + b"\x00")
        return self._msg_id

    def _wait_result(self, mid: int, timeout: float) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self._pump()
            if mid in self._pending:
                resp = self._pending.pop(mid)
                if "error" in resp:
                    raise RenderError(
                        f"chrome error: {resp['error'].get('message', resp['error'])}"
                    )
                return resp
            time.sleep(0.02)
        raise RenderError(f"chrome did not answer a CDP command within {timeout:g}s")

    def _send_wait(self, method: str, params: dict | None = None,
                   session_id: str | None = None, timeout: float = 30.0) -> dict:
        return self._wait_result(self._send(method, params, session_id), timeout)

    def _browser_setup(self) -> None:
        """Keep flattened auto-attach on: each per-frame target then delivers
        its session as a Target.attachedToTarget event, and wait for startup
        quiescence — headless=new keeps an internal chrome://headless command
        page alive for a moment, and a createTarget issued during that window
        is silently never answered (verified in the task spike)."""
        mid = self._send("Target.setAutoAttach",
                         {"autoAttach": True, "waitForDebuggerOnStart": False,
                          "flatten": True})
    def _browser_setup(self) -> None:
        """Enable flattened auto-attach, then PROVE the transport with a
        throwaway target, relaunching chrome if it never answers.

        headless=new's startup has a nondeterministic window in which a
        createTarget is silently never answered (chrome://headless command
        page settling); observed with identical inputs, so it cannot be waited
        out by clock — it is waited out by proving a round trip works.
        """
        for attempt in range(5):
            mid = self._send("Target.setAutoAttach",
                             {"autoAttach": True, "waitForDebuggerOnStart": False,
                              "flatten": True})
            self._wait_result(mid, 30.0)
            time.sleep(1.0)  # let the startup attach burst finish
            probe = self._send("Target.createTarget", {"url": "about:blank"})
            try:
                target_id, _sid = self._await_session(probe, timeout=6.0)
                self._send("Target.closeTarget", {"targetId": target_id})
                self._pending.clear()
                self._events.clear()
                return
            except RenderError:
                if attempt == 4:
                    raise RenderError(
                        "chrome never accepted a render target over the debugging "
                        "pipe after 5 launches — the environment cannot render"
                    )
                self._kill_tree()  # relaunch fresh
                self._launch(self.binary)
                time.sleep(1.0)

    def _kill_tree(self) -> None:
        """Kill the chrome process group."""
        if self._proc is not None:
            try:
                os.killpg(os.getpgid(self._proc.pid), 9)
            except (ProcessLookupError, PermissionError):
                pass
            try:
                self._proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass

    def close(self) -> None:
        """Kill chrome AND its whole process tree, then reap promptly.

        Terminating only the parent leaves zygote/gpu/network children alive
        holding memory and profile locks — under a test suite of many renders
        that accumulation alone poisons subsequent launches.
        """
        self._kill_tree()
        shutil.rmtree(self._profile, ignore_errors=True)

    # ---- one frame ----------------------------------------------------------

    def render_frame(
        self, url: str, name: str, width: int, height: int,
        readiness_timeout: float,
    ) -> bytes:
        """One frame end to end: fresh target at its final URL, session
        attached, load waited, readiness polled, screenshot captured, target
        closed. Raises RenderError naming the frame on any failure."""
        create_id = self._send("Target.createTarget", {"url": url})
        self._pending_url = url
        target_id, sid = self._await_session(create_id)
        try:
            self._send_wait("Page.enable", session_id=sid)
            self._send_wait("Runtime.enable", session_id=sid)
            self._send_wait(
                "Emulation.setDeviceMetricsOverride",
                {"width": width, "height": height, "deviceScaleFactor": 1,
                 "mobile": False},
                sid,
            )
            self._wait_load(sid, name, url)
            self._wait_ready(sid, name, url, readiness_timeout)
            self._wait_settled(sid, name, url, readiness_timeout)
            resp = self._send_wait("Page.captureScreenshot", {"format": "png"},
                                   sid, 60.0)
            data = base64.b64decode(resp["result"]["data"])
            if not data:
                raise RenderError(f"empty render for frame {name!r} ({url})")
            return data
        finally:
            self._send("Target.closeTarget", {"targetId": target_id})

    def _await_session(self, create_id: int, timeout: float = 30.0) -> tuple[str, str]:
        """Wait for a created target's session. The attachedToTarget event can
        arrive BEFORE the createTarget ack, so page sessions are retained by
        targetId rather than discarded between iterations."""
        deadline = time.monotonic() + timeout
        target_id: str | None = None
        last_create_sent = time.monotonic()
        page_sessions: dict[str, str] = {}
        while time.monotonic() < deadline:
            self._pump()
            create_resp = self._pending.pop(create_id, None)
            if create_resp is not None:
                if "error" in create_resp:
                    raise RenderError(
                        "chrome error creating the render target: "
                        + str(create_resp["error"].get("message", create_resp["error"]))
                    )
                target_id = create_resp.get("result", {}).get("targetId")
            elif target_id is None and time.monotonic() - last_create_sent > 2.0:
                # headless=new's startup window can swallow a createTarget
                # entirely; retry rather than fail (the old id stays pending,
                # harmless — the ack is ignored when it finally arrives).
                create_id = self._send("Target.createTarget", {"url": self._pending_url})
                last_create_sent = time.monotonic()
            for ev in self._events:
                if ev.get("method") != "Target.attachedToTarget":
                    continue
                info = ev["params"]["targetInfo"]
                if info.get("type") == "page":
                    page_sessions[info["targetId"]] = ev["params"]["sessionId"]
            self._events.clear()
            if target_id is not None and target_id in page_sessions:
                return target_id, page_sessions[target_id]
            time.sleep(0.02)
        raise RenderError("chrome never attached a session for the render target")

    def _wait_load(self, sid: str, name: str, url: str,
                   timeout: float = LOAD_TIMEOUT_S) -> None:
        """Poll document.readyState via Runtime.evaluate.

        An event-driven wait (Page.loadEventFired) loses the race on a warm
        chrome: the load event can be consumed before Page.enable lands on the
        session, hanging the render for the full timeout. readyState polling
        cannot miss a completed load.
        """
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            resp = self._send_wait(
                "Runtime.evaluate",
                {"expression": "document.readyState", "returnByValue": True},
                sid, 10.0,
            )
            value = (resp.get("result", {}).get("result", {}) or {}).get("value", "")
            if value == "complete":
                return
            time.sleep(0.05)
        raise RenderError(
            f"frame {name!r} ({url}): page never finished loading within {timeout:g}s"
        )

    def _wait_ready(self, sid: str, name: str, url: str, timeout: float) -> None:
        """Poll the explicit readiness signal; a never-fired signal fails
        loudly naming the frame, the attributes polled, and that no value
        appeared (task 0017 AC-5: the message must let a reader tell a stuck
        page from a detection error, so it asserts neither)."""
        deadline = time.monotonic() + timeout
        # Both keys of the documentElement contract, in one evaluation: the
        # skill's original `ready` and the corpus's existing `rendered` (AC-4).
        expression = (
            "(function(){var d=document.documentElement;"
            "return [d.dataset.ready||'', d.dataset.rendered||''];})()"
        )
        while time.monotonic() < deadline:
            resp = self._send_wait(
                "Runtime.evaluate",
                {"expression": expression, "returnByValue": True},
                sid,
                min(10.0, timeout),
            )
            values = resp.get("result", {}).get("result", {}).get("value", []) or []
            if "true" in values:
                return
            if "error" in values:
                fired = "dataset.rendered" if values.index("error") == 1 else "dataset.ready"
                raise RenderError(
                    f"frame {name!r} ({url}): page signalled readiness error "
                    f"(documentElement.{fired} = 'error')"
                )
            time.sleep(0.05)
        raise RenderError(
            f"frame {name!r} ({url}): the page was detected as implementing the "
            "readiness signal, but no value appeared on either attribute polled "
            "(documentElement.dataset.ready, documentElement.dataset.rendered) "
            f"within {timeout:g}s — the signal was polled and never fired"
        )

    def _wait_settled(self, sid: str, name: str, url: str, timeout: float,
                      settle_cap: float = 10.0) -> None:
        """After the readiness signal fires, wait for the page's declared
        animations/transitions to materialise before capture (task 0017, AC-1
        reproduction).

        The corpus's brand CSS gives progressive-build layers a 240ms opacity
        transition (`brand.css` `.layer`); a capture taken at the moment the
        signal fires is mid-fade and renders partially visible layers that
        the corpus's own settled output does not have. The readiness signal
        marks the content as rendered; the settled wait covers the material-
        isation the signal's author cannot express. Strictly bounded (the
        corpus settle pattern completes in well under a second) so a page
        with an endless animation still captures at the cap. No Chrome flag
        and no budget changes — the invocation is untouched."""
        deadline = time.monotonic() + min(settle_cap, max(timeout, 1.0))
        expression = (
            "(function(){var a=document.getAnimations();"
            "for(var i=0;i<a.length;i++){var s=a[i].playState;"
            "if(s==='running'||s==='pending')return 'busy';}"
            "return 'settled';})()"
        )
        while time.monotonic() < deadline:
            resp = self._send_wait(
                "Runtime.evaluate",
                {"expression": expression, "returnByValue": True},
                sid, 10.0,
            )
            if resp.get("result", {}).get("result", {}).get("value") == "settled":
                return
            time.sleep(0.05)

    # Public CDP access for measurement instrumentation. Retain the old
    # methods for users of the render._Chrome compatibility alias.
    send = _send
    request = _send_wait



def open_frame(chrome: Chrome, url: str, name: str, width: int,
                height: int, signalled: bool) -> tuple[str, str]:
    create = chrome._send("Target.createTarget", {"url": url})
    chrome._pending_url = url
    target, sid = chrome._await_session(create)
    try:
        chrome._send_wait("Page.enable", session_id=sid)
        chrome._send_wait("Runtime.enable", session_id=sid)
        chrome._send_wait("DOM.enable", session_id=sid)
        chrome._send_wait("CSS.enable", session_id=sid)
        chrome._send_wait("Emulation.setDeviceMetricsOverride", {
            "width": width, "height": height, "deviceScaleFactor": 1,
            "mobile": False,
        }, sid)
        chrome._wait_load(sid, name, url)
        if signalled:
            chrome._wait_ready(sid, name, url, DEFAULT_READINESS_TIMEOUT_S)
            chrome._wait_settled(sid, name, url, DEFAULT_READINESS_TIMEOUT_S)
        else:
            chrome._send_wait("Runtime.evaluate", {
                "expression": "document.fonts.ready.then(() => true)",
                "awaitPromise": True, "returnByValue": True,
            }, sid)
        return target, sid
    except Exception:
        chrome._send("Target.closeTarget", {"targetId": target})
        raise
