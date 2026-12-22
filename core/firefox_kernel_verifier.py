from __future__ import annotations

import json
import re
import sys
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.firefox_bidi_session import (
    FirefoxBiDiSession,
    FirefoxBiDiSessionError,
    _decode_bidi_remote_value,
)
from core.kernel_cdp import (
    DevtoolsBlockResult,
    ExtensionInstallBlockResult,
    PasswordEyeResult,
    UrlBlockCheck,
    UrlsBlockResult,
)


FIREFOX_BLOCK_INDICATORS = (
    "NS_ERROR_BLOCKED_BY_POLICY",
    "ERR_BLOCKED_BY_CLIENT",
    "Blocked Page",
    "Your organization has blocked access to this page or website.",
    "您的组织已阻止访问此页面或网站",
)

FIREFOX_PASSWORD_MANAGER_BLOCK_INDICATORS = (
    "NS_ERROR_NOT_AVAILABLE",
    *FIREFOX_BLOCK_INDICATORS,
)

FIREFOX_PASSWORD_MANAGER_OPEN_INDICATORS = (
    "passwords",
    "登录名和密码",
    "search passwords",
    "搜索密码",
    "add password",
    "添加密码",
)

FIREFOX_ADDON_INSTALL_BLOCKED_NOTIFICATION_IDS = frozenset(
    {
        "addon-install-failed",
        "addon-install-blocked",
        "addon-install-origin-blocked",
        "addon-install-policy-blocked",
    }
)

FIREFOX_ADDON_INSTALL_ALLOWED_NOTIFICATION_IDS = frozenset(
    {
        "addon-webext-permissions",
        "addon-install-confirmation",
        "addon-installed",
    }
)

FIREFOX_ADDON_INSTALL_BLOCKED_MESSAGES = (
    "could not be installed",
    "cannot be installed",
    "not compatible with",
    "prevented this site from asking you to install",
    "organization has blocked",
    "无法安装",
    "未能安装",
    "不兼容",
    "禁止安装",
    "已阻止安装",
    "已被阻止",
    "您的组织已阻止",
)

FIREFOX_ADDON_INSTALL_TRANSIENT_IDS = frozenset(
    {
        "addon-progress",
        "addon-install-started",
    }
)

DEFAULT_FIREFOX_BILIBILI_LOGIN_URL = "https://passport.bilibili.com/login"
DEFAULT_FIREFOX_AMO_URL = "https://addons.mozilla.org/en-US/firefox/addon/cookie-editor/"
FALLBACK_FIREFOX_AMO_URLS = (
    "https://addons.mozilla.org/en-US/firefox/addon/darkreader/",
    "https://addons.mozilla.org/en-US/firefox/addon/styl-us/",
)
FIREFOX_AMO_UNAVAILABLE_MARKERS = (
    "not available in your region",
    "在您所在的地区不可用",
    "page not found",
    "找不到页面",
    "we couldn't find that page",
)


@dataclass
class FirefoxPasswordManagerBlockResult:
    requested_url: str
    target_url: str
    title: str
    blocked: bool
    error_text: str = ""
    evidence: str = ""


