from __future__ import annotations

import unittest
from pathlib import Path

from core.assertions import assert_equal, assert_true
from core.cdp_driver import CDPDriver
from core.config import load_config
from core.firefox_kernel_verifier import assert_firefox_site_after_cache_clear
from core.local_auth_lab.credentials import (
    ensure_local_auth_lab_users,
    local_auth_lab_login_credentials_by_site,
)
from core.local_open_api import LocalOpenApiClient
from core.logger import setup_logger
from pages.environment_page import EnvironmentPage
from pages.global_settings_page import GlobalSettingsPage
from pages.local_auth_lab_page import LocalAuthLabPage
from pages.login_page import LoginPage
from pages.personal_settings_page import PersonalSettingsPage


CASE_MODULE = "火狐内核"
ENVIRONMENT_NAME = '自动化-火狐全局单向同步-禁止当前账号'
WHITELIST_GROUP = '超管组'
EXPECT_CLOUD_SYNC = False
RUN_ID_PREFIX = 'ff-glb-ow-forbid'
ALL_SITE_IDS = ["cookie", "localstorage", "indexeddb"]
ALL_SYNC_ITEMS = ["Cookie", "Local Storage", "IndexedDB"]
FIREFOX_KERNEL_LABEL = "Firefox 158"
FIREFOX_KERNEL_MAJOR = "158"
LOGGED_IN_STATUS = "已登录"


class TestFirefoxGlobalOneWaySyncForbid(unittest.TestCase):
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

    def test_firefox_global_one_way_sync_disallows_current_account_data_upload(self) -> None:
        creds = local_auth_lab_login_credentials_by_site(self.config, ALL_SITE_IDS)
        ensure_local_auth_lab_users(self.config, creds)

        local_api = LocalOpenApiClient(cdp_driver=self.cdp, config=self.config)
        environment_page = EnvironmentPage(cdp_driver=self.cdp, config=self.config)
        global_settings_page = GlobalSettingsPage(cdp_driver=self.cdp, config=self.config)
        personal_settings_page = PersonalSettingsPage(cdp_driver=self.cdp, config=self.config)
        global_settings_page.prepare_api_recovery(
            affected_blocks={"data_sync_config", "env_data_sync"},
            bitmask_blocks={"data_sync_config"},
        )

        try:
            local_api.resolve_api_key()
            global_settings_page.open(force_reentry=True)
            configured_state = global_settings_page.configure_data_sync_one_way(ALL_SYNC_ITEMS, [WHITELIST_GROUP])
            assert_true(bool(configured_state.get("cookie")), "全局设置数据同步 Cookie 未保持勾选")
            assert_true(bool(configured_state.get("local_storage")), "全局设置数据同步 Local Storage 未保持勾选")
            assert_true(bool(configured_state.get("indexeddb")), "全局设置数据同步 IndexedDB 未保持勾选")
            assert_true(bool(configured_state.get("one_way_enabled")), "全局设置单向同步开关未保持开启")
            actual_whitelist = sorted(str(item) for item in configured_state.get("whitelist_groups", []))
            assert_equal(
                actual_whitelist,
                [WHITELIST_GROUP],
                f"全局设置单向同步白名单不正确: actual={actual_whitelist}",
            )

            profile_id = environment_page.prepare_clean_firefox_environment(ENVIRONMENT_NAME)

            with environment_page.open_environment_via_local_api(
                ENVIRONMENT_NAME,
                profile_id=profile_id,
                local_api=local_api,
                expected_browser_family="firefox",
                expected_version_prefix=FIREFOX_KERNEL_MAJOR,
            ) as env:
                first = LocalAuthLabPage(env.driver, self.config).visit_sites(
                    ALL_SITE_IDS,
                    login_credentials=creds,
                    run_id_prefix=RUN_ID_PREFIX,
                )
            for sid, (user, _) in creds.items():
                assert_equal(first[sid], (LOGGED_IN_STATUS, user), f"首次登录 {sid} 状态不符: {first}")

            personal_settings_page.delete_numeric_environment_cache_dirs_and_verify()

            with environment_page.open_environment_via_local_api(
                ENVIRONMENT_NAME,
                profile_id=profile_id,
                local_api=local_api,
                expected_browser_family="firefox",
                expected_version_prefix=FIREFOX_KERNEL_MAJOR,
            ) as env:
                second = LocalAuthLabPage(env.driver, self.config).visit_sites(ALL_SITE_IDS)
            for sid, (user, _) in creds.items():
                assert_firefox_site_after_cache_clear(
                    second,
                    site_id=sid,
                    expected_account=user,
                    cloud_sync_expected=EXPECT_CLOUD_SYNC,
                    context='全局单向同步禁止上传',
                )

            environment_page.delete_environment_and_assert_absent(ENVIRONMENT_NAME)
        finally:
            try:
                environment_page.cleanup_environment_if_present(ENVIRONMENT_NAME)
            except Exception:
                pass
            try:
                global_settings_page.restore_api_recovery_if_needed()
            finally:
                try:
                    environment_page.clear_search()
                except Exception:
                    pass


if __name__ == "__main__":
    unittest.main()
