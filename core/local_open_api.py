from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Mapping

from core.config import timeout_seconds as config_timeout_seconds
from core.firefox_bidi_session import FirefoxBiDiSession
from core.kernel_cdp_session import KernelCDPSession, close_kernel_browser
from core.kernel_process import wait_kernel_cdp_ready
from core.process import wait_for_pid_running, wait_for_pid_stopped


LOCAL_OPEN_API_BASE_URL_ENV = "DICLOAK_LOCAL_OPEN_API_BASE_URL"
LOCAL_OPEN_API_KEY_ENV = "DICLOAK_LOCAL_OPEN_API_KEY"
MEMBER_OPEN_API_TOKEN_ENV = "DICLOAK_API_MEMBER_EDIT_TOKEN"
DEFAULT_LOCAL_OPEN_API_BASE_URL = "http://127.0.0.1:52140"

_FIREFOX_FAMILY_ALIASES = frozenset({"firefox", "ginsfox"})
_CHROME_FAMILY_ALIASES = frozenset({"chrome", "chromium", "ginsbrowser"})


class LocalOpenApiError(RuntimeError):
    """Raised when DICloak Local Open API v2 requests or lifecycle operations fail."""


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def configured_member_open_api_token(config: Mapping[str, Any] | None) -> str:
    """Read the pre-configured 「成员 Open API token」 from runtime config / account group.

    Matches `tests/p0/member_management/member_open_api.py` isolation rules:
    test-package runs never fall back to production shell environment variables.
    """
    cfg = _mapping(config)
    test_data = _mapping(cfg.get("test_data"))
    api_member_edit = _mapping(test_data.get("api_member_edit"))
    account = _mapping(cfg.get("account"))
    is_test_package = (
        cfg.get("_app_package_kind") == "test"
        or cfg.get("_account_package_kind") == "test"
    )
    profile_selected = bool(cfg.get("_account_profile_file"))

    if "member_api_token" in account:
        token_from_config = str(account.get("member_api_token") or "").strip()
    else:
        token_from_config = str(api_member_edit.get("token") or "").strip()
    if token_from_config:
        return token_from_config
    if is_test_package or profile_selected:
        return ""
    return os.environ.get(MEMBER_OPEN_API_TOKEN_ENV, "").strip()


def _normalize_browser_family(value: str | None) -> str:
    text = str(value or "").strip().lower()
    if text in _FIREFOX_FAMILY_ALIASES:
        return "firefox"
    if text in _CHROME_FAMILY_ALIASES:
        return "chrome"
    return text


def _extract_port_from_ws_url(ws_url: str) -> int:
    text = str(ws_url or "").strip()
    if not text:
        return 0
    try:
        parsed = urllib.parse.urlsplit(text)
        return int(parsed.port or 0)
    except Exception:
        return 0


def _read_chrome_cdp_version(port: int, *, timeout_seconds: float = 5.0) -> tuple[str, str]:
    endpoint = f"http://127.0.0.1:{port}/json/version"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirects())
    try:
        with opener.open(endpoint, timeout=max(float(timeout_seconds), 1.0)) as resp:
            raw = resp.read(65536).decode("utf-8", errors="replace")
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            return "", ""
        browser_field = str(payload.get("Browser") or "").strip()
        if "/" in browser_field:
            name, version = browser_field.split("/", 1)
            return name.strip(), version.strip()
        return browser_field, ""
    except Exception:
        return "", ""


@dataclass(frozen=True)
class LocalOpenApiProfileSession:
    profile_id: str
    pid: int
    serial_number: int
    debug_port: int
    web_socket_url: str
    browser_family: str
    debug_protocol: str
    raw_data: dict[str, Any]

    @property
    def is_firefox(self) -> bool:
        if _normalize_browser_family(self.browser_family) == "firefox":
            return True
        if self.debug_protocol.strip().lower() in {"bidi", "webdriver-bidi"}:
            return True
        ws_lower = self.web_socket_url.strip().lower()
        return ws_lower.endswith("/session") or "/session/" in ws_lower

    @property
    def effective_debug_port(self) -> int:
        return self.debug_port or _extract_port_from_ws_url(self.web_socket_url)


