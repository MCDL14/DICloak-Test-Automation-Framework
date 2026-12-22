from __future__ import annotations

from typing import Any, Mapping

from core.assertions import assert_equal, assert_true
from core.config import timeout_seconds as config_timeout_seconds
from core.firefox_bidi_session import (
    FirefoxBiDiSession,
    FirefoxKernelRuntime,
    close_firefox_browser,
    resolve_firefox_runtime,
)
from core.kernel_cdp_session import KernelCDPSession, close_kernel_browser
from core.kernel_process import (
    KernelRuntime,
    kernel_version_from_cdp,
    kernel_version_from_command_line,
    resolve_kernel_runtime,
)
from core.local_open_api import (
    LocalOpenApiClient,
    LocalOpenApiEnvironmentHandle,
    open_environment_via_local_api,
)
from core.process import wait_for_pid_running, wait_for_pid_stopped


__all__ = [
    "LocalOpenApiClient",
    "LocalOpenApiEnvironmentHandle",
    "UiEnvironmentHandle",
    "open_environment_via_local_api",
    "open_environment_via_ui",
]

_FIREFOX_FAMILY_ALIASES = frozenset({"firefox", "ginsfox"})
_CHROME_FAMILY_ALIASES = frozenset({"chrome", "chromium", "ginsbrowser"})


def _normalize_kernel_family(value: str | None) -> str:
    text = str(value or "firefox").strip().lower()
    if text in _FIREFOX_FAMILY_ALIASES:
        return "firefox"
    if text in _CHROME_FAMILY_ALIASES:
        return "chrome"
    raise ValueError(f"unsupported kernel_family: {value!r} (expected 'firefox' or 'chrome')")


