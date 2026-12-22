from __future__ import annotations

from dataclasses import dataclass
import json
import time
from typing import Any
from urllib.parse import urlsplit

from core.kernel_cdp_session import KernelCDPSessionError
from core.kernel_process import (
    extract_cdp_port_from_request_params,
    extract_remote_debugging_port,
)
from core.process import listening_ports_by_pid, process_command_line_by_pid


class FirefoxBiDiSessionError(KernelCDPSessionError):
    """Raised when Firefox WebDriver BiDi connection or commands fail."""


@dataclass(frozen=True)
class FirefoxKernelRuntime:
    environment_name: str
    pid: int
    debug_port: int
    web_socket_url: str
    command_line: str = ""
    browser_name: str = ""
    browser_version: str = ""
    user_agent: str = ""


def probe_firefox_bidi_version(
    port: int,
    *,
    timeout_seconds: float = 5,
) -> dict[str, str] | None:
    """Connect to Firefox WebDriver BiDi on 127.0.0.1:<port>/session, read version info, and end session."""
    if not isinstance(port, int) or isinstance(port, bool) or not (1 <= port <= 65535):
        return None
    try:
        import websocket
    except ImportError as exc:
        raise FirefoxBiDiSessionError("websocket-client is required for Firefox WebDriver BiDi") from exc

    ws_url = f"ws://127.0.0.1:{port}/session"
    ws = None
    try:
        deadline = time.monotonic() + float(timeout_seconds)
        ws = websocket.create_connection(
            ws_url,
            timeout=min(float(timeout_seconds), 5.0),
            suppress_origin=True,
        )
        ws.send(json.dumps({"id": 1, "method": "session.new", "params": {"capabilities": {}}}))
        capabilities: dict[str, Any] | None = None
        while time.monotonic() < deadline:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            ws.settimeout(min(remaining, 5.0))
            raw = ws.recv()
            if not raw:
                return None
            msg = json.loads(raw)
            if msg.get("id") != 1:
                continue
            if msg.get("type") == "error" or "error" in msg:
                return None
            result = msg.get("result")
            if isinstance(result, dict):
                caps = result.get("capabilities")
                if isinstance(caps, dict):
                    capabilities = caps
            break
        if capabilities is None:
            return None
        try:
            ws.settimeout(min(max(deadline - time.monotonic(), 1.0), 3.0))
            ws.send(json.dumps({"id": 2, "method": "session.end", "params": {}}))
            end_deadline = time.monotonic() + 2.0
            while time.monotonic() < end_deadline:
                raw = ws.recv()
                if not raw:
                    break
                msg = json.loads(raw)
                if msg.get("id") == 2:
                    break
        except Exception:
            pass
        return {
            "browser_name": str(capabilities.get("browserName") or ""),
            "browser_version": str(capabilities.get("browserVersion") or ""),
            "user_agent": str(capabilities.get("userAgent") or ""),
            "web_socket_url": ws_url,
        }
    except Exception:
        return None
    finally:
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass


def resolve_firefox_runtime(
    environment_name: str,
    pid: int,
    timeout_seconds: int = 30,
    debug_port: int = 0,
    probe_timeout_seconds: int = 3,
) -> FirefoxKernelRuntime:
    """Resolve Firefox remote debugging port (WebDriver BiDi) from a UI-launched kernel PID."""
    deadline = time.monotonic() + max(float(timeout_seconds), 1.0)
    command_line = process_command_line_by_pid(pid)
    candidate_ports: list[int] = []
    for port in (
        debug_port,
        extract_remote_debugging_port(command_line),
        extract_cdp_port_from_request_params(command_line),
    ):
        if port and port not in candidate_ports:
            candidate_ports.append(port)

    # First give explicit / command-line candidate ports a short focused window.
    probe_deadline = min(deadline, time.monotonic() + max(float(probe_timeout_seconds), 1.0))
    while candidate_ports and time.monotonic() < probe_deadline:
        for port in candidate_ports:
            info = probe_firefox_bidi_version(port, timeout_seconds=min(3.0, max(probe_deadline - time.monotonic(), 0.5)))
            if info:
                return FirefoxKernelRuntime(
                    environment_name=environment_name,
                    pid=pid,
                    debug_port=port,
                    web_socket_url=info["web_socket_url"],
                    command_line=command_line,
                    browser_name=info["browser_name"],
                    browser_version=info["browser_version"],
                    user_agent=info["user_agent"],
                )
        time.sleep(0.3)

    # Fallback: poll both command-line candidates and listening ports owned by pid.
    while time.monotonic() < deadline:
        if not command_line:
            command_line = process_command_line_by_pid(pid)
            for port in (
                extract_remote_debugging_port(command_line),
                extract_cdp_port_from_request_params(command_line),
            ):
                if port and port not in candidate_ports:
                    candidate_ports.append(port)
        ports_to_try = list(candidate_ports)
        for port in listening_ports_by_pid(pid):
            if port and port not in ports_to_try:
                ports_to_try.append(port)
        for port in ports_to_try:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            info = probe_firefox_bidi_version(port, timeout_seconds=min(3.0, max(remaining, 0.5)))
            if info:
                return FirefoxKernelRuntime(
                    environment_name=environment_name,
                    pid=pid,
                    debug_port=port,
                    web_socket_url=info["web_socket_url"],
                    command_line=command_line,
                    browser_name=info["browser_name"],
                    browser_version=info["browser_version"],
                    user_agent=info["user_agent"],
                )
        time.sleep(0.5)

    raise TimeoutError(
        f"Firefox remote debugging (WebDriver BiDi) port was not ready for env={environment_name}, pid={pid}, "
        f"candidate_ports={candidate_ports}"
    )