def _split_command_line_tokens(command_line: str) -> list[str]:
    """Split a Windows/macOS/Linux command line into argv tokens without corrupting backslashes."""
    tokens: list[str] = []
    current: list[str] = []
    in_token = False
    quote: str | None = None
    index = 0
    length = len(command_line)

    while index < length:
        ch = command_line[index]
        if quote == "'":
            if ch == "'":
                quote = None
            else:
                current.append(ch)
            index += 1
            continue
        if quote == '"':
            if ch == "\\":
                # Follow Windows list2cmdline / C-runtime backslash rules only before a double quote;
                # preserve ordinary Windows path backslashes (e.g. C:\My Cache\firefox) verbatim.
                bs_start = index
                while index < length and command_line[index] == "\\":
                    index += 1
                bs_count = index - bs_start
                if index < length and command_line[index] == '"':
                    current.append("\\" * (bs_count // 2))
                    if bs_count % 2 == 1:
                        current.append('"')
                    else:
                        quote = None
                    index += 1
                else:
                    current.append("\\" * bs_count)
                continue
            if ch == '"':
                quote = None
            else:
                current.append(ch)
            index += 1
            continue

        if ch.isspace():
            if in_token:
                tokens.append("".join(current))
                current = []
                in_token = False
            index += 1
            continue
        if ch in {"'", '"'}:
            quote = ch
            in_token = True
            index += 1
            continue
        current.append(ch)
        in_token = True
        index += 1

    if in_token:
        tokens.append("".join(current))
    return tokens


def _strip_matching_outer_quotes(value: str) -> str:
    text = str(value or "").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {"'", '"'}:
        return text[1:-1].strip()
    return text


def extract_firefox_profile_dir(command_line: str) -> Path | None:
    """Extract the `--profile <path>` directory from a Ginsfox/Firefox command line across Windows/macOS/Linux."""
    text = str(command_line or "").strip()
    if not text:
        return None

    tokens = _split_command_line_tokens(text)
    for index, token in enumerate(tokens):
        if token in {"--profile", "-profile"}:
            if index + 1 >= len(tokens):
                return None
            raw = _strip_matching_outer_quotes(tokens[index + 1])
            if not raw:
                return None
            # Fallback for raw unquoted `ps` lines where spaces in e.g. `Application Support` were not quoted.
            candidate = Path(raw)
            if not candidate.exists():
                merged_parts = [raw]
                next_idx = index + 2
                while next_idx < len(tokens):
                    nxt = tokens[next_idx]
                    lowered = nxt.lower()
                    if nxt.startswith("-") or lowered.startswith(("http://", "https://", "about:", "file://")):
                        break
                    merged_parts.append(nxt)
                    merged_candidate = Path(" ".join(merged_parts))
                    if merged_candidate.exists():
                        return merged_candidate
                    next_idx += 1
            return candidate
        for prefix in ("--profile=", "-profile="):
            if token.startswith(prefix):
                raw = _strip_matching_outer_quotes(token[len(prefix) :])
                return Path(raw) if raw else None
    return None


def read_firefox_user_js_pref(profile_dir: Path | None, pref_name: str) -> str | None:
    """Read the last `user_pref("<pref_name>", <value>);` literal from `<profile_dir>/user.js`."""
    if not profile_dir:
        return None
    user_js = Path(profile_dir) / "user.js"
    if not user_js.is_file():
        return None
    content = user_js.read_text(encoding="utf-8", errors="ignore")
    pattern = re.compile(
        r'user_pref\(\s*["\']' + re.escape(pref_name) + r'["\']\s*,\s*([^)]+?)\s*\)\s*;'
    )
    matches = pattern.findall(content)
    return matches[-1].strip() if matches else None


def _is_firefox_blocked_evidence(
    evidence: str,
    extra_indicator: str = "",
    indicators: tuple[str, ...] = FIREFOX_BLOCK_INDICATORS,
) -> bool:
    haystack = str(evidence or "")
    if extra_indicator and extra_indicator in haystack:
        return True
    lowered = haystack.lower()
    return any(marker.lower() in lowered for marker in indicators)


def _is_missing_system_access_error(error_text: str) -> bool:
    lowered = str(error_text or "").lower()
    return (
        "-remote-allow-system-access" in lowered
        or "not allowed in this context" in lowered
        or "system access is required" in lowered
    )


def _url_host_matches(requested_url: str, target_url: str) -> bool:
    requested_host = urllib.parse.urlparse(requested_url).hostname or ""
    target_host = urllib.parse.urlparse(target_url).hostname or ""
    if not requested_host or not target_host:
        return False
    requested_host = requested_host.lower().lstrip("www.")
    target_host = target_host.lower().lstrip("www.")
    return requested_host == target_host or target_host.endswith(f".{requested_host}")


def _bidi_maximize_window(bidi: FirefoxBiDiSession) -> bool:
    """Maximize the Firefox browser window purely over WebDriver BiDi (no OS input)."""
    try:
        response = bidi.command("browser.getClientWindows", {}, timeout_seconds=5)
        windows = response.get("clientWindows") or []
        if not windows or not isinstance(windows[0], dict):
            return False
        client_window = str(windows[0].get("clientWindow") or "").strip()
        if not client_window:
            return False
        bidi.command(
            "browser.setClientWindowState",
            {"clientWindow": client_window, "state": "maximized"},
            timeout_seconds=5,
        )
        time.sleep(0.4)
        return True
    except Exception:
        return False


def _bidi_chrome_context_id(bidi: FirefoxBiDiSession) -> str:
    """Resolve the Firefox browser chrome window context via BiDi `moz:scope=chrome`."""
    tree = bidi.command("browsingContext.getTree", {"moz:scope": "chrome"}, timeout_seconds=10)
    contexts = tree.get("contexts") or []
    for ctx in contexts:
        if isinstance(ctx, dict) and "browser.xhtml" in str(ctx.get("url") or ""):
            context_id = str(ctx.get("context") or "").strip()
            if context_id:
                return context_id
    for ctx in contexts:
        if isinstance(ctx, dict):
            context_id = str(ctx.get("context") or "").strip()
            if context_id:
                return context_id
    raise FirefoxBiDiSessionError(
        "Firefox BiDi chrome context was not found; ensure Ginsfox was started with -remote-allow-system-access"
    )


def _bidi_try_chrome_context_id(bidi: FirefoxBiDiSession) -> str:
    try:
        return _bidi_chrome_context_id(bidi)
    except Exception:
        return ""


def _bidi_activate_tab_and_focus_window(bidi: FirefoxBiDiSession, chrome_ctx: str = "") -> None:
    """Activate the BiDi browsing context and focus the browser window (required on Linux X11/GNOME for trusted activation)."""
    if getattr(bidi, "context_id", ""):
        try:
            bidi.command("browsingContext.activate", {"context": bidi.context_id}, timeout_seconds=5)
        except Exception:
            pass
    if chrome_ctx:
        try:
            _bidi_eval_in_context(
                bidi,
                chrome_ctx,
                "(() => { window.focus(); return true; })()",
                timeout_seconds=5,
            )
        except Exception:
            pass


def _bidi_navigate_interactive(
    bidi: FirefoxBiDiSession,
    url: str,
    *,
    timeout_seconds: float,
) -> None:
    try:
        bidi.navigate(url, timeout_seconds=timeout_seconds, wait="interactive")
    except TypeError:
        bidi.navigate(url, timeout_seconds=timeout_seconds)


def _bidi_eval_in_context(
    bidi: FirefoxBiDiSession,
    context_id: str,
    expression: str,
    timeout_seconds: float = 10.0,
) -> Any:
    result = bidi.command(
        "script.evaluate",
        {
            "expression": expression,
            "target": {"context": context_id},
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


def verify_firefox_password_manager_blocked(
    web_socket_url: str,
    url: str = "about:logins",
    timeout_seconds: int = 20,
) -> FirefoxPasswordManagerBlockResult:
    """Navigate to `about:logins` purely over WebDriver BiDi and verify it is blocked."""
    with FirefoxBiDiSession(web_socket_url, timeout_seconds=float(timeout_seconds)) as bidi:
        error_text = ""
        try:
            _bidi_navigate_interactive(bidi, url, timeout_seconds=min(float(timeout_seconds), 15.0))
        except FirefoxBiDiSessionError as exc:
            error_text = str(exc)
            if _is_missing_system_access_error(error_text):
                raise FirefoxBiDiSessionError(
                    f"Cannot inspect {url} over BiDi without -remote-allow-system-access: {error_text}"
                ) from exc

        snapshot = _bidi_safe_page_snapshot(bidi)
        target_url = str(snapshot.get("url", ""))
        title = str(snapshot.get("title", ""))
        text = str(snapshot.get("text", ""))
        evidence = "\n".join([error_text, title, target_url, text])

        blocked = _is_firefox_blocked_evidence(
            evidence,
            indicators=FIREFOX_PASSWORD_MANAGER_BLOCK_INDICATORS,
        )
        if not blocked and not error_text:
            opened_markers = f"{title}\n{text}".lower()
            password_manager_opened = target_url.lower().startswith("about:logins") and any(
                marker in opened_markers for marker in FIREFOX_PASSWORD_MANAGER_OPEN_INDICATORS
            )
            blocked = not password_manager_opened and target_url.lower() != url.lower()

        return FirefoxPasswordManagerBlockResult(
            requested_url=url,
            target_url=target_url,
            title=title,
            blocked=blocked,
            error_text=error_text,
            evidence=evidence[:1500],
        )


def verify_firefox_bilibili_password_eye_blocked(
    web_socket_url: str,
    password: str = "12345678",
    url: str = DEFAULT_FIREFOX_BILIBILI_LOGIN_URL,
    timeout_seconds: int = 45,
) -> PasswordEyeResult:
    """Open Bilibili login in Firefox via pure BiDi, fill password, click eye icon, and confirm password stays masked."""
    deadline = time.time() + float(timeout_seconds)
    with FirefoxBiDiSession(web_socket_url, timeout_seconds=min(float(timeout_seconds), 30.0)) as bidi:
        _bidi_maximize_window(bidi)
        chrome_ctx = _bidi_try_chrome_context_id(bidi)
        try:
            created_tab = bidi.command("browsingContext.create", {"type": "tab"}, timeout_seconds=10)
            if isinstance(created_tab, dict) and created_tab.get("context"):
                bidi.context_id = str(created_tab["context"])
        except Exception:
            pass
        _bidi_activate_tab_and_focus_window(bidi, chrome_ctx)

        try:
            _bidi_navigate_interactive(
                bidi,
                url,
                timeout_seconds=min(20.0, max(8.0, deadline - time.time())),
            )
        except FirefoxBiDiSessionError as exc:
            if _is_missing_system_access_error(str(exc)):
                raise

        _bidi_wait_bilibili_ready(bidi, deadline)
        _bidi_open_bilibili_password_login(bidi, deadline)
        _bidi_fill_bilibili_password(bidi, password, deadline)
        before = _bidi_bilibili_password_state(bidi, password)
        eye_target = _bidi_click_bilibili_password_eye(
            bidi,
            password,
            deadline,
            chrome_ctx=chrome_ctx,
        )
        time.sleep(0.6)
        after = _bidi_bilibili_password_state(bidi, password)
        snapshot = _bidi_page_snapshot(bidi)

        input_type = str(after.get("type", "")).lower()
        text_security = str(after.get("textSecurity", "")).lower()
        password_visible = input_type == "text" and text_security in {"", "none"}
        return PasswordEyeResult(
            requested_url=url,
            target_id=bidi.context_id,
            target_url=str(snapshot.get("url", "")),
            title=str(snapshot.get("title", "")),
            password_value=str(after.get("value", "")),
            password_input_type=input_type,
            password_text_security=text_security,
            password_visible=password_visible,
            eye_click_target=str(eye_target),
            evidence=f"eye_target={eye_target}, before={before}, after={after}",
        )


def verify_firefox_devtools_blocked(
    web_socket_url: str,
    *,
    profile_dir: Path | None = None,
    url: str = "https://www.bilibili.com",
    timeout_seconds: int = 45,
) -> DevtoolsBlockResult:
    """Verify Firefox DevTools cannot be opened via pure BiDi keyboard/command/context-menu events (zero OS input)."""
    deadline = time.time() + float(timeout_seconds)
    user_js_pref = read_firefox_user_js_pref(profile_dir, "devtools.policy.disabled")
    attempts: list[str] = []
    opened_targets: list[dict[str, str]] = []

    with FirefoxBiDiSession(web_socket_url, timeout_seconds=min(float(timeout_seconds), 30.0)) as bidi:
        _bidi_maximize_window(bidi)
        chrome_ctx = _bidi_chrome_context_id(bidi)
        # Bilibili 首页第三方资源较多，按 interactive 返回后由 _bidi_wait_page_body_ready 确认主体可交互，避免 wait=complete 偶发卡满超时。
        try:
            bidi.navigate(url, timeout_seconds=min(25.0, max(10.0, deadline - time.time())), wait="interactive")
        except FirefoxBiDiSessionError:
            pass
        _bidi_wait_page_body_ready(bidi, deadline)
        snapshot = _bidi_page_snapshot(bidi)

        before_state = _chrome_devtools_state(bidi, chrome_ctx)

        attempts.append("F12")
        bidi.command(
            "input.performActions",
            {
                "context": chrome_ctx,
                "actions": [
                    {
                        "type": "key",
                        "id": "devtools_f12",
                        "actions": [
                            {"type": "keyDown", "value": "\uE03C"},
                            {"type": "keyUp", "value": "\uE03C"},
                        ],
                    }
                ],
            },
            timeout_seconds=10,
        )
        time.sleep(1.2)
        after_f12 = _chrome_devtools_state(bidi, chrome_ctx)

        attempts.append("Ctrl+Shift+I")
        bidi.command(
            "input.performActions",
            {
                "context": chrome_ctx,
                "actions": [
                    {
                        "type": "key",
                        "id": "devtools_csi",
                        "actions": [
                            {"type": "keyDown", "value": "\uE009"},
                            {"type": "keyDown", "value": "\uE008"},
                            {"type": "keyDown", "value": "i"},
                            {"type": "keyUp", "value": "i"},
                            {"type": "keyUp", "value": "\uE008"},
                            {"type": "keyUp", "value": "\uE009"},
                        ],
                    }
                ],
            },
            timeout_seconds=10,
        )
        time.sleep(1.2)
        after_csi = _chrome_devtools_state(bidi, chrome_ctx)

        shortcut_states: list[tuple[str, dict[str, Any]]] = [
            ("F12", after_f12),
            ("Ctrl+Shift+I", after_csi),
        ]
        after_mac_shortcut: dict[str, Any] | None = None
        if sys.platform == "darwin":
            attempts.append("Cmd+Option+I")
            bidi.command(
                "input.performActions",
                {
                    "context": chrome_ctx,
                    "actions": [
                        {
                            "type": "key",
                            "id": "devtools_cmd_opt_i",
                            "actions": [
                                {"type": "keyDown", "value": "\uE03D"},
                                {"type": "keyDown", "value": "\uE00A"},
                                {"type": "keyDown", "value": "i"},
                                {"type": "keyUp", "value": "i"},
                                {"type": "keyUp", "value": "\uE00A"},
                                {"type": "keyUp", "value": "\uE03D"},
                            ],
                        }
                    ],
                },
                timeout_seconds=10,
            )
            time.sleep(1.2)
            after_mac_shortcut = _chrome_devtools_state(bidi, chrome_ctx)
            shortcut_states.append(("Cmd+Option+I", after_mac_shortcut))

        attempts.append("right-click-context-inspect-shortcut")
        viewport = bidi.evaluate(
            "({x: Math.max(80, Math.floor(window.innerWidth / 2)), y: Math.max(80, Math.floor(window.innerHeight / 2))})",
            timeout_seconds=8,
        )
        vx = int(viewport.get("x", 300)) if isinstance(viewport, dict) else 300
        vy = int(viewport.get("y", 300)) if isinstance(viewport, dict) else 300
        bidi.command(
            "input.performActions",
            {
                "context": bidi.context_id,
                "actions": [
                    {
                        "type": "pointer",
                        "id": "devtools_rclick",
                        "parameters": {"pointerType": "mouse"},
                        "actions": [
                            {"type": "pointerMove", "origin": "viewport", "x": vx, "y": vy},
                            {"type": "pointerDown", "button": 2},
                            {"type": "pointerUp", "button": 2},
                        ],
                    }
                ],
            },
            timeout_seconds=10,
        )
        time.sleep(0.4)
        bidi.command(
            "input.performActions",
            {
                "context": chrome_ctx,
                "actions": [
                    {
                        "type": "key",
                        "id": "devtools_ctx_i",
                        "actions": [
                            {"type": "keyDown", "value": "q"},
                            {"type": "keyUp", "value": "q"},
                            {"type": "keyDown", "value": "\uE00C"},
                            {"type": "keyUp", "value": "\uE00C"},
                        ],
                    }
                ],
            },
            timeout_seconds=10,
        )
        time.sleep(1.0)
        after_ctx = _chrome_devtools_state(bidi, chrome_ctx)
        shortcut_states.append(("context-inspect", after_ctx))

        for stage_name, state in shortcut_states:
            if state.get("hasToolbox") or state.get("iframes"):
                opened_targets.append(
                    {
                        "type": f"devtools-{stage_name}",
                        "title": ",".join(state.get("iframes") or []) or "toolbox",
                        "url": "",
                    }
                )

        evidence_parts = [
            f"user_js_devtools_policy_disabled={user_js_pref}",
            f"before={before_state}",
            f"after_f12={after_f12}",
            f"after_csi={after_csi}",
        ]
        if after_mac_shortcut is not None:
            evidence_parts.append(f"after_cmd_opt_i={after_mac_shortcut}")
        evidence_parts.append(f"after_ctx={after_ctx}")
        return DevtoolsBlockResult(
            requested_url=url,
            target_id=bidi.context_id,
            target_url=str(snapshot.get("url", "")),
            title=str(snapshot.get("title", "")),
            devtools_opened=bool(opened_targets),
            opened_targets=opened_targets,
            attempts=attempts,
            evidence=", ".join(evidence_parts),
        )


def verify_firefox_extension_management_and_install_blocked(
    web_socket_url: str,
    *,
    addons_url: str = "about:addons",
    amo_url: str = DEFAULT_FIREFOX_AMO_URL,
    fallback_amo_urls: tuple[str, ...] = FALLBACK_FIREFOX_AMO_URLS,
    timeout_seconds: int = 85,
) -> ExtensionInstallBlockResult:
    """Verify Firefox `about:addons` is blocked and AMO extension install is rejected via pure BiDi (zero OS input)."""
    deadline = time.time() + float(timeout_seconds)
    with FirefoxBiDiSession(web_socket_url, timeout_seconds=min(float(timeout_seconds), 35.0)) as bidi:
        maximized = _bidi_maximize_window(bidi)
        chrome_ctx = _bidi_chrome_context_id(bidi)

        # 1. Verify about:addons is blocked via BiDi
        addons_error = ""
        try:
            _bidi_navigate_interactive(
                bidi,
                addons_url,
                timeout_seconds=min(15.0, max(5.0, deadline - time.time())),
            )
        except FirefoxBiDiSessionError as exc:
            addons_error = str(exc)
            if _is_missing_system_access_error(addons_error):
                raise FirefoxBiDiSessionError(
                    f"Cannot inspect {addons_url} over BiDi without -remote-allow-system-access: {addons_error}"
                ) from exc

        addons_snapshot = _bidi_safe_page_snapshot(bidi)
        addons_evidence = "\n".join(
            [
                addons_error,
                str(addons_snapshot.get("title", "")),
                str(addons_snapshot.get("url", "")),
                str(addons_snapshot.get("text", "")),
            ]
        )
        addons_blocked = _is_firefox_blocked_evidence(addons_evidence)

        # 2. Navigate to AMO in a clean activated tab via BiDi, click stabilized "Add to Firefox" via BiDi virtual pointer,
        #    and inspect PopupNotifications via chrome ctx (avoids residual about:neterror state & unfocused Linux tabs).
        try:
            created_tab = bidi.command("browsingContext.create", {"type": "tab"}, timeout_seconds=10)
            if isinstance(created_tab, dict) and created_tab.get("context"):
                bidi.context_id = str(created_tab["context"])
        except Exception:
            pass
        _bidi_activate_tab_and_focus_window(bidi, chrome_ctx)
        _chrome_dismiss_addon_notifications(bidi, chrome_ctx)

        candidate_urls = [amo_url, *(u for u in fallback_amo_urls if u and u != amo_url)]
        chosen_amo_url = amo_url
        amo_nav_error = ""
        button_wait_diagnostics: dict[str, str] = {}
        button_info: dict[str, Any] | None = None

        for candidate_index, candidate_url in enumerate(candidate_urls):
            if candidate_index > 0 and deadline - time.time() <= 6.0:
                break
            chosen_amo_url = candidate_url
            amo_nav_error = ""
            button_wait_diagnostics.pop("unavailable_reason", None)
            try:
                _bidi_navigate_interactive(
                    bidi,
                    candidate_url,
                    timeout_seconds=min(20.0, max(5.0, deadline - time.time())),
                )
            except FirefoxBiDiSessionError as exc:
                amo_nav_error = str(exc)
                if _is_missing_system_access_error(amo_nav_error):
                    raise FirefoxBiDiSessionError(
                        f"Cannot inspect AMO page over BiDi without -remote-allow-system-access: {amo_nav_error}"
                    ) from exc

            button_info = _bidi_wait_amo_add_button(
                bidi,
                min(deadline, time.time() + 25.0),
                diagnostics=button_wait_diagnostics,
            )
            if isinstance(button_info, dict) and button_info.get("x") is not None and button_info.get("y") is not None:
                break
            if not button_wait_diagnostics.get("unavailable_reason") and not amo_nav_error:
                break

        install_button_clicked = False
        install_error_visible = False
        install_error_text = ""
        install_allowed_prompt_seen = False
        popup_history: list[dict[str, Any]] = []

        if isinstance(button_info, dict) and button_info.get("x") is not None and button_info.get("y") is not None:
            for click_attempt in range(2):
                if time.time() >= deadline:
                    break
                _bidi_activate_tab_and_focus_window(bidi, chrome_ctx)
                if click_attempt > 0:
                    refreshed = _bidi_wait_amo_add_button(
                        bidi,
                        min(deadline, time.time() + 6.0),
                        diagnostics=button_wait_diagnostics,
                    )
                    if isinstance(refreshed, dict) and refreshed.get("x") is not None and refreshed.get("y") is not None:
                        button_info = refreshed

                bidi.command(
                    "input.performActions",
                    {
                        "context": bidi.context_id,
                        "actions": [
                            {
                                "type": "pointer",
                                "id": "amo_mouse",
                                "parameters": {"pointerType": "mouse"},
                                "actions": [
                                    {
                                        "type": "pointerMove",
                                        "origin": "viewport",
                                        "x": int(round(float(button_info["x"]))),
                                        "y": int(round(float(button_info["y"]))),
                                    },
                                    {"type": "pointerDown", "button": 0},
                                    {"type": "pointerUp", "button": 0},
                                ],
                            }
                        ],
                    },
                    timeout_seconds=10,
                )
                install_button_clicked = True

                pop_deadline = min(deadline, time.time() + (4.5 if click_attempt == 0 else 20.0))
                saw_any_notification = False
                while time.time() < pop_deadline:
                    pop_state = _chrome_popup_notifications_state(bidi, chrome_ctx)
                    active_notes = pop_state.get("active") or []
                    if active_notes:
                        saw_any_notification = True
                        popup_history.append(pop_state)
                        pop_deadline = min(deadline, max(pop_deadline, time.time() + 18.0))
                    terminal_blocked = _find_blocked_addon_notification(active_notes)
                    if terminal_blocked:
                        install_error_visible = True
                        install_error_text = terminal_blocked
                        break
                    terminal_allowed = _find_allowed_addon_notification(active_notes)
                    if terminal_allowed:
                        install_allowed_prompt_seen = True
                        break
                    time.sleep(0.35)

                if install_error_visible or install_allowed_prompt_seen or saw_any_notification:
                    break

            _chrome_dismiss_addon_notifications(bidi, chrome_ctx)

        final_snapshot = _bidi_safe_page_snapshot(bidi)
        final_text_snippet = re.sub(r"\s+", " ", str(final_snapshot.get("text", ""))).strip()[:240]
        button_wait_error = str(
            button_wait_diagnostics.get("last_error")
            or button_wait_diagnostics.get("unavailable_reason")
            or ""
        ).strip()
        status_after = (
            "install_prompt_shown"
            if install_allowed_prompt_seen
            else ("blocked" if install_error_visible else "unknown")
        )
        return ExtensionInstallBlockResult(
            extensions_requested_url=addons_url,
            extensions_target_url=str(addons_snapshot.get("url", "") or addons_url),
            extensions_blocked=addons_blocked,
            extensions_evidence=addons_evidence[:1200],
            webstore_requested_url=chosen_amo_url,
            webstore_target_url=str(final_snapshot.get("url", "") or chosen_amo_url),
            install_button_clicked=install_button_clicked,
            install_error_visible=install_error_visible,
            install_error_text=install_error_text,
            target_id=bidi.context_id,
            title=str(final_snapshot.get("title", "")),
            kernel_window_maximized=maximized,
            extension_status_before_click="not_installed",
            extension_status_after_click=status_after,
            webstore_switch_chrome_prompt_visible=False,
            evidence=(
                f"addons_blocked={addons_blocked}, chosen_amo_url={chosen_amo_url!r}, amo_nav_error={amo_nav_error}, "
                f"button_info={button_info}, button_wait_error={button_wait_error}, "
                f"final_url={final_snapshot.get('url', '')!r}, final_title={final_snapshot.get('title', '')!r}, "
                f"final_text={final_text_snippet!r}, "
                f"install_error_visible={install_error_visible}, "
                f"install_error_text={install_error_text}, install_allowed_prompt_seen={install_allowed_prompt_seen}, "
                f"popup_history={popup_history[-3:]}"
            ),
        )


def verify_firefox_website_blocklist_rules(
    web_socket_url: str,
    *,
    blocked_urls: list[str],
    allowed_url: str,
    expected_block_text: str = "NS_ERROR_BLOCKED_BY_POLICY",
    timeout_seconds: int = 60,
) -> UrlsBlockResult:
    """Verify blocked URLs fail under Firefox access-rules blocklist while allowed_url loads cleanly (pure BiDi)."""
    if not blocked_urls:
        raise ValueError("blocked_urls must not be empty")
    if not allowed_url:
        raise ValueError("allowed_url is required")

    deadline = time.time() + float(timeout_seconds)
    checks: list[UrlBlockCheck] = []
    with FirefoxBiDiSession(web_socket_url, timeout_seconds=min(float(timeout_seconds), 25.0)) as bidi:
        maximized = _bidi_maximize_window(bidi)
        for url in blocked_urls:
            checks.append(
                _bidi_check_url_blocked(
                    bidi,
                    url=url,
                    expected_block_text=expected_block_text,
                    deadline=deadline,
                )
            )
        checks.append(
            _bidi_check_url_allowed(
                bidi,
                url=allowed_url,
                expected_block_text=expected_block_text,
                deadline=deadline,
            )
        )
        return UrlsBlockResult(
            target_id=bidi.context_id,
            checks=checks,
            kernel_window_maximized=maximized,
        )


def verify_firefox_website_allowlist_rules(
    web_socket_url: str,
    *,
    allowed_url: str,
    blocked_urls: list[str],
    expected_block_text: str = "NS_ERROR_BLOCKED_BY_POLICY",
    timeout_seconds: int = 60,
) -> UrlsBlockResult:
    """Verify allowed_url loads cleanly under Firefox allowlist while other URLs are blocked (pure BiDi)."""
    if not allowed_url:
        raise ValueError("allowed_url is required")
    if not blocked_urls:
        raise ValueError("blocked_urls must not be empty")

    deadline = time.time() + float(timeout_seconds)
    checks: list[UrlBlockCheck] = []
    with FirefoxBiDiSession(web_socket_url, timeout_seconds=min(float(timeout_seconds), 25.0)) as bidi:
        maximized = _bidi_maximize_window(bidi)
        checks.append(
            _bidi_check_url_allowed(
                bidi,
                url=allowed_url,
                expected_block_text=expected_block_text,
                deadline=deadline,
            )
        )
        for url in blocked_urls:
            checks.append(
                _bidi_check_url_blocked(
                    bidi,
                    url=url,
                    expected_block_text=expected_block_text,
                    deadline=deadline,
                )
            )
        return UrlsBlockResult(
            target_id=bidi.context_id,
            checks=checks,
            kernel_window_maximized=maximized,
        )


def _chrome_devtools_state(bidi: FirefoxBiDiSession, chrome_ctx: str) -> dict[str, Any]:
    state = _bidi_eval_in_context(
        bidi,
        chrome_ctx,
        """
        (() => {
            const policyDisabled = Boolean(
                typeof Services !== "undefined"
                && Services.prefs
                && Services.prefs.getBoolPref("devtools.policy.disabled", false)
            );
            let hasToolbox = false;
            try {
                const { DevToolsShim } = ChromeUtils.importESModule(
                    "chrome://devtools-startup/content/DevToolsShim.sys.mjs"
                );
                if (DevToolsShim && DevToolsShim.isInitialized && DevToolsShim.isInitialized()) {
                    hasToolbox = Boolean(DevToolsShim.hasToolboxForTab(gBrowser.selectedTab));
                }
            } catch (_) {
                hasToolbox = false;
            }
            const iframes = Array.from(document.querySelectorAll("iframe, browser"))
                .map((el) => String(el.className || el.id || el.getAttribute("src") || ""))
                .filter((text) => /devtools|toolbox/i.test(text));
            return { policyDisabled, hasToolbox, iframes };
        })()
        """,
        timeout_seconds=8.0,
    )
    return state if isinstance(state, dict) else {"policyDisabled": False, "hasToolbox": False, "iframes": []}


def _chrome_popup_notifications_state(bidi: FirefoxBiDiSession, chrome_ctx: str) -> dict[str, Any]:
    state = _bidi_eval_in_context(
        bidi,
        chrome_ctx,
        """
        (() => {
            const notes = (window.PopupNotifications && PopupNotifications._currentNotifications) || [];
            const active = Array.from(notes).map((n) => ({
                id: String(n.id || ""),
                message: String(n.message || ""),
                mainLabel: n.mainAction ? String(n.mainAction.label || "") : "",
                secondaryLabels: (n.secondaryActions || []).map((a) => String(a.label || "")),
            }));
            const panel = document.getElementById("notification-popup");
            return {
                active,
                panelState: panel ? String(panel.state || "") : "",
                panelText: panel ? String(panel.textContent || "").trim().slice(0, 400) : "",
            };
        })()
        """,
        timeout_seconds=8.0,
    )
    return state if isinstance(state, dict) else {"active": [], "panelState": "", "panelText": ""}


def _chrome_dismiss_addon_notifications(bidi: FirefoxBiDiSession, chrome_ctx: str) -> None:
    try:
        _bidi_eval_in_context(
            bidi,
            chrome_ctx,
            """
            (() => {
                const notes = (window.PopupNotifications && PopupNotifications._currentNotifications) || [];
                for (const n of Array.from(notes)) {
                    if (String(n.id || "").startsWith("addon-")) {
                        PopupNotifications.remove(n);
                    }
                }
                return true;
            })()
            """,
            timeout_seconds=5.0,
        )
    except Exception:
        pass


def _find_blocked_addon_notification(active_notes: list[dict[str, Any]]) -> str:
    for note in active_notes:
        if not isinstance(note, dict):
            continue
        note_id = str(note.get("id") or "").strip().lower()
        message = str(note.get("message") or "").strip()
        if note_id in FIREFOX_ADDON_INSTALL_TRANSIENT_IDS:
            continue
        if note_id in FIREFOX_ADDON_INSTALL_BLOCKED_NOTIFICATION_IDS:
            return f"[{note_id}] {message}" if message else f"[{note_id}]"
        if any(marker in message.lower() for marker in FIREFOX_ADDON_INSTALL_BLOCKED_MESSAGES):
            return f"[{note_id}] {message}"
    return ""


def _find_allowed_addon_notification(active_notes: list[dict[str, Any]]) -> str:
    for note in active_notes:
        if not isinstance(note, dict):
            continue
        note_id = str(note.get("id") or "").strip().lower()
        if note_id in FIREFOX_ADDON_INSTALL_ALLOWED_NOTIFICATION_IDS:
            return f"[{note_id}] {note.get('message', '')}"
    return ""


def _rects_close(left: tuple[int, int, int, int] | None, right: tuple[int, int, int, int] | None) -> bool:
    if left is None or right is None:
        return False
    return all(abs(a - b) <= 2 for a, b in zip(left, right))


def _bidi_wait_amo_add_button(
    bidi: FirefoxBiDiSession,
    deadline: float,
    *,
    diagnostics: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    unavailable_markers_json = json.dumps(list(FIREFOX_AMO_UNAVAILABLE_MARKERS))
    prev_rect: tuple[int, int, int, int] | None = None
    last_ready_button: dict[str, Any] | None = None

    while time.time() < deadline:
        try:
            button = bidi.evaluate(
                f"""
                (() => {{
                    const unavailableMarkers = {unavailable_markers_json};
                    const bodyText = String((document.body && document.body.innerText) || "");
                    const loweredBody = bodyText.toLowerCase();
                    const hitMarker = unavailableMarkers.find((m) => loweredBody.includes(String(m).toLowerCase()));
                    if (hitMarker) {{
                        return {{ unavailable: true, reason: `amo_page_unavailable:${{hitMarker}}` }};
                    }}
                    const visible = (el) => {{
                        if (!el) return false;
                        const style = window.getComputedStyle(el);
                        const rect = el.getBoundingClientRect();
                        return style.display !== "none"
                            && style.visibility !== "hidden"
                            && rect.width > 0
                            && rect.height > 0;
                    }};
                    const clean = (value) => String(value || "").replace(/\\s+/g, " ").trim();
                    const describeTarget = (el) => {{
                        el.scrollIntoView({{ block: "center", inline: "center" }});
                        const style = window.getComputedStyle(el);
                        const r = el.getBoundingClientRect();
                        const cx = r.x + r.width / 2;
                        const cy = r.y + r.height / 2;
                        const hit = document.elementFromPoint(cx, cy);
                        const hitInside = Boolean(hit && (hit === el || el.contains(hit)));
                        const styled = r.height >= 24
                            || style.backgroundColor !== "rgba(0, 0, 0, 0)"
                            || document.readyState === "complete";
                        return {{
                            text: clean(el.innerText || el.textContent),
                            href: String(el.getAttribute("href") || ""),
                            x: cx,
                            y: cy,
                            rect: [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)],
                            styled,
                            hitInside,
                        }};
                    }};
                    const preferred = Array.from(
                        document.querySelectorAll(
                            "a.AMInstallButton-button, .AMInstallButton-button, a.InstallButtonWrapper-download-link, a[href*='.xpi'], [class*='InstallButton'] a, [class*='InstallButton'] button"
                        )
                    ).find((el) => visible(el) && !el.disabled && el.getAttribute("aria-disabled") !== "true");
                    if (preferred) {{
                        return describeTarget(preferred);
                    }}
                    const exactLabels = new Set([
                        "add to firefox",
                        "添加到 firefox",
                        "add to ginsfox",
                        "添加到 ginsfox",
                        "download file",
                        "下载文件",
                    ]);
                    const fallback = Array.from(document.querySelectorAll("a, button"))
                        .filter((el) => visible(el) && !el.disabled && el.getAttribute("aria-disabled") !== "true")
                        .find((el) => {{
                            const text = clean(el.innerText || el.textContent);
                            const lowered = text.toLowerCase();
                            return exactLabels.has(lowered)
                                || lowered.includes("add to firefox")
                                || lowered.includes("add to ginsfox")
                                || lowered.includes("添加到 firefox")
                                || lowered.includes("添加到 ginsfox");
                        }});
                    if (!fallback) return null;
                    return describeTarget(fallback);
                }})()
                """,
                timeout_seconds=min(8.0, max(1.0, deadline - time.time())),
            )
            if isinstance(button, dict):
                if button.get("unavailable"):
                    if diagnostics is not None:
                        diagnostics["unavailable_reason"] = str(button.get("reason") or "amo_page_unavailable")
                    return None
                if button.get("x") is not None and button.get("y") is not None:
                    # Preserve compatibility with minimal unit-test mocks that return {x, y} without rect/styled/hitInside.
                    if "rect" not in button:
                        return button
                    raw_rect = button.get("rect")
                    cur_rect = (
                        (int(raw_rect[0]), int(raw_rect[1]), int(raw_rect[2]), int(raw_rect[3]))
                        if isinstance(raw_rect, list) and len(raw_rect) == 4
                        else None
                    )
                    if button.get("styled") and button.get("hitInside"):
                        last_ready_button = button
                        if _rects_close(prev_rect, cur_rect):
                            return button
                    prev_rect = cur_rect
        except FirefoxBiDiSessionError as exc:
            if diagnostics is not None:
                diagnostics["last_error"] = str(exc)
            if _is_missing_system_access_error(str(exc)):
                raise FirefoxBiDiSessionError(
                    f"Cannot inspect AMO page over BiDi without -remote-allow-system-access: {exc}"
                ) from exc
        time.sleep(0.25)
    return last_ready_button


def _bidi_check_url_blocked(
    bidi: FirefoxBiDiSession,
    *,
    url: str,
    expected_block_text: str,
    deadline: float,
) -> UrlBlockCheck:
    error_text = ""
    try:
        bidi.navigate(url, timeout_seconds=max(5.0, min(15.0, deadline - time.time())))
    except FirefoxBiDiSessionError as exc:
        error_text = str(exc)

    snapshot = _bidi_safe_page_snapshot(bidi)
    evidence = "\n".join(
        [
            error_text,
            str(snapshot.get("title", "")),
            str(snapshot.get("url", "")),
            str(snapshot.get("text", "")),
        ]
    )
    if not _is_firefox_blocked_evidence(evidence, expected_block_text):
        wait_until = min(deadline, time.time() + 5.0)
        while time.time() < wait_until:
            snapshot = _bidi_safe_page_snapshot(bidi)
            evidence = "\n".join(
                [
                    error_text,
                    str(snapshot.get("title", "")),
                    str(snapshot.get("url", "")),
                    str(snapshot.get("text", "")),
                ]
            )
            if _is_firefox_blocked_evidence(evidence, expected_block_text):
                break
            time.sleep(0.3)

    blocked = _is_firefox_blocked_evidence(evidence, expected_block_text)
    return UrlBlockCheck(
        requested_url=url,
        target_url=str(snapshot.get("url", "")),
        title=str(snapshot.get("title", "")),
        blocked=blocked,
        loaded=False,
        evidence=evidence,
        error_text=error_text,
    )


def _bidi_check_url_allowed(
    bidi: FirefoxBiDiSession,
    *,
    url: str,
    expected_block_text: str,
    deadline: float,
) -> UrlBlockCheck:
    error_text = ""
    try:
        bidi.navigate(url, timeout_seconds=max(5.0, min(20.0, deadline - time.time())))
    except FirefoxBiDiSessionError as exc:
        error_text = str(exc)

    wait_until = min(deadline, time.time() + 12.0)
    snapshot: dict[str, str] = {}
    evidence = ""
    while time.time() < wait_until:
        snapshot = _bidi_safe_page_snapshot(bidi)
        evidence = "\n".join(
            [
                error_text,
                str(snapshot.get("title", "")),
                str(snapshot.get("url", "")),
                str(snapshot.get("text", "")),
            ]
        )
        if _is_firefox_blocked_evidence(evidence, expected_block_text):
            break
        if _url_host_matches(url, str(snapshot.get("url", ""))) and len(str(snapshot.get("text", ""))) > 20:
            break
        time.sleep(0.3)

    blocked = _is_firefox_blocked_evidence(evidence, expected_block_text)
    loaded = (
        not blocked
        and not error_text
        and _url_host_matches(url, str(snapshot.get("url", "")))
        and len(str(snapshot.get("text", ""))) > 20
    )
    return UrlBlockCheck(
        requested_url=url,
        target_url=str(snapshot.get("url", "")),
        title=str(snapshot.get("title", "")),
        blocked=blocked,
        loaded=loaded,
        evidence=evidence,
        error_text=error_text,
    )


def _bidi_page_snapshot(bidi: FirefoxBiDiSession) -> dict[str, str]:
    value = bidi.evaluate(
        """
        (() => ({
            title: String(document.title || ""),
            url: String(location.href || ""),
            text: String((document.body && document.body.innerText) || (document.documentElement && document.documentElement.innerText) || "")
        }))()
        """,
        timeout_seconds=8,
    )
    if not isinstance(value, dict):
        return {"title": "", "url": "", "text": ""}
    return {str(k): str(v or "") for k, v in value.items()}


def _bidi_safe_page_snapshot(bidi: FirefoxBiDiSession) -> dict[str, str]:
    try:
        return _bidi_page_snapshot(bidi)
    except Exception as exc:
        return {"title": "", "url": "", "text": f"snapshot failed: {exc}"}


def _bidi_wait_page_body_ready(bidi: FirefoxBiDiSession, deadline: float) -> None:
    while time.time() < deadline:
        ready = bidi.evaluate(
            """
            (() => {
                const text = document.body ? (document.body.innerText || "") : "";
                return (document.readyState === "complete" || document.readyState === "interactive") && text.length > 20;
            })()
            """,
            timeout_seconds=min(8.0, max(1.0, deadline - time.time())),
        )
        if ready:
            return
        time.sleep(0.4)
    raise TimeoutError("Firefox page body did not become ready")


def _bidi_wait_bilibili_ready(bidi: FirefoxBiDiSession, deadline: float) -> None:
    complete_wait_cap = min(deadline, time.time() + 12.0)
    while time.time() < deadline:
        try:
            state = bidi.evaluate(
                """
                (() => {
                    const text = document.body ? (document.body.innerText || "") : "";
                    return {
                        onBili: location.href.includes("bilibili.com") && text.length > 10,
                        readyState: String(document.readyState || ""),
                    };
                })()
                """,
                timeout_seconds=min(8.0, max(1.0, deadline - time.time())),
            )
            if isinstance(state, dict) and state.get("onBili"):
                if state.get("readyState") == "complete" or time.time() >= complete_wait_cap:
                    return
            elif state is True:
                return
        except FirefoxBiDiSessionError:
            pass
        time.sleep(0.3)
    raise TimeoutError("bilibili page did not become ready in Firefox")


def _bidi_has_visible_bilibili_password_input(bidi: FirefoxBiDiSession, deadline: float) -> bool:
    try:
        return bool(
            bidi.evaluate(
                """
                (() => {
                    const visible = (el) => {
                        if (!el) return false;
                        const style = window.getComputedStyle(el);
                        const rect = el.getBoundingClientRect();
                        return style.display !== "none"
                            && style.visibility !== "hidden"
                            && rect.width > 0
                            && rect.height > 0;
                    };
                    return Array.from(document.querySelectorAll("input"))
                        .filter(visible)
                        .some((input) => {
                            const placeholder = String(input.getAttribute("placeholder") || "");
                            return input.type === "password"
                                || placeholder.includes("密码")
                                || placeholder.toLowerCase().includes("password");
                        });
                })()
                """,
                timeout_seconds=min(6.0, max(1.0, deadline - time.time())),
            )
        )
    except FirefoxBiDiSessionError:
        return False


def _bidi_open_bilibili_password_login(bidi: FirefoxBiDiSession, deadline: float) -> None:
    fallback_navigated = False
    start_ts = time.time()
    while time.time() < deadline:
        if _bidi_has_visible_bilibili_password_input(bidi, deadline):
            return
        try:
            bidi.evaluate(
                """
                (() => {
                    const visible = (el) => {
                        if (!el) return false;
                        const rect = el.getBoundingClientRect();
                        const style = window.getComputedStyle(el);
                        return style.display !== "none"
                            && style.visibility !== "hidden"
                            && rect.width > 0
                            && rect.height > 0;
                    };
                    const clean = (value) => String(value || "").replace(/\\s+/g, " ").trim();
                    const passwordTab = Array.from(document.querySelectorAll("button,a,span,div"))
                        .filter(visible)
                        .find((el) => [
                            "密码登录",
                            "账号登录",
                            "其他方式登录",
                            "Password Login",
                            "Login with Password",
                        ].includes(clean(el.innerText || el.textContent)));
                    if (passwordTab) {
                        passwordTab.click();
                        return true;
                    }
                    const popoverLogin = document.querySelector(".login-panel-popover .login-btn");
                    if (popoverLogin && visible(popoverLogin)) {
                        popoverLogin.click();
                        return true;
                    }
                    const headerEntry = [
                        ".header-login-entry",
                        ".header-avatar-unlogin-entry",
                        ".header-avatar-unlogin-inner",
                        ".header-avatar-unlogin-wrap",
                    ]
                        .map((selector) => document.querySelector(selector))
                        .find((el) => el && visible(el));
                    if (headerEntry) {
                        headerEntry.click();
                        return true;
                    }
                    const loginBtn = Array.from(document.querySelectorAll("button,a,span,div"))
                        .filter(visible)
                        .map((el) => ({ el, text: clean(el.innerText || el.textContent), rect: el.getBoundingClientRect() }))
                        .filter((item) => ["登录", "立即登录", "Login", "Log in"].includes(item.text))
                        .filter((item) => item.rect.y < 240)
                        .sort((left, right) => (left.rect.y - right.rect.y) || (left.rect.x - left.rect.x))[0];
                    if (loginBtn && loginBtn.el) {
                        loginBtn.el.click();
                        return true;
                    }
                    return false;
                })()
                """,
                timeout_seconds=min(6.0, max(1.0, deadline - time.time())),
            )
        except FirefoxBiDiSessionError:
            pass

        if not fallback_navigated and time.time() - start_ts > 14.0 and deadline - time.time() > 8.0:
            fallback_navigated = True
            try:
                cur_url = str(bidi.evaluate("String(location.href || '')", timeout_seconds=4.0) or "")
            except Exception:
                cur_url = ""
            if "passport.bilibili.com" not in cur_url:
                try:
                    _bidi_navigate_interactive(
                        bidi,
                        DEFAULT_FIREFOX_BILIBILI_LOGIN_URL,
                        timeout_seconds=min(15.0, max(5.0, deadline - time.time())),
                    )
                except FirefoxBiDiSessionError:
                    pass
        time.sleep(0.4)
    raise TimeoutError("bilibili password login form was not found in Firefox")


def _bidi_fill_bilibili_password(bidi: FirefoxBiDiSession, password: str, deadline: float) -> None:
    quoted = json.dumps(password)
    while time.time() < deadline:
        try:
            filled = bidi.evaluate(
                f"""
                (() => {{
                    const password = {quoted};
                    const visible = (el) => {{
                        if (!el) return false;
                        const rect = el.getBoundingClientRect();
                        const style = window.getComputedStyle(el);
                        return style.display !== "none"
                            && style.visibility !== "hidden"
                            && rect.width > 0
                            && rect.height > 0;
                    }};
                    const inputs = Array.from(document.querySelectorAll("input"))
                        .filter(visible)
                        .filter((input) =>
                            input.type === "password"
                            || String(input.placeholder || "").includes("密码")
                            || String(input.placeholder || "").toLowerCase().includes("password")
                        );
                    const input = inputs[inputs.length - 1] || null;
                    if (!input) return false;
                    input.scrollIntoView({{ block: "center", inline: "center" }});
                    input.focus();
                    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
                    setter.call(input, password);
                    input.dispatchEvent(new Event("input", {{ bubbles: true }}));
                    input.dispatchEvent(new Event("change", {{ bubbles: true }}));
                    return input.value === password;
                }})()
                """,
                timeout_seconds=min(8.0, max(1.0, deadline - time.time())),
            )
            if filled:
                # Confirm Vue CSR hydration did not re-mount and clear the input value immediately after SSR load.
                time.sleep(0.35)
                still_filled = bidi.evaluate(
                    f"""
                    (() => {{
                        const password = {quoted};
                        const visible = (el) => {{
                            if (!el) return false;
                            const rect = el.getBoundingClientRect();
                            const style = window.getComputedStyle(el);
                            return style.display !== "none"
                                && style.visibility !== "hidden"
                                && rect.width > 0
                                && rect.height > 0;
                        }};
                        const inputs = Array.from(document.querySelectorAll("input"))
                            .filter(visible)
                            .filter((input) =>
                                input.type === "password"
                                || String(input.placeholder || "").includes("密码")
                                || String(input.placeholder || "").toLowerCase().includes("password")
                            );
                        const input = inputs[inputs.length - 1] || null;
                        return Boolean(input && input.value === password);
                    }})()
                    """,
                    timeout_seconds=min(6.0, max(1.0, deadline - time.time())),
                )
                if still_filled:
                    return
        except FirefoxBiDiSessionError:
            pass
        time.sleep(0.3)
    raise TimeoutError("bilibili password input was not filled in Firefox")


def _bidi_locate_stabilized_bilibili_eye(
    bidi: FirefoxBiDiSession,
    password: str,
    deadline: float,
) -> dict[str, Any] | None:
    quoted = json.dumps(password)
    prev_rect: tuple[int, int, int, int] | None = None
    last_candidate: dict[str, Any] | None = None

    while time.time() < deadline:
        try:
            target = bidi.evaluate(
                """
                (() => {
                    const expectedPassword = __PASSWORD__;
                    const visible = (el) => {
                        if (!el) return false;
                        const style = window.getComputedStyle(el);
                        const rect = el.getBoundingClientRect();
                        return style.display !== "none"
                            && style.visibility !== "hidden"
                            && rect.width > 0
                            && rect.height > 0;
                    };
                    const clean = (value) => String(value || "").replace(/\\s+/g, " ").trim();
                    const getCls = (el) => {
                        if (typeof el.className === "string") return el.className;
                        return String((el.getAttribute && el.getAttribute("class")) || "");
                    };
                    const passwordInput = Array.from(document.querySelectorAll("input"))
                        .filter(visible)
                        .find((input) =>
                            input.value === expectedPassword
                            || input.type === "password"
                            || String(input.placeholder || "").includes("密码")
                            || String(input.placeholder || "").toLowerCase().includes("password")
                        );
                    const passwordRect = passwordInput ? passwordInput.getBoundingClientRect() : null;
                    if (!passwordInput || !passwordRect) return null;

                    const describe = (el, reason) => {
                        el.scrollIntoView({ block: "center", inline: "center" });
                        const r = el.getBoundingClientRect();
                        const cx = r.x + r.width / 2;
                        const cy = r.y + r.height / 2;
                        const hit = document.elementFromPoint(cx, cy);
                        const hitOk = Boolean(
                            hit
                            && (
                                hit === el
                                || el.contains(hit)
                                || (hit.closest && hit.closest(".eye-btn"))
                            )
                        );
                        const paths = Array.from(el.querySelectorAll ? el.querySelectorAll("path") : [])
                            .map((p) => String(p.getAttribute("d") || ""))
                            .filter(Boolean);
                        return {
                            reason,
                            text: clean(el.innerText || el.textContent),
                            className: getCls(el),
                            tagName: String(el.tagName || ""),
                            x: cx,
                            y: cy,
                            rect: [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)],
                            hitOk,
                            inputValue: String(passwordInput.value || ""),
                            svgMarkup: paths.length ? paths.join("|") : String(el.outerHTML || ""),
                        };
                    };

                    const row = passwordInput.closest(".form__item") || passwordInput.parentElement;
                    if (row) {
                        const rowEye = Array.from(row.querySelectorAll(".eye-btn, [class*='eye'], svg"))
                            .filter(visible)
                            .find((el) => el !== passwordInput);
                        if (rowEye) {
                            return describe(rowEye, "row-eye-btn");
                        }
                    }

                    const nearPasswordRow = (el) => {
                        const r = el.getBoundingClientRect();
                        const centerY = r.y + r.height / 2;
                        return Math.abs(centerY - (passwordRect.y + passwordRect.height / 2)) < 35
                            && r.x >= passwordRect.x
                            && r.x <= passwordRect.x + passwordRect.width + 80
                            && r.width < 80
                            && r.height < 60;
                    };

                    const classCandidates = Array.from(document.querySelectorAll("button,a,span,div,i,svg"))
                        .filter(visible)
                        .filter((el) => el !== passwordInput)
                        .filter((el) => {
                            const cls = getCls(el).toLowerCase();
                            return cls.includes("eye") || cls.includes("pwd") || cls.includes("visible") || cls.includes("visibility");
                        })
                        .filter(nearPasswordRow);
                    if (classCandidates.length) {
                        classCandidates.sort((a, b) => b.getBoundingClientRect().x - a.getBoundingClientRect().x);
                        return describe(classCandidates[0], "class-near-password-row");
                    }

                    const svgCandidates = Array.from(document.querySelectorAll("svg"))
                        .filter(visible)
                        .filter(nearPasswordRow);
                    if (svgCandidates.length) {
                        svgCandidates.sort((a, b) => b.getBoundingClientRect().x - a.getBoundingClientRect().x);
                        return describe(svgCandidates[0], "svg-near-password-row");
                    }
                    return null;
                })()
                """.replace("__PASSWORD__", quoted),
                timeout_seconds=min(8.0, max(1.0, deadline - time.time())),
            )
            if isinstance(target, dict) and target.get("x") is not None and target.get("y") is not None:
                if "rect" not in target:
                    return target
                raw_rect = target.get("rect")
                cur_rect = (
                    (int(raw_rect[0]), int(raw_rect[1]), int(raw_rect[2]), int(raw_rect[3]))
                    if isinstance(raw_rect, list) and len(raw_rect) == 4
                    else None
                )
                if target.get("hitOk", True):
                    last_candidate = target
                    if _rects_close(prev_rect, cur_rect):
                        return target
                prev_rect = cur_rect
        except FirefoxBiDiSessionError:
            pass
        time.sleep(0.25)
    return last_candidate


def _bidi_click_bilibili_password_eye(
    bidi: FirefoxBiDiSession,
    password: str,
    deadline: float,
    *,
    chrome_ctx: str = "",
) -> dict[str, Any]:
    target = _bidi_locate_stabilized_bilibili_eye(
        bidi,
        password,
        min(deadline, time.time() + 15.0),
    )
    if not isinstance(target, dict) or target.get("x") is None or target.get("y") is None:
        raise TimeoutError("bilibili password eye button was not found in Firefox")

    initial_svg = str(target.get("svgMarkup") or "")
    svg_toggled = False
    for attempt in range(2):
        if time.time() >= deadline:
            break
        _bidi_activate_tab_and_focus_window(bidi, chrome_ctx)
        if attempt > 0 or target.get("inputValue", password) != password:
            if target.get("inputValue", password) != password:
                _bidi_fill_bilibili_password(bidi, password, min(deadline, time.time() + 8.0))
            refreshed = _bidi_locate_stabilized_bilibili_eye(
                bidi,
                password,
                min(deadline, time.time() + 5.0),
            )
            if isinstance(refreshed, dict) and refreshed.get("x") is not None and refreshed.get("y") is not None:
                target = refreshed
                initial_svg = str(target.get("svgMarkup") or initial_svg)

        bidi.command(
            "input.performActions",
            {
                "context": bidi.context_id,
                "actions": [
                    {
                        "type": "pointer",
                        "id": "mouse",
                        "parameters": {"pointerType": "mouse"},
                        "actions": [
                            {
                                "type": "pointerMove",
                                "origin": "viewport",
                                "x": int(round(float(target["x"]))),
                                "y": int(round(float(target["y"]))),
                            },
                            {"type": "pointerDown", "button": 0},
                            {"type": "pointerUp", "button": 0},
                        ],
                    }
                ],
            },
            timeout_seconds=min(10.0, max(1.0, deadline - time.time())),
        )
        if not initial_svg:
            break
        check_until = min(deadline, time.time() + 1.0)
        hydrated_wipe_detected = False
        while time.time() < check_until:
            time.sleep(0.25)
            after_target = _bidi_locate_stabilized_bilibili_eye(
                bidi,
                password,
                min(deadline, time.time() + 2.0),
            )
            if isinstance(after_target, dict):
                if after_target.get("inputValue", password) != password:
                    hydrated_wipe_detected = True
                    break
                if str(after_target.get("svgMarkup") or "") not in {"", initial_svg}:
                    svg_toggled = True
                    break
        if hydrated_wipe_detected:
            _bidi_fill_bilibili_password(bidi, password, min(deadline, time.time() + 8.0))
            continue
        if svg_toggled:
            break

    return {
        "reason": target.get("reason", ""),
        "text": target.get("text", ""),
        "className": target.get("className", ""),
        "tagName": target.get("tagName", ""),
        "x": target.get("x"),
        "y": target.get("y"),
        "svg_toggled": svg_toggled,
    }


def _bidi_bilibili_password_state(bidi: FirefoxBiDiSession, password: str) -> dict[str, str]:
    quoted = json.dumps(password)
    state = bidi.evaluate(
        f"""
        (() => {{
            const password = {quoted};
            const visible = (el) => {{
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            }};
            const inputs = Array.from(document.querySelectorAll("input"))
                .filter(visible)
                .filter((input) =>
                    input.value === password
                    || input.type === "password"
                    || String(input.placeholder || "").includes("密码")
                    || String(input.placeholder || "").toLowerCase().includes("password")
                );
            const input = inputs[inputs.length - 1] || null;
            if (!input) return {{}};
            const style = window.getComputedStyle(input);
            return {{
                value: String(input.value || ""),
                type: String(input.type || ""),
                attrType: String(input.getAttribute("type") || ""),
                textSecurity: String(style.webkitTextSecurity || ""),
                placeholder: String(input.placeholder || ""),
                outerHTML: String(input.outerHTML || "").slice(0, 400),
            }};
        }})()
        """,
        timeout_seconds=8,
    )
    if not isinstance(state, dict) or not state:
        raise RuntimeError("bilibili password input state was not found in Firefox")
    return {str(k): str(v) for k, v in state.items()}


# 火狐内核当前仅支持云端同步 Cookie，不支持同步 Local Storage 和 IndexedDB；
# 只要本地缓存被清理（手动删缓存或开启每次打开清缓存），Local Storage / IndexedDB 必然掉登。
FIREFOX_CLOUD_SYNC_SUPPORTED_SITES = frozenset({"cookie"})
_SITE_DISPLAY_LABELS = {
    "cookie": "Cookie",
    "localstorage": "Local Storage",
    "indexeddb": "IndexedDB",
}


def expected_firefox_status_after_cache_clear(site_id: str, *, cloud_sync_expected: bool) -> str:
    """Return expected login status for Firefox after local cache is cleared."""
    if cloud_sync_expected and site_id in FIREFOX_CLOUD_SYNC_SUPPORTED_SITES:
        return "已登录"
    return "未登录"


def assert_firefox_site_after_cache_clear(
    statuses: dict[str, tuple[str, str]],
    *,
    site_id: str,
    expected_account: str | None,
    cloud_sync_expected: bool,
    context: str,
) -> None:
    """Assert expected Firefox auth-lab status after local cache deletion or clear-on-open."""
    from core.assertions import assert_equal

    sync_label = _SITE_DISPLAY_LABELS.get(site_id, site_id)
    status, account = statuses[site_id]
    expected_status = expected_firefox_status_after_cache_clear(
        site_id,
        cloud_sync_expected=cloud_sync_expected,
    )
    if expected_status == "已登录":
        assert_equal(
            status,
            "已登录",
            f"{context} {sync_label} 模拟站应保持已登录: actual_status={status}, actual_account={account}",
        )
        if expected_account is not None:
            assert_equal(
                account,
                expected_account,
                f"{context} {sync_label} 模拟站账号不符: expected={expected_account}, actual={account}",
            )
    else:
        reason = (
            f"火狐不支持同步 {sync_label}，清理本地缓存后应掉登"
            if cloud_sync_expected and site_id not in FIREFOX_CLOUD_SYNC_SUPPORTED_SITES
            else f"{context} {sync_label} 模拟站应为未登录"
        )
        assert_equal(
            status,
            "未登录",
            f"{reason}: actual_status={status}, actual_account={account}",
        )
