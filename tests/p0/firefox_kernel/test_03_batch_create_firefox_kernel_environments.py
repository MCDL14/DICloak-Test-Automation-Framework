from __future__ import annotations

import sys
import unittest
from pathlib import Path

from core.assertions import assert_equal, assert_true
from core.cdp_driver import CDPDriver
from core.config import load_config, timeout_seconds
from core.firefox_bidi_session import resolve_firefox_runtime
from core.logger import setup_logger
from core.process import wait_for_pid_running, wait_for_pid_stopped
from core.test_names import cleanup_prefix, test_prefix
from pages.environment_page import EnvironmentPage
from pages.login_page import LoginPage


CASE_MODULE = "火狐内核"
FIREFOX_KERNEL_LABEL = "Firefox 158"
FIREFOX_KERNEL_PREFIX = "158"
DEFAULT_BATCH_COUNT = 3


class TestBatchCreateFirefoxKernelEnvironments(unittest.TestCase):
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

    def test_batch_create_open_verify_close_delete_firefox_kernel_environments(self) -> None:
        data = self.config.get("test_data", {}).get("environment_batch_create_firefox_kernel", {})
        name_prefix = test_prefix(self.config, "batch-create-firefox")
        name_cleanup_prefix = cleanup_prefix(self.config, "batch-create-firefox")
        create_count = int(data.get("create_count", DEFAULT_BATCH_COUNT)) if isinstance(data, dict) else DEFAULT_BATCH_COUNT
        environment_open_timeout = timeout_seconds(self.config, "environment_open_seconds", 90)
        environment_close_timeout = timeout_seconds(self.config, "environment_close_seconds", 90)
        kernel_process_timeout = timeout_seconds(self.config, "kernel_process_seconds", 90)
        kernel_cdp_timeout = timeout_seconds(self.config, "kernel_cdp_seconds", 30)
        kernel_cdp_probe_timeout = timeout_seconds(self.config, "kernel_cdp_probe_seconds", 3)
        firefox_process_name = "ginsfox.exe" if sys.platform.startswith("win") else "ginsfox"

        environment_page = EnvironmentPage(cdp_driver=self.cdp, config=self.config)
        created_names: list[str] = []
        kernel_pids: list[int] = []
        environments_opened = False

        try:
            environment_page.cleanup_environments_by_prefix(
                name_cleanup_prefix,
                close_timeout_seconds=environment_close_timeout,
            )

            environment_page.batch_create_environments_with_kernel(name_prefix, create_count, FIREFOX_KERNEL_LABEL)
            environment_page.search_environment_without_assert(name_prefix)
            created_names = environment_page.wait_environment_count_by_prefix_in_current_list(
                name_prefix,
                create_count,
            )
            assert_equal(
                len(created_names),
                create_count,
                f"batch created Firefox kernel environment count is incorrect: names={created_names}",
            )

            environment_page.select_environments(created_names)
            kernel_pids = environment_page.open_selected_environments_and_capture_pids(
                expected_count=create_count,
                timeout_seconds=environment_open_timeout,
                process_name=firefox_process_name,
            )
            assert_equal(
                len(kernel_pids),
                create_count,
                f"open_env pid count is incorrect: pids={kernel_pids}",
            )
            for pid in kernel_pids:
                assert_true(
                    wait_for_pid_running(pid, timeout_seconds=kernel_process_timeout),
                    f"Firefox kernel process did not start: pid={pid}",
                )
            environment_page.wait_environments_action_text(
                created_names,
                "关闭",
                timeout_seconds=environment_open_timeout,
            )
            environments_opened = True
            for name in created_names:
                assert_equal(
                    environment_page.environment_action_text(name),
                    "关闭",
                    f"environment was not opened successfully: {name}",
                )

            for name, pid in zip(created_names, kernel_pids):
                firefox_runtime = resolve_firefox_runtime(
                    name,
                    pid,
                    timeout_seconds=kernel_cdp_timeout,
                    probe_timeout_seconds=kernel_cdp_probe_timeout,
                )
                assert_true(
                    firefox_runtime.debug_port > 0,
                    f"Firefox remote debugging port was not opened: name={name}, runtime={firefox_runtime}",
                )
                assert_equal(
                    firefox_runtime.browser_name.lower(),
                    "firefox",
                    f"Firefox remote debugging browserName mismatch: name={name}, actual={firefox_runtime.browser_name}",
                )
                assert_true(
                    firefox_runtime.browser_version.startswith(FIREFOX_KERNEL_PREFIX),
                    f"Firefox kernel version should start with {FIREFOX_KERNEL_PREFIX}: name={name}, actual={firefox_runtime.browser_version}",
                )

            environment_page.select_environments(created_names)
            environment_page.click_batch_action("关闭环境")
            environment_page.confirm_secondary_dialog_if_present()
            for pid in kernel_pids:
                assert_true(
                    wait_for_pid_stopped(pid, timeout_seconds=kernel_process_timeout),
                    f"Firefox kernel process did not stop: pid={pid}",
                )
            environment_page.wait_environments_action_text(
                created_names,
                "打开",
                timeout_seconds=environment_close_timeout,
            )
            environments_opened = False
            for name in created_names:
                assert_equal(
                    environment_page.environment_action_text(name),
                    "打开",
                    f"environment was not closed successfully: {name}",
                )

            environment_page.delete_environments_by_prefix_from_current_list(name_prefix)
            environment_page.search_environment_without_assert(name_prefix)
            assert_true(
                not environment_page.environment_names_by_prefix_in_current_list(name_prefix),
                f"batch created Firefox kernel environments were not deleted: prefix={name_prefix}",
            )
            created_names = []
        finally:
            try:
                if environments_opened and created_names:
                    environment_page.close_environments_if_open(
                        created_names,
                        timeout_seconds=environment_close_timeout,
                        kernel_pids=kernel_pids,
                        kernel_process_timeout=kernel_process_timeout,
                    )
            except Exception:
                pass
            try:
                if created_names:
                    environment_page.clear_selected_environments()
                    environment_page.cleanup_environments_by_prefix(
                        name_prefix,
                        close_timeout_seconds=environment_close_timeout,
                    )
            except Exception:
                pass
            try:
                environment_page.clear_selected_environments()
            except Exception:
                pass
            try:
                environment_page.clear_search()
            except Exception:
                pass


if __name__ == "__main__":
    unittest.main()
