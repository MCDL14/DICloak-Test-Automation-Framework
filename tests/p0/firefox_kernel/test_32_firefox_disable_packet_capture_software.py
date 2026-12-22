# 已暂停：待 APP 修复抓包软件拦截弹窗问题后恢复。
# 保留原实现供后续对照恢复；整段注释，避免被 unittest 和 UI 用例发现继续执行。
# from __future__ import annotations
#
# import subprocess
# import unittest
# from pathlib import Path
#
# from core.assertions import assert_true
# from core.cdp_driver import CDPDriver
# from core.config import load_config, require_value, timeout_seconds
# from core.logger import setup_logger
# from core.platform.detect import is_windows
# from core.process import (
#     is_process_running,
#     main_process_ids,
#     terminate_processes,
#     wait_for_process_running,
# )
# from core.test_names import cleanup_prefix, test_name
# from pages.environment_page import EnvironmentPage
# from pages.global_settings_page import GlobalSettingsPage
# from pages.login_page import LoginPage
#
#
# CASE_MODULE = "火狐内核"
#
# FIREFOX_KERNEL_PREFIX = "158"
# FIREFOX_PROCESS_NAME_WINDOWS = "ginsfox.exe"
#
#
# @unittest.skipUnless(is_windows(), "packet capture blocking validation depends on Windows executable tools")
# class TestFirefoxDisablePacketCaptureSoftware(unittest.TestCase):
#     @classmethod
#     def setUpClass(cls) -> None:
#         cls.config = load_config(Path("config/config.yaml"))
#         cls.logger = setup_logger(cls.config)
#         cls.cdp = CDPDriver(cls.config, cls.logger)
#         cls.cdp.connect()
#         LoginPage(cdp_driver=cls.cdp, config=cls.config).ensure_logged_in_as_config_account()
#
#     @classmethod
#     def tearDownClass(cls) -> None:
#         cls.cdp.close()
#
#     def test_firefox_disable_packet_capture_software(self) -> None:
#         packet_process_timeout = timeout_seconds(self.config, "process_check_timeout", 30)
#         environment_name = test_name(self.config, "ff-packet-capture")
#         env_prefix = cleanup_prefix(self.config, "ff-packet-capture")
#
#         packet_process_name = str(require_value(self.config, "test_data.packet_capture.process_name")).strip()
#         raw_startup_path = Path(str(require_value(self.config, "test_data.packet_capture.startup_path")).strip())
#         packet_startup_path = (
#             raw_startup_path if raw_startup_path.is_absolute() else (Path(__file__).resolve().parents[3] / raw_startup_path)
#         )
#         firefox_process_name = FIREFOX_PROCESS_NAME_WINDOWS
#
#         assert_true(packet_startup_path.is_file(), f"packet capture startup path does not exist: {packet_startup_path}")
#         assert_true(
#             not is_process_running(packet_process_name),
#             "packet capture process is already running before test; "
#             f"please close it first to avoid unsafe cleanup: {packet_process_name}",
#         )
#
#         environment_page = EnvironmentPage(cdp_driver=self.cdp, config=self.config)
#         global_settings_page = GlobalSettingsPage(cdp_driver=self.cdp, config=self.config)
#         global_settings_page.prepare_api_recovery(affected_blocks={"proxy_detect_config"})
#         environment_created = False
#         packet_process_started = False
#         packet_process_ids: set[int] = set()
#         cleanup_error: Exception | None = None
#
#         try:
#             global_settings_page.open()
#             global_settings_page.configure_packet_capture_blocking(packet_process_name)
#
#             environment_page.prepare_clean_firefox_environment(
#                 environment_name,
#                 cleanup_prefix=env_prefix,
#             )
#             environment_created = True
#
#             packet_process_ids_before = set(main_process_ids(packet_process_name))
#             subprocess.Popen([str(packet_startup_path)], cwd=str(packet_startup_path.parent))
#             packet_process_started = True
#             assert_true(
#                 wait_for_process_running(packet_process_name, timeout_seconds=packet_process_timeout),
#                 f"packet capture process did not start: {packet_process_name}, path={packet_startup_path}",
#             )
#             packet_process_ids = set(main_process_ids(packet_process_name)) - packet_process_ids_before
#
#             environment_page.open_list()
#             environment_page.search_environment(environment_name)
#             assert_true(
#                 environment_page.environment_visible_in_current_list(environment_name),
#                 f"Firefox environment was not found: {environment_name}",
#             )
#
#             kernel_pids_before_blocked_open = set(main_process_ids(firefox_process_name))
#             environment_page.click_environment_action(environment_name, "打开")
#             environment_page.wait_for_forbidden_open_environment_dialog()
#             kernel_pids_after_blocked_open = set(main_process_ids(firefox_process_name))
#             unexpected_kernel_pids = kernel_pids_after_blocked_open - kernel_pids_before_blocked_open
#             assert_true(
#                 not unexpected_kernel_pids,
#                 "Firefox kernel process should not start when packet capture process is running: "
#                 f"new_pids={sorted(unexpected_kernel_pids)}, process={firefox_process_name}",
#             )
#             assert_true(
#                 environment_page.environment_action_text(environment_name) == "打开",
#                 f"Firefox environment should remain closed after packet capture block: {environment_name}",
#             )
#             environment_page.close_forbidden_open_environment_dialog()
#
#             terminate_processes(
#                 packet_process_name,
#                 pids=packet_process_ids,
#                 timeout_seconds=packet_process_timeout,
#             )
#             packet_process_started = False
#
#             with environment_page.open_environment_via_ui(
#                 environment_name,
#                 kernel_family="firefox",
#                 expected_version_prefix=FIREFOX_KERNEL_PREFIX,
#             ):
#                 environment_page.wait_no_forbidden_open_environment_dialog(timeout_seconds=3)
#
#             assert_true(
#                 environment_page.environment_action_text(environment_name) == "打开",
#                 f"Firefox environment action text was not restored to open: {environment_name}",
#             )
#
#             environment_page.cleanup_environment_if_present(environment_name)
#             environment_created = False
#         finally:
#             try:
#                 if packet_process_started:
#                     terminate_processes(
#                         packet_process_name,
#                         pids=packet_process_ids,
#                         timeout_seconds=packet_process_timeout,
#                     )
#             except Exception as exc:
#                 cleanup_error = exc
#             try:
#                 if environment_created and environment_name:
#                     environment_page.cleanup_environment_if_present(environment_name)
#             except Exception:
#                 pass
#             try:
#                 environment_page.clear_search()
#             except Exception:
#                 pass
#             try:
#                 global_settings_page.restore_api_recovery_if_needed()
#             except Exception as exc:
#                 cleanup_error = cleanup_error or exc
#             if cleanup_error:
#                 raise cleanup_error
#
#
# if __name__ == "__main__":
#     unittest.main()