class LocalOpenApiEnvironmentHandle:
    """Managed browser environment launched via DICloak Local Open API v2.

    Usable both as a context manager (`with ... as env:`) and via explicit `.close()`.
    Automatically attaches `FirefoxBiDiSession` for Firefox kernels or `KernelCDPSession`
    for Chrome/Chromium kernels, and handles graceful shutdown, PID exit verification,
    and optional APP environment-list state synchronization.
    """

    def __init__(
        self,
        *,
        client: "LocalOpenApiClient",
        session: LocalOpenApiProfileSession,
        environment_name: str = "",
        environment_page: Any = None,
        config: Mapping[str, Any] | None = None,
        driver: Any = None,
        browser_name: str = "",
        browser_version: str = "",
        wait_app_closed: bool = True,
        close_timeout_seconds: float | None = None,
        process_timeout_seconds: float | None = None,
        driver_timeout_seconds: float = 25,
    ) -> None:
        self.client = client
        self.session = session
        self.environment_name = str(environment_name or "").strip()
        self.environment_page = environment_page
        self.config = dict(config or client.config or {})
        self.driver = driver
        self.browser_name = str(browser_name or "").strip()
        self.browser_version = str(browser_version or "").strip()
        self._wait_app_closed = bool(wait_app_closed)
        self._close_timeout_seconds = close_timeout_seconds
        self._process_timeout_seconds = process_timeout_seconds
        self._driver_timeout_seconds = float(driver_timeout_seconds)
        self._closed = False

    @property
    def profile_id(self) -> str:
        return self.session.profile_id

    @property
    def pid(self) -> int:
        return self.session.pid

    @property
    def debug_port(self) -> int:
        return self.session.effective_debug_port

    @property
    def web_socket_url(self) -> str:
        return self.session.web_socket_url

    @property
    def browser_family(self) -> str:
        return self.session.browser_family

    @property
    def is_firefox(self) -> bool:
        return self.session.is_firefox

    @property
    def is_chrome(self) -> bool:
        return not self.is_firefox

    @property
    def closed(self) -> bool:
        return self._closed

    def __enter__(self) -> "LocalOpenApiEnvironmentHandle":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close(raise_on_error=(exc_type is None))

    def connect_driver(self, *, timeout_seconds: float | None = None) -> Any:
        """Connect and attach the matching protocol driver (BiDi for Firefox, CDP for Chrome)."""
        if self.driver is not None:
            return self.driver
        timeout = float(timeout_seconds or self._driver_timeout_seconds or 25)
        if self.is_firefox:
            if not self.web_socket_url:
                raise LocalOpenApiError(
                    f"Local Open API 未返回火狐 WebDriver BiDi web_socket_url: {self.session.raw_data}"
                )
            bidi = FirefoxBiDiSession(self.web_socket_url, timeout_seconds=timeout)
            bidi.connect()
            self.driver = bidi
            self.browser_name = str(bidi.browser_name or "").strip()
            self.browser_version = str(bidi.browser_version or "").strip()
            return bidi

        port = self.debug_port
        if port <= 0:
            raise LocalOpenApiError(
                f"Local Open API 未返回有效的 Chrome CDP debug_port: {self.session.raw_data}"
            )
        wait_kernel_cdp_ready(port, timeout_seconds=max(int(timeout), 1))
        name, version = _read_chrome_cdp_version(port, timeout_seconds=min(timeout, 5.0))
        cdp_session = KernelCDPSession(port, timeout_seconds=timeout)
        cdp_session.connect()
        self.driver = cdp_session
        self.browser_name = name
        self.browser_version = version
        return cdp_session

    def _app_cdp_port(self) -> int:
        cdp_cfg = _mapping(self.config.get("cdp"))
        try:
            port = int(cdp_cfg.get("port") or 9222)
            return port if 1 <= port <= 65535 else 9222
        except Exception:
            return 9222

    def _request_browser_shutdown(self, *, close_timeout: float) -> bool:
        """Attempt graceful protocol close first; fall back to Local Open API stop_profile."""
        graceful_sent = False
        if self.is_firefox and self.driver is not None:
            try:
                self.driver.close_browser()
                graceful_sent = True
            except Exception:
                pass
            finally:
                self.driver = None
        elif self.is_chrome:
            if self.driver is not None:
                try:
                    self.driver.close()
                except Exception:
                    pass
                finally:
                    self.driver = None
            port = self.debug_port
            if port > 0:
                try:
                    close_kernel_browser(
                        port,
                        timeout_seconds=min(close_timeout, 20.0),
                        app_cdp_port=self._app_cdp_port(),
                    )
                    graceful_sent = True
                except Exception:
                    pass

        if not graceful_sent:
            try:
                self.client.stop_profile(self.profile_id, timeout_seconds=close_timeout)
            except Exception:
                pass
        return graceful_sent

    def close(
        self,
        *,
        wait_app_closed: bool | None = None,
        close_timeout_seconds: float | None = None,
        process_timeout_seconds: float | None = None,
        raise_on_error: bool = True,
    ) -> None:
        """Close the browser cleanly, verify process exit, and optionally sync APP list state."""
        if self._closed:
            return
        self._closed = True

        close_timeout = float(
            close_timeout_seconds
            if close_timeout_seconds is not None
            else (
                self._close_timeout_seconds
                if self._close_timeout_seconds is not None
                else config_timeout_seconds(self.config, "environment_close_seconds", 90)
            )
        )
        process_timeout = float(
            process_timeout_seconds
            if process_timeout_seconds is not None
            else (
                self._process_timeout_seconds
                if self._process_timeout_seconds is not None
                else config_timeout_seconds(self.config, "kernel_process_seconds", 90)
            )
        )
        sync_app = self._wait_app_closed if wait_app_closed is None else bool(wait_app_closed)

        graceful_sent = self._request_browser_shutdown(close_timeout=close_timeout)

        # Wait for process exit; if graceful protocol close stalled, escalate to stop_profile.
        stopped = False
        if graceful_sent and process_timeout > 10:
            first_wait = min(process_timeout / 2.0, 20.0)
            stopped = wait_for_pid_stopped(self.pid, timeout_seconds=int(max(first_wait, 1)))
            if not stopped:
                try:
                    self.client.stop_profile(self.profile_id, timeout_seconds=close_timeout)
                except Exception:
                    pass
                remaining = max(process_timeout - first_wait, 1.0)
                stopped = wait_for_pid_stopped(self.pid, timeout_seconds=int(remaining))
        else:
            stopped = wait_for_pid_stopped(self.pid, timeout_seconds=int(max(process_timeout, 1)))

        if not stopped and raise_on_error:
            label = self.environment_name or self.profile_id
            raise AssertionError(f"浏览器内核进程未正常退出: env={label}, pid={self.pid}")

        if sync_app and self.environment_page is not None and self.environment_name:
            try:
                self.environment_page.open_list()
                self.environment_page.search_environment(self.environment_name)
                self.environment_page.wait_environment_action_text(
                    self.environment_name,
                    "打开",
                    timeout_seconds=int(max(close_timeout, 1)),
                )
            except Exception:
                if raise_on_error:
                    raise


