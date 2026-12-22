from __future__ import annotations

import unittest
from pathlib import Path

from core.assertions import assert_true
from core.cdp_driver import CDPDriver
from core.config import load_config
from core.firefox_kernel_verifier import verify_firefox_website_blocklist_rules
from core.local_http import LocalHttpProbe
from core.logger import setup_logger
from core.test_names import cleanup_prefix, test_name
from pages.environment_page import EnvironmentPage
from pages.global_settings_page import GlobalSettingsPage
from pages.login_page import LoginPage


CASE_MODULE = "火狐内核"

FIREFOX_KERNEL_PREFIX = "158"
BLOCKED_URLS = [
    "https://baidu.com",
    "https://chromewebstore.google.com",
]
EXPECTED_BLOCK_TEXT = "NS_ERROR_BLOCKED_BY_POLICY"


class TestFirefoxBlockSpecificWebsites(unittest.TestCase):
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

    def test_firefox_block_specific_websites_google_shortcut_and_baidu(self) -> None:
        environment_name = test_name(self.config, "ff-block-sites")
        env_prefix = cleanup_prefix(self.config, "ff-block-sites")

        environment_page = EnvironmentPage(cdp_driver=self.cdp, config=self.config)
        global_settings_page = GlobalSettingsPage(cdp_driver=self.cdp, config=self.config)
        global_settings_page.prepare_api_recovery(affected_blocks={"access_limit"})
        environment_created = False
        cleanup_error: Exception | None = None

        try:
            with LocalHttpProbe() as allowed_probe:
                global_settings_page.open()
                global_settings_page.validate_website_restriction_controls_without_saving(
                    test_url="https://baidu.com",
                    shortcut_name="Chrome 应用商店",
                )
                global_settings_page.configure_website_restriction_blocklist(
                    urls=["https://baidu.com"],
                    shortcut_name="Chrome 应用商店",
                )

                environment_page.prepare_clean_firefox_environment(
                    environment_name,
                    cleanup_prefix=env_prefix,
                )
                environment_created = True

                with environment_page.open_environment_via_ui(
                    environment_name,
                    kernel_family="firefox",
                    expected_version_prefix=FIREFOX_KERNEL_PREFIX,
                ) as env:
                    result = verify_firefox_website_blocklist_rules(
                        env.web_socket_url,
                        blocked_urls=BLOCKED_URLS,
                        allowed_url=allowed_probe.url,
                        expected_block_text=EXPECTED_BLOCK_TEXT,
                        timeout_seconds=60,
                    )
                    for check in result.checks[: len(BLOCKED_URLS)]:
                        assert_true(
                            check.blocked,
                            "url was not blocked as expected in Firefox: "
                            f"requested_url={check.requested_url}, target_url={check.target_url}, "
                            f"title={check.title}, error={check.error_text}, evidence={check.evidence[:1000]}",
                        )
                    allowed_check = result.checks[-1]
                    assert_true(
                        allowed_check.loaded and not allowed_check.blocked,
                        "allowed url was not loaded as expected under Firefox blocklist: "
                        f"requested_url={allowed_check.requested_url}, target_url={allowed_check.target_url}, "
                        f"title={allowed_check.title}, error={allowed_check.error_text}, "
                        f"evidence={allowed_check.evidence[:1000]}",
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
