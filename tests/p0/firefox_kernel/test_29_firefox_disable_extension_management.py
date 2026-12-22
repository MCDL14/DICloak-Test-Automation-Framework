from __future__ import annotations

import unittest
from pathlib import Path

from core.assertions import assert_true
from core.cdp_driver import CDPDriver
from core.config import load_config
from core.firefox_kernel_verifier import (
    DEFAULT_FIREFOX_AMO_URL,
    verify_firefox_extension_management_and_install_blocked,
)
from core.logger import setup_logger
from core.test_names import cleanup_prefix, test_name
from pages.environment_page import EnvironmentPage
from pages.global_settings_page import GlobalSettingsPage
from pages.login_page import LoginPage


CASE_MODULE = "火狐内核"

FIREFOX_KERNEL_PREFIX = "158"
FIREFOX_SYSTEM_ACCESS_START_PARAM = "-remote-allow-system-access"
ADDONS_URL = "about:addons"
AMO_EXTENSION_URL = DEFAULT_FIREFOX_AMO_URL


class TestFirefoxDisableExtensionManagement(unittest.TestCase):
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

    def test_firefox_disable_extension_management_and_install(self) -> None:
        environment_name = test_name(self.config, "ff-disable-ext")
        env_prefix = cleanup_prefix(self.config, "ff-disable-ext")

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
            global_settings_page.ensure_disable_extension_management_enabled()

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
                result = verify_firefox_extension_management_and_install_blocked(
                    env.web_socket_url,
                    addons_url=ADDONS_URL,
                    amo_url=AMO_EXTENSION_URL,
                    timeout_seconds=85,
                )
                assert_true(
                    result.extensions_blocked,
                    "Firefox about:addons page was not blocked as expected: "
                    f"url={result.extensions_target_url}, evidence={result.extensions_evidence}",
                )
                assert_true(
                    result.install_button_clicked,
                    f"Firefox AMO 'Add to Firefox' button was not clicked: {result.evidence}",
                )
                assert_true(
                    result.install_error_visible,
                    "Firefox AMO extension install was not blocked after clicking 'Add to Firefox': "
                    f"url={result.webstore_target_url}, kernel_window_maximized={result.kernel_window_maximized}, "
                    f"status_after={result.extension_status_after_click}, evidence={result.evidence}",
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
            try:
                environment_page.open_list()
            except Exception:
                pass
            if cleanup_error:
                raise cleanup_error


if __name__ == "__main__":
    unittest.main()