class LocalOpenApiClient:
    """General-purpose client for DICloak Local Open API v2 (http://127.0.0.1:52140).

    Uses the pre-configured 「成员 Open API token」 from the selected account group /
    `config/test_data.yaml` (`test_data.api_member_edit.token`) by default, without
    navigating or scraping the APP UI.
    """

    def __init__(
        self,
        *,
        cdp_driver: Any = None,
        config: Mapping[str, Any] | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout_seconds: float = 30,
    ) -> None:
        self.cdp = cdp_driver
        self.config = dict(config or (getattr(cdp_driver, "config", None) or {}))
        self.timeout_seconds = float(timeout_seconds)
        self._explicit_base_url = (base_url or "").strip()
        self._explicit_api_key = (api_key or "").strip()
        self._cached_base_url = ""
        self._cached_api_key = ""

    @property
    def base_url(self) -> str:
        if self._explicit_base_url:
            return self._explicit_base_url.rstrip("/")
        if self._cached_base_url:
            return self._cached_base_url
        env_url = os.environ.get(LOCAL_OPEN_API_BASE_URL_ENV, "").strip()
        if env_url:
            self._cached_base_url = env_url.rstrip("/")
            return self._cached_base_url
        cfg_url = str(
            _mapping(self.config.get("api")).get("local_open_api_base_url")
            or DEFAULT_LOCAL_OPEN_API_BASE_URL
        ).strip()
        self._cached_base_url = cfg_url.rstrip("/")
        return self._cached_base_url

    def resolve_api_key(self) -> str:
        """Resolve the API key, prioritizing the pre-configured 「成员 Open API token」."""
        if self._explicit_api_key:
            return self._explicit_api_key
        if self._cached_api_key:
            return self._cached_api_key

        member_token = configured_member_open_api_token(self.config)
        if member_token:
            self._cached_api_key = member_token
            return member_token

        cfg_key = str(
            _mapping(self.config.get("account")).get("local_open_api_key")
            or _mapping(self.config.get("api")).get("local_open_api_key")
            or ""
        ).strip()
        if cfg_key:
            self._cached_api_key = cfg_key
            return cfg_key

        is_test_package = (
            self.config.get("_app_package_kind") == "test"
            or self.config.get("_account_package_kind") == "test"
        )
        profile_selected = bool(self.config.get("_account_profile_file"))
        if not is_test_package and not profile_selected:
            env_key = os.environ.get(LOCAL_OPEN_API_KEY_ENV, "").strip()
            if env_key:
                self._cached_api_key = env_key
                return env_key

        raise LocalOpenApiError(
            "未获取到 Local Open API 密钥：请在账号组配置中填写「成员 Open API token」"
            "（或配置 test_data.api_member_edit.token）"
        )

    @staticmethod
    def _redact_secret(text: str, secret: str) -> str:
        if not secret:
            return text
        return str(text or "").replace(secret, "***")

    def _request_json(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        api_key = self.resolve_api_key()
        url = f"{self.base_url}{path}"
        data = json.dumps(payload or {}).encode("utf-8") if method in {"POST", "PUT", "PATCH"} else None
        headers = {"X-API-KEY": api_key}
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, method=method, headers=headers)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirects())
        timeout = timeout_seconds or self.timeout_seconds
        try:
            with opener.open(request, timeout=timeout) as response:
                raw = response.read(65536).decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            err_body = self._redact_secret(exc.read(1024).decode("utf-8", errors="replace"), api_key)
            raise LocalOpenApiError(
                f"Local Open API {method} {path} returned HTTP {exc.code}: {err_body}"
            ) from None
        except Exception as exc:
            raise LocalOpenApiError(
                f"Local Open API {method} {path} failed: {self._redact_secret(str(exc), api_key)}"
            ) from None

        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise LocalOpenApiError(
                f"Local Open API {method} {path} returned invalid JSON: {raw[:200]}"
            ) from exc
        if not isinstance(parsed, dict):
            raise LocalOpenApiError(f"Local Open API {method} {path} returned non-object payload")
        return parsed

    def resolve_profile_id(
        self,
        environment_name: str,
        *,
        environment_page: Any = None,
    ) -> str:
        """Resolve an environment's profile ID from its display name via EnvironmentPage."""
        target_name = str(environment_name or "").strip()
        if not target_name:
            raise ValueError("environment_name must not be empty")
        page = environment_page
        if page is None:
            if self.cdp is None:
                raise ValueError("resolve_profile_id 需要提供 environment_page 或 cdp_driver")
            from pages.environment_page import EnvironmentPage

            page = EnvironmentPage(cdp_driver=self.cdp, config=self.config)
        return page.resolve_environment_id(target_name)

    def start_profile(
        self,
        profile_id: str,
        *,
        timeout_seconds: float | None = None,
    ) -> LocalOpenApiProfileSession:
        target_id = str(profile_id or "").strip()
        if not target_id:
            raise ValueError("profile_id must not be empty")
        body = self._request_json(
            "POST",
            f"/openapi/v2/profiles/{urllib.parse.quote(target_id, safe='')}/start",
            payload={},
            timeout_seconds=timeout_seconds or self.timeout_seconds,
        )
        if body.get("code") != 0:
            raise LocalOpenApiError(
                f"Local Open API start profile failed: id={target_id}, code={body.get('code')}, "
                f"msg={body.get('msg')}, data={body.get('data')}"
            )
        data = body.get("data")
        if not isinstance(data, dict):
            raise LocalOpenApiError(f"Local Open API start profile returned empty data: {body}")
        pid = int(str(data.get("pid") or "0") or 0)
        debug_port = int(data.get("debug_port") or data.get("debugPort") or 0)
        ws_url = str(data.get("web_socket_url") or data.get("webSocketUrl") or "").strip()
        if pid <= 0:
            raise LocalOpenApiError(f"Local Open API start profile returned invalid pid: {data}")
        return LocalOpenApiProfileSession(
            profile_id=str(data.get("id") or target_id),
            pid=pid,
            serial_number=int(data.get("serial_number") or 0),
            debug_port=debug_port,
            web_socket_url=ws_url,
            browser_family=str(data.get("browser_family") or "").strip().lower(),
            debug_protocol=str(data.get("debug_protocol") or "").strip(),
            raw_data=data,
        )

    def stop_profile(
        self,
        profile_id: str,
        *,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        target_id = str(profile_id or "").strip()
        if not target_id:
            raise ValueError("profile_id must not be empty")
        return self._request_json(
            "POST",
            f"/openapi/v2/profiles/{urllib.parse.quote(target_id, safe='')}/stop",
            payload={},
            timeout_seconds=timeout_seconds or self.timeout_seconds,
        )

    def open_environment(
        self,
        *,
        profile_id: str | None = None,
        environment_name: str = "",
        environment_page: Any = None,
        connect_driver: bool = True,
        expected_browser_family: str | None = None,
        expected_version_prefix: str | None = None,
        wait_app_closed: bool = True,
        ensure_closed_before_open: bool = False,
        open_timeout_seconds: float | None = None,
        close_timeout_seconds: float | None = None,
        process_timeout_seconds: float | None = None,
        driver_timeout_seconds: float = 25,
    ) -> LocalOpenApiEnvironmentHandle:
        """Open an environment via Local Open API v2 and return a managed handle.

        Handles API key resolution (pre-configured 「成员 Open API token」), optional
        profile ID lookup by name, PID startup verification, kernel family/version
        assertions, protocol driver connection (BiDi/CDP), and cleanup on failure.
        """
        env_name = str(environment_name or "").strip()
        open_timeout = float(
            open_timeout_seconds
            if open_timeout_seconds is not None
            else config_timeout_seconds(self.config, "environment_open_seconds", 90)
        )
        close_timeout = float(
            close_timeout_seconds
            if close_timeout_seconds is not None
            else config_timeout_seconds(self.config, "environment_close_seconds", 90)
        )
        process_timeout = float(
            process_timeout_seconds
            if process_timeout_seconds is not None
            else config_timeout_seconds(self.config, "kernel_process_seconds", 90)
        )

        # Fail fast if the pre-configured 成员 Open API token is missing.
        self.resolve_api_key()

        target_id = str(profile_id or "").strip()
        if not target_id:
            if not env_name:
                raise ValueError("open_environment 至少需要传入 profile_id 或 environment_name")
            target_id = self.resolve_profile_id(env_name, environment_page=environment_page)

        if ensure_closed_before_open and environment_page is not None and env_name:
            if not environment_page.environment_visible_in_current_list(env_name):
                environment_page.open_list()
                environment_page.search_environment(env_name)
            if environment_page.environment_action_text(env_name) == "关闭":
                environment_page.click_environment_action(env_name, "关闭")
                environment_page.wait_environment_action_text(
                    env_name,
                    "打开",
                    timeout_seconds=int(max(close_timeout, 1)),
                )

        session = self.start_profile(target_id, timeout_seconds=open_timeout)
        handle = LocalOpenApiEnvironmentHandle(
            client=self,
            session=session,
            environment_name=env_name,
            environment_page=environment_page,
            config=self.config,
            wait_app_closed=wait_app_closed,
            close_timeout_seconds=close_timeout,
            process_timeout_seconds=process_timeout,
            driver_timeout_seconds=driver_timeout_seconds,
        )
        label = env_name or target_id
        try:
            if not wait_for_pid_running(session.pid, timeout_seconds=int(max(process_timeout, 1))):
                raise AssertionError(f"浏览器内核进程未启动: env={label}, pid={session.pid}")

            if expected_browser_family:
                want_family = _normalize_browser_family(expected_browser_family)
                if want_family == "firefox" and not handle.is_firefox:
                    raise AssertionError(
                        f"Local API 返回的浏览器内核类型不是 firefox: actual={session.browser_family!r}, raw={session.raw_data}"
                    )
                if want_family == "chrome" and not handle.is_chrome:
                    raise AssertionError(
                        f"Local API 返回的浏览器内核类型不是 chrome: actual={session.browser_family!r}, raw={session.raw_data}"
                    )

            if connect_driver:
                handle.connect_driver(timeout_seconds=driver_timeout_seconds)
                if expected_browser_family:
                    want_family = _normalize_browser_family(expected_browser_family)
                    actual_name = handle.browser_name.lower()
                    if want_family == "firefox" and actual_name and actual_name != "firefox":
                        raise AssertionError(
                            f"WebDriver BiDi 返回的 browserName 不是 firefox: actual={handle.browser_name!r}"
                        )
                    if want_family == "chrome" and actual_name and "chrome" not in actual_name and "chromium" not in actual_name:
                        raise AssertionError(
                            f"CDP 返回的 Browser 不是 chrome/chromium: actual={handle.browser_name!r}"
                        )
                if expected_version_prefix:
                    prefix = str(expected_version_prefix).strip()
                    if prefix and not handle.browser_version.startswith(prefix):
                        raise AssertionError(
                            f"浏览器内核版本不匹配: env={label}, expected={prefix}*, actual={handle.browser_version!r}"
                        )
            return handle
        except Exception:
            try:
                handle.close(raise_on_error=False)
            except Exception:
                pass
            raise


def open_environment_via_local_api(
    *,
    config: Mapping[str, Any] | None = None,
    cdp_driver: Any = None,
    environment_page: Any = None,
    environment_name: str = "",
    profile_id: str | None = None,
    local_api: LocalOpenApiClient | None = None,
    connect_driver: bool = True,
    expected_browser_family: str | None = None,
    expected_version_prefix: str | None = None,
    wait_app_closed: bool = True,
    ensure_closed_before_open: bool = False,
    open_timeout_seconds: float | None = None,
    close_timeout_seconds: float | None = None,
    process_timeout_seconds: float | None = None,
    driver_timeout_seconds: float = 25,
    base_url: str | None = None,
    api_key: str | None = None,
) -> LocalOpenApiEnvironmentHandle:
    """Universal one-call entry point to open any environment through DICloak Local Open API v2.

    Example:
        with open_environment_via_local_api(
            config=self.config,
            environment_page=environment_page,
            environment_name=env_name,
        ) as env:
            # env.driver is FirefoxBiDiSession (Firefox) or KernelCDPSession (Chrome)
            ...
    """
    resolved_cdp = cdp_driver or (getattr(environment_page, "cdp", None) if environment_page is not None else None)
    resolved_config = config
    if resolved_config is None:
        if environment_page is not None:
            resolved_config = getattr(environment_page, "config", None)
        elif resolved_cdp is not None:
            resolved_config = getattr(resolved_cdp, "config", None)
    client = local_api or LocalOpenApiClient(
        cdp_driver=resolved_cdp,
        config=resolved_config,
        base_url=base_url,
        api_key=api_key,
    )
    return client.open_environment(
        profile_id=profile_id,
        environment_name=environment_name,
        environment_page=environment_page,
        connect_driver=connect_driver,
        expected_browser_family=expected_browser_family,
        expected_version_prefix=expected_version_prefix,
        wait_app_closed=wait_app_closed,
        ensure_closed_before_open=ensure_closed_before_open,
        open_timeout_seconds=open_timeout_seconds,
        close_timeout_seconds=close_timeout_seconds,
        process_timeout_seconds=process_timeout_seconds,
        driver_timeout_seconds=driver_timeout_seconds,
    )
