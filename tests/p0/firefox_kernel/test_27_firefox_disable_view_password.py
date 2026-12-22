from __future__ import annotations

import unittest
from pathlib import Path

from core.assertions import assert_true
from core.cdp_driver import CDPDriver
from core.config import load_config
from core.firefox_kernel_verifier import (
    DEFAULT_FIREFOX_BILIBILI_LOGIN_URL,
    verify_firefox_bilibili_password_eye_blocked,
    verify_firefox_password_manager_blocked,
)
from core.logger import setup_logger
from core.test_names import cleanup_prefix, test_name
from pages.environment_page import EnvironmentPage
from pages.global_settings_page import GlobalSettingsPage
from pages.login_page import LoginPage


CASE_MODULE = "火狐内核"

FIREFOX_KERNEL_PREFIX = "158"
FIREFOX_SYSTEM_ACCESS_START_PARAM = "-remote-allow-system-access"
BLOCKED_PASSWORD_MANAGER_URL = "about:logins"
BILIBILI_URL = DEFAULT_FIREFOX_BILIBILI_LOGIN_URL
BILIBILI_PASSWORD = "12345678"


class TestFirefoxDisableViewPassword(unittest.TestCase):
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

    def test_firefox_disable_view_password_blocks_password_manager(self) -> None:
        environment_name = test_name(self.config, "ff-disable-view-pwd")
        env_prefix = cleanup_prefix(self.config, "ff-disable-view-pwd")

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
            global_settings_page.ensure_disable_view_password_enabled()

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
                password_manager = verify_firefox_password_manager_blocked(
                    env.web_socket_url,
                    url=BLOCKED_PASSWORD_MANAGER_URL,
                    timeout_seconds=20,
                )
                assert_true(
                    password_manager.blocked,
                    "Firefox password manager page (about:logins) was not blocked as expected: "
                    f"url={BLOCKED_PASSWORD_MANAGER_URL}, target_url={password_manager.target_url}, "
                    f"title={password_manager.title}, error={password_manager.error_text}, "
                    f"evidence={password_manager.evidence}",
                )

                password_eye = verify_firefox_bilibili_password_eye_blocked(
                    env.web_socket_url,
                    password=BILIBILI_PASSWORD,
                    url=BILIBILI_URL,
                    timeout_seconds=45,
                )
                assert_true(
                    password_eye.password_value == BILIBILI_PASSWORD,
                    f"bilibili password input was not filled correctly in Firefox: {password_eye.evidence}",
                )
                assert_true(
                    bool(password_eye.eye_click_target),
                    f"bilibili password eye button was not clicked in Firefox: {password_eye.evidence}",
                )
                assert_true(
                    not password_eye.password_visible,
                    "bilibili password became visible after clicking eye button in Firefox: "
                    f"type={password_eye.password_input_type}, "
                    f"text_security={password_eye.password_text_security}, "
                    f"target_url={password_eye.target_url}, evidence={password_eye.evidence}",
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
