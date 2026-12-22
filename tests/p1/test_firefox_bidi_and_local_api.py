from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch

from core.case_module import normalize_case_module
from core.environment_create_api import build_environment_create_payload
from core.firefox_bidi_session import (
    FirefoxBiDiSession,
    _decode_bidi_remote_value,
    probe_firefox_bidi_version,
    resolve_firefox_runtime,
)
from core.local_open_api import LocalOpenApiClient
from core.process import _is_main_process_command_line


class FirefoxBidiAndLocalApiTests(unittest.TestCase):
    def test_firefox_module_aliases_normalize_to_canonical_name(self) -> None:
        for alias in ("firefox", "firefox_kernel", "火狐", "火狐内核", "火狐环境"):
            self.assertEqual(normalize_case_module(alias), "火狐内核")

    def test_decode_bidi_remote_value_handles_primitives_arrays_and_objects(self) -> None:
        self.assertIsNone(_decode_bidi_remote_value({"type": "undefined"}))
        self.assertIsNone(_decode_bidi_remote_value({"type": "null"}))
        self.assertEqual(_decode_bidi_remote_value({"type": "string", "value": "已登录"}), "已登录")
        self.assertEqual(_decode_bidi_remote_value({"type": "boolean", "value": True}), True)
        self.assertEqual(_decode_bidi_remote_value({"type": "number", "value": 158}), 158)
        self.assertEqual(
            _decode_bidi_remote_value(
                {
                    "type": "object",
                    "value": [
                        [{"type": "string", "value": "ok"}, {"type": "boolean", "value": True}],
                        [
                            {"type": "string", "value": "items"},
                            {"type": "array", "value": [{"type": "string", "value": "a"}]},
                        ],
                    ],
                }
            ),
            {"ok": True, "items": ["a"]},
        )

    def test_bidi_session_translates_network_get_cookies_to_storage_get_cookies(self) -> None:
        session = FirefoxBiDiSession("ws://127.0.0.1:59126/session/test")
        calls: list[tuple[str, dict]] = []

        def fake_bidi(method: str, params=None, timeout_seconds=None):
            calls.append((method, params or {}))
            return {
                "cookies": [
                    {
                        "name": "lab_session",
                        "value": {"type": "string", "value": "tok123"},
                        "domain": "cookie.dicloak.localhost",
                        "path": "/",
                        "httpOnly": True,
                        "secure": False,
                    }
                ]
            }

        session._bidi_command = fake_bidi  # type: ignore[method-assign]
        res = session.command("Network.getCookies", {"urls": ["http://cookie.dicloak.localhost:18080/"]})
        self.assertEqual(calls, [("storage.getCookies", {"filter": {"domain": "cookie.dicloak.localhost"}})])
        self.assertEqual(len(res["cookies"]), 1)
        self.assertEqual(res["cookies"][0]["name"], "lab_session")
        self.assertEqual(res["cookies"][0]["value"], "tok123")
        self.assertTrue(res["cookies"][0]["httpOnly"])

    def test_local_open_api_client_resolves_explicit_key_and_base_url(self) -> None:
        client = LocalOpenApiClient(base_url="http://127.0.0.1:52140/", api_key="dck_test_key")
        self.assertEqual(client.base_url, "http://127.0.0.1:52140")
        self.assertEqual(client.resolve_api_key(), "dck_test_key")

    def test_build_environment_create_payload_supports_firefox_browser(self) -> None:
        payload = build_environment_create_payload(
            name="火狐接口环境",
            browser_version_id="F158",
            browser="FIREFOX",
            start_params="-remote-allow-system-access",
            group_ids=["1849736955234795522"],
        )
        self.assertEqual(payload["browser"], "FIREFOX")
        self.assertEqual(payload["browser_version_id"], "F158")
        self.assertEqual(payload["extensions_type"], "BAN")
        self.assertEqual(payload["extensions_group_id"], "")
        self.assertEqual(payload["data_config_option"], [1])
        self.assertEqual(payload["group_ids"], ["1849736955234795522"])
        self.assertIn("Firefox/158.0", str(payload["ua"]))
        inner_cfg = json.loads(str(payload["config"]))
        self.assertEqual(inner_cfg["startParams"], "-remote-allow-system-access")

    def test_build_environment_create_payload_supports_custom_data_sync_modes(self) -> None:
        cookie_only = build_environment_create_payload(
            name="火狐单独开启Cookie同步",
            browser_version_id="F158",
            browser="FIREFOX",
            data_sync_mode="custom",
            custom_data_sync_items=["Cookie"],
        )
        self.assertEqual(cookie_only["data_type"], "custom")
        self.assertEqual(cookie_only["data_config_option"], [1])
        self.assertEqual(cookie_only["data_config"], '{"type":1,"dataType":"custom"}')

        cookie_disabled = build_environment_create_payload(
            name="火狐单独关闭Cookie同步",
            browser_version_id="F158",
            browser="FIREFOX",
            data_sync_mode="custom",
            custom_data_sync_items=[],
        )
        self.assertEqual(cookie_disabled["data_type"], "custom")
        self.assertEqual(cookie_disabled["data_config_option"], [])
        self.assertEqual(cookie_disabled["data_config"], '{"type":0,"dataType":"custom"}')

    def test_create_environment_resolves_team_default_group_when_requested(self) -> None:
        from core.environment_create_api import EnvironmentCreateApiClient

        cdp = MagicMock()
        cdp.config = {}
        cdp.evaluate.return_value = {"has_token": True, "app_version": "3.0.14"}
        cdp.evaluate_with_args.side_effect = [
            {
                "status": 200,
                "response_body": json.dumps(
                    {
                        "code": 0,
                        "msg": "成功",
                        "data": {
                            "list": [
                                {"id": "group-other", "name": "分组二", "is_default": False},
                                {"id": "group-default-team2", "name": "未分组", "is_default": True},
                            ]
                        },
                    },
                    ensure_ascii=False,
                ),
                "error": "",
            },
            {
                "status": 200,
                "response_body": '{"code":0,"msg":"成功","data":{"id":"ff-env-001"}}',
                "error": "",
            },
        ]
        client = EnvironmentCreateApiClient(cdp)
        resp = client.create_environment(
            name="火狐Cookie校验",
            browser_version_id="F158",
            browser="FIREFOX",
            resolve_default_group=True,
        )
        self.assertEqual(resp["data"]["id"], "ff-env-001")
        self.assertEqual(cdp.evaluate_with_args.call_count, 2)
        create_call_args = cdp.evaluate_with_args.call_args_list[1].args[1]
        self.assertEqual(create_call_args["payload"]["group_ids"], ["group-default-team2"])
        self.assertEqual(create_call_args["payload"]["extensions_type"], "BAN")
        self.assertEqual(create_call_args["payload"]["extensions_group_id"], "")

    def test_probe_firefox_bidi_version_reads_capabilities_and_ends_session(self) -> None:
        fake_ws = MagicMock()
        fake_ws.recv.side_effect = [
            json.dumps(
                {
                    "id": 1,
                    "type": "success",
                    "result": {
                        "sessionId": "abc",
                        "capabilities": {
                            "browserName": "firefox",
                            "browserVersion": "158.0",
                            "userAgent": "Mozilla/5.0 Firefox/158.0",
                        },
                    },
                }
            ),
            json.dumps({"id": 2, "type": "success", "result": {}}),
        ]
        with patch("websocket.create_connection", return_value=fake_ws) as create_conn:
            info = probe_firefox_bidi_version(54338, timeout_seconds=5)
        self.assertIsNotNone(info)
        assert info is not None
        self.assertEqual(info["browser_name"], "firefox")
        self.assertEqual(info["browser_version"], "158.0")
        self.assertEqual(info["web_socket_url"], "ws://127.0.0.1:54338/session")
        create_conn.assert_called_once()
        self.assertEqual(create_conn.call_args.args[0], "ws://127.0.0.1:54338/session")
        self.assertTrue(create_conn.call_args.kwargs["suppress_origin"])
        sent_methods = [json.loads(call.args[0])["method"] for call in fake_ws.send.call_args_list]
        self.assertEqual(sent_methods, ["session.new", "session.end"])
        fake_ws.close.assert_called_once()

    def test_resolve_firefox_runtime_extracts_port_from_command_line(self) -> None:
        cmdline = (
            r"C:\.DICloakCache\browsers\firefox\158.1.1\core\ginsfox\ginsfox.exe "
            r"--new-instance --remote-debugging-port=54338"
        )
        fake_info = {
            "browser_name": "firefox",
            "browser_version": "158.0",
            "user_agent": "Mozilla/5.0 Firefox/158.0",
            "web_socket_url": "ws://127.0.0.1:54338/session",
        }
        with (
            patch("core.firefox_bidi_session.process_command_line_by_pid", return_value=cmdline),
            patch("core.firefox_bidi_session.probe_firefox_bidi_version", return_value=fake_info) as probe,
        ):
            runtime = resolve_firefox_runtime("ff-env", 8952, timeout_seconds=5, probe_timeout_seconds=2)
        self.assertEqual(runtime.debug_port, 54338)
        self.assertEqual(runtime.browser_name, "firefox")
        self.assertEqual(runtime.browser_version, "158.0")
        self.assertEqual(runtime.web_socket_url, "ws://127.0.0.1:54338/session")
        probe.assert_called_once()

    def test_is_main_process_command_line_excludes_firefox_content_process(self) -> None:
        self.assertTrue(_is_main_process_command_line(r"ginsfox.exe --new-instance --remote-debugging-port=54338"))
        self.assertFalse(_is_main_process_command_line(r"ginsfox.exe -contentproc -parentBuildID 12345 tab"))
        self.assertFalse(_is_main_process_command_line(r"GinsBrowser.exe --type=renderer"))

    def test_firefox_post_cache_clear_expectations_only_restore_cookie(self) -> None:
        from core.firefox_kernel_verifier import (
            assert_firefox_site_after_cache_clear,
            expected_firefox_status_after_cache_clear,
        )

        # When cloud sync is expected, Firefox only restores Cookie; LocalStorage and IndexedDB log out.
        self.assertEqual(expected_firefox_status_after_cache_clear("cookie", cloud_sync_expected=True), "已登录")
        self.assertEqual(expected_firefox_status_after_cache_clear("localstorage", cloud_sync_expected=True), "未登录")
        self.assertEqual(expected_firefox_status_after_cache_clear("indexeddb", cloud_sync_expected=True), "未登录")

        # When cloud sync is disabled or disallowed, all three log out.
        for site_id in ("cookie", "localstorage", "indexeddb"):
            self.assertEqual(expected_firefox_status_after_cache_clear(site_id, cloud_sync_expected=False), "未登录")

        statuses = {
            "cookie": ("已登录", "MCDL004"),
            "localstorage": ("未登录", ""),
            "indexeddb": ("未登录", ""),
        }
        assert_firefox_site_after_cache_clear(
            statuses,
            site_id="cookie",
            expected_account="MCDL004",
            cloud_sync_expected=True,
            context="sync",
        )
        assert_firefox_site_after_cache_clear(
            statuses,
            site_id="localstorage",
            expected_account="MCDL005",
            cloud_sync_expected=True,
            context="sync",
        )
        assert_firefox_site_after_cache_clear(
            statuses,
            site_id="indexeddb",
            expected_account="MCDL006",
            cloud_sync_expected=True,
            context="sync",
        )
        with self.assertRaises(AssertionError):
            assert_firefox_site_after_cache_clear(
                {"localstorage": ("已登录", "MCDL005")},
                site_id="localstorage",
                expected_account="MCDL005",
                cloud_sync_expected=True,
                context="sync",
            )

    def test_extract_firefox_profile_dir_and_read_user_js_pref(self) -> None:
        import tempfile
        from pathlib import Path

        from core.firefox_kernel_verifier import extract_firefox_profile_dir, read_firefox_user_js_pref

        # Windows (subprocess.list2cmdline: unquoted & double-quoted with spaces and backslashes)
        cmd_win_unquoted = r'C:\ginsfox\ginsfox.exe --new-instance --profile C:\.DICloakCache\123\ud_123\firefox --remote-debugging-port=58319'
        cmd_win_quoted = r'"C:\Program Files\ginsfox\ginsfox.exe" --profile "C:\My Cache\ud_123\firefox" --remote-debugging-port=58319'
        cmd_win_equals = r'C:\ginsfox\ginsfox.exe --profile="C:\My Cache\ud_123\firefox"'
        self.assertEqual(extract_firefox_profile_dir(cmd_win_unquoted), Path(r"C:\.DICloakCache\123\ud_123\firefox"))
        self.assertEqual(extract_firefox_profile_dir(cmd_win_quoted), Path(r"C:\My Cache\ud_123\firefox"))
        self.assertEqual(extract_firefox_profile_dir(cmd_win_equals), Path(r"C:\My Cache\ud_123\firefox"))

        # macOS (shlex.join: single-quoted paths containing spaces like "Application Support")
        cmd_mac_single = (
            "'/Users/tianji/Library/Application Support/DICloak/browsers/firefox/158.0/Ginsfox.app/Contents/MacOS/ginsfox' "
            "--new-instance --profile '/Users/tianji/Library/Application Support/DICloak/2121811621535731713/ud_2121811621535731713/firefox' "
            "--remote-debugging-port=58319 -remote-allow-system-access"
        )
        cmd_mac_equals_whole = (
            "ginsfox '--profile=/Users/tianji/Library/Application Support/DICloak/123/firefox' --remote-debugging-port=58319"
        )
        cmd_mac_apostrophe = (
            "ginsfox --profile '/Users/o'\"'\"'brien/Library/Application Support/DICloak/123/firefox'"
        )
        self.assertEqual(
            extract_firefox_profile_dir(cmd_mac_single),
            Path("/Users/tianji/Library/Application Support/DICloak/2121811621535731713/ud_2121811621535731713/firefox"),
        )
        self.assertEqual(
            extract_firefox_profile_dir(cmd_mac_equals_whole),
            Path("/Users/tianji/Library/Application Support/DICloak/123/firefox"),
        )
        self.assertEqual(
            extract_firefox_profile_dir(cmd_mac_apostrophe),
            Path("/Users/o'brien/Library/Application Support/DICloak/123/firefox"),
        )

        # Linux (shlex.join: unquoted POSIX path and single-quoted path with spaces, plus -profile alias)
        cmd_linux_unquoted = "/home/dic/.DICloakCache/browsers/firefox/158.0/ginsfox --profile /home/dic/.DICloakCache/123/ud_123/firefox --remote-debugging-port=58319"
        cmd_linux_quoted = "/home/dic/ginsfox -profile '/home/dic/dicloak cache/123/firefox' --remote-debugging-port=58319"
        self.assertEqual(
            extract_firefox_profile_dir(cmd_linux_unquoted),
            Path("/home/dic/.DICloakCache/123/ud_123/firefox"),
        )
        self.assertEqual(
            extract_firefox_profile_dir(cmd_linux_quoted),
            Path("/home/dic/dicloak cache/123/firefox"),
        )

        self.assertIsNone(extract_firefox_profile_dir("ginsfox.exe --new-instance"))

        with tempfile.TemporaryDirectory() as tmp_dir:
            # Also verify unquoted raw ps fallback when an existing directory contains spaces.
            spaced_dir = Path(tmp_dir) / "Application Support" / "DICloak" / "firefox"
            spaced_dir.mkdir(parents=True)
            (spaced_dir / "user.js").write_text(
                'user_pref("devtools.policy.disabled", false);\n'
                'user_pref("devtools.policy.disabled", true);\n',
                encoding="utf-8",
            )
            cmd_raw_unquoted_spaces = f"ginsfox --profile {spaced_dir} --remote-debugging-port=58319"
            extracted = extract_firefox_profile_dir(cmd_raw_unquoted_spaces)
            self.assertEqual(extracted, spaced_dir)
            self.assertEqual(read_firefox_user_js_pref(extracted, "devtools.policy.disabled"), "true")
            self.assertIsNone(read_firefox_user_js_pref(extracted, "nonexistent.pref"))

    def test_firefox_website_blocklist_and_allowlist_verifier_handles_bidi_errors(self) -> None:
        from core.firefox_bidi_session import FirefoxBiDiSessionError
        from core.firefox_kernel_verifier import (
            verify_firefox_website_allowlist_rules,
            verify_firefox_website_blocklist_rules,
        )

        class FakeBiDi:
            def __init__(self, ws_url: str, timeout_seconds: float = 20) -> None:
                self.context_id = "ctx-1"
                self.last_url = ""

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return None

            def command(self, method: str, params=None, timeout_seconds=None):
                if method == "browser.getClientWindows":
                    return {"clientWindows": [{"clientWindow": "win-1"}]}
                return {}

            def navigate(self, url: str, timeout_seconds: float | None = None) -> None:
                self.last_url = url
                if "127.0.0.1" not in url:
                    raise FirefoxBiDiSessionError(
                        "Firefox BiDi command failed: browsingContext.navigate: unknown error: Error: NS_ERROR_BLOCKED_BY_POLICY"
                    )

            def evaluate(self, expression: str, timeout_seconds: float | None = None):
                if "127.0.0.1" in self.last_url:
                    return {
                        "title": "Local Probe",
                        "url": self.last_url,
                        "text": "DICloak local probe page content is ready and reachable",
                    }
                return {"title": "Blocked Page", "url": self.last_url, "text": ""}

        with patch("core.firefox_kernel_verifier.FirefoxBiDiSession", FakeBiDi):
            block_res = verify_firefox_website_blocklist_rules(
                "ws://127.0.0.1:50000/session",
                blocked_urls=["https://baidu.com", "https://chromewebstore.google.com"],
                allowed_url="http://127.0.0.1:18888/",
                timeout_seconds=10,
            )
            self.assertEqual(len(block_res.checks), 3)
            self.assertTrue(block_res.checks[0].blocked)
            self.assertTrue(block_res.checks[1].blocked)
            self.assertTrue(block_res.checks[2].loaded)
            self.assertFalse(block_res.checks[2].blocked)

            allow_res = verify_firefox_website_allowlist_rules(
                "ws://127.0.0.1:50000/session",
                allowed_url="http://127.0.0.1:18888/",
                blocked_urls=["https://chromewebstore.google.com", "https://baidu.com"],
                timeout_seconds=10,
            )
            self.assertEqual(len(allow_res.checks), 3)
            self.assertTrue(allow_res.checks[0].loaded)
            self.assertFalse(allow_res.checks[0].blocked)
            self.assertTrue(allow_res.checks[1].blocked)
            self.assertTrue(allow_res.checks[2].blocked)

    def test_firefox_pure_bidi_addon_notification_classifiers_and_password_manager_check(self) -> None:
        from core.firefox_bidi_session import FirefoxBiDiSessionError
        from core.firefox_kernel_verifier import (
            _find_allowed_addon_notification,
            _find_blocked_addon_notification,
            verify_firefox_password_manager_blocked,
        )

        # Transient progress notification is ignored.
        self.assertEqual(
            _find_blocked_addon_notification([{"id": "addon-progress", "message": "Downloading and verifying add-on…"}]),
            "",
        )
        # Blocked install notification is detected cleanly.
        self.assertIn(
            "addon-install-failed",
            _find_blocked_addon_notification(
                [
                    {
                        "id": "addon-install-failed",
                        "message": "uBlock Origin could not be installed because it is not compatible with Ginsfox 158.0.",
                    }
                ]
            ),
        )
        # Allowed install prompt is recognized as allowed, never blocked.
        allowed_notes = [{"id": "addon-webext-permissions", "message": "Add uBlock Origin?"}]
        self.assertEqual(_find_blocked_addon_notification(allowed_notes), "")
        self.assertIn("addon-webext-permissions", _find_allowed_addon_notification(allowed_notes))

        class FakeBlockedLoginsBiDi:
            def __init__(self, ws_url: str, timeout_seconds: float = 20) -> None:
                self.context_id = "ctx-logins"

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return None

            def navigate(self, url: str, timeout_seconds: float | None = None) -> None:
                raise FirefoxBiDiSessionError(
                    "Firefox BiDi command failed: browsingContext.navigate: unknown error: Error: NS_ERROR_NOT_AVAILABLE"
                )

            def evaluate(self, expression: str, timeout_seconds: float | None = None):
                return {"title": "", "url": "about:blank", "text": ""}

        with patch("core.firefox_kernel_verifier.FirefoxBiDiSession", FakeBlockedLoginsBiDi):
            res = verify_firefox_password_manager_blocked("ws://127.0.0.1:50000/session")
            self.assertTrue(res.blocked)
            self.assertIn("NS_ERROR_NOT_AVAILABLE", res.error_text)

    def test_firefox_extension_block_verifier_uses_clean_amo_tab_and_records_diagnostics(self) -> None:
        from core.firefox_bidi_session import FirefoxBiDiSessionError
        from core.firefox_kernel_verifier import verify_firefox_extension_management_and_install_blocked

        class FakeAmoDiagnosticBiDi:
            def __init__(self, ws_url: str, timeout_seconds: float = 20) -> None:
                self.context_id = "ctx-addons"
                self.navigated: list[tuple[str, str]] = []
                self.created_tabs = 0

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return None

            def command(self, method: str, params=None, timeout_seconds=None):
                if method == "browser.getClientWindows":
                    return {"clientWindows": [{"clientWindow": "win-1"}]}
                if method == "browsingContext.getTree":
                    return {"contexts": [{"context": "chrome-1", "url": "chrome://browser/content/browser.xhtml"}]}
                if method == "browsingContext.create":
                    self.created_tabs += 1
                    return {"context": f"ctx-amo-{self.created_tabs}"}
                return {}

            def navigate(self, url: str, timeout_seconds: float | None = None, *, wait: str = "complete") -> None:
                self.navigated.append((self.context_id, url))
                if url == "about:addons":
                    raise FirefoxBiDiSessionError(
                        "Firefox BiDi command failed: browsingContext.navigate: unknown error: Error: NS_ERROR_BLOCKED_BY_POLICY"
                    )

            def evaluate(self, expression: str, timeout_seconds: float | None = None):
                if "AMInstallButton" in expression:
                    raise FirefoxBiDiSessionError("transient evaluation error")
                return {
                    "title": "Client Challenge",
                    "url": "https://addons.mozilla.org/en-US/firefox/addon/ublock-origin/",
                    "text": "Verifying browser before loading AMO",
                }

        with (
            patch("core.firefox_kernel_verifier.FirefoxBiDiSession", FakeAmoDiagnosticBiDi),
            patch("core.firefox_kernel_verifier.time.sleep", return_value=None),
        ):
            res = verify_firefox_extension_management_and_install_blocked(
                "ws://127.0.0.1:50000/session",
                timeout_seconds=1,
            )
            self.assertTrue(res.extensions_blocked)
            self.assertFalse(res.install_button_clicked)
            self.assertIn("button_wait_error=transient evaluation error", res.evidence)
            self.assertIn("final_title='Client Challenge'", res.evidence)
            self.assertIn("Verifying browser before loading AMO", res.evidence)

    def test_firefox_extension_block_verifier_falls_back_on_geoblock_and_waits_for_styled_stable_button(self) -> None:
        from core.firefox_bidi_session import FirefoxBiDiSessionError
        from core.firefox_kernel_verifier import verify_firefox_extension_management_and_install_blocked

        class FakeGeoFallbackAmoBiDi:
            def __init__(self, ws_url: str, timeout_seconds: float = 20) -> None:
                self.context_id = "ctx-addons"
                self.current_url = ""
                self.activated_contexts: list[str] = []
                self.pointer_clicks: list[tuple[int, int]] = []
                self.amo_eval_step = 0

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return None

            def command(self, method: str, params=None, timeout_seconds=None):
                params = params or {}
                if method == "browser.getClientWindows":
                    return {"clientWindows": [{"clientWindow": "win-1"}]}
                if method == "browsingContext.getTree":
                    return {"contexts": [{"context": "chrome-1", "url": "chrome://browser/content/browser.xhtml"}]}
                if method == "browsingContext.create":
                    return {"context": "ctx-amo-clean"}
                if method == "browsingContext.activate":
                    self.activated_contexts.append(str(params.get("context", "")))
                    return {}
                if method == "input.performActions":
                    move = params["actions"][0]["actions"][0]
                    self.pointer_clicks.append((move["x"], move["y"]))
                    return {}
                if method == "script.evaluate":
                    expr = str(params.get("expression", ""))
                    if "PopupNotifications._currentNotifications" in expr and "remove(" not in expr:
                        # First click produces Chinese blocked notification immediately.
                        active = (
                            [
                                {
                                    "id": "addon-install-failed",
                                    "message": "“Dark Reader”未能安装，因为它与 Ginsfox 158.0 不兼容。",
                                    "mainLabel": "",
                                    "secondaryLabels": [],
                                }
                            ]
                            if self.pointer_clicks
                            else []
                        )
                        return {
                            "result": {
                                "type": "object",
                                "value": [
                                    [
                                        {"type": "string", "value": "active"},
                                        {
                                            "type": "array",
                                            "value": [
                                                {
                                                    "type": "object",
                                                    "value": [
                                                        [{"type": "string", "value": "id"}, {"type": "string", "value": n["id"]}],
                                                        [{"type": "string", "value": "message"}, {"type": "string", "value": n["message"]}],
                                                    ],
                                                }
                                                for n in active
                                            ],
                                        },
                                    ],
                                ],
                            }
                        }
                    return {"result": {"type": "boolean", "value": True}}
                return {}

            def navigate(self, url: str, timeout_seconds: float | None = None, *, wait: str = "complete") -> None:
                self.current_url = url
                if url == "about:addons":
                    raise FirefoxBiDiSessionError(
                        "Firefox BiDi command failed: browsingContext.navigate: unknown error: Error: NS_ERROR_BLOCKED_BY_POLICY"
                    )

            def evaluate(self, expression: str, timeout_seconds: float | None = None):
                if "AMInstallButton" in expression:
                    if "ublock-origin" in self.current_url:
                        return {"unavailable": True, "reason": "amo_page_unavailable:not available in your region"}
                    self.amo_eval_step += 1
                    if self.amo_eval_step == 1:
                        # Pre-CSS unstyled link at x=8, h=17 -> must NOT be clicked yet!
                        return {
                            "text": "Add to Firefox",
                            "href": "https://addons.mozilla.org/firefox/downloads/file/1/darkreader.xpi",
                            "x": 55.0,
                            "y": 477.0,
                            "rect": [8, 469, 95, 17],
                            "styled": False,
                            "hitInside": True,
                        }
                    # Post-CSS stabilized button across two consecutive polls.
                    return {
                        "text": "Add to Firefox",
                        "href": "https://addons.mozilla.org/firefox/downloads/file/1/darkreader.xpi",
                        "x": 1236.0,
                        "y": 196.0,
                        "rect": [1011, 172, 450, 48],
                        "styled": True,
                        "hitInside": True,
                    }
                return {
                    "title": "Dark Reader – Get this Extension for Firefox",
                    "url": self.current_url,
                    "text": "Dark Reader extension page",
                }

        with (
            patch("core.firefox_kernel_verifier.FirefoxBiDiSession", FakeGeoFallbackAmoBiDi),
            patch("core.firefox_kernel_verifier.time.sleep", return_value=None),
        ):
            res = verify_firefox_extension_management_and_install_blocked(
                "ws://127.0.0.1:50000/session",
                amo_url="https://addons.mozilla.org/en-US/firefox/addon/ublock-origin/",
                fallback_amo_urls=("https://addons.mozilla.org/en-US/firefox/addon/darkreader/",),
                timeout_seconds=30,
            )
        self.assertTrue(res.extensions_blocked)
        self.assertEqual(res.webstore_requested_url, "https://addons.mozilla.org/en-US/firefox/addon/darkreader/")
        self.assertTrue(res.install_button_clicked)
        self.assertTrue(res.install_error_visible)
        self.assertIn("addon-install-failed", res.install_error_text)
        self.assertIn("未能安装", res.install_error_text)
        self.assertIn("chosen_amo_url='https://addons.mozilla.org/en-US/firefox/addon/darkreader/'", res.evidence)

    def test_firefox_bilibili_password_eye_verifier_uses_activated_tab_and_verifies_svg_toggle(self) -> None:
        from core.firefox_bidi_session import FirefoxBiDiSessionError
        from core.firefox_kernel_verifier import (
            DEFAULT_FIREFOX_BILIBILI_LOGIN_URL,
            verify_firefox_bilibili_password_eye_blocked,
        )

        class FakePassportBiliBiDi:
            def __init__(self, ws_url: str, timeout_seconds: float = 20) -> None:
                self.context_id = "ctx-init"
                self.navigated: list[tuple[str, str, str]] = []
                self.activated: list[str] = []
                self.eye_clicks = 0
                self.eye_poll_count = 0
                self.fill_calls = 0
                self.confirm_fill_calls = 0

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return None

            def command(self, method: str, params=None, timeout_seconds=None):
                params = params or {}
                if method == "browser.getClientWindows":
                    return {"clientWindows": [{"clientWindow": "win-1"}]}
                if method == "browsingContext.getTree":
                    return {"contexts": [{"context": "chrome-1", "url": "chrome://browser/content/browser.xhtml"}]}
                if method == "browsingContext.create":
                    return {"context": "ctx-bili"}
                if method == "browsingContext.activate":
                    self.activated.append(str(params.get("context", "")))
                    return {}
                if method == "input.performActions":
                    self.eye_clicks += 1
                    return {}
                if method == "script.evaluate":
                    return {"result": {"type": "boolean", "value": True}}
                return {}

            def navigate(self, url: str, timeout_seconds: float | None = None, *, wait: str = "complete") -> None:
                self.navigated.append((self.context_id, url, wait))
                # Simulate slow third-party asset timeout on navigate; verifier must continue via DOM readiness polling.
                raise FirefoxBiDiSessionError("Firefox BiDi receive failed for browsingContext.navigate: timed out")

            def evaluate(self, expression: str, timeout_seconds: float | None = None):
                if 'location.href.includes("bilibili.com")' in expression:
                    return {"onBili": True, "readyState": "complete"}
                if "some((input) =>" in expression:
                    return True
                if "Object.getOwnPropertyDescriptor(HTMLInputElement.prototype" in expression:
                    self.fill_calls += 1
                    return True
                if "Boolean(input && input.value === password)" in expression:
                    self.confirm_fill_calls += 1
                    # Simulate SSR -> CSR Vue i18n hydration wiping input on first confirmation check.
                    return self.confirm_fill_calls >= 2
                if "row-eye-btn" in expression:
                    self.eye_poll_count += 1
                    svg = "<svg><path d='open'/></svg>" if self.eye_clicks > 0 else "<svg><path d='closed'/></svg>"
                    return {
                        "reason": "row-eye-btn",
                        "text": "",
                        "className": "eye-btn",
                        "tagName": "DIV",
                        "x": 1274.0,
                        "y": 334.0,
                        "rect": [1264, 324, 20, 20],
                        "hitOk": True,
                        "svgMarkup": svg,
                    }
                if "webkitTextSecurity" in expression:
                    return {
                        "value": "12345678",
                        "type": "password",
                        "attrType": "password",
                        "textSecurity": "none",
                        "placeholder": "请输入密码",
                        "outerHTML": '<input type="password" placeholder="请输入密码">',
                    }
                return {
                    "title": "账号登录",
                    "url": DEFAULT_FIREFOX_BILIBILI_LOGIN_URL,
                    "text": "密码登录",
                }

        with (
            patch("core.firefox_kernel_verifier.FirefoxBiDiSession", FakePassportBiliBiDi),
            patch("core.firefox_kernel_verifier.time.sleep", return_value=None),
        ):
            res = verify_firefox_bilibili_password_eye_blocked("ws://127.0.0.1:50000/session", timeout_seconds=15)
        self.assertEqual(res.requested_url, DEFAULT_FIREFOX_BILIBILI_LOGIN_URL)
        self.assertEqual(res.target_id, "ctx-bili")
        self.assertEqual(res.password_value, "12345678")
        self.assertEqual(res.password_input_type, "password")
        self.assertFalse(res.password_visible)
        self.assertIn("'svg_toggled': True", res.eye_click_target)

    def test_firefox_module_discovers_all_28_cases_with_display_names(self) -> None:
        import copy
        import logging

        from core.case_display import case_display_name
        from core.case_module import get_test_case_module
        from core.config import DEFAULT_CONFIG
        from core.runner import AutomationRunner

        runner = AutomationRunner(copy.deepcopy(DEFAULT_CONFIG), logging.getLogger("ff-discovery-test"))
        suite = runner._build_suite(level="p0", module="firefox_kernel", case=None)
        cases = list(runner._iter_tests(suite))
        ids = [case.id() for case in cases]
        self.assertEqual(len(ids), 27)
        for case in cases:
            self.assertEqual(get_test_case_module(case), "火狐内核")

        display_names = {case_display_name(case_id) for case_id in ids}
        for expected in (
            "火狐 禁用查看网站密码",
            "火狐 禁用浏览器开发者工具",
            "火狐 禁用扩展管理和本地安装",
            "火狐 禁止访问指定网站",
            "火狐 仅允许访问指定网站",
        ):
            self.assertIn(expected, display_names)
        for removed in (
            "火狐 禁用抓包软件",
            "火狐 书签设置覆盖导入",
            "火狐 书签设置追加和清空",
            "火狐 环境单独设置 Local Storage 同步恢复",
            "火狐 环境单独设置 IndexedDB 同步恢复",
            "火狐 单向同步禁止当前账号上传数据",
            "火狐 单向同步允许当前账号上传数据",
        ):
            self.assertNotIn(removed, display_names)

    def test_local_open_api_resolves_preconfigured_member_open_api_token_without_ui(self) -> None:
        import os
        from core.account_groups import (
            account_group_missing_fields,
            apply_runtime_account_profile,
            runtime_account_profile,
        )
        from core.config import DEFAULT_CONFIG
        from core.local_open_api import (
            LOCAL_OPEN_API_KEY_ENV,
            MEMBER_OPEN_API_TOKEN_ENV,
            LocalOpenApiClient,
            LocalOpenApiError,
        )

        group = {
            "name": "测试包账号组 1",
            "automation_account": {
                "username": "main@example.com",
                "password": "secret",
                "team_name": "测试团队",
                "member_id": "",
            },
            "case_external_member": {"name": "", "email": ""},
            "internal_member": {"username": "", "password": "", "member_id": ""},
            "member_api_token": "dck_preconfigured_member_token",
            "member_http_api_key": "separate_member_http_api_key",
            "http_api_key": "",
        }
        # Only requires 成员 Open API token (not internal account or member IDs).
        self.assertEqual(account_group_missing_fields(group, require_open_api_token=True), [])
        missing_group = {**group, "member_api_token": ""}
        self.assertEqual(
            account_group_missing_fields(missing_group, require_open_api_token=True),
            ["成员 Open API token"],
        )

        merged = apply_runtime_account_profile(
            DEFAULT_CONFIG,
            runtime_account_profile(group, package_kind="test"),
            profile_file="profile.yaml",
        )
        fake_cdp = MagicMock()
        client = LocalOpenApiClient(cdp_driver=fake_cdp, config=merged)
        self.assertEqual(client.resolve_api_key(), "dck_preconfigured_member_token")
        fake_cdp.evaluate.assert_not_called()

        # Test-package runs never leak production shell env tokens when group token is empty.
        merged_empty = apply_runtime_account_profile(
            DEFAULT_CONFIG,
            runtime_account_profile(missing_group, package_kind="test"),
            profile_file="profile.yaml",
        )
        with patch.dict(
            os.environ,
            {
                MEMBER_OPEN_API_TOKEN_ENV: "prod_member_token",
                LOCAL_OPEN_API_KEY_ENV: "prod_local_key",
            },
            clear=False,
        ):
            empty_client = LocalOpenApiClient(cdp_driver=fake_cdp, config=merged_empty)
            with self.assertRaisesRegex(LocalOpenApiError, "成员 Open API token"):
                empty_client.resolve_api_key()
        fake_cdp.evaluate.assert_not_called()

    def test_open_environment_via_local_api_supports_firefox_and_chrome_lifecycles(self) -> None:
        from core.local_open_api import (
            LocalOpenApiClient,
            LocalOpenApiProfileSession,
            open_environment_via_local_api,
        )

        # 1. Firefox lifecycle: resolves profile_id via environment_page, connects BiDi, closes gracefully & syncs APP.
        ff_session = LocalOpenApiProfileSession(
            profile_id="env-ff-1",
            pid=43210,
            serial_number=1,
            debug_port=59100,
            web_socket_url="ws://127.0.0.1:59100/session",
            browser_family="firefox",
            debug_protocol="bidi",
            raw_data={"id": "env-ff-1", "pid": 43210},
        )
        fake_env_page = MagicMock()
        fake_env_page.resolve_environment_id.return_value = "env-ff-1"
        fake_bidi = MagicMock()
        fake_bidi.browser_name = "firefox"
        fake_bidi.browser_version = "158.0"

        cfg = {"test_data": {"api_member_edit": {"token": "dck_unit_token"}}}
        client = LocalOpenApiClient(config=cfg)
        with (
            patch.object(client, "start_profile", return_value=ff_session) as mock_start,
            patch("core.local_open_api.wait_for_pid_running", return_value=True),
            patch("core.local_open_api.wait_for_pid_stopped", return_value=True),
            patch("core.local_open_api.FirefoxBiDiSession", return_value=fake_bidi),
        ):
            with open_environment_via_local_api(
                config=cfg,
                environment_page=fake_env_page,
                environment_name="火狐测试环境",
                local_api=client,
                expected_browser_family="firefox",
                expected_version_prefix="158",
            ) as env:
                self.assertTrue(env.is_firefox)
                self.assertEqual(env.profile_id, "env-ff-1")
                self.assertEqual(env.pid, 43210)
                self.assertIs(env.driver, fake_bidi)
                self.assertEqual(env.browser_version, "158.0")
        fake_env_page.resolve_environment_id.assert_called_once_with("火狐测试环境")
        mock_start.assert_called_once()
        fake_bidi.connect.assert_called_once()
        fake_bidi.close_browser.assert_called_once()
        fake_env_page.wait_environment_action_text.assert_called_once()

        # 2. Chrome lifecycle: uses pre-known profile_id, connects CDP, reads version, closes gracefully via Browser.close.
        chrome_session = LocalOpenApiProfileSession(
            profile_id="env-ch-1",
            pid=54321,
            serial_number=2,
            debug_port=59200,
            web_socket_url="ws://127.0.0.1:59200/devtools/browser/abc",
            browser_family="chrome",
            debug_protocol="cdp",
            raw_data={"id": "env-ch-1", "pid": 54321},
        )
        fake_cdp_session = MagicMock()
        with (
            patch.object(client, "start_profile", return_value=chrome_session),
            patch("core.local_open_api.wait_for_pid_running", return_value=True),
            patch("core.local_open_api.wait_for_pid_stopped", return_value=True),
            patch("core.local_open_api.wait_kernel_cdp_ready"),
            patch("core.local_open_api._read_chrome_cdp_version", return_value=("Chrome", "142.0.7444.175")),
            patch("core.local_open_api.KernelCDPSession", return_value=fake_cdp_session),
            patch("core.local_open_api.close_kernel_browser") as mock_close_chrome,
        ):
            with open_environment_via_local_api(
                config=cfg,
                profile_id="env-ch-1",
                local_api=client,
                expected_browser_family="chrome",
                expected_version_prefix="142",
                wait_app_closed=False,
            ) as env:
                self.assertTrue(env.is_chrome)
                self.assertIs(env.driver, fake_cdp_session)
                self.assertEqual(env.browser_version, "142.0.7444.175")
        fake_cdp_session.connect.assert_called_once()
        fake_cdp_session.close.assert_called_once()
        mock_close_chrome.assert_called_once()

        # 3. Version mismatch cleans up browser automatically so no orphan process leaks.
        fake_bad_bidi = MagicMock()
        fake_bad_bidi.browser_name = "firefox"
        fake_bad_bidi.browser_version = "140.0"
        with (
            patch.object(client, "start_profile", return_value=ff_session),
            patch("core.local_open_api.wait_for_pid_running", return_value=True),
            patch("core.local_open_api.wait_for_pid_stopped", return_value=True),
            patch("core.local_open_api.FirefoxBiDiSession", return_value=fake_bad_bidi),
        ):
            with self.assertRaisesRegex(AssertionError, "浏览器内核版本不匹配"):
                open_environment_via_local_api(
                    config=cfg,
                    profile_id="env-ff-1",
                    local_api=client,
                    expected_browser_family="firefox",
                    expected_version_prefix="158",
                    wait_app_closed=False,
                )
        fake_bad_bidi.close_browser.assert_called_once()

    def test_open_environment_via_ui_supports_firefox_and_chrome_lifecycles(self) -> None:
        from core.environment_launcher import (
            open_environment_via_local_api,
            open_environment_via_ui,
        )
        from core.firefox_bidi_session import FirefoxKernelRuntime
        from core.kernel_process import KernelRuntime

        self.assertTrue(callable(open_environment_via_ui))
        self.assertTrue(callable(open_environment_via_local_api))

        # 1. Firefox UI-open lifecycle (default connect_driver=False, close_mode="ui").
        fake_env_page = MagicMock()
        fake_env_page.config = {}
        fake_env_page.environment_visible_in_current_list.return_value = True
        fake_env_page.open_environment_and_capture_pid.return_value = 31001
        ff_runtime = FirefoxKernelRuntime(
            environment_name="火狐UI环境",
            pid=31001,
            debug_port=59301,
            web_socket_url="ws://127.0.0.1:59301/session",
            command_line=r'ginsfox.exe --profile C:\p --remote-debugging-port=59301',
            browser_name="firefox",
            browser_version="158.0",
        )
        with (
            patch("core.environment_launcher.wait_for_pid_running", return_value=True),
            patch("core.environment_launcher.wait_for_pid_stopped", return_value=True),
            patch("core.environment_launcher.resolve_firefox_runtime", return_value=ff_runtime),
        ):
            with open_environment_via_ui(
                environment_page=fake_env_page,
                environment_name="火狐UI环境",
                kernel_family="firefox",
                expected_version_prefix="158",
            ) as env:
                self.assertTrue(env.is_firefox)
                self.assertIsNone(env.driver)
                self.assertEqual(env.pid, 31001)
                self.assertEqual(env.debug_port, 59301)
                self.assertEqual(env.web_socket_url, "ws://127.0.0.1:59301/session")
                self.assertEqual(env.browser_version, "158.0")
        fake_env_page.open_environment_and_capture_pid.assert_called_once()
        fake_env_page.close_environment_if_open.assert_called_once()

        # 2. Chrome UI-open lifecycle with connect_driver=True and close_mode="protocol".
        chrome_page = MagicMock()
        chrome_page.config = {"cdp": {"port": 9222}}
        chrome_page.environment_visible_in_current_list.return_value = True
        chrome_page.open_environment_and_capture_pid.return_value = 32002
        chrome_runtime = KernelRuntime(
            environment_name="ChromeUI环境",
            pid=32002,
            cdp_port=59402,
            command_line="GinsBrowser.exe --remote-debugging-port=59402",
        )
        fake_cdp = MagicMock()
        with (
            patch("core.environment_launcher.wait_for_pid_running", return_value=True),
            patch("core.environment_launcher.wait_for_pid_stopped", return_value=True),
            patch("core.environment_launcher.resolve_kernel_runtime", return_value=chrome_runtime),
            patch("core.environment_launcher.kernel_version_from_cdp", return_value="142.0.7444.175"),
            patch("core.environment_launcher.KernelCDPSession", return_value=fake_cdp),
            patch("core.environment_launcher.close_kernel_browser") as mock_close_chrome,
        ):
            with open_environment_via_ui(
                environment_page=chrome_page,
                environment_name="ChromeUI环境",
                kernel_family="chrome",
                expected_version_prefix="142",
                connect_driver=True,
                close_mode="protocol",
            ) as env:
                self.assertTrue(env.is_chrome)
                self.assertIs(env.driver, fake_cdp)
                self.assertEqual(env.debug_port, 59402)
                self.assertEqual(env.browser_version, "142.0.7444.175")
        fake_cdp.connect.assert_called_once()
        fake_cdp.close.assert_called_once()
        mock_close_chrome.assert_called_once()
        chrome_page.wait_environment_action_text.assert_any_call(
            "ChromeUI环境", "打开", timeout_seconds=90
        )

        # 3. Version mismatch triggers automatic cleanup via APP UI close.
        bad_page = MagicMock()
        bad_page.config = {}
        bad_page.environment_visible_in_current_list.return_value = True
        bad_page.open_environment_and_capture_pid.return_value = 33003
        bad_runtime = FirefoxKernelRuntime(
            environment_name="火狐旧版本",
            pid=33003,
            debug_port=59503,
            web_socket_url="ws://127.0.0.1:59503/session",
            browser_name="firefox",
            browser_version="140.0",
        )
        with (
            patch("core.environment_launcher.wait_for_pid_running", return_value=True),
            patch("core.environment_launcher.wait_for_pid_stopped", return_value=True),
            patch("core.environment_launcher.resolve_firefox_runtime", return_value=bad_runtime),
        ):
            with self.assertRaisesRegex(AssertionError, "浏览器内核版本应以 158 开头"):
                open_environment_via_ui(
                    environment_page=bad_page,
                    environment_name="火狐旧版本",
                    kernel_family="firefox",
                    expected_version_prefix="158",
                )
        bad_page.close_environment_if_open.assert_called_once()


if __name__ == "__main__":
    unittest.main()
