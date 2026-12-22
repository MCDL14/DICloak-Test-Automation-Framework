from __future__ import annotations

import unittest
from pathlib import Path

from core.assertions import assert_true
from core.cdp_driver import CDPDriver
from core.config import load_config
from core.firefox_kernel_verifier import (
    extract_firefox_profile_dir,
    read_firefox_user_js_pref,
    verify_firefox_devtools_blocked,
)
from core.logger import setup_logger
from core.test_names import cleanup_prefix, test_name
from pages.environment_page import EnvironmentPage
from pages.global_settings_page import GlobalSettingsPage
from pages.login_page import LoginPage


CASE_MODULE = "火狐内核"

FIREFOX_KERNEL_PREFIX = "158"
FIREFOX_SYSTEM_ACCESS_START_PARAM = "-remote-allow-system-access"
BILIBILI_URL = "https://www.bilibili.com"


class TestFirefoxDisableBrowserDevtools(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_config(Path("config/config.yaml"))
        cls.logger = setup_logger(cls.config)
        cls.cdp = CDPDriver(cls.config, cls.logger)
        cls.cdp.connect()
        LoginPage(cdp_driver=cls.cdp, config=cls.config).ensure_logged_in_as_config_account()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.cdp.close()

    def test_firefox_disable_browser_devtools(self) -> None:
        environment_name = test_name(self.config, "ff-disable-devtools")
        env_prefix = cleanup_prefix(self.config, "ff-disable-devtools")

        environment_page = EnvironmentPage(cdp_driver=self.cdp, config=self.config)
        global_settings_page = GlobalSettingsPage(cdp_driver=self.cdp, config=self.config)
        global_settings_page.prepare_api_recovery(
            affected_blocks={"browser_config"},
            bitmask_blocks={"browser_config"},
        )
        environment_created = False
        cleanup_error: Exception | None = None

        try:
            global_settings_page.open()
            global_settings_page.ensure_disable_devtools_enabled()

            environment_page.prepare_clean_firefox_environment(
                environment_name,
                cleanup_prefix=env_prefix,
                start_params=FIREFOX_SYSTEM_ACCESS_START_PARAM,
            )
            environment_created = True

            with environment_page.open_environment_via_ui(
                environment_name,
                kernel_family="firefox",
                expected_version_prefix=FIREFOX_KERNEL_PREFIX,
            ) as env:
                profile_dir = extract_firefox_profile_dir(env.command_line)
                devtools_policy_pref = read_firefox_user_js_pref(profile_dir, "devtools.policy.disabled")
                assert_true(
                    devtools_policy_pref == "true",
                    "Firefox user.js did not disable DevTools policy as expected: "
                    f"profile_dir={profile_dir}, devtools.policy.disabled={devtools_policy_pref!r}",
                )

                devtools_result = verify_firefox_devtools_blocked(
                    env.web_socket_url,
                    profile_dir=profile_dir,
                    url=BILIBILI_URL,
                    timeout_seconds=45,
                )
                assert_true(
                    not devtools_result.devtools_opened,
                    "Firefox browser devtools should be blocked but devtools toolbox opened: "
                    f"attempts={devtools_result.attempts}, opened={devtools_result.opened_targets}, "
                    f"target_url={devtools_result.target_url}, evidence={devtools_result.evidence}",
                )

            assert_true(
                environment_page.environment_action_text(environment_name) == "打开",
                f"Firefox environment action text was not restored to open: {environment_name}",
            )

            environment_page.cleanup_environment_if_present(environment_name)
            environment_created = False
        finally:
            try:
                if environment_created and environment_name:
                    environment_page.cleanup_environment_if_present(environment_name)
            except Exception:
                pass
            try:
                environment_page.clear_search()
            except Exception:
                pass
            try:
                global_settings_page.restore_api_recovery_if_needed()
            except Exception as exc:
                cleanup_error = exc
            if cleanup_error:
                raise cleanup_error


if __name__ == "__main__":
    unittest.main()