class UiEnvironmentHandle:
    """Managed browser environment opened by clicking 「打开」 in the DICloak APP UI.

    Designed as the symmetric counterpart to `LocalOpenApiEnvironmentHandle`:
    - Supports both `with environment_page.open_environment_via_ui(...) as env:` and
      explicit `env.close()`.
    - Exposes the same runtime metadata (`.pid`, `.debug_port`, `.web_socket_url`,
      `.command_line`, `.browser_name`, `.browser_version`, `.driver`).
    - Supports closing via APP UI 「关闭」 (`close_mode="ui"`, default) or via browser
      protocol graceful shutdown (`close_mode="protocol"`).
    """

    def __init__(
        self,
        *,
        environment_page: Any,
        environment_name: str,
        pid: int,
        kernel_family: str,
        runtime: FirefoxKernelRuntime | KernelRuntime | None = None,
        debug_port: int = 0,
        web_socket_url: str = "",
        command_line: str = "",
        browser_name: str = "",
        browser_version: str = "",
        config: Mapping[str, Any] | None = None,
        driver: Any = None,
        close_mode: str = "ui",
        wait_app_closed: bool = True,
        close_timeout_seconds: int | None = None,
        process_timeout_seconds: int | None = None,
        driver_timeout_seconds: float = 25,
    ) -> None:
        self.environment_page = environment_page
        self.environment_name = str(environment_name or "").strip()
        self.pid = int(pid)
        self.browser_family = _normalize_kernel_family(kernel_family)
        self.runtime = runtime
        self.debug_port = int(debug_port or 0)
        self.web_socket_url = str(web_socket_url or "").strip()
        self.command_line = str(command_line or "")
        self.browser_name = str(browser_name or "").strip()
        self.browser_version = str(browser_version or "").strip()
        self.config = dict(config or getattr(environment_page, "config", None) or {})
        self.driver = driver
        self._close_mode = str(close_mode or "ui").strip().lower()
        self._wait_app_closed = bool(wait_app_closed)
        self._close_timeout_seconds = close_timeout_seconds
        self._process_timeout_seconds = process_timeout_seconds
        self._driver_timeout_seconds = float(driver_timeout_seconds)
        self._closed = False

    @property
    def is_firefox(self) -> bool:
        return self.browser_family == "firefox"

    @property
    def is_chrome(self) -> bool:
        return self.browser_family == "chrome"

    @property
    def closed(self) -> bool:
        return self._closed

    def __enter__(self) -> "UiEnvironmentHandle":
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
                raise RuntimeError(f"火狐远程调试 web_socket_url 为空: env={self.environment_name}")
            bidi = FirefoxBiDiSession(self.web_socket_url, timeout_seconds=timeout)
            bidi.connect()
            self.driver = bidi
            if bidi.browser_name:
                self.browser_name = str(bidi.browser_name).strip()
            if bidi.browser_version:
                self.browser_version = str(bidi.browser_version).strip()
            return bidi

        if self.debug_port <= 0:
            raise RuntimeError(f"Chrome 远程调试端口无效: env={self.environment_name}")
        cdp_session = KernelCDPSession(self.debug_port, timeout_seconds=timeout)
        cdp_session.connect()
        self.driver = cdp_session
        return cdp_session

    def _app_cdp_port(self) -> int:
        cdp_cfg = self.config.get("cdp")
        if isinstance(cdp_cfg, Mapping):
            try:
                port = int(cdp_cfg.get("port") or 9222)
                return port if 1 <= port <= 65535 else 9222
            except Exception:
                return 9222
        return 9222

    def _disconnect_driver_without_killing_browser(self) -> None:
        if self.driver is None:
            return
        driver = self.driver
        self.driver = None
        try:
            driver.close()
        except Exception:
            pass

    def _request_protocol_shutdown(self, *, close_timeout: int) -> bool:
        graceful_sent = False
        if self.is_firefox:
            if self.driver is not None:
                driver = self.driver
                self.driver = None
                try:
                    driver.close_browser()
                    graceful_sent = True
                except Exception:
                    pass
            elif self.web_socket_url:
                try:
                    close_firefox_browser(self.web_socket_url, timeout_seconds=min(close_timeout, 20))
                    graceful_sent = True
                except Exception:
                    pass
        else:
            self._disconnect_driver_without_killing_browser()
            if self.debug_port > 0:
                try:
                    close_kernel_browser(
                        self.debug_port,
                        timeout_seconds=min(close_timeout, 20),
                        app_cdp_port=self._app_cdp_port(),
                    )
                    graceful_sent = True
                except Exception:
                    pass
        return graceful_sent

    def close(
        self,
        *,
        close_mode: str | None = None,
        wait_app_closed: bool | None = None,
        close_timeout_seconds: int | None = None,
        process_timeout_seconds: int | None = None,
        raise_on_error: bool = True,
    ) -> None:
        """Close the UI-opened environment, verify PID exit, and wait for APP row 「打开」."""
        if self._closed:
            return
        self._closed = True

        mode = str(close_mode or self._close_mode or "ui").strip().lower()
        close_timeout = int(
            close_timeout_seconds
            if close_timeout_seconds is not None
            else (
                self._close_timeout_seconds
                if self._close_timeout_seconds is not None
                else config_timeout_seconds(self.config, "environment_close_seconds", 90)
            )
        )
        process_timeout = int(
            process_timeout_seconds
            if process_timeout_seconds is not None
            else (
                self._process_timeout_seconds
                if self._process_timeout_seconds is not None
                else config_timeout_seconds(self.config, "kernel_process_seconds", 90)
            )
        )
        sync_app = self._wait_app_closed if wait_app_closed is None else bool(wait_app_closed)

        if mode == "protocol":
            graceful_sent = self._request_protocol_shutdown(close_timeout=close_timeout)
            stopped = False
            if graceful_sent and process_timeout > 10:
                first_wait = min(process_timeout // 2, 20)
                stopped = wait_for_pid_stopped(self.pid, timeout_seconds=max(first_wait, 1))
                if not stopped:
                    try:
                        self.environment_page.close_environment_if_open(
                            self.environment_name,
                            timeout_seconds=close_timeout,
                            kernel_pid=self.pid,
                            kernel_process_timeout=max(process_timeout - first_wait, 1),
                            ensure_visible=True,
                        )
                        stopped = True
                    except Exception:
                        if raise_on_error:
                            raise
            elif graceful_sent:
                stopped = wait_for_pid_stopped(self.pid, timeout_seconds=max(process_timeout, 1))
            else:
                try:
                    self.environment_page.close_environment_if_open(
                        self.environment_name,
                        timeout_seconds=close_timeout,
                        kernel_pid=self.pid,
                        kernel_process_timeout=process_timeout,
                        ensure_visible=True,
                    )
                    stopped = True
                except Exception:
                    if raise_on_error:
                        raise

            if not stopped and raise_on_error:
                raise AssertionError(f"浏览器内核进程未正常退出: env={self.environment_name}, pid={self.pid}")

            if sync_app and self.environment_name:
                try:
                    self.environment_page.open_list()
                    self.environment_page.search_environment(self.environment_name)
                    self.environment_page.wait_environment_action_text(
                        self.environment_name,
                        "打开",
                        timeout_seconds=close_timeout,
                    )
                except Exception:
                    if raise_on_error:
                        raise
            return

        # Default mode == "ui": disconnect any attached protocol socket, click APP 「关闭」, verify PID exit & 「打开」.
        self._disconnect_driver_without_killing_browser()
        try:
            self.environment_page.close_environment_if_open(
                self.environment_name,
                timeout_seconds=close_timeout,
                kernel_pid=self.pid,
                kernel_process_timeout=process_timeout,
                ensure_visible=True,
            )
            if self.pid and not wait_for_pid_stopped(self.pid, timeout_seconds=process_timeout):
                if raise_on_error:
                    raise AssertionError(
                        f"浏览器内核进程未正常退出: env={self.environment_name}, pid={self.pid}"
                    )
        except Exception:
            if raise_on_error:
                raise


def open_environment_via_ui(
    *,
    environment_page: Any,
    environment_name: str,
    kernel_family: str = "firefox",
    expected_version_prefix: str | None = None,
    connect_driver: bool = False,
    close_mode: str = "ui",
    wait_app_closed: bool = True,
    ensure_closed_before_open: bool = False,
    open_timeout_seconds: int | None = None,
    close_timeout_seconds: int | None = None,
    process_timeout_seconds: int | None = None,
    cdp_timeout_seconds: int | None = None,
    cdp_probe_timeout_seconds: int | None = None,
    http_probe_timeout_seconds: int | None = None,
    driver_timeout_seconds: float = 25,
) -> UiEnvironmentHandle:
    """Universal method to open any environment by clicking 「打开」 in the DICloak APP UI.

    Symmetric to `open_environment_via_local_api`, supporting both Firefox (`kernel_family="firefox"`)
    and Chrome (`kernel_family="chrome"`):

        with environment_page.open_environment_via_ui(
            environment_name,
            kernel_family="firefox",
            expected_version_prefix="158",
        ) as env:
            # env.pid / env.debug_port / env.web_socket_url / env.command_line / env.browser_version
            ...
    """
    env_name = str(environment_name or "").strip()
    if not env_name:
        raise ValueError("environment_name must not be empty")
    family = _normalize_kernel_family(kernel_family)
    cfg = getattr(environment_page, "config", None) or {}

    open_timeout = open_timeout_seconds or config_timeout_seconds(cfg, "environment_open_seconds", 90)
    close_timeout = close_timeout_seconds or config_timeout_seconds(cfg, "environment_close_seconds", 90)
    process_timeout = process_timeout_seconds or config_timeout_seconds(cfg, "kernel_process_seconds", 90)
    cdp_timeout = cdp_timeout_seconds or config_timeout_seconds(cfg, "kernel_cdp_seconds", 30)
    cdp_probe_timeout = cdp_probe_timeout_seconds or config_timeout_seconds(cfg, "kernel_cdp_probe_seconds", 3)
    http_probe_timeout = http_probe_timeout_seconds or config_timeout_seconds(cfg, "http_probe_seconds", 2)

    environment_page.open_list()
    environment_page.search_environment(env_name)
    assert_true(
        environment_page.environment_visible_in_current_list(env_name),
        f"环境未在列表中找到: {env_name}",
    )
    if ensure_closed_before_open:
        environment_page.close_environment_if_open(
            env_name,
            timeout_seconds=close_timeout,
            kernel_process_timeout=process_timeout,
        )

    kernel_pid = environment_page.open_environment_and_capture_pid(env_name, timeout_seconds=open_timeout)
    handle = UiEnvironmentHandle(
        environment_page=environment_page,
        environment_name=env_name,
        pid=kernel_pid,
        kernel_family=family,
        config=cfg,
        close_mode=close_mode,
        wait_app_closed=wait_app_closed,
        close_timeout_seconds=close_timeout,
        process_timeout_seconds=process_timeout,
        driver_timeout_seconds=driver_timeout_seconds,
    )
    try:
        assert_true(
            wait_for_pid_running(kernel_pid, timeout_seconds=process_timeout),
            f"浏览器内核进程未启动: env={env_name}, pid={kernel_pid}",
        )
        environment_page.wait_environment_action_text(
            env_name,
            "关闭",
            timeout_seconds=open_timeout,
        )

        if family == "firefox":
            runtime = resolve_firefox_runtime(
                env_name,
                kernel_pid,
                timeout_seconds=cdp_timeout,
                probe_timeout_seconds=cdp_probe_timeout,
            )
            assert_true(
                runtime.debug_port > 0,
                f"火狐远程调试端口未开启: runtime={runtime}",
            )
            assert_equal(
                runtime.browser_name.lower(),
                "firefox",
                f"火狐远程调试 browserName 不符: actual={runtime.browser_name}",
            )
            handle.runtime = runtime
            handle.debug_port = runtime.debug_port
            handle.web_socket_url = runtime.web_socket_url
            handle.command_line = runtime.command_line
            handle.browser_name = runtime.browser_name
            handle.browser_version = runtime.browser_version
        else:
            runtime = resolve_kernel_runtime(
                env_name,
                kernel_pid,
                timeout_seconds=cdp_timeout,
                probe_timeout_seconds=cdp_probe_timeout,
                http_timeout_seconds=http_probe_timeout,
            )
            actual_version = kernel_version_from_cdp(runtime.cdp_port, timeout_seconds=http_probe_timeout)
            if not actual_version:
                actual_version = kernel_version_from_command_line(runtime.command_line)
            handle.runtime = runtime
            handle.debug_port = runtime.cdp_port
            handle.command_line = runtime.command_line
            handle.browser_name = "Chrome"
            handle.browser_version = actual_version

        if expected_version_prefix:
            prefix = str(expected_version_prefix).strip()
            assert_true(
                handle.browser_version.startswith(prefix),
                f"浏览器内核版本应以 {prefix} 开头: env={env_name}, actual={handle.browser_version!r}",
            )

        if connect_driver:
            handle.connect_driver(timeout_seconds=driver_timeout_seconds)

        return handle
    except Exception:
        try:
            handle.close(raise_on_error=False)
        except Exception:
            pass
        raise
