from __future__ import annotations

import unittest
from pathlib import Path

from core.assertions import assert_equal, assert_true
from core.cdp_driver import CDPDriver
from core.config import load_config, timeout_seconds
from core.logger import setup_logger
from core.test_names import cleanup_prefix, test_name
from pages.environment_page import EnvironmentPage
from pages.login_page import LoginPage


CASE_MODULE = "火狐内核"
FIREFOX_KERNEL_LABEL = "Firefox 158"
FIREFOX_KERNEL_PREFIX = "158"


class TestCreateFirefoxKernelEnvironment(unittest.TestCase):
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

    def test_create_open_verify_close_delete_firefox_kernel_environment(self) -> None:
        environment_name = test_name(self.config, "create-firefox")
        environment_cleanup_prefix = cleanup_prefix(self.config, "create-firefox")
        environment_close_timeout = timeout_seconds(self.config, "environment_close_seconds", 90)

        environment_page = EnvironmentPage(cdp_driver=self.cdp, config=self.config)
        environment_created = False

        try:
            environment_page.cleanup_environments_by_prefix(
                environment_cleanup_prefix,
                close_timeout_seconds=environment_close_timeout,
            )

            environment_page.create_environment_with_kernel(environment_name, FIREFOX_KERNEL_LABEL)
            environment_created = True
            environment_page.wait_environment_visible_in_current_list(environment_name)
            assert_equal(
                environment_page.environment_action_text(environment_name),
                "打开",
                f"created Firefox kernel environment is not ready to open: {environment_name}",
            )

            with environment_page.open_environment_via_ui(
                environment_name,
                kernel_family="firefox",
                expected_version_prefix=FIREFOX_KERNEL_PREFIX,
            ):
                pass

            assert_equal(
                environment_page.environment_action_text(environment_name),
                "打开",
                f"Firefox environment action text was not restored to open: {environment_name}",
            )

            environment_page.delete_environment_from_current_list(environment_name)
            environment_created = False
            environment_page.search_environment_without_assert(environment_name)
            assert_true(
                not environment_page.environment_visible_in_current_list(environment_name),
                f"environment was not deleted: {environment_name}",
            )
        finally:
            try:
                if environment_created:
                    environment_page.cleanup_environment_if_present(
                        environment_name,
                        close_timeout_seconds=environment_close_timeout,
                    )
            except Exception:
                pass
            try:
                environment_page.clear_search()
            except Exception:
                pass


if __name__ == "__main__":
    unittest.main()