def _decode_bidi_remote_value(node: Any) -> Any:
    if not isinstance(node, dict):
        return node
    value_type = node.get("type")
    if value_type in {"undefined", "null"}:
        return None
    if value_type in {"string", "number", "boolean"}:
        return node.get("value")
    if value_type == "bigint":
        raw = node.get("value")
        try:
            return int(raw)
        except (TypeError, ValueError):
            return raw
    if value_type == "array":
        items = node.get("value")
        return [_decode_bidi_remote_value(item) for item in items] if isinstance(items, list) else []
    if value_type == "object":
        pairs = node.get("value")
        if not isinstance(pairs, list):
            return {}
        result: dict[str, Any] = {}
        for pair in pairs:
            if isinstance(pair, (list, tuple)) and len(pair) == 2:
                key = _decode_bidi_remote_value(pair[0])
                result[str(key)] = _decode_bidi_remote_value(pair[1])
        return result
    return node.get("value")


def close_firefox_browser(
    web_socket_url: str,
    timeout_seconds: float = 20,
) -> None:
    """Gracefully shut down a Firefox/Ginsfox kernel via WebDriver BiDi browser.close."""
    url = str(web_socket_url or "").strip()
    if not url:
        raise ValueError("web_socket_url must not be empty")
    try:
        import websocket
    except ImportError as exc:
        raise FirefoxBiDiSessionError("websocket-client is required for Firefox WebDriver BiDi") from exc

    ws = None
    try:
        ws = websocket.create_connection(
            url,
            timeout=min(float(timeout_seconds), 10),
            suppress_origin=True,
        )
        ws.settimeout(min(float(timeout_seconds), 10))
        ws.send(json.dumps({"id": 1, "method": "session.new", "params": {"capabilities": {}}}))
        deadline = time.monotonic() + float(timeout_seconds)
        while time.monotonic() < deadline:
            raw = ws.recv()
            msg = json.loads(raw)
            if msg.get("id") == 1:
                break
        ws.send(json.dumps({"id": 2, "method": "browser.close", "params": {}}))
        while time.monotonic() < deadline:
            try:
                raw = ws.recv()
            except Exception:
                return
            if not raw:
                return
            msg = json.loads(raw)
            if msg.get("id") == 2:
                if msg.get("type") == "error":
                    raise FirefoxBiDiSessionError(
                        f"Firefox BiDi browser.close failed: {msg.get('error')}: {msg.get('message')}"
                    )
                return
    except FirefoxBiDiSessionError:
        raise
    except Exception as exc:
        raise FirefoxBiDiSessionError(f"Firefox BiDi browser.close failed: {exc}") from exc
    finally:
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass


