from __future__ import annotations

import sys
import unittest
from pathlib import Path

from core.assertions import assert_equal, assert_true
from core.cdp_driver import CDPDriver
from core.config import load_config, timeout_seconds
from core.kernel_cache import (
    kernel_browsers_dir_candidates,
    resolve_kernel_browsers_dir,
    wait_for_kernel_executable_dir,
)
from core.local_open_api import LocalOpenApiClient
from core.logger import setup_logger
from core.test_names import cleanup_prefix, test_name
from pages.environment_page import EnvironmentPage
from pages.login_page import LoginPage
from pages.personal_settings_page import PersonalSettingsPage


CASE_MODULE = "火狐内核"
FIREFOX_KERNEL_LABEL = "Firefox 158"
FIREFOX_KERNEL_MAJOR = "158"


class TestDownloadFirefoxKernel(unittest.TestCase):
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

    def test_download_firefox_kernel_and_verify_environment(self) -> None:
        environment_name = test_name(self.config, "download-firefox")
        environment_cleanup_prefix = cleanup_prefix(self.config, "download-firefox")
        kernel_download_timeout = timeout_seconds(self.config, "kernel_download_seconds", 300)
        executable_name = "ginsfox.exe" if sys.platform.startswith("win") else "ginsfox"

        local_api = LocalOpenApiClient(cdp_driver=self.cdp, config=self.config)
        personal_settings = PersonalSettingsPage(cdp_driver=self.cdp, config=self.config)
        environment_page = EnvironmentPage(cdp_driver=self.cdp, config=self.config)
        created = False

        try:
            local_api.resolve_api_key()
            personal_settings.open_from_avatar()
            personal_settings.open_basic_settings()
            cache_dir = personal_settings.environment_cache_dir()
            cache_candidates = kernel_browsers_dir_candidates(cache_dir, subdir_name="browsers/firefox")

            removed_versions = personal_settings.delete_downloaded_kernels(
                FIREFOX_KERNEL_MAJOR,
                kernel_family="firefox",
            )
            for version in removed_versions:
                for candidate in cache_candidates:
                    assert_true(
                        not (candidate / version).exists(),
                        f"已删除的火狐内核缓存目录仍存在: {candidate / version}",
                    )

            downloaded_version = personal_settings.download_latest_kernel(
                FIREFOX_KERNEL_MAJOR,
                kernel_family="firefox",
            )
            personal_settings.wait_kernel_download_completed(
                FIREFOX_KERNEL_MAJOR,
                downloaded_version,
                timeout_seconds=kernel_download_timeout,
                kernel_family="firefox",
            )
            browsers_dir = resolve_kernel_browsers_dir(
                cache_dir,
                subdir_name="browsers/firefox",
                version=downloaded_version,
            )
            version_dir = wait_for_kernel_executable_dir(
                browsers_dir,
                FIREFOX_KERNEL_MAJOR,
                executable_name=executable_name,
                timeout_seconds=kernel_download_timeout,
                version=downloaded_version,
            )
            assert_equal(
                version_dir.name,
                downloaded_version,
                f"下载的火狐内核缓存目录版本不匹配: expected={downloaded_version}, actual={version_dir.name}",
            )

            environment_page.cleanup_environments_by_prefix(environment_cleanup_prefix)
            environment_page.create_environment_with_kernel(environment_name, FIREFOX_KERNEL_LABEL)
            created = True

            with environment_page.open_environment_via_local_api(
                environment_name,
                local_api=local_api,
                expected_browser_family="firefox",
                expected_version_prefix=FIREFOX_KERNEL_MAJOR,
            ):
                pass

            environment_page.delete_environment_from_current_list(environment_name)
            created = False
            environment_page.wait_environment_absent_in_current_list(environment_name)
        finally:
            if created:
                try:
                    environment_page.cleanup_environment_if_present(environment_name)
                except Exception:
                    pass
            try:
                environment_page.clear_search()
            except Exception:
                pass


if __name__ == "__main__":
    unittest.main()
