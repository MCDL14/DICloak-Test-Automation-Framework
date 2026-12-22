from __future__ import annotations

import time
import unittest
from pathlib import Path

from core.assertions import assert_equal, assert_true
from core.cdp_driver import CDPDriver
from core.config import load_config
from core.firefox_kernel_verifier import assert_firefox_site_after_cache_clear
from core.local_auth_lab.credentials import (
    ensure_local_auth_lab_users,
    local_auth_lab_login_credentials,
)
from core.local_open_api import LocalOpenApiClient
from core.logger import setup_logger
from pages.environment_page import EnvironmentPage
from pages.global_settings_page import GlobalSettingsPage
from pages.local_auth_lab_page import LocalAuthLabPage
from pages.login_page import LoginPage
from pages.personal_settings_page import PersonalSettingsPage


CASE_MODULE = "火狐内核"
ENVIRONMENT_NAME = '火狐Local Storage校验'
SITE_ID = 'localstorage'
SYNC_LABEL = 'Local Storage'
FIREFOX_KERNEL_MAJOR = "158"
LOGGED_IN_STATUS = "已登录"


class TestFirefoxLocalStorageDataValidation(unittest.TestCase):
    REQUIRED_RUNTIME_SERVICES = {"local_auth_lab"}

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

    def test_firefox_local_storage_data_survives_close_reopen_and_local_cache_deletion(self) -> None:
        creds = {SITE_ID: local_auth_lab_login_credentials(self.config, SITE_ID)}
        ensure_local_auth_lab_users(self.config, creds)
        local_api = LocalOpenApiClient(cdp_driver=self.cdp, config=self.config)
        environment_page = EnvironmentPage(cdp_driver=self.cdp, config=self.config)
        global_settings_page = GlobalSettingsPage(cdp_driver=self.cdp, config=self.config)
        personal_settings_page = PersonalSettingsPage(cdp_driver=self.cdp, config=self.config)
        global_settings_page.prepare_api_recovery(
            affected_blocks={"data_sync_config"},
            bitmask_blocks={"data_sync_config"},
        )

        try:
            local_api.resolve_api_key()
            global_settings_page.open(force_reentry=True)
            global_settings_page.ensure_local_storage_data_sync_enabled()
            assert_true(
                global_settings_page.local_storage_data_sync_enabled(),
                f"数据设置 → 数据同步中的 {SYNC_LABEL} 未保持勾选状态",
            )

            profile_id = environment_page.resolve_environment_id(ENVIRONMENT_NAME)
            environment_page.close_environment_if_open(ENVIRONMENT_NAME)

            with environment_page.open_environment_via_local_api(
                ENVIRONMENT_NAME,
                profile_id=profile_id,
                local_api=local_api,
                expected_browser_family="firefox",
                expected_version_prefix=FIREFOX_KERNEL_MAJOR,
            ) as env:
                first = LocalAuthLabPage(env.driver, self.config).visit_sites(
                    [SITE_ID],
                    login_credentials=creds,
                    ensure_only_if_logged_out=True,
                    run_id_prefix="ff-preset-localstorage",
                )
            assert_equal(
                first[SITE_ID][0],
                LOGGED_IN_STATUS,
                f"首次打开预置火狐环境未登录: {ENVIRONMENT_NAME}, actual={first}",
            )

            time.sleep(3)

            with environment_page.open_environment_via_local_api(
                ENVIRONMENT_NAME,
                profile_id=profile_id,
                local_api=local_api,
                expected_browser_family="firefox",
                expected_version_prefix=FIREFOX_KERNEL_MAJOR,
            ) as env:
                second = LocalAuthLabPage(env.driver, self.config).visit_sites([SITE_ID])
            assert_equal(
                second[SITE_ID][0],
                LOGGED_IN_STATUS,
                f"二次打开预置火狐环境未登录: {ENVIRONMENT_NAME}, actual={second}",
            )

            personal_settings_page.delete_numeric_environment_cache_dirs_and_verify()

            with environment_page.open_environment_via_local_api(
                ENVIRONMENT_NAME,
                profile_id=profile_id,
                local_api=local_api,
                expected_browser_family="firefox",
                expected_version_prefix=FIREFOX_KERNEL_MAJOR,
            ) as env:
                third = LocalAuthLabPage(env.driver, self.config).visit_sites([SITE_ID])
            assert_firefox_site_after_cache_clear(
                third,
                site_id=SITE_ID,
                expected_account=None,
                cloud_sync_expected=True,
                context=f"删本地缓存后预置火狐环境({ENVIRONMENT_NAME})",
            )
        finally:
            try:
                global_settings_page.restore_api_recovery_if_needed()
            finally:
                try:
                    environment_page.clear_search()
                except Exception:
                    pass


if __name__ == "__main__":
    unittest.main()