class FirefoxBiDiSession:
    """Drop-in WebDriver BiDi session compatible with LocalAuthLabPage and BrowserStorageInspector."""

    def __init__(self, web_socket_url: str, timeout_seconds: float = 20) -> None:
        url = str(web_socket_url or "").strip()
        if not url:
            raise ValueError("web_socket_url must not be empty")
        self.web_socket_url = url
        self.timeout_seconds = float(timeout_seconds)
        self.session_id = ""
        self.browser_name = ""
        self.browser_version = ""
        self.user_agent = ""
        self.context_id = ""
        self._ws = None
        self._command_id = 0

    def connect(self, initial_url: str = "about:blank") -> "FirefoxBiDiSession":
        if self._ws is not None:
            return self
        try:
            import websocket
        except ImportError as exc:
            raise FirefoxBiDiSessionError("websocket-client is required for Firefox WebDriver BiDi") from exc
        try:
            self._ws = websocket.create_connection(
                self.web_socket_url,
                timeout=min(self.timeout_seconds, 10),
                suppress_origin=True,
            )
            self._ws.settimeout(min(self.timeout_seconds, 10))
            sess = self._bidi_command("session.new", {"capabilities": {}})
            self.session_id = str(sess.get("sessionId") or "")
            caps = sess.get("capabilities") or {}
            if isinstance(caps, dict):
                self.browser_name = str(caps.get("browserName") or "")
                self.browser_version = str(caps.get("browserVersion") or "")
                self.user_agent = str(caps.get("userAgent") or "")
            created = self._bidi_command("browsingContext.create", {"type": "tab"})
            self.context_id = str(created.get("context") or "")
            if not self.context_id:
                raise FirefoxBiDiSessionError(f"Firefox BiDi did not return a browsing context: {created}")
            if initial_url and initial_url != "about:blank":
                self.navigate(initial_url)
        except Exception:
            self.close()
            raise
        return self

    def __enter__(self) -> "FirefoxBiDiSession":
        return self.connect()

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    def close(self) -> None:
        ws = self._ws
        ctx = self.context_id
        session_id = self.session_id
        self.context_id = ""
        self.session_id = ""
        if ws is not None and ctx:
            try:
                self._bidi_command("browsingContext.close", {"context": ctx}, timeout_seconds=5)
            except Exception:
                pass
        if ws is not None and session_id:
            try:
                self._bidi_command("session.end", {}, timeout_seconds=3)
            except Exception:
                pass
        self._ws = None
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass

    def close_browser(self) -> None:
        if self._ws is None:
            close_firefox_browser(self.web_socket_url, timeout_seconds=self.timeout_seconds)
            return
        self.context_id = ""
        self.session_id = ""
        try:
            self._bidi_command("browser.close", {}, timeout_seconds=min(self.timeout_seconds, 10))
        except FirefoxBiDiSessionError as exc:
            # Firefox often closes the BiDi websocket immediately upon browser.close.
            if "closed while waiting" not in str(exc) and "Connection is already closed" not in str(exc):
                raise
        finally:
            ws = self._ws
            self._ws = None
            if ws is not None:
                try:
                    ws.close()
                except Exception:
                    pass

    def _bidi_command(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        if self._ws is None:
            raise FirefoxBiDiSessionError("Firefox BiDi session is not connected")
        self._command_id += 1
        command_id = self._command_id
        timeout = float(timeout_seconds or self.timeout_seconds)
        deadline = time.monotonic() + timeout
        self._ws.settimeout(max(timeout, 1.0))
        self._ws.send(json.dumps({"id": command_id, "method": method, "params": params or {}}))
        while time.monotonic() < deadline:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            self._ws.settimeout(max(remaining, 0.5))
            try:
                raw = self._ws.recv()
            except Exception as exc:
                raise FirefoxBiDiSessionError(f"Firefox BiDi receive failed for {method}: {exc}") from exc
            if not raw:
                raise FirefoxBiDiSessionError(f"Firefox BiDi closed while waiting for {method}")
            message = json.loads(raw)
            if message.get("id") != command_id:
                continue
            if message.get("type") == "error" or "error" in message:
                raise FirefoxBiDiSessionError(
                    f"Firefox BiDi command failed: {method}: {message.get('error')}: {message.get('message')}"
                )
            result = message.get("result")
            return result if isinstance(result, dict) else {}
        raise FirefoxBiDiSessionError(f"Firefox BiDi command timed out: {method}")

    def command(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        if method == "Network.getCookies":
            urls = (params or {}).get("urls") or []
            filter_params: dict[str, Any] = {}
            if urls:
                parsed = urlsplit(str(urls[0]))
                if parsed.hostname:
                    filter_params["domain"] = parsed.hostname
            result = self._bidi_command(
                "storage.getCookies",
                {"filter": filter_params} if filter_params else {},
                timeout_seconds=timeout_seconds,
            )
            cookies = []
            for raw_cookie in result.get("cookies") or []:
                if not isinstance(raw_cookie, dict):
                    continue
                val_obj = raw_cookie.get("value")
                val = val_obj.get("value", "") if isinstance(val_obj, dict) else str(val_obj or "")
                cookies.append(
                    {
                        "name": str(raw_cookie.get("name") or ""),
                        "value": str(val),
                        "domain": str(raw_cookie.get("domain") or ""),
                        "path": str(raw_cookie.get("path") or "/"),
                        "httpOnly": bool(raw_cookie.get("httpOnly", False)),
                        "secure": bool(raw_cookie.get("secure", False)),
                    }
                )
            return {"cookies": cookies}
        return self._bidi_command(method, params, timeout_seconds=timeout_seconds)

    def navigate(
        self,
        url: str,
        timeout_seconds: float | None = None,
        *,
        wait: str = "complete",
    ) -> None:
        timeout = timeout_seconds or self.timeout_seconds
        self._bidi_command(
            "browsingContext.navigate",
            {"context": self.context_id, "url": url, "wait": wait},
            timeout_seconds=timeout,
        )

    def evaluate(self, expression: str, timeout_seconds: float | None = None) -> Any:
        result = self._bidi_command(
            "script.evaluate",
            {
                "expression": expression,
                "target": {"context": self.context_id},
                "awaitPromise": True,
                "resultOwnership": "none",
            },
            timeout_seconds=timeout_seconds,
        )
        if result.get("type") == "exception" or result.get("exceptionDetails"):
            details = result.get("exceptionDetails") or {}
            text = details.get("text") if isinstance(details, dict) else str(details)
            raise FirefoxBiDiSessionError(str(text or "JavaScript evaluation failed"))
        return _decode_bidi_remote_value(result.get("result"))

    def wait_until(
        self,
        expression: str,
        timeout_seconds: float | None = None,
        message: str = "condition was not satisfied",
    ) -> Any:
        deadline = time.time() + (timeout_seconds or self.timeout_seconds)
        last_value: Any = None
        while time.time() < deadline:
            last_value = self.evaluate(expression, timeout_seconds=max(0.5, deadline - time.time()))
            if last_value:
                return last_value
            time.sleep(0.1)
        raise FirefoxBiDiSessionError(f"{message}; last_value={last_value!r}")

    def wait_for_selector(self, selector: str, timeout_seconds: float | None = None) -> None:
        encoded = json.dumps(selector)
        self.wait_until(
            """
            (() => {
              const element = document.querySelector(%s);
              if (!element || element.hidden) return false;
              const style = getComputedStyle(element);
              return style.display !== 'none' && style.visibility !== 'hidden';
            })()
            """ % encoded,
            timeout_seconds,
            f"selector not visible: {selector}",
        )

    def fill(self, selector: str, value: str) -> None:
        result = self.evaluate(
            """
            (() => {
              const element = document.querySelector(%s);
              if (!element) return {ok: false, reason: 'NOT_FOUND'};
              const setter = Object.getOwnPropertyDescriptor(
                element instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype,
                'value'
              ).set;
              setter.call(element, %s);
              element.dispatchEvent(new Event('input', {bubbles: true}));
              element.dispatchEvent(new Event('change', {bubbles: true}));
              return {ok: true};
            })()
            """ % (json.dumps(selector), json.dumps(value))
        )
        if not isinstance(result, dict) or not result.get("ok"):
            raise FirefoxBiDiSessionError(f"cannot fill selector {selector}: {result}")

    def click(self, selector: str) -> None:
        result = self.evaluate(
            """
            (() => {
              const element = document.querySelector(%s);
              if (!element) return {ok: false, reason: 'NOT_FOUND'};
              element.click();
              return {ok: true};
            })()
            """ % json.dumps(selector)
        )
        if not isinstance(result, dict) or not result.get("ok"):
            raise FirefoxBiDiSessionError(f"cannot click selector {selector}: {result}")

    def text(self, selector: str) -> str:
        value = self.evaluate(
            """
            (() => {
              const element = document.querySelector(%s);
              return element ? (element.textContent || '').trim() : null;
            })()
            """ % json.dumps(selector)
        )
        if value is None:
            raise FirefoxBiDiSessionError(f"cannot read selector: {selector}")
        return str(value)

    @property
    def current_url(self) -> str:
        return str(self.evaluate("location.href") or "")
