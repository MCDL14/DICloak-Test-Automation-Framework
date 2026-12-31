from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from core.app_config import resolve_app_config
from core.config import timeout_seconds as config_timeout_seconds
from core.process import main_process_ids, wait_for_new_main_process_ids
from pages.base_page import BasePage


class _CreateEnvironmentSubmitNotStarted(RuntimeError):
    pass


class EnvironmentPage(BasePage):
    locator_file = "environment_locators.yaml"
    COLUMN_SETTINGS_DIALOG_TITLES = ("列表字段", "列表字段设置")
    MORE_FINGERPRINT_LABELS = ("指纹设置", "更多指纹")
    CREATE_ENVIRONMENT_DEFAULT_GROUP = "未分组"
    CREATE_ENVIRONMENT_DRAWER_REOPEN_RETRIES = 2
    CREATE_ENVIRONMENT_DEFAULT_GROUP_SECONDS = 20
    CREATE_ENVIRONMENT_SUBMIT_STATE_SECONDS = 3
    CREATE_ENVIRONMENT_SECOND_SUBMIT_DELAY_SECONDS = 2
    ENVIRONMENT_LIST_LOADING_SECONDS = 20
    ENVIRONMENT_LIST_LOADING_REFRESH_RETRIES = 2
    CREATE_ENVIRONMENT_ONE_WAY_SYNC_TEXT = "防止成员覆盖云端数据，导致环境内账号退出登录"
    CREATE_ENVIRONMENT_ONE_WAY_SYNC_WHITELIST_LABEL = "白名单"
    CLEAR_LOCAL_CACHE_SYNC_CLOUD_TEXT = "清除后，再同步云端数据"
    CREATE_ENVIRONMENT_DATA_SYNC_OPTIONS = (
        "Cookie",
        "账号密码",
        "标签",
        "Local Storage",
        "IndexedDB",
        "扩展数据",
    )
    _ENVIRONMENT_HEADER_ALIASES = {
        "环境序号": ("环境序号", "序号"),
        "环境名称": ("环境名称", "名称"),
        "环境分组": ("环境分组", "分组"),
        "环境状态": ("环境状态", "状态"),
        "备注": ("备注",),
        "标签": ("标签",),
        "操作": ("操作",),
    }

    def recover_to_module_home(self) -> None:
        # Module recovery owns only Environment Management state. The global
        # recovery layer handles blocking overlays before this method is called.
        self.open_list()
        self.clear_search()
        self.clear_selected_environments()
        self.dismiss_blocking_overlays()

    def create_environment_button_state(self) -> dict[str, bool]:
        value = self.cdp.evaluate(self._create_environment_button_state_script())
        if not isinstance(value, dict):
            return {"visible": False, "enabled": False}
        return {
            "visible": bool(value.get("visible")),
            "enabled": bool(value.get("enabled")),
        }

    def open_create_environment_drawer(self) -> None:
        self.cdp.click_element_by_script(self._visible_locator_script("create_button"))
        self._wait_create_environment_default_group_selected(
            timeout_seconds=self.CREATE_ENVIRONMENT_DEFAULT_GROUP_SECONDS
        )

    def create_environment_drawer_visible(self) -> bool:
        return self._create_environment_drawer_visible()

    def fill_create_environment_name(self, name: str) -> None:
        self.fill("environment_name_input", name)

    def create_environment_name_value(self) -> str:
        return self._active_environment_name_input_value()

    def select_create_environment_proxy_mode(self, mode: str) -> None:
        if self._active_drawer_form_radio_button_selected("代理设置", mode):
            return
        self.cdp.click_element_by_script(
            self._active_drawer_form_radio_button_script("代理设置", mode)
        )
        self._wait_active_drawer_form_radio_button_selected("代理设置", mode)

    def create_environment_proxy_controls_state(self) -> dict[str, bool]:
        return {
            "quick_input_visible": self._active_drawer_input_visible_by_placeholder("选填"),
            "parse_button_visible": self._active_drawer_form_button_visible("快捷输入", "解析"),
        }

    def parse_create_environment_proxy(self, proxy_address: str) -> None:
        expected_ip, expected_port = self._proxy_host_port_from_quick_input(proxy_address)
        self.cdp.fill_element_by_script(
            self._active_drawer_input_by_placeholder_script("选填"),
            proxy_address,
        )
        self.cdp.click_element_by_script(
            self._active_drawer_form_button_script("快捷输入", "解析")
        )
        self._wait_create_environment_proxy_values(expected_ip, expected_port)

    def create_environment_proxy_values(self) -> tuple[str, str]:
        return (
            self._active_drawer_input_value_by_placeholder("代理主机"),
            self._active_drawer_input_value_by_placeholder("代理端口"),
        )

    def create_environment_existing_proxy_select_visible(self) -> bool:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            if self._active_drawer_select_visible_by_placeholder_text("请选择已有代理"):
                return True
            time.sleep(0.2)
        return False

    def select_first_create_environment_existing_proxy(self, search_text: str) -> str:
        input_script = self._active_drawer_select_search_input_by_placeholder_text_script(
            "请选择已有代理"
        )
        control_id = self._select_search_input_control_id(input_script)
        self.cdp.click_element_by_script(input_script)
        self.cdp.fill_element_by_script(input_script, search_text)
        self._wait_first_visible_enabled_select_dropdown_item()
        self.cdp.click_element_by_script(
            self._first_visible_enabled_select_dropdown_item_script()
        )
        self._wait_select_dropdown_closed()
        return self._wait_create_environment_existing_proxy_selected_text(control_id)

    def submit_create_environment(self, context: str) -> None:
        self._submit_active_create_environment_drawer(context)
        self._wait_for_environment_list_not_loading_with_refresh_retry()

    def open_list(self) -> None:
        with self.phase_timing("environment.open_list"):
            last_error: Exception | None = None
            for _ in range(5):
                self.dismiss_blocking_overlays()
                try:
                    self.cdp.click_element_by_script(self._environment_management_menu_item_script(), timeout=3000)
                except Exception as exc:
                    last_error = exc
                    try:
                        self._click_menu_item_by_text("环境管理")
                    except Exception:
                        pass
                    try:
                        self._click_known_left_menu_position("环境管理")
                    except Exception:
                        pass
                try:
                    self._wait_for_environment_list(timeout_seconds=5)
                    self._wait_for_environment_list_not_loading_with_refresh_retry()
                    self.clear_selected_environments()
                    return
                except Exception as exc:
                    last_error = exc
                    time.sleep(0.5)
            raise TimeoutError(f"environment list did not appear after menu retry: {last_error}")

    def create_environment(self, name: str) -> None:
        def open_drawer() -> None:
            self.cdp.click_element_by_script(self._visible_locator_script("create_button"))

        def populate_drawer() -> None:
            self.fill("environment_name_input", name)

        self._run_create_environment_drawer_flow(open_drawer, populate_drawer, context=f"create environment: {name}")

    def create_environment_with_custom_data_sync(
        self,
        name: str,
        sync_items: list[str],
        *,
        kernel_label: str | None = None,
    ) -> list[str]:
        expected_items = self._unique_non_empty(sync_items)

        def open_drawer() -> None:
            self.cdp.click_element_by_script(self._visible_locator_script("create_button"))

        def populate_drawer() -> list[str]:
            self.fill("environment_name_input", name)
            if kernel_label:
                self._expand_create_environment_fingerprint_settings()
                self._expand_more_fingerprint_settings()
                self._select_create_environment_kernel(kernel_label)
            self._expand_create_environment_advanced_settings()
            self._select_create_environment_data_sync_mode("自定义")
            self._set_create_environment_data_sync_options(expected_items)
            return self.create_environment_selected_data_sync_options()

        return self._run_create_environment_drawer_flow(
            open_drawer,
            populate_drawer,
            context=f"create environment with custom data sync: {name}",
        )

    def create_environment_with_custom_data_sync_disabled(
        self,
        name: str,
        disabled_sync_items: list[str],
        *,
        kernel_label: str | None = None,
    ) -> list[str]:
        disabled_items = self._unique_non_empty(disabled_sync_items)

        def open_drawer() -> None:
            self.cdp.click_element_by_script(self._visible_locator_script("create_button"))

        def populate_drawer() -> list[str]:
            self.fill("environment_name_input", name)
            if kernel_label:
                self._expand_create_environment_fingerprint_settings()
                self._expand_more_fingerprint_settings()
                self._select_create_environment_kernel(kernel_label)
            self._expand_create_environment_advanced_settings()
            self._select_create_environment_data_sync_mode("自定义")
            self._disable_create_environment_data_sync_options(disabled_items)
            return self.create_environment_selected_data_sync_options()

        return self._run_create_environment_drawer_flow(
            open_drawer,
            populate_drawer,
            context=f"create environment with disabled custom data sync: {name}",
        )

    def create_environment_with_custom_data_sync_and_one_way_sync(
        self,
        name: str,
        sync_items: list[str],
        whitelist_groups: list[str],
        *,
        kernel_label: str | None = None,
    ) -> tuple[list[str], list[str]]:
        expected_items = self._unique_non_empty(sync_items)
        expected_whitelist = self._unique_non_empty(whitelist_groups)

        def open_drawer() -> None:
            self.cdp.click_element_by_script(self._visible_locator_script("create_button"))

        def populate_drawer() -> tuple[list[str], list[str]]:
            self.fill("environment_name_input", name)
            if kernel_label:
                self._expand_create_environment_fingerprint_settings()
                self._expand_more_fingerprint_settings()
                self._select_create_environment_kernel(kernel_label)
            self._expand_create_environment_advanced_settings()
            self._select_create_environment_data_sync_mode("自定义")
            self._set_create_environment_data_sync_options(expected_items)
            self._enable_create_environment_one_way_sync()
            self._wait_create_environment_one_way_sync_whitelist_visible()
            self._clear_create_environment_one_way_sync_whitelist()
            self._select_create_environment_one_way_sync_whitelist(expected_whitelist)
            self._close_select_dropdowns()
            return (
                self.create_environment_selected_data_sync_options(),
                self.create_environment_one_way_sync_whitelist_values(),
            )

        return self._run_create_environment_drawer_flow(
            open_drawer,
            populate_drawer,
            context=f"create environment with custom data sync and one-way sync: {name}",
        )

    def create_environment_with_kernel(self, name: str, kernel_label: str) -> None:
        def open_drawer() -> None:
            self.cdp.click_element_by_script(self._visible_locator_script("create_button"))

        def populate_drawer() -> None:
            self.fill("environment_name_input", name)
            self._expand_create_environment_fingerprint_settings()
            self._expand_more_fingerprint_settings()
            self._select_create_environment_kernel(kernel_label)

        self._run_create_environment_drawer_flow(
            open_drawer,
            populate_drawer,
            context=f"create environment with kernel: {name}",
        )

    def create_environment_with_groups(self, name: str, group_names: list[str]) -> tuple[list[str], list[str]]:
        def open_drawer() -> None:
            self.cdp.click_element_by_script(self._visible_locator_script("create_button"))

        def populate_drawer() -> tuple[list[str], list[str]]:
            self.fill("environment_name_input", name)
            initial_groups = self.create_environment_selected_groups()
            self._select_create_environment_groups(group_names)
            expected_groups = self._unique_non_empty(
                initial_groups + self.create_environment_selected_groups() + group_names
            )
            return initial_groups, expected_groups

        return self._run_create_environment_drawer_flow(
            open_drawer,
            populate_drawer,
            context=f"create environment with groups: {name}",
        )

    def create_environment_with_exact_groups_from_default_name(self, group_names: list[str]) -> tuple[str, list[str]]:
        def open_drawer() -> None:
            self.cdp.click_element_by_script(self._visible_locator_script("create_button"))

        def populate_drawer() -> tuple[str, list[str]]:
            environment_name = self._active_environment_name_input_value()
            if not environment_name:
                raise RuntimeError("create environment drawer default environment name is empty")
            expected_groups = self._unique_non_empty(group_names)
            self._clear_create_environment_groups()
            self._select_create_environment_groups(expected_groups)
            extra_groups = [group for group in self.create_environment_selected_groups() if group not in expected_groups]
            self._deselect_create_environment_groups(extra_groups)
            self._close_select_dropdowns()
            final_groups = self.create_environment_selected_groups()
            if set(final_groups) != set(expected_groups):
                raise AssertionError(
                    "create environment groups were not exact after clearing defaults: "
                    f"expected={expected_groups}, actual={final_groups}"
                )
            return environment_name, final_groups

        return self._run_create_environment_drawer_flow(
            open_drawer,
            populate_drawer,
            context="create environment with exact groups from default name",
        )

    def create_environment_with_tags(self, name: str, tag_names: list[str]) -> list[str]:
        def open_drawer() -> None:
            self.cdp.click_element_by_script(self._visible_locator_script("create_button"))

        def populate_drawer() -> list[str]:
            self.fill("environment_name_input", name)
            self.cdp.click_element_by_script(self._create_environment_set_tag_button_script())
            self._select_create_environment_tags(tag_names)
            selected_tags = self._unique_non_empty(tag_names)
            self.cdp.press("Escape")
            self._wait_select_dropdown_closed()
            return selected_tags

        return self._run_create_environment_drawer_flow(
            open_drawer,
            populate_drawer,
            context=f"create environment with tags: {name}",
        )

    def batch_create_environments(self, name_prefix: str, count: int) -> None:
        def open_drawer() -> None:
            self.clear_selected_environments()
            self.cdp.click_element_by_script(self._visible_text_element_script("批量创建", "batch_create_button"))

        def populate_drawer() -> None:
            self.fill("batch_create_count_input", str(count))
            self.fill("batch_create_name_prefix_input", name_prefix)

        self._run_create_environment_drawer_flow(
            open_drawer,
            populate_drawer,
            context=f"batch create environments: {name_prefix}",
        )

    def batch_create_environments_with_kernel(self, name_prefix: str, count: int, kernel_label: str) -> None:
        def open_drawer() -> None:
            self.clear_selected_environments()
            self.cdp.click_element_by_script(self._visible_text_element_script("批量创建", "batch_create_button"))

        def populate_drawer() -> None:
            self.fill("batch_create_count_input", str(count))
            self.fill("batch_create_name_prefix_input", name_prefix)
            self._expand_create_environment_fingerprint_settings()
            self._expand_more_fingerprint_settings()
            self._select_create_environment_kernel(kernel_label)

        self._run_create_environment_drawer_flow(
            open_drawer,
            populate_drawer,
            context=f"batch create environments with kernel: {name_prefix}",
        )

    def batch_create_environments_with_groups(
        self,
        name_prefix: str,
        count: int,
        group_names: list[str],
    ) -> tuple[list[str], list[str]]:
        def open_drawer() -> None:
            self.clear_selected_environments()
            self.cdp.click_element_by_script(self._visible_text_element_script("批量创建", "batch_create_button"))

        def populate_drawer() -> tuple[list[str], list[str]]:
            self.fill("batch_create_count_input", str(count))
            self.fill("batch_create_name_prefix_input", name_prefix)
            initial_groups = self.create_environment_selected_groups()
            self._select_create_environment_groups(group_names)
            expected_groups = self._unique_non_empty(
                initial_groups + self.create_environment_selected_groups() + group_names
            )
            return initial_groups, expected_groups

        return self._run_create_environment_drawer_flow(
            open_drawer,
            populate_drawer,
            context=f"batch create environments with groups: {name_prefix}",
        )

    def batch_create_environments_with_tags(
        self,
        name_prefix: str,
        count: int,
        tag_names: list[str],
    ) -> list[str]:
        def open_drawer() -> None:
            self.clear_selected_environments()
            self.cdp.click_element_by_script(self._visible_text_element_script("批量创建", "batch_create_button"))

        def populate_drawer() -> list[str]:
            self.fill("batch_create_count_input", str(count))
            self.fill("batch_create_name_prefix_input", name_prefix)
            self.cdp.click_element_by_script(self._create_environment_set_tag_button_script())
            self._select_create_environment_tags(tag_names)
            selected_tags = self._unique_non_empty(tag_names)
            self.cdp.press("Escape")
            self._wait_select_dropdown_closed()
            return selected_tags

        return self._run_create_environment_drawer_flow(
            open_drawer,
            populate_drawer,
            context=f"batch create environments with tags: {name_prefix}",
        )

    def _run_create_environment_drawer_flow(self, open_drawer, populate_drawer, *, context: str):
        with self.phase_timing("environment.create_environment_flow", context=context):
            attempts = self.CREATE_ENVIRONMENT_DRAWER_REOPEN_RETRIES + 1
            last_error: Exception | None = None
            for attempt in range(1, attempts + 1):
                self.dismiss_blocking_overlays()
                open_drawer()
                try:
                    self._wait_create_environment_default_group_selected(
                        timeout_seconds=self.CREATE_ENVIRONMENT_DEFAULT_GROUP_SECONDS
                    )
                except TimeoutError as exc:
                    last_error = exc
                    continue

                result = populate_drawer()
                try:
                    self._submit_active_create_environment_drawer(context)
                except _CreateEnvironmentSubmitNotStarted as exc:
                    last_error = exc
                    continue
                self._wait_for_environment_list_not_loading_with_refresh_retry()
                return result

            raise TimeoutError(
                "create environment drawer did not become ready after "
                f"{self.CREATE_ENVIRONMENT_DRAWER_REOPEN_RETRIES} reopen retries: context={context}; "
                f"last_error={last_error}"
            )

    def _wait_create_environment_default_group_selected(self, timeout_seconds: int) -> None:
        deadline = time.time() + timeout_seconds
        last_groups: list[str] = []
        while time.time() < deadline:
            last_groups = self.create_environment_selected_groups()
            if self.CREATE_ENVIRONMENT_DEFAULT_GROUP in last_groups:
                return
            time.sleep(0.5)
        raise TimeoutError(
            "create environment drawer default group was not selected: "
            f"expected={self.CREATE_ENVIRONMENT_DEFAULT_GROUP}, actual={last_groups}"
        )

    def _submit_active_create_environment_drawer(self, context: str) -> None:
        with self.phase_timing("environment.submit_create_environment", context=context):
            self._close_select_dropdowns()
            self.cdp.click_element_by_script(self._create_environment_submit_button_script())
            state = self._wait_create_environment_submit_state(
                timeout_seconds=self.CREATE_ENVIRONMENT_SUBMIT_STATE_SECONDS
            )
            if state == "closed":
                return
            if state == "loading":
                self._wait_for_create_drawer_overlay_closed()
                return

            time.sleep(self.CREATE_ENVIRONMENT_SECOND_SUBMIT_DELAY_SECONDS)
            # A slow first request can enter loading while the retry delay is
            # running. Recheck before clicking so one create cannot be sent twice.
            delayed_state = self._wait_create_environment_submit_state(timeout_seconds=0)
            if delayed_state == "closed":
                return
            if delayed_state == "loading":
                self._wait_for_create_drawer_overlay_closed()
                return
            self.cdp.click_element_by_script(self._create_environment_submit_button_script())
            second_state = self._wait_create_environment_submit_state(
                timeout_seconds=self.CREATE_ENVIRONMENT_SUBMIT_STATE_SECONDS
            )
            if second_state == "closed":
                return
            if second_state == "loading":
                self._wait_for_create_drawer_overlay_closed()
                return

            raise _CreateEnvironmentSubmitNotStarted(
                "create environment drawer submit did not start loading after second confirm click and drawer stayed open: "
                f"context={context}; button_state={self._create_environment_submit_button_state()}"
            )

    def _wait_create_environment_submit_state(self, timeout_seconds: int) -> str:
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if not self._create_environment_drawer_visible():
                return "closed"
            button_state = self._create_environment_submit_button_state()
            if bool(button_state.get("loading")):
                return "loading"
            time.sleep(0.2)
        if not self._create_environment_drawer_visible():
            return "closed"
        button_state = self._create_environment_submit_button_state()
        return "loading" if bool(button_state.get("loading")) else "idle"

    def search_environment(self, name: str) -> None:
        # “序号/名称/备注”筛选框默认展示；直接 fill 触发 Vue/Element Plus 的真实输入绑定。
        self.dismiss_blocking_overlays()
        self.clear_selected_environments()
        self._wait_for_search_input_visible()
        self._fill_search_input(name)
        self.cdp.click_element_by_script(self._search_button_script())
        self._wait_for_search_result(name)

    def clear_search(self) -> None:
        # 清空筛选按钮在搜索按钮右侧更靠后的位置；按输入框同一行、按钮 x 坐标顺序定位。
        self.dismiss_blocking_overlays()
        self.clear_selected_environments()
        self._wait_for_search_input_visible()
        self.cdp.click_element_by_script(self._clear_search_button_script())
        self._wait_for_environment_list()

    def filter_by_environment_group(self, group_name: str) -> None:
        # 环境分组筛选框位于“序号/名称/备注”输入框左侧，筛选后需要点击搜索按钮才会刷新列表。
        self.dismiss_blocking_overlays()
        self.clear_selected_environments()
        self._wait_for_environment_group_filter_visible()
        self.cdp.click_element_by_script(self._environment_group_filter_select_script())
        self.cdp.click_element_by_script(self._select_dropdown_option_script(group_name))
        self._wait_environment_group_filter_selected(group_name)
        self.cdp.click_element_by_script(self._search_button_script())
        self.wait_environment_groups_in_current_list(group_name)

    def filter_by_remark_keyword(self, remark_keyword: str) -> None:
        # 备注筛选复用“序号/名称/备注”输入框；筛选后逐行校验备注列，而不是只判断页面有关键字。
        keyword = str(remark_keyword).strip()
        self.dismiss_blocking_overlays()
        self.clear_selected_environments()
        self._wait_for_search_input_visible()
        self._fill_search_input(keyword)
        self.cdp.click_element_by_script(self._search_button_script())
        self.wait_environment_remarks_contain_in_current_list(keyword)

    def filter_by_tag(self, tag_name: str) -> None:
        # 标签筛选位于“更多筛选”抽屉内；结果校验必须回到列表标签列，而不是读取筛选抽屉状态。
        tag = str(tag_name).strip()
        self.dismiss_blocking_overlays()
        self.clear_selected_environments()
        self._wait_for_search_input_visible()
        self.cdp.click_element_by_script(self._more_filter_button_script())
        self._wait_more_filter_drawer_visible()
        self.cdp.fill_element_by_script(self._filter_drawer_tag_input_script(), tag)
        self._click_filter_drawer_tag_option_if_present(tag)
        self.cdp.click_element_by_script(self._active_overlay_button_script("立即筛选"))
        self._wait_for_overlay_closed()
        self.wait_environment_tags_contain_in_current_list(tag)

    def environment_group_values_in_current_list(self) -> list[str]:
        return [
            str(row.get("group", "")).strip()
            for row in self._environment_rows()
            if str(row.get("group", "")).strip()
        ]

    def environment_group_values_by_name_in_current_list(self, name: str) -> list[str]:
        row = self._environment_row(name)
        return self._parse_environment_group_text(str(row.get("group", "")).strip())

    def environment_group_text_by_name_in_current_list(self, name: str) -> str:
        row = self._environment_row(name)
        return str(row.get("group", "")).strip()

    def environment_group_full_text_by_name_in_current_list(self, name: str) -> str:
        base_text = self.environment_group_text_by_name_in_current_list(name)
        return self._environment_group_full_text_from_view_button(
            base_text,
            self._environment_group_view_button_script(name),
        )

    def environment_group_text_by_serial(self, serial: str) -> str:
        row = self._environment_row_by_serial(serial)
        return str(row.get("group", "")).strip()

    def environment_group_full_text_by_serial(self, serial: str) -> str:
        base_text = self.environment_group_text_by_serial(serial)
        return self._environment_group_full_text_from_view_button(
            base_text,
            self._environment_group_view_button_by_serial_script(serial),
        )

    def _environment_group_full_text_from_view_button(
        self,
        base_text: str,
        button_script: str,
    ) -> str:
        if "查看" not in base_text:
            return base_text
        # Element Plus 会复用 popper DOM 并以动画关闭。切换行前必须等旧浮层真正消失，
        # 否则快速读取多行时可能取到上一行（通常是首行）的分组内容。
        self._dismiss_environment_group_popover()
        button_rect = self._element_rect_by_script(button_script)
        self.cdp.click_element_by_script(button_script)
        try:
            # 浮层的 .view-more-main 是完整分组列表；不再拼接单元格内的
            # “xxx 等 N 个 / 查看”折叠摘要，避免将 UI 文案误当作真实分组。
            return self._wait_environment_group_detail_text(base_text, button_rect)
        finally:
            self._dismiss_environment_group_popover(button_script)

    def environment_remark_values_in_current_list(self) -> list[str]:
        return [
            str(row.get("remark", "")).strip()
            for row in self._environment_rows()
            if str(row.get("remark", "")).strip()
        ]

    def environment_infos_in_current_list(self) -> list[dict[str, str]]:
        # 读取当前可见环境列表的核心字段，供导出、筛选等用例与外部文件内容做一致性校验。
        infos: list[dict[str, str]] = []
        for row in self._environment_rows():
            infos.append(
                {
                    "serial": str(row.get("serial", "")).strip(),
                    "name": str(row.get("name", "")).strip(),
                    "remark": str(row.get("remark", "")).strip(),
                    "group": str(row.get("group", "")).strip(),
                }
            )
        return infos

    def wait_environment_groups_in_current_list(
        self,
        group_name: str,
        timeout_seconds: int | None = None,
    ) -> list[str]:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "search_result_seconds", 10)
        deadline = time.time() + timeout_seconds
        last_groups: list[str] = []
        while time.time() < deadline:
            rows = self._environment_rows()
            last_groups = [
                str(row.get("group", "")).strip()
                for row in rows
                if str(row.get("group", "")).strip()
            ]
            if rows and last_groups and all(group == group_name for group in last_groups):
                return last_groups
            time.sleep(0.5)
        raise TimeoutError(
            "environment group filter result did not match expected group: "
            f"expected={group_name}, actual={last_groups}"
        )

    def wait_environment_remarks_contain_in_current_list(
        self,
        remark_keyword: str,
        timeout_seconds: int | None = None,
    ) -> list[str]:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "search_result_seconds", 10)
        keyword = str(remark_keyword).strip()
        deadline = time.time() + timeout_seconds
        last_remarks: list[str] = []
        while time.time() < deadline:
            rows = self._environment_rows()
            last_remarks = [
                str(row.get("remark", "")).strip()
                for row in rows
                if str(row.get("remark", "")).strip()
            ]
            if rows and last_remarks and all(keyword in remark for remark in last_remarks):
                return last_remarks
            time.sleep(0.5)
        raise TimeoutError(
            "environment remark filter result did not match expected keyword: "
            f"expected_contains={keyword}, actual={last_remarks}"
        )

    def dismiss_blocking_overlays(self) -> None:
        # 调试中断后可能残留创建环境抽屉、二次确认弹窗等，先关闭避免遮挡列表按钮。
        self._hide_nonessential_floating_widgets()
        for _ in range(4):
            has_overlay = self.cdp.evaluate(
                """
                () => Boolean(document.querySelector(__OVERLAY_SELECTOR__))
                """.replace("__OVERLAY_SELECTOR__", repr(self.locator("blocking_overlay")))
            )
            if not has_overlay:
                return
            clicked = self.cdp.evaluate(
                """
                () => {
                    const closeButtonSelector = __CLOSE_BUTTON_SELECTOR__;
                    const visible = (el) => {
                        const rect = el.getBoundingClientRect();
                        return rect.width > 0 && rect.height > 0;
                    };
                    for (const activityDlg of Array.from(document.querySelectorAll(".popup-activity-dialog")).filter(visible)) {
                        const dRect = activityDlg.getBoundingClientRect();
                        const hotzone = Array.from(activityDlg.querySelectorAll(".tw-cursor-pointer, [style*='cursor']"))
                            .find((el) => {
                                if (!visible(el)) return false;
                                const r = el.getBoundingClientRect();
                                return r.width < dRect.width * 0.5
                                    && (r.top - dRect.top) < 120
                                    && (r.right - dRect.left) > dRect.width * 0.6;
                            });
                        if (hotzone) {
                            hotzone.click();
                            return true;
                        }
                    }
                    const button = Array.from(document.querySelectorAll(closeButtonSelector)).find(visible);
                    if (button) {
                        button.click();
                        return true;
                    }
                    return false;
                }
                """.replace("__CLOSE_BUTTON_SELECTOR__", repr(self.locator("overlay_close_button")))
            )
            if not clicked:
                self.cdp.press("Escape")
            time.sleep(0.5)

    def _hide_nonessential_floating_widgets(self) -> None:
        # Crisp 在线客服浮层会固定在右下角并拦截分页控件点击；隐藏不影响被测业务页面。
        try:
            self.cdp.evaluate(
                """
                () => {
                    const hidden = new Set();
                    const hide = (el) => {
                        if (!el || hidden.has(el)) return;
                        hidden.add(el);
                        el.style.setProperty("display", "none", "important");
                        el.style.setProperty("pointer-events", "none", "important");
                    };
                    for (const el of Array.from(document.querySelectorAll(".crisp-client, [class*='crisp-client']"))) {
                        hide(el);
                    }
                    const visible = (el) => {
                        const style = window.getComputedStyle(el);
                        const rect = el.getBoundingClientRect();
                        return style.display !== "none"
                            && style.visibility !== "hidden"
                            && rect.width > 0
                            && rect.height > 0;
                    };
                    for (const el of Array.from(document.body ? document.body.children : [])) {
                        if (!visible(el)) continue;
                        const text = String(el.innerText || el.textContent || "").toLowerCase();
                        if (!text.includes("chat with us") && !text.includes("questions?")) continue;
                        const rect = el.getBoundingClientRect();
                        const style = window.getComputedStyle(el);
                        const fixedLike = ["fixed", "sticky"].includes(style.position);
                        const bottomRight = rect.right > window.innerWidth - 420 && rect.bottom > window.innerHeight - 260;
                        if (fixedLike || bottomRight) hide(el);
                    }
                    return hidden.size;
                }
                """
            )
        except Exception:
            return

    def _wait_for_search_input_visible(self) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            if self._is_search_input_visible():
                return
            time.sleep(0.2)
        raise RuntimeError("environment search input did not appear")

    def _is_search_input_visible(self) -> bool:
        script = """
        () => {
            const input = document.querySelector(__SEARCH_INPUT_SELECTOR__);
            if (!input) return false;
            const rect = input.getBoundingClientRect();
            return rect.width > 0 && rect.height > 0;
        }
        """.replace("__SEARCH_INPUT_SELECTOR__", repr(self.locator("search_input")))
        return bool(self.cdp.evaluate(script))

    def _fill_search_input(self, name: str) -> None:
        self.fill("search_input", name)

    def _wait_for_environment_group_filter_visible(self) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            if self.cdp.evaluate(
                """
                () => {
                    const input = document.querySelector(__SEARCH_INPUT_SELECTOR__);
                    if (!input) return false;
                    const inputRect = input.getBoundingClientRect();
                    const visible = (el) => {
                        const rect = el.getBoundingClientRect();
                        return rect.width > 0 && rect.height > 0;
                    };
                    return Array.from(document.querySelectorAll(__SELECT_SELECTOR__))
                        .filter(visible)
                        .some((select) => {
                            const rect = select.getBoundingClientRect();
                            return rect.x < inputRect.x && Math.abs(rect.y - inputRect.y) < 30;
                        });
                }
                """.replace("__SEARCH_INPUT_SELECTOR__", repr(self.locator("search_input"))).replace(
                    "__SELECT_SELECTOR__",
                    repr(self.locator("select")),
                )
            ):
                return
            time.sleep(0.2)
        raise RuntimeError("environment group filter did not appear")

    def _environment_group_filter_select_script(self) -> str:
        # 环境分组筛选控件没有稳定的业务 id；按“搜索输入框左侧同一行最近的 el-select”定位。
        return """
        () => {
            const input = document.querySelector(__SEARCH_INPUT_SELECTOR__);
            if (!input) return null;
            const inputRect = input.getBoundingClientRect();
            const visible = (el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };
            const selects = Array.from(document.querySelectorAll(__SELECT_SELECTOR__))
                .filter((el) => visible(el) && !el.closest("header, .el-header, .tool-bar-ri"))
                .map((select) => {
                    const rect = select.getBoundingClientRect();
                    return { select, rect };
                })
                .filter((item) => item.rect.x < inputRect.x)
                .filter((item) => Math.abs(item.rect.y - inputRect.y) < 30)
                .sort((left, right) => right.rect.x - left.rect.x);
            const select = selects[0]?.select || null;
            if (!select) return null;
            return select.querySelector(".el-select__wrapper, input") || select;
        }
        """.replace("__SEARCH_INPUT_SELECTOR__", repr(self.locator("search_input"))).replace(
            "__SELECT_SELECTOR__",
            repr(self.locator("select")),
        )

    def _wait_environment_group_filter_selected(self, group_name: str) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        expected = json.dumps(str(group_name))
        while time.time() < deadline:
            selected = self.cdp.evaluate(
                f"""
                () => {{
                    const expected = {expected};
                    const input = document.querySelector({self.locator("search_input")!r});
                    if (!input) return false;
                    const inputRect = input.getBoundingClientRect();
                    const visible = (el) => {{
                        const rect = el.getBoundingClientRect();
                        return rect.width > 0 && rect.height > 0;
                    }};
                    const selects = Array.from(document.querySelectorAll({self.locator("select")!r}))
                        .filter((el) => visible(el) && !el.closest("header, .el-header, .tool-bar-ri"))
                        .map((select) => {{
                            const rect = select.getBoundingClientRect();
                            return {{ select, rect }};
                        }})
                        .filter((item) => item.rect.x < inputRect.x)
                        .filter((item) => Math.abs(item.rect.y - inputRect.y) < 30)
                        .sort((left, right) => right.rect.x - left.rect.x);
                    const select = selects[0]?.select || null;
                    if (!select) return false;
                    const text = (select.innerText || select.textContent || "").trim();
                    const value = select.querySelector("input")?.value || "";
                    return text.includes(expected) || value.includes(expected);
                }}
                """,
            )
            if selected:
                return
            time.sleep(0.2)
        raise TimeoutError(f"environment group filter was not selected: {group_name}")

    def _click_filter_drawer_tag_option_if_present(self, tag_name: str) -> None:
        try:
            self.cdp.click_element_by_script(self._filter_drawer_tag_option_script(tag_name), timeout=1500)
        except TimeoutError:
            pass

    def _search_button_script(self) -> str:
        # 放大镜只负责提交搜索；按输入框右侧同一行的搜索按钮定位，避免点到表格行按钮。
        return """
        () => {
            const input = document.querySelector(__SEARCH_INPUT_SELECTOR__);
            if (!input) return null;
            const inputRect = input.getBoundingClientRect();
            const visible = (el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };
            const buttons = Array.from(document.querySelectorAll(__BUTTON_SELECTOR__))
                .filter((button) => visible(button) && button.querySelector(".icon-search"))
                .map((button) => {
                    const rect = button.getBoundingClientRect();
                    return { button, rect };
                })
                .filter((item) => item.rect.x >= inputRect.x + inputRect.width)
                .filter((item) => Math.abs(item.rect.y - inputRect.y) < 30)
                .sort((left, right) => left.rect.x - right.rect.x);
            return buttons[0]?.button || null;
        }
        """.replace("__SEARCH_INPUT_SELECTOR__", repr(self.locator("search_input"))).replace(
            "__BUTTON_SELECTOR__",
            repr(self.locator("button")),
        )

    def _more_filter_button_script(self) -> str:
        # 更多筛选入口位于搜索按钮右侧、清除筛选按钮左侧；同一行按钮按 x 坐标排序后取第二个。
        return """
        () => {
            const input = document.querySelector(__SEARCH_INPUT_SELECTOR__);
            if (!input) return null;
            const inputRect = input.getBoundingClientRect();
            const visible = (el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };
            const buttons = Array.from(document.querySelectorAll(__BUTTON_SELECTOR__))
                .filter((button) => visible(button))
                .map((button) => {
                    const rect = button.getBoundingClientRect();
                    return { button, rect };
                })
                .filter((item) => item.rect.x >= inputRect.x + inputRect.width)
                .filter((item) => Math.abs(item.rect.y - inputRect.y) < 30)
                .sort((left, right) => left.rect.x - right.rect.x);
            return buttons[1]?.button || null;
        }
        """.replace("__SEARCH_INPUT_SELECTOR__", repr(self.locator("search_input"))).replace(
            "__BUTTON_SELECTOR__",
            repr(self.locator("button")),
        )

    def _filter_drawer_tag_input_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };
            const clean = (value) => String(value || "").trim();
            const drawers = Array.from(document.querySelectorAll(__DRAWER_SELECTOR__))
                .filter((drawer) => visible(drawer) && (drawer.innerText || "").includes("立即筛选"));
            for (const drawer of drawers.reverse()) {
                const items = Array.from(drawer.querySelectorAll(__FORM_ITEM_SELECTOR__));
                for (const item of items) {
                    const label = item.querySelector("label, .el-form-item__label");
                    if (!label || clean(label.innerText || label.textContent) !== "标签") continue;
                    const input = Array.from(item.querySelectorAll(__INPUT_SELECTOR__))
                        .find((el) => visible(el) && !el.disabled && !el.readOnly);
                    if (input) return input;
                }
            }
            return null;
        }
        """.replace("__DRAWER_SELECTOR__", repr(self.locator("drawer"))).replace(
            "__FORM_ITEM_SELECTOR__",
            repr(self.locator("form_item")),
        ).replace("__INPUT_SELECTOR__", repr(self.locator("input")))

    def _filter_drawer_tag_option_script(self, tag_name: str) -> str:
        return f"""
        () => {{
            const expectedText = {tag_name!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const clean = (value) => String(value || "").trim();
            const poppers = Array.from(document.querySelectorAll(".el-popper, .el-select__popper"))
                .filter((popper) => visible(popper) && (popper.innerText || "").includes(expectedText));
            for (const popper of poppers.reverse()) {{
                const candidates = Array.from(popper.querySelectorAll(".el-select-dropdown__item, li, div, span"))
                    .filter((el) => visible(el) && clean(el.innerText || el.textContent) === expectedText)
                    .map((el) => {{
                        const rect = el.getBoundingClientRect();
                        return {{ el, area: rect.width * rect.height }};
                    }})
                    .sort((left, right) => left.area - right.area);
                if (candidates.length) return candidates[0].el;
            }}
            return null;
        }}
        """

    def _clear_search_button_script(self) -> str:
        return """
        () => {
            const input = document.querySelector(__SEARCH_INPUT_SELECTOR__);
            if (!input) return null;
            const inputRect = input.getBoundingClientRect();
            const visible = (el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };
            const buttons = Array.from(document.querySelectorAll(__BUTTON_SELECTOR__))
                .filter((button) => visible(button))
                .map((button) => {
                    const rect = button.getBoundingClientRect();
                    return { button, rect };
                })
                .filter((item) => item.rect.x >= inputRect.x + inputRect.width)
                .filter((item) => Math.abs(item.rect.y - inputRect.y) < 30)
                .sort((left, right) => left.rect.x - right.rect.x);
            return buttons[2]?.button || null;
        }
        """.replace("__SEARCH_INPUT_SELECTOR__", repr(self.locator("search_input"))).replace(
            "__BUTTON_SELECTOR__",
            repr(self.locator("button")),
        )

    def _tag_management_button_script(self) -> str:
        # 标签管理按钮位于清除筛选按钮右侧；同一行按钮按 x 坐标排序后取清除按钮后一个。
        return """
        () => {
            const input = document.querySelector(__SEARCH_INPUT_SELECTOR__);
            if (!input) return null;
            const inputRect = input.getBoundingClientRect();
            const visible = (el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };
            const buttons = Array.from(document.querySelectorAll(__BUTTON_SELECTOR__))
                .filter((button) => visible(button))
                .map((button) => {
                    const rect = button.getBoundingClientRect();
                    return { button, rect };
                })
                .filter((item) => item.rect.x >= inputRect.x + inputRect.width)
                .filter((item) => Math.abs(item.rect.y - inputRect.y) < 30)
                .sort((left, right) => left.rect.x - right.rect.x);
            return buttons[3]?.button || null;
        }
        """.replace("__SEARCH_INPUT_SELECTOR__", repr(self.locator("search_input"))).replace(
            "__BUTTON_SELECTOR__",
            repr(self.locator("button")),
        )

    def _wait_for_search_result(self, keyword: str, timeout_seconds: int | None = None) -> None:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "search_result_seconds", 10)
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            rows = self._environment_rows()
            if rows and all(keyword in "\n".join(row.get("cells", [])) for row in rows):
                return
            time.sleep(0.5)
        raise TimeoutError(f"environment search result did not appear: {keyword}")

    def environment_exists(self, name: str) -> bool:
        self.search_environment_without_assert(name)
        deadline = time.time() + config_timeout_seconds(self.config, "search_result_seconds", 10)
        while time.time() < deadline:
            if self.environment_visible_in_current_list(name):
                return True
            if self._table_empty_text_visible():
                return False
            time.sleep(0.5)
        return False

    def environment_visible_in_current_list(self, name: str) -> bool:
        return any(row.get("name") == name for row in self._environment_rows())

    def environment_row_cells_in_current_list(self, name: str) -> list[str]:
        row = self._environment_row(name)
        cells = row.get("cells", [])
        return [str(cell).strip() for cell in cells if str(cell).strip()] if isinstance(cells, list) else []

    def wait_environment_row_cells_contain(
        self,
        name: str,
        expected_values: list[str],
        timeout_seconds: int | None = None,
    ) -> list[str]:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "search_result_seconds", 10)
        deadline = time.time() + timeout_seconds
        expected = self._unique_non_empty(expected_values)
        last_cells: list[str] = []
        while time.time() < deadline:
            last_cells = self.environment_row_cells_in_current_list(name)
            row_text = "\n".join(last_cells)
            if all(value in row_text for value in expected):
                return last_cells
            time.sleep(0.5)
        raise TimeoutError(f"environment row cells did not contain expected values: expected={expected}, actual={last_cells}")

    def environment_names_by_prefix_in_current_list(self, name_prefix: str) -> list[str]:
        return [
            str(row.get("name", ""))
            for row in self._environment_rows()
            if str(row.get("name", "")).startswith(name_prefix)
        ]

    def wait_environment_visible_in_current_list(self, name: str, timeout_seconds: int | None = None) -> None:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "search_result_seconds", 10)
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if self.environment_visible_in_current_list(name):
                return
            time.sleep(0.5)
        raise TimeoutError(f"environment did not appear in current list: {name}")

    def wait_environment_absent_in_current_list(self, name: str, timeout_seconds: int | None = None) -> None:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "search_result_seconds", 10)
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if not self.environment_visible_in_current_list(name):
                return
            time.sleep(0.5)
        raise TimeoutError(f"environment still exists in current list: {name}")

    def wait_environment_count_by_prefix_in_current_list(
        self,
        name_prefix: str,
        expected_count: int,
        timeout_seconds: int | None = None,
    ) -> list[str]:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "search_result_seconds", 10)
        deadline = time.time() + timeout_seconds
        last_names: list[str] = []
        while time.time() < deadline:
            last_names = self.environment_names_by_prefix_in_current_list(name_prefix)
            if len(last_names) >= expected_count:
                return last_names[:expected_count]
            time.sleep(0.5)
        raise TimeoutError(
            "environment count by prefix did not reach expected count: "
            f"prefix={name_prefix}, expected={expected_count}, actual={len(last_names)}, names={last_names}"
        )

    def wait_no_environment_by_prefix_in_current_list(
        self,
        name_prefix: str,
        timeout_seconds: int | None = None,
    ) -> None:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "search_result_seconds", 10)
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if not self.environment_names_by_prefix_in_current_list(name_prefix):
                return
            time.sleep(0.5)
        raise TimeoutError(f"environment still exists by prefix: {name_prefix}")

    def search_environment_without_assert(self, name: str) -> None:
        self.dismiss_blocking_overlays()
        self.clear_selected_environments()
        self._wait_for_search_input_visible()
        self._fill_search_input(name)
        self.cdp.click_element_by_script(self._search_button_script())
        self._wait_for_environment_list_not_loading_with_refresh_retry()

    def open_environment(self, name: str) -> None:
        self.search_environment(name)
        self.click_environment_action(name, "打开")

    def close_environment(self, name: str) -> None:
        self.search_environment(name)
        self.click_environment_action(name, "关闭")

    def close_environment_and_confirm(self, name: str, timeout_seconds: int) -> None:
        with self.phase_timing("environment.close_environment", name=name, timeout_seconds=timeout_seconds):
            self.click_environment_action(name, "关闭")
            if self._wait_active_overlay_visible(timeout_seconds=10):
                self.confirm_secondary_dialog(preferred_texts=("确定", "确认"))
            self.wait_environment_action_text(name, "打开", timeout_seconds=timeout_seconds)

    def delete_environment(self, name: str) -> None:
        self.search_environment(name)
        self.delete_environment_from_current_list(name)
        self.wait_environment_deleted(name)

    def delete_environment_from_current_list(self, name: str) -> None:
        with self.phase_timing("environment.delete_environment", name=name):
            for _ in range(3):
                self.click_environment_more(name)
                self.click_visible_dropdown_item("删除")
                if self._wait_delete_environment_secondary_dialog_visible(name, timeout_seconds=2):
                    break
                self.cdp.press("Escape")
                time.sleep(0.3)
            else:
                raise TimeoutError(f"delete environment secondary dialog did not appear: {name}")
            self.confirm_secondary_dialog(preferred_texts=("确定删除", "确定", "确认"))
            self.wait_environment_absent_in_current_list(name)

    def delete_environments_by_prefix_from_current_list(self, name_prefix: str) -> None:
        # 批量删除当前筛选结果中指定前缀的环境：勾选行 -> 顶部“更多操作” -> “删除环境” -> 确定。
        names = self.environment_names_by_prefix_in_current_list(name_prefix)
        if not names:
            return
        self.select_environments(names)
        self.delete_selected_environments_from_batch_menu()
        self.wait_no_environment_by_prefix_in_current_list(name_prefix)

    def click_environment_more(self, name: str) -> None:
        # 行内“打开”右侧的 icon-more 按钮，必须限定在目标环境所在行内点击。
        self._wait_for_table_not_loading()
        self.cdp.click_element_by_script(self._environment_more_button_script(name))

    def click_environment_more_by_serial(self, serial: str) -> None:
        # 环境名称会被编辑；编辑类用例用环境序号精确定位同一行。
        self._wait_for_table_not_loading()
        self.cdp.click_element_by_script(self._environment_more_button_by_serial_script(serial))

    def click_visible_dropdown_item(self, text: str) -> None:
        self.cdp.click_element_by_script(self._visible_dropdown_item_script(text))

    def confirm_secondary_dialog(self, preferred_texts: tuple[str, ...] = ("确定", "确认")) -> None:
        # 二次确认弹窗在不同业务里可能显示“确定”或“确认”；逐个短超时探测，避免等满默认 10 秒。
        last_error: TimeoutError | None = None
        for text in preferred_texts:
            try:
                self.cdp.click_element_by_script(self._active_overlay_button_script(text), timeout=1000)
                self._wait_for_overlay_closed()
                return
            except TimeoutError as exc:
                last_error = exc
        raise TimeoutError(f"secondary dialog confirm button was not found: {preferred_texts}") from last_error

    def confirm_secondary_dialog_if_present(self) -> None:
        if not self._active_overlay_visible():
            return
        self.confirm_secondary_dialog()

    def _wait_active_overlay_visible(self, timeout_seconds: int | None = None) -> bool:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "page_seconds", 10)
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if self._active_overlay_visible():
                return True
            time.sleep(0.2)
        return False

    def _wait_delete_environment_secondary_dialog_visible(
        self,
        name: str,
        timeout_seconds: int | None = None,
    ) -> bool:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "page_seconds", 10)
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if self._delete_environment_secondary_dialog_visible(name):
                return True
            time.sleep(0.2)
        return False

    def _delete_environment_secondary_dialog_visible(self, name: str) -> bool:
        return bool(
            self.cdp.evaluate(
                f"""
                () => {{
                    const expectedName = {name!r};
                    const visible = (el) => {{
                        const style = window.getComputedStyle(el);
                        const rect = el.getBoundingClientRect();
                        return style.display !== "none"
                            && style.visibility !== "hidden"
                            && rect.width > 0
                            && rect.height > 0;
                    }};
                    const clean = (value) => String(value || "").replace(/\\s+/g, " ").trim();
                    return Array.from(document.querySelectorAll(".el-message-box, .el-dialog"))
                        .filter(visible)
                        .some((overlay) => {{
                            const text = clean(overlay.innerText || overlay.textContent);
                            return text.includes("删除")
                                && (text.includes(expectedName)
                                    || text.includes("确定删除")
                                    || text.includes("删除环境")
                                    || text.includes("是否"));
                        }});
                }}
                """
            )
        )

    def wait_environment_deleted(self, name: str) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "search_result_seconds", 10)
        while time.time() < deadline:
            self.search_environment_without_assert(name)
            if not any(row.get("name") == name for row in self._environment_rows()):
                return
            time.sleep(0.5)
        raise TimeoutError(f"environment was not deleted: {name}")

    def read_environment_table(self) -> str:
        return self.text("environment_table")

    def first_environment_name(self) -> str:
        return self.environment_name_at_position(1)

    def environment_name_at_position(self, position: int) -> str:
        rows = self._environment_rows()
        if position <= 0:
            raise ValueError(f"environment row position must be 1-based: {position}")
        if len(rows) < position:
            raise RuntimeError(f"environment list has fewer than {position} visible rows: actual={len(rows)}")
        return str(rows[position - 1].get("name", "")).strip()

    def first_environment_serial_and_name(self) -> tuple[str, str]:
        rows = self._environment_rows()
        if not rows:
            raise RuntimeError("environment list has no visible rows")
        return str(rows[0].get("serial", "")).strip(), str(rows[0].get("name", "")).strip()

    def environment_serial_at_position(self, position: int) -> str:
        rows = self._environment_rows()
        if position <= 0:
            raise ValueError(f"environment row position must be 1-based: {position}")
        if len(rows) < position:
            raise RuntimeError(f"environment list has fewer than {position} visible rows: actual={len(rows)}")
        return str(rows[position - 1].get("serial", "")).strip()

    def first_environment_serial(self) -> str:
        return self.environment_serial_at_position(1)

    def click_environment_serial_cell(self, serial: str) -> None:
        self.cdp.click_element_by_script(self._environment_serial_cell_by_serial_script(serial))

    def hover_environment_row_by_serial(self, serial: str) -> None:
        # 部分快捷编辑入口只在真实鼠标 hover 后出现；横扫整行可覆盖 IP 代理等列的 CSS hover 态。
        rect = self.cdp.evaluate(self._environment_row_rect_by_serial_script(serial))
        if not isinstance(rect, dict) or rect.get("width", 0) <= 0:
            raise TimeoutError(f"environment row was not visible before hover: serial={serial}")
        x0 = rect["left"] + 10
        y = rect["top"] + rect["height"] // 2
        x1 = rect["right"] - 10
        page = self.cdp._page()
        page.mouse.move(x0, y)
        time.sleep(0.2)
        for step_x in range(int(x0), int(x1), 60):
            page.mouse.move(step_x, y)
            time.sleep(0.02)
        page.mouse.move(x1, y)

    def quick_edit_entries_in_row_by_serial(self, serial: str) -> dict:
        result = self.cdp.evaluate(self._quick_edit_entries_in_row_by_serial_script(serial))
        if isinstance(result, dict):
            return result
        return {"found": bool(result), "columns": []}

    def dropdown_item_visible(self, text: str) -> bool:
        return bool(self.cdp.evaluate(self._visible_dropdown_item_exists_script(text)))

    def batch_action_visible(self, action_text: str) -> bool:
        return bool(self.cdp.evaluate(self._batch_action_visible_script(action_text)))

    def hover_batch_more_operation(self) -> None:
        self.cdp.hover_element_by_script(self._batch_more_operation_script())

    def batch_more_menu_item_visible(self, text: str) -> bool:
        return bool(self.cdp.evaluate(self._batch_more_menu_item_exists_script(text)))

    def environment_serials_at_positions(self, count: int) -> list[str]:
        rows = self._environment_rows()
        if count <= 0:
            raise ValueError(f"environment row count must be positive: {count}")
        if len(rows) < count:
            raise RuntimeError(f"environment list has fewer than {count} visible rows: actual={len(rows)}")
        return [str(row.get("serial", "")).strip() for row in rows[:count]]

    def environment_serials_in_current_list(self) -> list[int]:
        serials: list[int] = []
        for row in self._environment_rows():
            serial_text = str(row.get("serial", "")).strip()
            if not serial_text:
                continue
            try:
                serials.append(int(serial_text))
            except ValueError:
                continue
        return serials

    def environment_serial_sort_state(self) -> str:
        # Element Plus 会把当前排序方向挂在表头 th class 上：ascending、descending 或无排序。
        value = self.cdp.evaluate(
            """
            () => {
                const normalizeHeader = (value) => {
                    const text = String(value || "")
                        .replace(/\\s+/g, "")
                        .replace(/升序/g, "")
                        .replace(/降序/g, "")
                        .replace(/排序/g, "")
                        .replace(/[▲▼]/g, "")
                        .trim();
                    const aliases = {
                        "环境序号": ["环境序号", "序号"],
                        "环境名称": ["环境名称", "名称"],
                    };
                    for (const [canonical, values] of Object.entries(aliases)) {
                        if (values.some((item) => text === item || text.includes(item))) return canonical;
                    }
                    return text;
                };
                const th = (() => {
                    const visible = (el) => {
                        const rect = el.getBoundingClientRect();
                        return rect.width > 0 && rect.height > 0;
                    };
                    return Array.from(document.querySelectorAll(".el-table__header th, thead th"))
                        .filter(visible)
                        .find((item) => normalizeHeader(item.innerText || item.textContent) === "环境序号");
                })();
                if (!th) return "unknown";
                if (th.classList.contains("ascending")) return "ascending";
                if (th.classList.contains("descending")) return "descending";
                return "none";
            }
            """
        )
        return str(value or "unknown")

    def clear_environment_serial_sort_if_active(self) -> None:
        state = self.environment_serial_sort_state()
        if state not in {"ascending", "descending"}:
            return
        self.click_environment_serial_sort(state)
        self.wait_environment_serial_sort_state("none")

    def click_environment_serial_sort(self, direction: str) -> None:
        if direction not in {"ascending", "descending"}:
            raise ValueError(f"unsupported environment serial sort direction: {direction}")
        self.dismiss_blocking_overlays()
        self.cdp.click_element_by_script(self._environment_serial_sort_caret_script(direction))

    def wait_environment_serial_sort_state(
        self,
        expected_state: str,
        timeout_seconds: int | None = None,
    ) -> None:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "search_result_seconds", 10)
        deadline = time.time() + timeout_seconds
        last_state = ""
        while time.time() < deadline:
            last_state = self.environment_serial_sort_state()
            if last_state == expected_state:
                return
            time.sleep(0.2)
        raise TimeoutError(
            "environment serial sort state did not become expected: "
            f"expected={expected_state}, actual={last_state}"
        )

    def wait_environment_serials_sorted(
        self,
        direction: str,
        timeout_seconds: int | None = None,
    ) -> list[int]:
        if direction not in {"ascending", "descending"}:
            raise ValueError(f"unsupported environment serial sort direction: {direction}")
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "search_result_seconds", 10)
        deadline = time.time() + timeout_seconds
        last_serials: list[int] = []
        while time.time() < deadline:
            last_serials = self.environment_serials_in_current_list()
            comparable_serials = self._serials_without_leading_sort_exceptions(last_serials, direction)
            if len(comparable_serials) >= 2 and self._serials_match_sort(comparable_serials, direction):
                return comparable_serials
            time.sleep(0.5)
        raise TimeoutError(
            "environment serials did not match sort direction: "
            f"direction={direction}, serials={last_serials}"
        )

    def sortable_header_sort_buttons_visible_by_header(self) -> dict[str, bool]:
        value = self.cdp.evaluate(self._sortable_header_sort_buttons_visible_by_header_script())
        if not isinstance(value, dict):
            return {}
        return {str(key): bool(item) for key, item in value.items() if str(key).strip()}

    def wait_all_header_sort_buttons_hidden(self, timeout_seconds: int | None = None) -> dict[str, bool]:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "page_seconds", 10)
        deadline = time.time() + timeout_seconds
        last_states: dict[str, bool] = {}
        while time.time() < deadline:
            last_states = self.sortable_header_sort_buttons_visible_by_header()
            if last_states and not any(last_states.values()):
                return last_states
            time.sleep(0.3)
        raise TimeoutError(f"table header sort buttons were still visible: {last_states}")

    def wait_header_sort_buttons_visible(self, timeout_seconds: int | None = None) -> dict[str, bool]:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "page_seconds", 10)
        deadline = time.time() + timeout_seconds
        last_states: dict[str, bool] = {}
        while time.time() < deadline:
            last_states = self.sortable_header_sort_buttons_visible_by_header()
            if last_states and any(last_states.values()) and last_states.get("环境序号"):
                return last_states
            time.sleep(0.3)
        raise TimeoutError(f"table header sort buttons did not become visible: {last_states}")

    def wait_environment_tags_contain_in_current_list(
        self,
        tag_name: str,
        timeout_seconds: int | None = None,
    ) -> dict[str, list[str]]:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "search_result_seconds", 10)
        expected_tag = str(tag_name).strip()
        deadline = time.time() + timeout_seconds
        last_values: dict[str, list[str]] = {}
        while time.time() < deadline:
            last_values = self.environment_tag_values_in_current_list()
            if last_values and all(expected_tag in tags for tags in last_values.values()):
                return last_values
            time.sleep(0.5)
        raise TimeoutError(f"environment tag filter result mismatch: expected={expected_tag}, actual={last_values}")

    def environment_header_texts(self) -> list[str]:
        value = self.cdp.evaluate(
            """
            () => {
                const visible = (el) => {
                    const rect = el.getBoundingClientRect();
                    return rect.width > 0 && rect.height > 0;
                };
                return Array.from(document.querySelectorAll(".el-table__header th, thead th"))
                    .filter(visible)
                    .map((th) => (th.innerText || th.textContent || "").trim())
                    .filter(Boolean);
            }
            """
        )
        if not isinstance(value, list):
            return []
        return [self._canonical_environment_header(str(item)) for item in value if str(item).strip()]

    def environment_business_header_texts(self) -> list[str]:
        return [
            header
            for header in self.environment_header_texts()
            if header and header != "操作"
        ]

    def column_settings_button_visible(self) -> bool:
        return bool(self.cdp.evaluate(self._column_settings_button_visible_script()))

    def wait_column_settings_button_visible(self, timeout_seconds: int | None = None) -> None:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "page_seconds", 10)
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if self.column_settings_button_visible():
                return
            time.sleep(0.3)
        raise TimeoutError("column settings button did not become visible")

    def wait_column_settings_button_hidden(self, timeout_seconds: int | None = None) -> None:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "page_seconds", 10)
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if not self.column_settings_button_visible():
                return
            time.sleep(0.3)
        raise TimeoutError("column settings button did not become hidden")

    def verify_column_settings_button_clickable(self) -> None:
        self.open_column_settings()
        self.dismiss_blocking_overlays()
        self._wait_for_environment_list()

    def open_column_settings(self) -> None:
        self.dismiss_blocking_overlays()
        self.cdp.click_element_by_script(self._column_settings_button_script())
        self._wait_column_settings_dialog_visible()

    def move_column_before(self, source_text: str, target_text: str) -> None:
        self.cdp.drag_element_by_script_to_element_by_script(
            self._column_settings_sort_icon_script(source_text),
            self._column_settings_sortable_item_script(target_text),
            target_y_ratio=-0.2,
        )
        self._wait_column_settings_field_before(source_text, target_text)

    def move_column_after(self, source_text: str, target_text: str) -> None:
        self.cdp.drag_element_by_script_to_element_by_script(
            self._column_settings_sort_icon_script(source_text),
            self._column_settings_sortable_item_script(target_text),
            target_y_ratio=1.2,
        )
        self._wait_column_settings_field_after(source_text, target_text)

    def confirm_column_settings(self) -> None:
        self.cdp.click_element_by_script(self._active_overlay_button_script("确定"))
        self._wait_for_overlay_closed()
        self._wait_for_environment_list()

    def open_tag_management(self) -> None:
        # 标签管理入口在清除筛选按钮右侧，按搜索输入框同一行按钮的横向顺序定位。
        self.dismiss_blocking_overlays()
        self.clear_selected_environments()
        self._wait_for_search_input_visible()
        self.cdp.click_element_by_script(self._tag_management_button_script())
        self._wait_tag_management_dialog_visible()

    def create_tag(self, tag_name: str) -> None:
        # “标签管理”弹窗内创建标签：先点“创建标签”，再填写标签名称并点“创建”。
        self.cdp.click_element_by_script(self._tag_management_button_by_text_script("创建标签"))
        self.cdp.fill_element_by_script(self._tag_name_input_script(), tag_name)
        self.cdp.click_element_by_script(self._active_overlay_button_script("确定"))
        self.wait_tag_visible(tag_name)

    def delete_tag(self, tag_name: str) -> None:
        # 标签列表操作列第二个按钮是删除入口；删除后如出现二次确认弹窗则兼容确认。
        self.cdp.click_element_by_script(self._tag_delete_button_script(tag_name))
        self._confirm_message_box_if_present()
        self.wait_tag_absent(tag_name)

    def wait_tag_visible(self, tag_name: str, timeout_seconds: int | None = None) -> None:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "search_result_seconds", 10)
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if self._tag_exists_in_management_dialog(tag_name):
                return
            time.sleep(0.3)
        raise TimeoutError(f"tag was not visible in tag management dialog: {tag_name}")

    def wait_tag_absent(self, tag_name: str, timeout_seconds: int | None = None) -> None:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "search_result_seconds", 10)
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if not self._tag_exists_in_management_dialog(tag_name):
                return
            time.sleep(0.3)
        raise TimeoutError(f"tag was still visible in tag management dialog: {tag_name}")

    def tag_exists_in_management(self, tag_name: str) -> bool:
        return self._tag_exists_in_management_dialog(tag_name)

    def close_tag_management(self) -> None:
        self.cdp.click_element_by_script(self._tag_management_close_button_script())
        self._wait_for_overlay_closed()

    def wait_header_order(self, expected_prefix: list[str], timeout_seconds: int | None = None) -> None:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "search_result_seconds", 10)
        deadline = time.time() + timeout_seconds
        expected = [self._canonical_environment_header(item) for item in expected_prefix if str(item).strip()]
        last_headers: list[str] = []
        while time.time() < deadline:
            last_headers = self.environment_header_texts()
            if last_headers[: len(expected)] == expected:
                return
            time.sleep(0.5)
        raise TimeoutError(f"header order did not match expected prefix: expected={expected}, actual={last_headers}")

    def wait_business_headers_equal(
        self,
        expected_headers: list[str],
        timeout_seconds: int | None = None,
    ) -> None:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "search_result_seconds", 10)
        expected = [self._canonical_environment_header(item) for item in expected_headers if str(item).strip()]
        deadline = time.time() + timeout_seconds
        last_headers: list[str] = []
        while time.time() < deadline:
            last_headers = self.environment_business_header_texts()
            if last_headers == expected:
                return
            time.sleep(0.5)
        raise TimeoutError(f"business headers did not match expected: expected={expected}, actual={last_headers}")

    def wait_business_headers_include(
        self,
        expected_headers: list[str],
        timeout_seconds: int | None = None,
    ) -> list[str]:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "search_result_seconds", 10)
        expected = [self._canonical_environment_header(item) for item in expected_headers if str(item).strip()]
        deadline = time.time() + timeout_seconds
        last_headers: list[str] = []
        while time.time() < deadline:
            last_headers = self.environment_business_header_texts()
            if all(header in last_headers for header in expected):
                return last_headers
            time.sleep(0.5)
        raise TimeoutError(f"business headers did not include expected: expected={expected}, actual={last_headers}")

    def environment_row_count_in_current_page(self) -> int:
        return len(self._environment_rows())

    def pagination_size_selector_visible(self) -> bool:
        return bool(self.cdp.evaluate(self._pagination_size_selector_visible_script()))

    def wait_pagination_size_selector_visible(self, timeout_seconds: int | None = None) -> None:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "page_seconds", 10)
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if self.pagination_size_selector_visible():
                return
            time.sleep(0.3)
        raise TimeoutError("pagination size selector did not become visible")

    def wait_pagination_size_selector_hidden(self, timeout_seconds: int | None = None) -> None:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "page_seconds", 10)
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if not self.pagination_size_selector_visible():
                return
            time.sleep(0.3)
        raise TimeoutError("pagination size selector did not become hidden")

    def set_pagination_size(self, page_size_text: str) -> None:
        normalized = str(page_size_text or "").replace(" ", "").strip()
        if not normalized:
            raise ValueError("pagination page size must not be empty")
        self.dismiss_blocking_overlays()
        self.wait_pagination_size_selector_visible()
        if self.cdp.evaluate(self._pagination_size_selected_script(normalized)):
            return
        self._open_pagination_size_selector()
        self._click_visible_dropdown_item_by_normalized_text(normalized)
        self.wait_pagination_size_selected(normalized)

    def _open_pagination_size_selector(self) -> None:
        try:
            self.cdp.click_element_by_script(self._pagination_size_selector_script())
            return
        except Exception:
            point = self.cdp.evaluate(self._pagination_size_selector_center_script())
            if point:
                self.cdp.click_at(float(point["x"]), float(point["y"]))
                return
            if not self.cdp.evaluate(self._open_pagination_size_selector_script()):
                raise

    def _click_visible_dropdown_item_by_normalized_text(self, text: str) -> None:
        try:
            self.cdp.click_element_by_script(self._visible_dropdown_item_by_normalized_text_script(text))
            return
        except Exception:
            if not self.cdp.evaluate(self._click_visible_dropdown_item_by_normalized_text_script(text)):
                raise

    def wait_pagination_size_selected(self, page_size_text: str, timeout_seconds: int | None = None) -> None:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "page_seconds", 10)
        normalized = str(page_size_text or "").replace(" ", "").strip()
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if self.cdp.evaluate(self._pagination_size_selected_script(normalized)):
                return
            time.sleep(0.3)
        raise TimeoutError(f"pagination size was not selected: expected={normalized}")

    def wait_current_page_row_count_between(
        self,
        min_exclusive: int,
        max_inclusive: int,
        timeout_seconds: int | None = None,
    ) -> int:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "search_result_seconds", 10)
        deadline = time.time() + timeout_seconds
        last_count = 0
        while time.time() < deadline:
            last_count = self.environment_row_count_in_current_page()
            if min_exclusive < last_count <= max_inclusive:
                return last_count
            time.sleep(0.5)
        raise TimeoutError(
            "current page environment row count did not fall within expected range: "
            f"min_exclusive={min_exclusive}, max_inclusive={max_inclusive}, actual={last_count}"
        )

    def wait_current_page_row_count(self, expected_count: int, timeout_seconds: int | None = None) -> int:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "search_result_seconds", 10)
        deadline = time.time() + timeout_seconds
        last_count = 0
        while time.time() < deadline:
            last_count = self.environment_row_count_in_current_page()
            if last_count == expected_count:
                return last_count
            time.sleep(0.5)
        raise TimeoutError(f"current page environment row count mismatch: expected={expected_count}, actual={last_count}")

    def environment_name_by_serial(self, serial: str) -> str:
        row = self._environment_row_by_serial(serial)
        return str(row.get("name", "")).strip()

    def wait_environment_by_serial_visible(self, serial: str, timeout_seconds: int | None = None) -> None:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "search_result_seconds", 10)
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            try:
                self._environment_row_by_serial(serial)
                return
            except RuntimeError:
                time.sleep(0.5)
        raise TimeoutError(f"environment row was not visible by serial: {serial}")

    def top_environment_by_serial(self, serial: str) -> None:
        # 行内“置顶”会调用 env/batch/top；等待接口响应后再交给用例校验列表排序。
        self.click_environment_more_by_serial(serial)
        response = self.cdp.click_element_by_script_and_wait_for_response(
            self._visible_dropdown_item_script("置顶"),
            "env/batch/top",
        )
        self._assert_response_success(response, "top environment")

    def cancel_top_environment_by_serial(self, serial: str) -> None:
        # 取消置顶使用同一个 env/batch/top 接口，菜单文案变为“取消置顶”。
        self.click_environment_more_by_serial(serial)
        response = self.cdp.click_element_by_script_and_wait_for_response(
            self._visible_dropdown_item_script("取消置顶"),
            "env/batch/top",
        )
        self._assert_response_success(response, "cancel top environment")

    def wait_first_environment_serial(
        self,
        serial: str,
        timeout_seconds: int | None = None,
    ) -> None:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "search_result_seconds", 10)
        deadline = time.time() + timeout_seconds
        last_serial = ""
        while time.time() < deadline:
            last_serial = self.first_environment_serial()
            if last_serial == serial:
                return
            time.sleep(0.5)
        raise TimeoutError(f"first environment serial did not become expected: expected={serial}, actual={last_serial}")

    def wait_first_environment_serial_not(
        self,
        serial: str,
        timeout_seconds: int | None = None,
    ) -> None:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "search_result_seconds", 10)
        deadline = time.time() + timeout_seconds
        last_serial = ""
        while time.time() < deadline:
            last_serial = self.first_environment_serial()
            if last_serial != serial:
                return
            time.sleep(0.5)
        raise TimeoutError(f"first environment serial was still unexpected top serial: {last_serial}")

    def environment_action_text(self, name: str) -> str:
        row = self._environment_row(name)
        return str(row.get("action", "")).strip()

    def click_environment_action(self, name: str, action_text: str) -> None:
        self._wait_for_table_not_loading()
        self.cdp.click_element_by_script(self._environment_action_element_script(name, action_text))

    def forbidden_open_environment_dialog_visible(self) -> bool:
        return bool(self.cdp.evaluate(self._forbidden_open_environment_dialog_visible_script()))

    def wait_for_forbidden_open_environment_dialog(self, timeout_seconds: int | None = None) -> None:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "page_seconds", 10)
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if self.forbidden_open_environment_dialog_visible():
                return
            time.sleep(0.2)
        raise TimeoutError("禁止打开环境 dialog did not appear")

    def wait_no_forbidden_open_environment_dialog(self, timeout_seconds: int | None = None) -> None:
        timeout_seconds = timeout_seconds or 3
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if self.forbidden_open_environment_dialog_visible():
                raise AssertionError("禁止打开环境 dialog appeared unexpectedly")
            time.sleep(0.2)

    def close_forbidden_open_environment_dialog(self) -> None:
        self.cdp.click_element_by_script(self._forbidden_open_environment_dialog_close_button_script())
        self._wait_for_overlay_closed()

    def open_environment_failure_dialog_visible(self) -> bool:
        return bool(self.cdp.evaluate(self._open_environment_failure_dialog_visible_script()))

    def wait_open_environment_failure_dialog(self, timeout_seconds: int | None = None) -> bool:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "page_seconds", 10)
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if self.open_environment_failure_dialog_visible():
                return True
            time.sleep(0.2)
        return False

    def open_environment_failure_dialog_text(self) -> str:
        return str(self.cdp.evaluate(self._open_environment_failure_dialog_text_script()) or "").strip()

    def wait_open_environment_failure_dialog_text_contains(
        self,
        expected_text: str,
        timeout_seconds: int | None = None,
    ) -> str:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "page_seconds", 10)
        deadline = time.time() + timeout_seconds
        last_text = ""
        while time.time() < deadline:
            last_text = self.open_environment_failure_dialog_text()
            if expected_text in last_text:
                return last_text
            time.sleep(0.2)
        return last_text

    def close_open_environment_failure_dialog(self) -> None:
        self.cdp.click_element_by_script(self._open_environment_failure_dialog_close_button_script())
        self._wait_for_overlay_closed()

    def select_environments(self, names: list[str]) -> None:
        self.clear_selected_environments()
        for name in names:
            self.cdp.click_element_by_script(self._environment_checkbox_script(name))
        self._wait_selected_count(len(names))

    def select_environments_by_serials(self, serials: list[str]) -> None:
        # 批量编辑这类用例不能依赖环境名称，按环境序号逐行勾选能避免名称变更带来的误选。
        self.clear_selected_environments()
        clean_serials = self._unique_non_empty(serials)
        for serial in clean_serials:
            self.cdp.click_element_by_script(self._environment_checkbox_by_serial_script(serial))
        self._wait_selected_count(len(clean_serials))

    def select_all_environments_in_current_list(self) -> int:
        # 表头最左侧全选框只选择当前筛选结果页内的行；先清空旧选择，避免跨用例残留选择影响导出。
        self.clear_selected_environments()
        rows = self._environment_rows()
        if not rows:
            raise RuntimeError("cannot select all environments because current list is empty")
        self.cdp.click_element_by_script(self._header_select_all_checkbox_script())
        self._wait_selected_count(len(rows))
        return len(rows)

    def clear_selected_environments(self) -> None:
        # 列表选择状态会影响顶部工具栏；用例开始和切换操作前统一清掉已有选择。
        for _ in range(5):
            selected_count = int(self._selected_environment_count())
            if selected_count == 0:
                return
            self.cdp.evaluate(
                """
                () => {
                    const visible = (el) => {
                        const rect = el.getBoundingClientRect();
                        return rect.width > 0 && rect.height > 0;
                    };
                    const checked = Array.from(document.querySelectorAll(".el-checkbox.is-checked"))
                        .filter((el) => visible(el) && !el.closest("thead"));
                    for (const checkbox of checked) {
                        checkbox.click();
                    }
                }
                """
            )
            time.sleep(0.3)
        if self._selected_environment_count() != 0:
            raise TimeoutError("selected environments were not cleared")

    def click_batch_action(self, action_text: str) -> None:
        # 选中环境后顶部批量工具栏里的操作是 div 结构，不是 button；按可见文案定位可点击容器。
        self.cdp.click_element_by_script(self._batch_action_element_script(action_text))

    def delete_selected_environments_from_batch_menu(self) -> None:
        # 批量删除入口在顶部批量工具栏“更多操作”的 hover 菜单中，菜单项文案为“删除环境”。
        self.cdp.hover_element_by_script(self._batch_more_operation_script())
        self.cdp.click_element_by_script(self._batch_more_menu_item_script("删除环境"))
        self.confirm_secondary_dialog()

    def batch_set_environment_groups(self, modify_mode: str, group_names: list[str]) -> list[str]:
        # 顶部批量工具栏“更多操作”进入“设置环境分组”；弹窗内先选修改方式，再选目标分组。
        self.cdp.hover_element_by_script(self._batch_more_operation_script())
        self.cdp.click_element_by_script(self._batch_more_menu_item_script("设置环境分组"))
        self._wait_batch_set_group_dialog_visible()
        self._select_batch_environment_groups(group_names)
        selected_groups = self.batch_environment_group_selected_values()
        self.cdp.press("Escape")
        self._wait_select_dropdown_closed()
        # 选择分组会重新渲染表单，并把“修改方式”恢复成默认的“追加”。因此必须在
        # 分组下拉关闭后最后选择修改方式；用 DOM click 避免底层表格 tooltip 抢占指针。
        self._select_batch_group_modify_mode(modify_mode)
        self.cdp.click_element_by_script(self._active_overlay_button_script("确定"))
        self._wait_for_overlay_closed()
        self._wait_for_environment_list_not_loading_with_refresh_retry()
        return selected_groups

    def _select_batch_group_modify_mode(self, modify_mode: str) -> None:
        clicked = self.cdp.evaluate(
            f"""
            () => {{
                const finder = {self._batch_group_modify_mode_script(modify_mode)};
                const radio = finder();
                if (!radio) return false;
                radio.click();
                return true;
            }}
            """
        )
        if not clicked:
            raise TimeoutError(f"batch group modify mode was not found: {modify_mode}")
        self._wait_batch_group_modify_mode_selected(modify_mode)

    def batch_set_environment_tags(self, modify_mode: str, tag_names: list[str]) -> list[str]:
        self.cdp.click_element_by_script(self._batch_more_operation_script())
        self.cdp.click_element_by_script(self._batch_more_menu_item_script("编辑标签"))
        self._wait_batch_edit_tag_dialog_visible()
        self.cdp.click_element_by_script(self._batch_tag_modify_mode_script(modify_mode))
        self._wait_batch_tag_modify_mode_selected(modify_mode)
        self._select_batch_environment_tags(tag_names)
        selected_tags = self.batch_environment_tag_selected_values()
        self.cdp.press("Escape")
        self._wait_select_dropdown_closed()
        self.cdp.click_element_by_script(self._active_overlay_button_script("确定"))
        if str(modify_mode).strip() == "清空标签":
            self.confirm_secondary_dialog()
        else:
            self._wait_for_overlay_closed()
        return selected_tags

    def open_export_selected_environments_dialog(self) -> None:
        # 顶部批量工具栏“更多操作”里先展开“导出环境”，再点击二级菜单“导出所选”。
        self.cdp.hover_element_by_script(self._batch_more_operation_script())
        self.cdp.hover_element_by_script(self._batch_more_menu_item_script("导出环境"))
        self.cdp.click_element_by_script(self._batch_more_menu_item_script("导出所选"))
        self._wait_export_environment_dialog_visible()

    def confirm_export_environment(self) -> None:
        # “导出环境”弹窗确认按钮；确认后可能触发浏览器下载，也可能弹出系统保存窗口。
        self.cdp.click_element_by_script(self._active_overlay_button_script("确定"))

    def confirm_export_environment_and_save_download(
        self,
        file_path: str | Path,
        timeout_seconds: int | None = None,
    ) -> str:
        # Chromium 下载事件路径：确认导出后直接把下载文件保存到配置中的导出路径。
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "batch_export_seconds", 120)
        return self.cdp.click_element_by_script_and_save_download(
            self._active_overlay_button_script("确定"),
            file_path,
            timeout=timeout_seconds * 1000,
        )

    def wait_environments_action_text(
        self,
        names: list[str],
        action_text: str,
        timeout_seconds: int | None = None,
    ) -> None:
        default_key = "environment_open_seconds" if action_text == "关闭" else "environment_close_seconds"
        default_value = 90 if action_text in {"打开", "关闭"} else 60
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, default_key, default_value)
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            rows_by_name = {
                str(row.get("name", "")): str(row.get("action", "")).strip()
                for row in self._environment_rows()
            }
            if all(rows_by_name.get(name) == action_text for name in names):
                return
            time.sleep(0.5)
        states = {
            name: self.environment_action_text(name)
            for name in names
            if self.environment_visible_in_current_list(name)
        }
        raise TimeoutError(f"environment action text did not become {action_text}: states={states}")

    def open_environment_and_capture_pid(self, name: str, timeout_seconds: int | None = None) -> int:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "environment_open_seconds", 90)
        with self.phase_timing("environment.open_environment", name=name, timeout_seconds=timeout_seconds):
            request = self.cdp.click_element_by_script_and_wait_for_request(
                script=self._environment_action_element_script(name, "打开"),
                url_contains="/open_env",
                method="PATCH",
                timeout=timeout_seconds * 1000,
            )
            return self._pid_from_open_env_request(request)

    def resolve_environment_id(self, name: str) -> str:
        """Search the environment list and resolve the matching environment profile ID."""
        target_name = str(name or "").strip()
        if not target_name:
            raise ValueError("environment name must not be empty")
        found_ids: list[str] = []

        def _on_list_response(resp) -> None:
            if resp.request.method == "POST" and "/gin/v1/env/list" in resp.url:
                try:
                    for row in (resp.json().get("data") or {}).get("list") or []:
                        if str(row.get("name") or "").strip() == target_name:
                            rid = str(row.get("id") or "").strip()
                            if rid:
                                found_ids.append(rid)
                except Exception:
                    pass

        self.cdp.page.on("response", _on_list_response)
        try:
            self.open_list()
            self.search_environment(target_name)
        finally:
            self.cdp.page.remove_listener("response", _on_list_response)
        if not found_ids:
            raise RuntimeError(f"未能从环境列表接口解析到环境 ID: {target_name}")
        return found_ids[-1]

    def open_environment_via_ui(
        self,
        name: str,
        *,
        kernel_family: str = "firefox",
        expected_version_prefix: str | None = None,
        connect_driver: bool = False,
        close_mode: str = "ui",
        wait_app_closed: bool = True,
        ensure_closed_before_open: bool = False,
        open_timeout_seconds: int | None = None,
        close_timeout_seconds: int | None = None,
        process_timeout_seconds: int | None = None,
        cdp_timeout_seconds: int | None = None,
        cdp_probe_timeout_seconds: int | None = None,
        http_probe_timeout_seconds: int | None = None,
        driver_timeout_seconds: float = 25,
    ):
        """Open an environment by clicking 「打开」 in APP UI and return a managed handle.

        Symmetric to `open_environment_via_local_api`:
            with environment_page.open_environment_via_ui(
                env_name,
                kernel_family="firefox",
                expected_version_prefix="158",
            ) as env:
                ...
        """
        from core.environment_launcher import open_environment_via_ui

        return open_environment_via_ui(
            environment_page=self,
            environment_name=name,
            kernel_family=kernel_family,
            expected_version_prefix=expected_version_prefix,
            connect_driver=connect_driver,
            close_mode=close_mode,
            wait_app_closed=wait_app_closed,
            ensure_closed_before_open=ensure_closed_before_open,
            open_timeout_seconds=open_timeout_seconds,
            close_timeout_seconds=close_timeout_seconds,
            process_timeout_seconds=process_timeout_seconds,
            cdp_timeout_seconds=cdp_timeout_seconds,
            cdp_probe_timeout_seconds=cdp_probe_timeout_seconds,
            http_probe_timeout_seconds=http_probe_timeout_seconds,
            driver_timeout_seconds=driver_timeout_seconds,
        )

    def open_environment_via_local_api(
        self,
        name: str = "",
        *,
        profile_id: str | None = None,
        local_api: Any = None,
        connect_driver: bool = True,
        expected_browser_family: str | None = None,
        expected_version_prefix: str | None = None,
        wait_app_closed: bool = True,
        ensure_closed_before_open: bool = False,
        open_timeout_seconds: float | None = None,
        close_timeout_seconds: float | None = None,
        process_timeout_seconds: float | None = None,
        driver_timeout_seconds: float = 25,
        base_url: str | None = None,
        api_key: str | None = None,
    ):
        """Open an environment via DICloak Local Open API v2 and return a managed handle.

        Any test case can use this with a single `with` block:
            with environment_page.open_environment_via_local_api(env_name) as env:
                ...
        """
        from core.local_open_api import open_environment_via_local_api

        return open_environment_via_local_api(
            config=self.config,
            cdp_driver=self.cdp,
            environment_page=self,
            environment_name=name,
            profile_id=profile_id,
            local_api=local_api,
            connect_driver=connect_driver,
            expected_browser_family=expected_browser_family,
            expected_version_prefix=expected_version_prefix,
            wait_app_closed=wait_app_closed,
            ensure_closed_before_open=ensure_closed_before_open,
            open_timeout_seconds=open_timeout_seconds,
            close_timeout_seconds=close_timeout_seconds,
            process_timeout_seconds=process_timeout_seconds,
            driver_timeout_seconds=driver_timeout_seconds,
            base_url=base_url,
            api_key=api_key,
        )

    def close_environment_if_open(
        self,
        name: str,
        *,
        timeout_seconds: int | None = None,
        kernel_pid: int = 0,
        kernel_process_timeout: int | None = None,
        ensure_visible: bool = False,
    ) -> None:
        """Close the named environment in APP UI if it is currently running."""
        from core.process import wait_for_pid_stopped

        target_name = str(name or "").strip()
        if not target_name:
            return
        close_timeout = timeout_seconds or config_timeout_seconds(self.config, "environment_close_seconds", 90)
        process_timeout = kernel_process_timeout or config_timeout_seconds(self.config, "kernel_process_seconds", 90)
        if not self.environment_visible_in_current_list(target_name):
            if not ensure_visible:
                return
            self.open_list()
            self.search_environment_without_assert(target_name)
            if not self.environment_visible_in_current_list(target_name):
                return
        if self.environment_action_text(target_name) != "关闭":
            return
        self.click_environment_action(target_name, "关闭")
        if kernel_pid:
            wait_for_pid_stopped(kernel_pid, timeout_seconds=process_timeout)
        self.wait_environment_action_text(target_name, "打开", timeout_seconds=close_timeout)

    def close_environments_if_open(
        self,
        names: list[str],
        *,
        timeout_seconds: int | None = None,
        kernel_pids: list[int] | None = None,
        kernel_process_timeout: int | None = None,
    ) -> None:
        """Batch-close any currently open environments among `names`."""
        from core.process import wait_for_pid_stopped

        close_timeout = timeout_seconds or config_timeout_seconds(self.config, "environment_close_seconds", 90)
        process_timeout = kernel_process_timeout or config_timeout_seconds(self.config, "kernel_process_seconds", 90)
        open_names = [
            name
            for name in names
            if self.environment_visible_in_current_list(name)
            and self.environment_action_text(name) == "关闭"
        ]
        if not open_names:
            return
        self.select_environments(open_names)
        self.click_batch_action("关闭环境")
        self.confirm_secondary_dialog_if_present()
        for pid in kernel_pids or []:
            wait_for_pid_stopped(pid, timeout_seconds=process_timeout)
        self.wait_environments_action_text(open_names, "打开", timeout_seconds=close_timeout)

    def cleanup_environment_if_present(
        self,
        name: str,
        *,
        close_timeout_seconds: int | None = None,
        kernel_process_timeout: int | None = None,
    ) -> None:
        """Close (if open) and delete a single environment if it exists."""
        target_name = str(name or "").strip()
        if not target_name:
            return
        self.open_list()
        self.search_environment_without_assert(target_name)
        if not self.environment_visible_in_current_list(target_name):
            return
        self.close_environment_if_open(
            target_name,
            timeout_seconds=close_timeout_seconds,
            kernel_process_timeout=kernel_process_timeout,
        )
        self.delete_environment_from_current_list(target_name)
        self.wait_environment_absent_in_current_list(target_name)

    def cleanup_environments_by_prefix(
        self,
        prefix: str,
        *,
        close_timeout_seconds: int | None = None,
        kernel_process_timeout: int | None = None,
    ) -> None:
        """Close (if open) and delete all environments matching `prefix`."""
        target_prefix = str(prefix or "").strip()
        if not target_prefix:
            return
        self.open_list()
        self.search_environment_without_assert(target_prefix)
        existing_names = self.environment_names_by_prefix_in_current_list(target_prefix)
        for existing_name in existing_names:
            self.close_environment_if_open(
                existing_name,
                timeout_seconds=close_timeout_seconds,
                kernel_process_timeout=kernel_process_timeout,
            )
        self.delete_environments_by_prefix_from_current_list(target_prefix)
        self.wait_no_environment_by_prefix_in_current_list(target_prefix)

    def delete_environment_and_assert_absent(self, name: str) -> None:
        """Delete the environment from the list and verify it no longer appears."""
        from core.assertions import assert_true

        self.open_list()
        self.search_environment_without_assert(name)
        if self.environment_visible_in_current_list(name):
            self.delete_environment_from_current_list(name)
        self.search_environment_without_assert(name)
        assert_true(
            not self.environment_visible_in_current_list(name),
            f"环境删除后仍然存在: {name}",
        )

    def prepare_clean_firefox_environment(
        self,
        name: str,
        *,
        cleanup_prefix: str = "",
        kernel_label: str = "Firefox 158",
        version_id: str = "F158",
        start_params: str | None = None,
        data_sync_mode: str | None = None,
        custom_data_sync_items: list[str] | tuple[str, ...] | None = None,
        use_api: bool = True,
        close_timeout_seconds: int | None = None,
    ) -> str:
        """Clean stale environments and create a fresh Firefox environment ready to open."""
        from core.assertions import assert_equal
        from core.environment_create_api import (
            EnvironmentCreateApiClient,
            environment_id_from_create_response,
        )

        if cleanup_prefix:
            self.cleanup_environments_by_prefix(cleanup_prefix, close_timeout_seconds=close_timeout_seconds)
        else:
            self.cleanup_environment_if_present(name, close_timeout_seconds=close_timeout_seconds)

        created_id = ""
        if use_api:
            api = EnvironmentCreateApiClient(self.cdp)
            response = api.create_environment(
                name=name,
                browser_version_id=version_id,
                browser="FIREFOX",
                start_params=start_params,
                data_sync_mode=data_sync_mode,
                custom_data_sync_items=custom_data_sync_items,
                resolve_default_group=True,
            )
            created_id = environment_id_from_create_response(response)
            self.open_list()
            self.search_environment(name)
        else:
            self.create_environment_with_kernel(name, kernel_label)

        self.wait_environment_visible_in_current_list(name)
        assert_equal(
            self.environment_action_text(name),
            "打开",
            f"新建火狐环境未处于可打开状态: {name}",
        )
        return created_id or self.resolve_environment_id(name)

    def edit_environment_name_by_serial(self, serial: str, new_name: str) -> None:
        self.click_environment_more_by_serial(serial)
        self.click_visible_dropdown_item("编辑")
        self._wait_edit_environment_drawer_visible()
        self.fill("environment_name_input", new_name)
        self.cdp.click_element_by_script(self._active_overlay_button_script("确定"))
        self._confirm_edit_save_message_if_present()
        self._wait_for_overlay_closed()

    @staticmethod
    def _is_unresolved_group_id(value: str) -> bool:
        text = str(value or "").strip()
        return text.isdigit() and len(text) >= 15

    def _wait_edit_environment_groups_ready(self, timeout_seconds: int | None = None) -> list[str]:
        timeout = timeout_seconds if timeout_seconds is not None else config_timeout_seconds(
            self.config, "page_seconds", 10
        )
        deadline = time.time() + timeout
        last_groups: list[str] = []
        while time.time() < deadline:
            last_groups = self.create_environment_selected_groups()
            if last_groups and not any(self._is_unresolved_group_id(group) for group in last_groups):
                return last_groups
            time.sleep(0.2)
        raise TimeoutError(
            "edit environment drawer selected groups were not resolved: "
            f"actual={last_groups}"
        )

    def edit_environment_groups_by_serial(
        self,
        serial: str,
        add_groups: list[str] | None = None,
        remove_groups: list[str] | None = None,
    ) -> tuple[list[str], list[str]]:
        self.click_environment_more_by_serial(serial)
        self.click_visible_dropdown_item("编辑")
        self._wait_edit_environment_drawer_visible()
        initial_groups = self._wait_edit_environment_groups_ready()
        self._select_create_environment_groups(add_groups or [])
        self._deselect_create_environment_groups(remove_groups or [])
        final_groups = self.create_environment_selected_groups()
        self.cdp.click_element_by_script(self._active_overlay_button_script("确定"))
        self._confirm_edit_save_message_if_present()
        self._wait_for_overlay_closed()
        return initial_groups, final_groups

    def edit_environment_tags_by_serial(self, serial: str, tag_names: list[str]) -> list[str]:
        self.click_environment_more_by_serial(serial)
        self.click_visible_dropdown_item("编辑")
        self._wait_edit_environment_drawer_visible()
        self.cdp.click_element_by_script(self._create_environment_set_tag_button_script())
        expected_tags = self._unique_non_empty(tag_names)
        current_tags = self.create_environment_selected_tags()
        extra_tags = [tag for tag in current_tags if tag not in expected_tags]
        self._deselect_create_environment_tags(extra_tags)
        self._select_create_environment_tags(expected_tags)
        final_tags = self.create_environment_selected_tags()
        self.cdp.press("Escape")
        self._wait_select_dropdown_closed()
        self.cdp.click_element_by_script(self._active_overlay_button_script("确定"))
        self._confirm_edit_save_message_if_present()
        self._wait_for_overlay_closed()
        return final_tags

    def batch_environment_group_selected_values(self) -> list[str]:
        value = self.cdp.evaluate(self._batch_environment_group_selected_values_script())
        if not isinstance(value, list):
            return []
        return self._unique_non_empty([str(item).strip() for item in value])

    def batch_environment_tag_selected_values(self) -> list[str]:
        value = self.cdp.evaluate(self._batch_environment_tag_selected_values_script())
        if not isinstance(value, list):
            return []
        return self._unique_non_empty([str(item).strip() for item in value])

    def environment_group_values_by_serial(self, serial: str) -> list[str]:
        return self._parse_environment_group_text(self.environment_group_full_text_by_serial(serial))

    def environment_tag_text_by_serial(self, serial: str) -> str:
        return "\n".join(self.environment_tag_values_by_serial(serial))

    def environment_tag_values_by_serial(self, serial: str) -> list[str]:
        value = self.cdp.evaluate(self._environment_tag_values_by_serial_script(serial))
        if not isinstance(value, list):
            return []
        return self._normal_tag_values([str(item).strip() for item in value])

    def environment_tag_values_in_current_list(self) -> dict[str, list[str]]:
        values: dict[str, list[str]] = {}
        for serial in self.environment_serials_at_positions(len(self._environment_rows())):
            values[serial] = self.environment_tag_values_by_serial(serial)
        return values

    def quick_edit_environment_name_by_serial(self, serial: str, new_name: str) -> None:
        # 列表快捷编辑入口在环境名称列内，必须先点名称再点名称右侧的 edit 图标。
        self.dismiss_blocking_overlays()
        self.cdp.click_element_by_script(self._environment_name_text_by_serial_script(serial))
        self.cdp.click_element_by_script(self._environment_name_quick_edit_button_by_serial_script(serial))
        self._wait_quick_edit_environment_name_dialog_visible()
        self.cdp.fill_element_by_script(self._quick_edit_environment_name_input_script(), new_name)
        self.cdp.click_element_by_script(self._active_overlay_button_script("确定"))
        self._confirm_edit_save_message_if_present()
        self._wait_for_overlay_closed()

    def edit_environment_fixed_open_url(self, name: str, fixed_url: str) -> None:
        # 编辑环境 -> 高级设置 -> 固定打开网页。按表单标签定位 textarea，避免依赖输入框顺序。
        self.click_environment_more(name)
        self.click_visible_dropdown_item("编辑")
        self._wait_edit_environment_drawer_visible()
        self._expand_edit_environment_advanced_settings()
        self.cdp.fill_element_by_script(self._active_drawer_form_control_script("固定打开网页"), fixed_url)
        self._wait_active_drawer_form_control_value("固定打开网页", fixed_url)
        self.cdp.click_element_by_script(self._active_overlay_button_script("确定"))
        self._confirm_edit_save_message_if_present()
        self._wait_for_overlay_closed()

    def edit_environment_clear_all_local_cache_every_open_sync_cloud_data(self, name: str) -> None:
        self._edit_environment_clear_all_local_cache_every_open(name, sync_cloud_data=True)

    def edit_environment_clear_all_local_cache_every_open_no_cloud_sync_data(self, name: str) -> None:
        self._edit_environment_clear_all_local_cache_every_open(name, sync_cloud_data=False)

    def _edit_environment_clear_all_local_cache_every_open(self, name: str, *, sync_cloud_data: bool) -> None:
        self.click_environment_more(name)
        self.click_visible_dropdown_item("编辑")
        self._wait_edit_environment_drawer_visible()
        self._expand_edit_environment_advanced_settings()
        self._select_edit_environment_clear_local_cache_mode("自定义")
        self._select_active_drawer_form_select_option("清除方式", "清除本地全部缓存")
        self._select_active_drawer_form_select_option("清除频率", "每次打开环境时都清除")
        self._set_active_drawer_switch_by_text(self.CLEAR_LOCAL_CACHE_SYNC_CLOUD_TEXT, sync_cloud_data)
        self._close_select_dropdowns()
        self.cdp.click_element_by_script(self._active_overlay_button_script("确定"))
        self._confirm_edit_save_message_if_present()
        self._wait_for_overlay_closed()
        self._wait_for_environment_list_not_loading_with_refresh_retry()

    def wait_environment_name_by_serial(
        self,
        serial: str,
        expected_name: str,
        timeout_seconds: int | None = None,
    ) -> None:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "search_result_seconds", 10)
        deadline = time.time() + timeout_seconds
        last_name = ""
        while time.time() < deadline:
            try:
                last_name = self.environment_name_by_serial(serial)
                if last_name == expected_name:
                    return
            except Exception:
                pass
            time.sleep(0.5)
        raise TimeoutError(
            f"environment name did not become expected by serial: serial={serial}, "
            f"expected={expected_name}, actual={last_name}"
        )

    def open_selected_environments_and_capture_pids(
        self,
        expected_count: int,
        timeout_seconds: int | None = None,
        *,
        process_name: str | None = None,
    ) -> list[int]:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "environment_open_seconds", 90)
        resolved_process_name = str(
            process_name
            or self.config.get("test_data", {})
            .get("kernel_integrity", {})
            .get("browser_process_name", resolve_app_config(self.config).browser_process_name)
        )
        existing_pids = set(main_process_ids(resolved_process_name))
        requests = self.cdp.click_element_by_script_and_collect_requests(
            script=self._batch_action_element_script("打开环境"),
            url_contains="/open_env",
            method="PATCH",
            expected_count=expected_count,
            timeout=timeout_seconds * 1000,
            raise_on_timeout=False,
        )
        pids = [self._pid_from_open_env_request(request) for request in requests]
        if len(pids) >= expected_count:
            return pids[:expected_count]
        # 部分批量打开请求不经过当前 CDP page 事件；此时用点击前后的内核主进程 PID 差集兜底。
        fallback_pids = wait_for_new_main_process_ids(
            resolved_process_name,
            existing_pids,
            expected_count=expected_count,
            timeout_seconds=timeout_seconds,
        )
        return fallback_pids[:expected_count]


    def _environment_action_element_script(self, name: str, action_text: str) -> str:
        # 环境“打开/关闭”按钮不能全局按文案点，必须先匹配环境名称所在行，再在该行内找按钮。
        return f"""
        () => {{
            const expectedName = {name!r};
            const expectedAction = {action_text!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const rows = Array.from(document.querySelectorAll(".el-table__row, tbody tr"))
                .filter((row) => visible(row) && (row.innerText || "").includes(expectedName));
            for (const row of rows) {{
                const button = Array.from(row.querySelectorAll("button"))
                    .find((el) => visible(el) && (el.innerText || el.textContent || "").trim() === expectedAction);
                if (button) return button;
            }}
            return null;
        }}
        """

    def _environment_more_button_script(self, name: str) -> str:
        return f"""
        () => {{
            const expectedName = {name!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const clickable = (el) => {{
                if (!el) return null;
                return el.closest("button, [role='button'], .more-btn, .el-dropdown, .el-dropdown-link, span, div") || el;
            }};
            const findMore = (row) => {{
                const selectors = [
                    "button.more-btn",
                    "button:has(.icon-more)",
                    ".more-btn",
                    ".icon-more",
                    "[class*='icon-more']",
                    "[class*='more']",
                    "[aria-label*='更多']",
                    "[title*='更多']",
                    ".el-dropdown",
                    ".el-dropdown-link",
                ];
                for (const selector of selectors) {{
                    for (const el of Array.from(row.querySelectorAll(selector))) {{
                        const target = clickable(el);
                        if (visible(target)) return target;
                    }}
                }}
                const textCandidate = Array.from(row.querySelectorAll("button, [role='button'], span, div"))
                    .find((el) => {{
                        const text = (el.innerText || el.textContent || "").trim();
                        return visible(el) && ["更多", "...", "⋮"].includes(text);
                    }});
                return clickable(textCandidate);
            }};
            const rows = Array.from(document.querySelectorAll(".el-table__row, tbody tr"))
                .filter((row) => visible(row) && (row.innerText || "").includes(expectedName));
            for (const row of rows) {{
                const button = findMore(row);
                if (button) return button;
            }}
            return null;
        }}
        """

    def _environment_more_button_by_serial_script(self, serial: str) -> str:
        return f"""
        () => {{
            const expectedSerial = {serial!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const clickable = (el) => {{
                if (!el) return null;
                return el.closest("button, [role='button'], .more-btn, .el-dropdown, .el-dropdown-link, span, div") || el;
            }};
            const findMore = (row) => {{
                const selectors = [
                    "button.more-btn",
                    "button:has(.icon-more)",
                    ".more-btn",
                    ".icon-more",
                    "[class*='icon-more']",
                    "[class*='more']",
                    "[aria-label*='更多']",
                    "[title*='更多']",
                    ".el-dropdown",
                    ".el-dropdown-link",
                ];
                for (const selector of selectors) {{
                    for (const el of Array.from(row.querySelectorAll(selector))) {{
                        const target = clickable(el);
                        if (visible(target)) return target;
                    }}
                }}
                const textCandidate = Array.from(row.querySelectorAll("button, [role='button'], span, div"))
                    .find((el) => {{
                        const text = (el.innerText || el.textContent || "").trim();
                        return visible(el) && ["更多", "...", "⋮"].includes(text);
                    }});
                return clickable(textCandidate);
            }};
            const rows = Array.from(document.querySelectorAll(".el-table__row, tbody tr"))
                .filter(visible);
            for (const row of rows) {{
                const cells = Array.from(row.querySelectorAll("td"))
                    .map((cell) => (cell.innerText || cell.textContent || "").trim())
                    .filter(Boolean);
                if (cells[0] !== expectedSerial) continue;
                const button = findMore(row);
                if (button) return button;
            }}
            return null;
        }}
        """

    def _environment_serial_cell_by_serial_script(self, serial: str) -> str:
        return f"""
        () => {{
            const expectedSerial = {serial!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const rows = Array.from(document.querySelectorAll(".el-table__row, tbody tr"))
                .filter(visible);
            for (const row of rows) {{
                const rawCells = Array.from(row.querySelectorAll("td"));
                const cells = rawCells
                    .map((cell) => (cell.innerText || cell.textContent || "").trim())
                    .filter(Boolean);
                if (cells[0] !== expectedSerial) continue;
                return rawCells[0] || null;
            }}
            return null;
        }}
        """

    def _environment_row_rect_by_serial_script(self, serial: str) -> str:
        return f"""
        () => {{
            const expectedSerial = {serial!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const rows = Array.from(document.querySelectorAll(".el-table__row, tbody tr"))
                .filter(visible);
            for (const row of rows) {{
                const cells = Array.from(row.querySelectorAll("td"))
                    .map((cell) => (cell.innerText || cell.textContent || "").trim())
                    .filter(Boolean);
                if (cells[0] !== expectedSerial) continue;
                const rect = row.getBoundingClientRect();
                return {{
                    top: rect.top,
                    left: rect.left,
                    right: rect.right,
                    bottom: rect.bottom,
                    width: rect.width,
                    height: rect.height,
                }};
            }}
            return {{ width: 0 }};
        }}
        """

    def _quick_edit_entries_in_row_by_serial_script(self, serial: str) -> str:
        return f"""
        () => {{
            const expectedSerial = {serial!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const rows = Array.from(document.querySelectorAll(".el-table__row, tbody tr"))
                .filter(visible);
            for (const row of rows) {{
                const cells = Array.from(row.querySelectorAll("td"))
                    .map((cell) => (cell.innerText || cell.textContent || "").trim())
                    .filter(Boolean);
                if (cells[0] !== expectedSerial) continue;
                const rawCells = Array.from(row.querySelectorAll("td"));
                const foundColumns = [];
                rawCells.forEach((td, index) => {{
                    const icons = Array.from(td.querySelectorAll(".icon-edit")).filter(visible);
                    if (!icons.length) return;
                    for (const icon of icons) {{
                        let parent = icon.parentElement;
                        while (parent && parent !== td) {{
                            if (parent.tagName === "BUTTON" && visible(parent)) {{
                                const headers = Array.from(document.querySelectorAll(".el-table__header th, thead th"));
                                const headerCell = headers[index];
                                const headerText = headerCell
                                    ? (headerCell.innerText || headerCell.textContent || "").trim()
                                    : ("column-" + index);
                                if (!foundColumns.includes(headerText)) foundColumns.push(headerText);
                                break;
                            }}
                            parent = parent.parentElement;
                        }}
                    }}
                }});
                return {{ found: foundColumns.length > 0, columns: foundColumns }};
            }}
            return {{ found: false, columns: [] }};
        }}
        """

    def _environment_group_view_button_script(self, name: str) -> str:
        return f"""
        () => {{
            const expectedName = {name!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const rows = Array.from(document.querySelectorAll(".el-table__row, tbody tr"))
                .filter((row) => visible(row) && (row.innerText || "").includes(expectedName));
            for (const row of rows) {{
                const groupCells = Array.from(row.querySelectorAll("td"))
                    .filter((cell) => visible(cell) && (cell.innerText || "").includes("等") && (cell.innerText || "").includes("查看"));
                for (const cell of groupCells) {{
                    const button = Array.from(cell.querySelectorAll("button"))
                        .find((el) => visible(el) && (el.innerText || el.textContent || "").trim() === "查看");
                    if (button) return button;
                }}
            }}
            return null;
        }}
        """

    def _environment_group_view_button_by_serial_script(self, serial: str) -> str:
        return f"""
        () => {{
            const expectedSerial = {serial!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const rows = Array.from(document.querySelectorAll(".el-table__row, tbody tr"))
                .filter(visible);
            for (const row of rows) {{
                const cells = Array.from(row.querySelectorAll("td"))
                    .map((cell) => (cell.innerText || cell.textContent || "").trim())
                    .filter(Boolean);
                if (cells[0] !== expectedSerial) continue;
                const groupCells = Array.from(row.querySelectorAll("td"))
                    .filter((cell) => visible(cell) && (cell.innerText || "").includes("等") && (cell.innerText || "").includes("查看"));
                for (const cell of groupCells) {{
                    const button = Array.from(cell.querySelectorAll("button"))
                        .find((el) => visible(el) && (el.innerText || el.textContent || "").trim() === "查看");
                    if (button) return button;
                }}
            }}
            return null;
        }}
        """

    def _environment_name_text_by_serial_script(self, serial: str) -> str:
        return f"""
        () => {{
            const expectedSerial = {serial!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const rows = Array.from(document.querySelectorAll(".el-table__row, tbody tr"))
                .filter(visible);
            for (const row of rows) {{
                const rawCells = Array.from(row.querySelectorAll("td"));
                const cells = rawCells
                    .map((cell) => (cell.innerText || cell.textContent || "").trim())
                    .filter(Boolean);
                if (cells[0] !== expectedSerial) continue;
                const nameCell = rawCells[2];
                return nameCell?.querySelector(".sle") || nameCell || null;
            }}
            return null;
        }}
        """

    def _environment_name_quick_edit_button_by_serial_script(self, serial: str) -> str:
        return f"""
        () => {{
            const expectedSerial = {serial!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const rows = Array.from(document.querySelectorAll(".el-table__row, tbody tr"))
                .filter(visible);
            for (const row of rows) {{
                const rawCells = Array.from(row.querySelectorAll("td"));
                const cells = rawCells
                    .map((cell) => (cell.innerText || cell.textContent || "").trim())
                    .filter(Boolean);
                if (cells[0] !== expectedSerial) continue;
                const nameCell = rawCells[2];
                if (!nameCell) continue;
                return nameCell.querySelector(".edit-btn-on-hover .icon-edit")
                    || nameCell.querySelector(".edit-btn-on-hover")
                    || null;
            }}
            return null;
        }}
        """

    def _environment_serial_sort_caret_script(self, direction: str) -> str:
        return f"""
        () => {{
            const expectedDirection = {direction!r};
            const normalizeHeader = (value) => {{
                const text = String(value || "")
                    .replace(/\\s+/g, "")
                    .replace(/升序/g, "")
                    .replace(/降序/g, "")
                    .replace(/排序/g, "")
                    .replace(/[▲▼]/g, "")
                    .trim();
                const aliases = {{
                    "环境序号": ["环境序号", "序号"],
                    "环境名称": ["环境名称", "名称"],
                }};
                for (const [canonical, values] of Object.entries(aliases)) {{
                    if (values.some((item) => text === item || text.includes(item))) return canonical;
                }}
                return text;
            }};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const th = Array.from(document.querySelectorAll(".el-table__header th, thead th"))
                .filter(visible)
                .find((item) => normalizeHeader(item.innerText || item.textContent) === "环境序号");
            if (!th) return null;
            return th.querySelector(`.sort-caret.${{expectedDirection}}`) || null;
        }}
        """

    def _sortable_header_sort_buttons_visible_by_header_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            };
            const clean = (value) => String(value || "").replace(/\\s+/g, " ").trim();
            const normalizeHeader = (value) => {
                const text = clean(value)
                    .replace(/升序/g, "")
                    .replace(/降序/g, "")
                    .replace(/排序/g, "")
                    .replace(/[▲▼]/g, "")
                    .replace(/\\s+/g, "")
                    .trim();
                const aliases = {
                    "环境序号": ["环境序号", "序号"],
                    "环境名称": ["环境名称", "名称"],
                    "环境分组": ["环境分组", "分组"],
                    "备注": ["备注"],
                    "标签": ["标签"],
                    "操作": ["操作"],
                };
                for (const [canonical, values] of Object.entries(aliases)) {
                    if (values.some((item) => text === item || text.includes(item))) return canonical;
                }
                return text;
            };
            const states = {};
            const headers = Array.from(document.querySelectorAll(".el-table__header th, thead th"))
                .filter(visible);
            for (const th of headers) {
                const header = normalizeHeader(th.innerText || th.textContent);
                if (!header || header === "操作") continue;
                const controls = Array.from(th.querySelectorAll(".caret-wrapper, .sort-caret, [class*='sort']"))
                    .filter((item) => !item.classList.contains("cell"))
                    .filter(visible);
                states[header] = controls.length > 0;
            }
            return states;
        }
        """

    def _column_settings_button_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };
            const headers = Array.from(document.querySelectorAll(".el-table__header th, thead th"))
                .filter(visible);
            for (const th of headers) {
                if (!(th.innerText || th.textContent || "").includes("操作")) continue;
                const button = th.querySelector(".custom-list, .icon-custom");
                if (button && visible(button)) return button;
            }
            return Array.from(document.querySelectorAll(".custom-list, .icon-custom")).find(visible) || null;
        }
        """

    def _column_settings_button_visible_script(self) -> str:
        return """
        () => Boolean((() => {
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            };
            const headers = Array.from(document.querySelectorAll(".el-table__header th, thead th"))
                .filter(visible);
            for (const th of headers) {
                if (!(th.innerText || th.textContent || "").includes("操作")) continue;
                const button = th.querySelector(".custom-list, .icon-custom");
                if (button && visible(button)) return button;
            }
            return Array.from(document.querySelectorAll(".custom-list, .icon-custom")).find(visible) || null;
        })())
        """

    def _pagination_size_selector_script(self) -> str:
        return """
        () => {
            const selector = ".el-pagination__sizes .el-select__wrapper, .el-pagination__sizes .el-select";
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            };
            return Array.from(document.querySelectorAll(selector)).find(visible) || null;
        }
        """

    def _pagination_size_selector_visible_script(self) -> str:
        return """
        () => Boolean((() => {
            const selector = ".el-pagination__sizes .el-select__wrapper, .el-pagination__sizes .el-select";
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            };
            return Array.from(document.querySelectorAll(selector)).find(visible) || null;
        })())
        """

    def _pagination_size_selector_center_script(self) -> str:
        return """
        () => {
            const finder = () => {
                const selector = ".el-pagination__sizes .el-select__wrapper, .el-pagination__sizes .el-select";
                const visible = (el) => {
                    const style = window.getComputedStyle(el);
                    const rect = el.getBoundingClientRect();
                    return style.display !== "none"
                        && style.visibility !== "hidden"
                        && rect.width > 0
                        && rect.height > 0;
                };
                return Array.from(document.querySelectorAll(selector)).find(visible) || null;
            };
            const element = finder();
            if (!element) return null;
            element.scrollIntoView({ block: "center", inline: "center" });
            const rect = element.getBoundingClientRect();
            return { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 };
        }
        """

    def _open_pagination_size_selector_script(self) -> str:
        return """
        () => {
            const finder = () => {
                const selector = ".el-pagination__sizes .el-select__wrapper, .el-pagination__sizes .el-select";
                const visible = (el) => {
                    const style = window.getComputedStyle(el);
                    const rect = el.getBoundingClientRect();
                    return style.display !== "none"
                        && style.visibility !== "hidden"
                        && rect.width > 0
                        && rect.height > 0;
                };
                return Array.from(document.querySelectorAll(selector)).find(visible) || null;
            };
            const wrapper = finder();
            if (!wrapper) return false;
            const targets = [
                wrapper,
                wrapper.querySelector?.("input"),
                wrapper.querySelector?.(".el-select__caret"),
            ].filter(Boolean);
            for (const target of targets) {
                target.scrollIntoView?.({ block: "center", inline: "center" });
                for (const type of ["pointerdown", "mousedown", "mouseup", "click"]) {
                    target.dispatchEvent(new MouseEvent(type, {
                        bubbles: true,
                        cancelable: true,
                        view: window,
                    }));
                }
                target.focus?.();
            }
            return true;
        }
        """

    def _pagination_size_selected_script(self, page_size_text: str) -> str:
        return f"""
        () => {{
            const expectedText = {page_size_text!r};
            const normalize = (value) => String(value || "").replace(/\\s+/g, "").trim();
            const visible = (el) => {{
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            }};
            const size = Array.from(document.querySelectorAll(".el-pagination__sizes"))
                .filter(visible)
                .find((item) => normalize(item.innerText || item.textContent).includes(expectedText));
            return Boolean(size);
        }}
        """

    def _visible_dropdown_item_by_normalized_text_script(self, text: str) -> str:
        return f"""
        () => {{
            const expectedText = {text!r};
            const normalize = (value) => String(value || "").replace(/\\s+/g, "").trim();
            const visible = (el) => {{
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            }};
            const items = Array.from(document.querySelectorAll(".el-select-dropdown__item, .el-dropdown-menu__item, li"))
                .filter((el) => visible(el))
                .filter((el) => normalize(el.innerText || el.textContent) === expectedText);
            return items[items.length - 1] || null;
        }}
        """

    def _click_visible_dropdown_item_by_normalized_text_script(self, text: str) -> str:
        return f"""
        () => {{
            const expectedText = {text!r};
            const normalize = (value) => String(value || "").replace(/\\s+/g, "").trim();
            const visible = (el) => {{
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            }};
            const items = Array.from(document.querySelectorAll(".el-select-dropdown__item, .el-dropdown-menu__item, li"))
                .filter((el) => visible(el))
                .filter((el) => normalize(el.innerText || el.textContent) === expectedText);
            const item = items[items.length - 1] || null;
            if (!item) return false;
            item.scrollIntoView?.({{ block: "center", inline: "center" }});
            for (const type of ["pointerdown", "mousedown", "mouseup", "click"]) {{
                item.dispatchEvent(new MouseEvent(type, {{
                    bubbles: true,
                    cancelable: true,
                    view: window,
                }}));
            }}
            return true;
        }}
        """

    def _tag_management_button_by_text_script(self, text: str) -> str:
        return f"""
        () => {{
            const expectedText = {text!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const dialogs = Array.from(document.querySelectorAll(".el-dialog"))
                .filter((dialog) => visible(dialog) && (dialog.innerText || "").includes("标签"));
            for (const dialog of dialogs.reverse()) {{
                const buttons = Array.from(dialog.querySelectorAll("button"))
                    .filter((button) => visible(button) && (button.innerText || button.textContent || "").trim() === expectedText);
                if (buttons.length) return buttons[buttons.length - 1];
            }}
            return null;
        }}
        """

    def _tag_name_input_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };
            const dialogs = Array.from(document.querySelectorAll(".el-dialog"))
                .filter((dialog) => visible(dialog) && (dialog.innerText || "").includes("创建标签"));
            for (const dialog of dialogs.reverse()) {
                const labels = Array.from(dialog.querySelectorAll("label, .el-form-item__label"))
                    .filter((el) => visible(el) && (el.innerText || el.textContent || "").trim() === "标签名称");
                for (const label of labels) {
                    const formItem = label.closest(".el-form-item");
                    const input = formItem?.querySelector("input");
                    if (input && visible(input)) return input;
                }
                const input = Array.from(dialog.querySelectorAll("input"))
                    .find((el) => visible(el) && ["标签名称", "请输入标签名称", "请输入"].includes(el.getAttribute("placeholder") || ""));
                if (input) return input;
            }
            return null;
        }
        """

    def _tag_delete_button_script(self, tag_name: str) -> str:
        return f"""
        () => {{
            const expectedName = {tag_name!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const dialogs = Array.from(document.querySelectorAll(".el-dialog"))
                .filter((dialog) => visible(dialog) && (dialog.innerText || "").includes("标签管理"));
            for (const dialog of dialogs.reverse()) {{
                const rows = Array.from(dialog.querySelectorAll(".el-table__row, tbody tr"))
                    .filter((row) => visible(row) && (row.innerText || "").includes(expectedName));
                for (const row of rows) {{
                    const buttons = Array.from(row.querySelectorAll("button"))
                        .filter((button) => visible(button));
                    if (buttons.length >= 2) return buttons[1];
                    const clickables = Array.from(row.querySelectorAll(".tw-cursor-pointer, i, svg"))
                        .filter((el) => visible(el));
                    if (clickables.length >= 2) return clickables[1];
                }}
            }}
            return null;
        }}
        """

    def _tag_management_close_button_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };
            const dialogs = Array.from(document.querySelectorAll(".el-dialog"))
                .filter((dialog) => visible(dialog) && (dialog.innerText || "").includes("标签管理"));
            const dialog = dialogs[dialogs.length - 1];
            if (!dialog) return null;
            return dialog.querySelector(".el-dialog__headerbtn, button[aria-label='Close']") || null;
        }
        """

    def _column_settings_sortable_item_script(self, field_text: str) -> str:
        return f"""
        () => {{
            const expectedText = {field_text!r};
            const dialogTitles = {list(self.COLUMN_SETTINGS_DIALOG_TITLES)!r};
            const normalizeField = (value) => {{
                const text = String(value || "").replace(/\\s+/g, "").trim();
                const aliases = {{
                    "环境序号": ["环境序号", "序号"],
                    "环境名称": ["环境名称", "名称"],
                    "环境分组": ["环境分组", "分组"],
                    "备注": ["备注"],
                    "标签": ["标签"],
                }};
                for (const [canonical, values] of Object.entries(aliases)) {{
                    if (values.some((item) => text === item)) return canonical;
                }}
                return text;
            }};
            const expectedCanonical = normalizeField(expectedText);
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const dialogs = Array.from(document.querySelectorAll(".el-dialog"))
                .filter((dialog) => visible(dialog) && dialogTitles.some((title) => (dialog.innerText || "").includes(title)));
            for (const dialog of dialogs.reverse()) {{
                const item = Array.from(dialog.querySelectorAll(".sortable"))
                    .find((el) => visible(el) && normalizeField(el.innerText || el.textContent) === expectedCanonical);
                if (item) return item;
            }}
            return null;
        }}
        """

    def _column_settings_sort_icon_script(self, field_text: str) -> str:
        return f"""
        () => {{
            const expectedText = {field_text!r};
            const dialogTitles = {list(self.COLUMN_SETTINGS_DIALOG_TITLES)!r};
            const normalizeField = (value) => {{
                const text = String(value || "").replace(/\\s+/g, "").trim();
                const aliases = {{
                    "环境序号": ["环境序号", "序号"],
                    "环境名称": ["环境名称", "名称"],
                    "环境分组": ["环境分组", "分组"],
                    "备注": ["备注"],
                    "标签": ["标签"],
                }};
                for (const [canonical, values] of Object.entries(aliases)) {{
                    if (values.some((item) => text === item)) return canonical;
                }}
                return text;
            }};
            const expectedCanonical = normalizeField(expectedText);
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const dialogs = Array.from(document.querySelectorAll(".el-dialog"))
                .filter((dialog) => visible(dialog) && dialogTitles.some((title) => (dialog.innerText || "").includes(title)));
            for (const dialog of dialogs.reverse()) {{
                const item = Array.from(dialog.querySelectorAll(".sortable"))
                    .find((el) => visible(el) && normalizeField(el.innerText || el.textContent) === expectedCanonical);
                if (!item) continue;
                return item.querySelector(".sortable-icon, .icon-sort") || item;
            }}
            return null;
        }}
        """

    def _environment_checkbox_script(self, name: str) -> str:
        return f"""
        () => {{
            const expectedName = {name!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const rows = Array.from(document.querySelectorAll(".el-table__row, tbody tr"))
                .filter((row) => visible(row) && (row.innerText || "").includes(expectedName));
            for (const row of rows) {{
                const checkbox = Array.from(row.querySelectorAll(".el-checkbox, label"))
                    .find((el) => visible(el));
                if (checkbox && !checkbox.classList.contains("is-checked")) return checkbox;
            }}
            return null;
        }}
        """

    def _environment_checkbox_by_serial_script(self, serial: str) -> str:
        # 环境列表行选择框：按第一列环境序号精确定位，避免名称重复或名称被编辑时误选。
        return f"""
        () => {{
            const expectedSerial = {serial!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const rows = Array.from(document.querySelectorAll(".el-table__row, tbody tr"))
                .filter((row) => visible(row));
            for (const row of rows) {{
                let cells = Array.from(row.querySelectorAll("td"))
                    .map((cell) => (cell.innerText || cell.textContent || "").trim())
                    .filter(Boolean);
                if (!cells.length) {{
                    cells = Array.from(row.querySelectorAll(".cell"))
                        .map((cell) => (cell.innerText || cell.textContent || "").trim())
                        .filter(Boolean);
                }}
                if ((cells[0] || "") !== expectedSerial) continue;
                const checkbox = Array.from(row.querySelectorAll(".el-checkbox, label"))
                    .find((el) => visible(el));
                if (!checkbox) return null;
                const wrapper = checkbox.closest(".el-checkbox") || checkbox;
                if (wrapper.classList.contains("is-checked")) return null;
                return checkbox;
            }}
            return null;
        }}
        """

    def _header_select_all_checkbox_script(self) -> str:
        # 环境列表表头最左侧 checkbox，用于批量导出/删除等当前列表全选操作。
        return """
        () => {
            const visible = (el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };
            const headers = Array.from(document.querySelectorAll(".el-table__header-wrapper, thead"))
                .filter(visible);
            for (const header of headers) {
                const checkbox = Array.from(header.querySelectorAll(".el-checkbox, label"))
                    .find((el) => visible(el));
                if (checkbox) return checkbox;
            }
            return null;
        }
        """

    def _expand_create_environment_fingerprint_settings(self) -> None:
        if self._create_environment_fingerprint_settings_expanded():
            return
        self.cdp.click_element_by_script(self._collapsed_active_drawer_collapse_header_script("指纹设置"))
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            if self._create_environment_fingerprint_settings_expanded():
                return
            time.sleep(0.2)
        raise TimeoutError("create environment fingerprint settings did not expand")

    def _expand_more_fingerprint_settings(self) -> None:
        if self._browser_kernel_select_visible():
            return
        self.cdp.click_element_by_script(self._more_fingerprint_button_script())
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            if self._browser_kernel_select_visible():
                return
            time.sleep(0.2)
        raise TimeoutError("more fingerprint settings did not expand")

    @staticmethod
    def _parse_browser_kernel_label(kernel_label: str) -> dict[str, object]:
        raw = str(kernel_label or "").strip()
        lower = raw.lower()
        version_match = re.search(r"(\d+(?:\.\d+)*)", raw)
        version = version_match.group(1) if version_match else ""

        if any(token in lower for token in ("firefox", "火狐")):
            engine = "firefox"
            button_prefixes = ["Firefox", "火狐"]
            option_candidates = [raw]
            display_candidates = [raw]
            if version:
                for candidate in (f"Firefox {version}", f"FirefoxBrowser {version}", f"火狐 {version}"):
                    if candidate not in option_candidates:
                        option_candidates.append(candidate)
                for candidate in (f"Firefox {version}", f"火狐 {version}"):
                    if candidate not in display_candidates:
                        display_candidates.append(candidate)
        elif any(token in lower for token in ("chrome", "chromium")):
            engine = "chromium"
            button_prefixes = ["Chromium", "Chrome"]
            option_candidates = [raw]
            display_candidates = [raw]
            if version:
                for candidate in (f"ChromeBrowser {version}", f"Chromium {version}"):
                    if candidate not in option_candidates:
                        option_candidates.append(candidate)
                for candidate in (f"Chromium {version}", f"ChromeBrowser {version}"):
                    if candidate not in display_candidates:
                        display_candidates.append(candidate)
        else:
            engine = ""
            button_prefixes = [raw] if raw else []
            option_candidates = [raw] if raw else []
            display_candidates = [raw] if raw else []

        return {
            "raw": raw,
            "engine": engine,
            "version": version,
            "button_prefixes": button_prefixes,
            "option_candidates": option_candidates,
            "display_candidates": display_candidates,
        }

    def _select_create_environment_kernel(self, kernel_label: str) -> None:
        if self._browser_kernel_ui_mode() == "dropdown_buttons":
            self._select_create_environment_kernel_dropdown_button(kernel_label)
            return
        self.cdp.click_element_by_script(self._browser_kernel_select_script())
        self.cdp.click_element_by_script(self._select_dropdown_option_script(kernel_label))
        self._wait_create_environment_kernel_selected(kernel_label)

    def _select_create_environment_kernel_dropdown_button(self, kernel_label: str) -> None:
        spec = self._parse_browser_kernel_label(kernel_label)
        button_prefixes = list(spec["button_prefixes"])
        option_candidates = list(spec["option_candidates"])
        version = str(spec["version"] or "")

        if self._is_browser_kernel_selected(kernel_label):
            self._close_browser_kernel_dropdown_if_open(button_prefixes)
            return

        if not self._browser_kernel_engine_button_expanded(button_prefixes):
            self.cdp.click_element_by_script(self._browser_kernel_engine_button_script(button_prefixes))

        if version:
            option_script = self._browser_kernel_dropdown_menu_option_script(
                button_prefixes,
                option_candidates,
            )
            try:
                self.cdp.click_element_by_script(option_script, timeout=3000)
            except TimeoutError:
                self.cdp.click_element_by_script(self._browser_kernel_engine_button_script(button_prefixes))
                self.cdp.click_element_by_script(option_script, timeout=3000)
        else:
            self._close_browser_kernel_dropdown_if_open(button_prefixes)

        self._wait_create_environment_kernel_selected(kernel_label)

    def _close_browser_kernel_dropdown_if_open(self, button_prefixes: list[str]) -> None:
        if self._browser_kernel_engine_button_expanded(button_prefixes):
            self.cdp.press("Escape")
            time.sleep(0.2)

    def create_environment_selected_groups(self) -> list[str]:
        value = self.cdp.evaluate(self._create_environment_group_selected_values_script())
        if not isinstance(value, list):
            return []
        return self._unique_non_empty([str(item).strip() for item in value])

    def _active_environment_name_input_value(self) -> str:
        return str(self.cdp.evaluate(self._active_environment_name_input_value_script()) or "").strip()

    def create_environment_selected_tags(self) -> list[str]:
        value = self.cdp.evaluate(self._create_environment_tag_selected_values_script())
        if not isinstance(value, list):
            return []
        return self._normal_tag_values([str(item).strip() for item in value])

    def _select_create_environment_groups(self, group_names: list[str]) -> None:
        # 创建环境抽屉里“环境分组”是多选控件；已默认选中的分组只记录并保留，不重复点击避免反选。
        for group_name in self._unique_non_empty(group_names):
            if group_name in self.create_environment_selected_groups():
                continue
            selected = False
            for _ in range(3):
                if not self._dropdown_option_visible(group_name):
                    self._open_create_environment_group_select()
                try:
                    self.cdp.click_element_by_script(self._select_dropdown_option_script(group_name), timeout=3000)
                    self._wait_create_environment_groups_selected([group_name])
                    selected = True
                    break
                except TimeoutError:
                    time.sleep(0.3)
            if not selected:
                raise TimeoutError(f"create environment group was not selected: {group_name}")
        self._wait_create_environment_groups_selected(group_names)

    def _deselect_create_environment_groups(self, group_names: list[str]) -> None:
        # 编辑环境还原分组时，已选项需要在同一个多选下拉中再次点击才能取消。
        for group_name in self._unique_non_empty(group_names):
            if group_name not in self.create_environment_selected_groups():
                continue
            deselected = False
            for _ in range(3):
                if not self._dropdown_option_visible(group_name):
                    self._open_create_environment_group_select()
                try:
                    self.cdp.click_element_by_script(self._select_dropdown_option_script(group_name), timeout=3000)
                    self._wait_create_environment_groups_not_selected([group_name])
                    deselected = True
                    break
                except TimeoutError:
                    time.sleep(0.3)
            if not deselected:
                raise TimeoutError(f"create environment group was not deselected: {group_name}")

    def _clear_create_environment_groups(self) -> None:
        self._close_select_dropdowns()
        for _ in range(12):
            selected_groups = self._create_environment_group_chip_values()
            if not selected_groups:
                return
            clicked = bool(self.cdp.evaluate(self._click_first_create_environment_group_close_script()))
            if not clicked:
                raise TimeoutError(f"create environment group close button was not found: selected={selected_groups}")
            time.sleep(0.3)
            self._close_select_dropdowns()
        remaining_groups = self._create_environment_group_chip_values()
        if remaining_groups:
            raise TimeoutError(f"create environment groups were not cleared: actual={remaining_groups}")
        selected_groups = self.create_environment_selected_groups()
        if selected_groups:
            self._deselect_create_environment_groups(selected_groups)
            self._close_select_dropdowns()
        selected_groups = self.create_environment_selected_groups()
        if selected_groups:
            raise TimeoutError(f"create environment selected groups were not cleared: actual={selected_groups}")

    def _create_environment_group_chip_values(self) -> list[str]:
        value = self.cdp.evaluate(self._create_environment_group_chip_values_script())
        if not isinstance(value, list):
            return []
        return self._unique_non_empty([str(item).strip() for item in value])

    def _close_select_dropdowns(self) -> None:
        for _ in range(5):
            visible_count = int(
                self.cdp.evaluate(
                    """
                    () => {
                        const visible = (el) => {
                            const rect = el.getBoundingClientRect();
                            return rect.width > 0 && rect.height > 0;
                        };
                        return Array.from(document.querySelectorAll(".el-select__popper, .el-popper"))
                            .filter((popper) => visible(popper) && popper.querySelector(".el-select-dropdown__item"))
                            .length;
                    }
                    """
                )
                or 0
            )
            if visible_count == 0:
                return
            self.cdp.press("Escape")
            time.sleep(0.2)

    def _wait_create_environment_groups_selected(self, expected_groups: list[str]) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        expected = set(self._unique_non_empty(expected_groups))
        last_groups: list[str] = []
        while time.time() < deadline:
            last_groups = self.create_environment_selected_groups()
            if expected.issubset(set(last_groups)):
                return
            time.sleep(0.2)
        raise TimeoutError(f"create environment groups were not selected: expected={sorted(expected)}, actual={last_groups}")

    def _wait_create_environment_groups_not_selected(self, unexpected_groups: list[str]) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        unexpected = set(self._unique_non_empty(unexpected_groups))
        last_groups: list[str] = []
        while time.time() < deadline:
            last_groups = self.create_environment_selected_groups()
            if unexpected.isdisjoint(set(last_groups)):
                return
            time.sleep(0.2)
        raise TimeoutError(
            f"create environment groups were still selected: unexpected={sorted(unexpected)}, actual={last_groups}"
        )

    def _select_create_environment_tags(self, tag_names: list[str]) -> None:
        # 创建环境抽屉里“设置标签”是可搜索多选控件；逐个输入标签名并选择下拉项。
        for tag_name in self._unique_non_empty(tag_names):
            if tag_name in self.create_environment_selected_tags():
                continue
            selected = False
            for _ in range(3):
                self.cdp.fill_element_by_script(self._create_environment_tag_input_script(), tag_name)
                time.sleep(0.3)
                try:
                    self.cdp.click_element_by_script(self._create_environment_tag_option_script(tag_name), timeout=3000)
                    self._wait_create_environment_tags_selected([tag_name])
                    selected = True
                    break
                except TimeoutError:
                    self._open_create_environment_tag_select()
                    time.sleep(0.3)
            if not selected:
                raise TimeoutError(f"create environment tag was not selected: {tag_name}")
        self._wait_create_environment_tags_selected(tag_names)

    def _deselect_create_environment_tags(self, tag_names: list[str]) -> None:
        for tag_name in self._unique_non_empty(tag_names):
            if tag_name not in self.create_environment_selected_tags():
                continue
            deselected = False
            try:
                self.cdp.click_element_by_script(
                    self._create_environment_selected_tag_close_script(tag_name),
                    timeout=1500,
                )
                self._wait_create_environment_tags_not_selected([tag_name])
                deselected = True
            except TimeoutError:
                pass
            if deselected:
                continue
            for _ in range(3):
                self.cdp.fill_element_by_script(self._create_environment_tag_input_script(), tag_name)
                time.sleep(0.3)
                try:
                    self.cdp.click_element_by_script(self._create_environment_tag_option_script(tag_name), timeout=3000)
                    self._wait_create_environment_tags_not_selected([tag_name])
                    deselected = True
                    break
                except TimeoutError:
                    self._open_create_environment_tag_select()
                    time.sleep(0.3)
            if not deselected:
                raise TimeoutError(f"create environment tag was not deselected: {tag_name}")

    def _wait_create_environment_tags_selected(self, expected_tags: list[str]) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        expected = set(self._unique_non_empty(expected_tags))
        last_tags: list[str] = []
        while time.time() < deadline:
            last_tags = self.create_environment_selected_tags()
            if expected.issubset(set(last_tags)):
                return
            selected_count = self._selected_tag_count_from_values(last_tags)
            if selected_count >= len(expected):
                return
            time.sleep(0.2)
        raise TimeoutError(f"create environment tags were not selected: expected={sorted(expected)}, actual={last_tags}")

    def _wait_create_environment_tags_not_selected(self, unexpected_tags: list[str]) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        unexpected = set(self._unique_non_empty(unexpected_tags))
        last_tags: list[str] = []
        while time.time() < deadline:
            last_tags = self.create_environment_selected_tags()
            if unexpected.isdisjoint(set(last_tags)):
                return
            time.sleep(0.2)
        raise TimeoutError(
            f"create environment tags were still selected: unexpected={sorted(unexpected)}, actual={last_tags}"
        )

    def _selected_tag_count_from_values(self, values: list[str]) -> int:
        for value in values:
            text = str(value).strip()
            if not text.startswith("设置标签"):
                continue
            try:
                return int(text.split("(", 1)[1].split(")", 1)[0])
            except (IndexError, ValueError):
                continue
        return 0

    def _open_create_environment_tag_select(self) -> None:
        opened = self.cdp.evaluate(self._open_create_environment_tag_select_script())
        if not opened:
            raise TimeoutError("create environment tag select was not opened")

    def _select_batch_environment_groups(self, group_names: list[str]) -> None:
        # 批量设置环境分组弹窗里的“环境分组”同样是 Element Plus 多选控件。
        for group_name in self._unique_non_empty(group_names):
            if group_name in self.batch_environment_group_selected_values():
                continue
            selected = False
            for _ in range(3):
                if not self._dropdown_option_visible(group_name):
                    self._open_batch_environment_group_select()
                try:
                    self.cdp.click_element_by_script(self._select_dropdown_option_script(group_name), timeout=3000)
                    self._wait_batch_environment_groups_selected([group_name])
                    selected = True
                    break
                except TimeoutError:
                    time.sleep(0.3)
            if not selected:
                raise TimeoutError(f"batch environment group was not selected: {group_name}")
        self._wait_batch_environment_groups_selected(group_names)

    def _select_batch_environment_tags(self, tag_names: list[str]) -> None:
        for tag_name in self._unique_non_empty(tag_names):
            if tag_name in self.batch_environment_tag_selected_values():
                continue
            selected = False
            for _ in range(3):
                self.cdp.fill_element_by_script(self._batch_environment_tag_input_script(), tag_name)
                time.sleep(0.3)
                try:
                    self.cdp.click_element_by_script(self._create_environment_tag_option_script(tag_name), timeout=3000)
                    self._wait_batch_environment_tags_selected([tag_name])
                    selected = True
                    break
                except TimeoutError:
                    self._open_batch_environment_tag_select()
                    time.sleep(0.3)
            if not selected:
                raise TimeoutError(f"batch environment tag was not selected: {tag_name}")
        self._wait_batch_environment_tags_selected(tag_names)

    def _wait_batch_environment_groups_selected(self, expected_groups: list[str]) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        expected = set(self._unique_non_empty(expected_groups))
        last_groups: list[str] = []
        while time.time() < deadline:
            last_groups = self.batch_environment_group_selected_values()
            if expected.issubset(set(last_groups)):
                return
            time.sleep(0.2)
        raise TimeoutError(f"batch environment groups were not selected: expected={sorted(expected)}, actual={last_groups}")

    def _wait_batch_environment_tags_selected(self, expected_tags: list[str]) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        expected = set(self._unique_non_empty(expected_tags))
        last_tags: list[str] = []
        while time.time() < deadline:
            last_tags = self.batch_environment_tag_selected_values()
            if expected.issubset(set(last_tags)):
                return
            time.sleep(0.2)
        raise TimeoutError(f"batch environment tags were not selected: expected={sorted(expected)}, actual={last_tags}")

    def _open_batch_environment_group_select(self) -> None:
        # 弹窗多选框普通 click 也可能不展开，复用 pointer/mouse 事件链打开下拉。
        opened = self.cdp.evaluate(self._open_batch_environment_group_select_script())
        if not opened:
            raise TimeoutError("batch environment group select was not opened")
        time.sleep(0.3)

    def _open_batch_environment_tag_select(self) -> None:
        opened = self.cdp.evaluate(self._open_batch_environment_tag_select_script())
        if not opened:
            raise TimeoutError("batch environment tag select was not opened")
        time.sleep(0.3)

    def _open_create_environment_group_select(self) -> None:
        # 该多选框普通 click 不一定展开，Element Plus 需要 pointer/mouse 事件链触发内部 popper。
        opened = self.cdp.evaluate(self._open_create_environment_group_select_script())
        if not opened:
            raise TimeoutError("create environment group select was not opened")
        time.sleep(0.3)

    def _dropdown_option_visible(self, text: str) -> bool:
        return bool(self.cdp.evaluate(self._dropdown_option_visible_script(text)))

    def _wait_select_dropdown_closed(self) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            visible_count = self.cdp.evaluate(
                """
                () => {
                    const visible = (el) => {
                        const rect = el.getBoundingClientRect();
                        return rect.width > 0 && rect.height > 0;
                    };
                    return Array.from(document.querySelectorAll(".el-select__popper, .el-popper"))
                        .filter((popper) => visible(popper) && popper.querySelector(".el-select-dropdown__item"))
                        .length;
                }
                """
            )
            if int(visible_count or 0) == 0:
                return
            self.cdp.press("Escape")
            time.sleep(0.2)
        raise TimeoutError("select dropdown did not close")

    def _expand_create_environment_advanced_settings(self) -> None:
        if self._create_environment_advanced_settings_expanded():
            return
        self.cdp.click_element_by_script(self._collapsed_active_drawer_collapse_header_script("高级设置"))
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            if self._create_environment_advanced_settings_expanded():
                return
            time.sleep(0.2)
        raise TimeoutError("create environment advanced settings did not expand")

    def _create_environment_advanced_settings_expanded(self) -> bool:
        return bool(self.cdp.evaluate(self._active_drawer_collapse_item_expanded_script("高级设置", "数据同步")))

    def _select_create_environment_data_sync_mode(self, mode: str) -> None:
        if self._create_environment_data_sync_mode_selected(mode):
            return
        self.cdp.click_element_by_script(self._active_drawer_form_radio_button_script("数据同步", mode))
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            if self._create_environment_data_sync_mode_selected(mode):
                return
            time.sleep(0.2)
        raise TimeoutError(f"create environment data sync mode was not selected: {mode}")

    def _create_environment_data_sync_mode_selected(self, mode: str) -> bool:
        return bool(self.cdp.evaluate(self._active_drawer_form_radio_button_selected_script("数据同步", mode)))

    def _set_create_environment_data_sync_options(self, enabled_options: list[str]) -> None:
        expected = set(self._unique_non_empty(enabled_options))
        unknown = expected - set(self.CREATE_ENVIRONMENT_DATA_SYNC_OPTIONS)
        if unknown:
            raise ValueError(f"unsupported create environment data sync options: {sorted(unknown)}")

        for option in self.CREATE_ENVIRONMENT_DATA_SYNC_OPTIONS:
            should_enable = option in expected
            if self._create_environment_data_sync_option_checked(option) == should_enable:
                continue
            self.cdp.click_element_by_script(self._active_drawer_form_checkbox_script("数据同步", option))
            self._wait_create_environment_data_sync_option_checked(option, should_enable)

        selected = set(self.create_environment_selected_data_sync_options())
        if selected != expected:
            raise AssertionError(
                "create environment custom data sync options were not exact: "
                f"expected={sorted(expected)}, actual={sorted(selected)}"
            )

    def create_environment_selected_data_sync_options(self) -> list[str]:
        value = self.cdp.evaluate(self._create_environment_data_sync_selected_options_script())
        if not isinstance(value, list):
            return []
        return self._unique_non_empty([str(item).strip() for item in value])

    def _disable_create_environment_data_sync_options(self, disabled_options: list[str]) -> None:
        disabled = set(self._unique_non_empty(disabled_options))
        unknown = disabled - set(self.CREATE_ENVIRONMENT_DATA_SYNC_OPTIONS)
        if unknown:
            raise ValueError(f"unsupported create environment data sync options: {sorted(unknown)}")

        for option in disabled:
            if not self._create_environment_data_sync_option_checked(option):
                continue
            self.cdp.click_element_by_script(self._active_drawer_form_checkbox_script("数据同步", option))
            self._wait_create_environment_data_sync_option_checked(option, False)

        selected = set(self.create_environment_selected_data_sync_options())
        still_enabled = selected & disabled
        if still_enabled:
            raise AssertionError(
                "create environment custom data sync options were not disabled: "
                f"disabled={sorted(disabled)}, actual={sorted(selected)}"
            )

    def _create_environment_data_sync_option_checked(self, option: str) -> bool:
        return bool(self.cdp.evaluate(self._active_drawer_form_checkbox_checked_script("数据同步", option)))

    def _wait_create_environment_data_sync_option_checked(self, option: str, expected: bool) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            if self._create_environment_data_sync_option_checked(option) == expected:
                return
            time.sleep(0.2)
        raise TimeoutError(f"create environment data sync option state did not become expected: {option}={expected}")

    def _enable_create_environment_one_way_sync(self) -> None:
        if self._create_environment_one_way_sync_enabled():
            return
        self.cdp.click_element_by_script(self._create_environment_one_way_sync_switch_script())
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            if self._create_environment_one_way_sync_enabled():
                return
            time.sleep(0.2)
        raise TimeoutError("create environment one-way sync switch was not enabled")

    def _create_environment_one_way_sync_enabled(self) -> bool:
        return bool(self.cdp.evaluate(self._create_environment_one_way_sync_enabled_script()))

    def _wait_create_environment_one_way_sync_whitelist_visible(self) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            if self.cdp.evaluate(self._create_environment_one_way_sync_whitelist_visible_script()):
                return
            time.sleep(0.2)
        raise TimeoutError("create environment one-way sync whitelist did not appear")

    def _clear_create_environment_one_way_sync_whitelist(self) -> None:
        self._close_select_dropdowns()
        for _ in range(12):
            selected_groups = self.create_environment_one_way_sync_whitelist_values()
            if not selected_groups:
                return
            clicked = bool(self.cdp.evaluate(self._click_first_create_environment_one_way_sync_whitelist_close_script()))
            if not clicked:
                raise TimeoutError(
                    "create environment one-way sync whitelist close button was not found: "
                    f"selected={selected_groups}"
                )
            time.sleep(0.3)
            self._close_select_dropdowns()
        remaining_groups = self.create_environment_one_way_sync_whitelist_values()
        if remaining_groups:
            raise TimeoutError(f"create environment one-way sync whitelist was not cleared: actual={remaining_groups}")

    def _select_create_environment_one_way_sync_whitelist(self, group_names: list[str]) -> None:
        for group_name in self._unique_non_empty(group_names):
            if group_name in self.create_environment_one_way_sync_whitelist_values():
                continue
            selected = False
            for _ in range(3):
                if not self._dropdown_option_visible(group_name):
                    self.cdp.click_element_by_script(self._create_environment_one_way_sync_whitelist_select_script())
                    time.sleep(0.3)
                try:
                    self.cdp.click_element_by_script(self._select_dropdown_option_script(group_name), timeout=3000)
                    self._wait_create_environment_one_way_sync_whitelist_selected([group_name])
                    selected = True
                    break
                except TimeoutError:
                    time.sleep(0.3)
            if not selected:
                raise TimeoutError(f"create environment one-way sync whitelist group was not selected: {group_name}")
        self._wait_create_environment_one_way_sync_whitelist_exact(group_names)

    def create_environment_one_way_sync_whitelist_values(self) -> list[str]:
        value = self.cdp.evaluate(self._create_environment_one_way_sync_whitelist_values_script())
        if not isinstance(value, list):
            return []
        return self._unique_non_empty([str(item).strip() for item in value])

    def _wait_create_environment_one_way_sync_whitelist_selected(self, expected_groups: list[str]) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        expected = set(self._unique_non_empty(expected_groups))
        last_groups: list[str] = []
        while time.time() < deadline:
            last_groups = self.create_environment_one_way_sync_whitelist_values()
            if expected.issubset(set(last_groups)):
                return
            time.sleep(0.2)
        raise TimeoutError(
            "create environment one-way sync whitelist groups were not selected: "
            f"expected={sorted(expected)}, actual={last_groups}"
        )

    def _wait_create_environment_one_way_sync_whitelist_exact(self, expected_groups: list[str]) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        expected = set(self._unique_non_empty(expected_groups))
        last_groups: list[str] = []
        while time.time() < deadline:
            last_groups = self.create_environment_one_way_sync_whitelist_values()
            if set(last_groups) == expected:
                return
            time.sleep(0.2)
        raise TimeoutError(
            "create environment one-way sync whitelist was not exact: "
            f"expected={sorted(expected)}, actual={last_groups}"
        )

    def _expand_edit_environment_advanced_settings(self) -> None:
        if self._active_drawer_form_control_visible("固定打开网页"):
            return
        self.cdp.click_element_by_script(self._collapsed_active_drawer_collapse_header_script("高级设置"))
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            if self._active_drawer_form_control_visible("固定打开网页"):
                return
            time.sleep(0.2)
        raise TimeoutError("edit environment advanced settings did not expand")

    def _active_drawer_form_control_visible(self, label_text: str) -> bool:
        return bool(self.cdp.evaluate(self._active_drawer_form_control_visible_script(label_text)))

    def _wait_active_drawer_form_control_value(self, label_text: str, expected_value: str) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            actual_value = self.cdp.evaluate(self._active_drawer_form_control_value_script(label_text))
            if actual_value == expected_value:
                return
            time.sleep(0.2)
        raise TimeoutError(f"form control value did not become expected: label={label_text}")

    def _select_edit_environment_clear_local_cache_mode(self, mode: str) -> None:
        if self._active_drawer_form_radio_button_selected("清除本地缓存", mode):
            return
        self.cdp.click_element_by_script(self._active_drawer_form_radio_button_script("清除本地缓存", mode))
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            if self._active_drawer_form_radio_button_selected("清除本地缓存", mode):
                return
            time.sleep(0.2)
        raise TimeoutError(f"edit environment clear local cache mode was not selected: {mode}")

    def _active_drawer_form_radio_button_selected(self, label_text: str, option_text: str) -> bool:
        return bool(self.cdp.evaluate(self._active_drawer_form_radio_button_selected_script(label_text, option_text)))

    def _wait_active_drawer_form_radio_button_selected(self, label_text: str, option_text: str) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            if self._active_drawer_form_radio_button_selected(label_text, option_text):
                return
            time.sleep(0.2)
        raise TimeoutError(
            "active drawer radio option was not selected: "
            f"label={label_text}, option={option_text}"
        )

    def _select_active_drawer_form_select_option(self, label_text: str, option_text: str) -> None:
        if option_text in self._active_drawer_form_select_value(label_text):
            return

        last_error: TimeoutError | None = None
        for _ in range(3):
            self.cdp.click_element_by_script(self._active_drawer_form_select_script(label_text))
            time.sleep(0.3)
            try:
                self.cdp.click_element_by_script(self._select_dropdown_option_script(option_text), timeout=3000)
                self._wait_select_dropdown_closed()
                self._wait_active_drawer_form_select_value(label_text, option_text)
                return
            except TimeoutError as exc:
                last_error = exc
                self.cdp.press("Escape")
                time.sleep(0.2)
        raise TimeoutError(
            f"active drawer select option was not selected: label={label_text}, option={option_text}"
        ) from last_error

    def _active_drawer_form_select_value(self, label_text: str) -> str:
        return str(self.cdp.evaluate(self._active_drawer_form_select_value_script(label_text)) or "").strip()

    def _wait_active_drawer_form_select_value(self, label_text: str, expected_value: str) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        last_value = ""
        while time.time() < deadline:
            last_value = self._active_drawer_form_select_value(label_text)
            if expected_value in last_value:
                return
            time.sleep(0.2)
        raise TimeoutError(
            f"active drawer select value did not become expected: "
            f"label={label_text}, expected={expected_value}, actual={last_value}"
        )

    def _set_active_drawer_switch_by_text(self, text: str, enabled: bool) -> None:
        if self._active_drawer_switch_by_text_enabled(text) == enabled:
            return
        self.cdp.click_element_by_script(self._active_drawer_switch_by_text_script(text))
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            if self._active_drawer_switch_by_text_enabled(text) == enabled:
                return
            time.sleep(0.2)
        raise TimeoutError(f"active drawer switch state did not become expected: text={text}, enabled={enabled}")

    def _active_drawer_switch_by_text_enabled(self, text: str) -> bool:
        return bool(self.cdp.evaluate(self._active_drawer_switch_by_text_enabled_script(text)))

    def _active_drawer_form_control_script(self, label_text: str) -> str:
        return f"""
        () => {{
            const expectedLabel = {label_text!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const drawers = Array.from(document.querySelectorAll(".el-drawer")).filter(visible);
            for (const drawer of drawers.reverse()) {{
                const items = Array.from(drawer.querySelectorAll(".el-form-item"));
                for (const item of items) {{
                    const label = item.querySelector("label, .el-form-item__label");
                    if (!label || (label.innerText || label.textContent || "").trim() !== expectedLabel) continue;
                    const control = Array.from(item.querySelectorAll("textarea, input"))
                        .find((el) => visible(el) && !el.disabled && el.getAttribute("type") !== "radio");
                    if (control) return control;
                }}
            }}
            return null;
        }}
        """

    def _active_drawer_form_control_visible_script(self, label_text: str) -> str:
        return f"""
        () => {{
            const finder = {self._active_drawer_form_control_script(label_text)};
            return Boolean(finder());
        }}
        """

    def _active_drawer_form_control_value_script(self, label_text: str) -> str:
        return f"""
        () => {{
            const finder = {self._active_drawer_form_control_script(label_text)};
            const control = finder();
            return control ? String(control.value || "") : null;
        }}
        """

    def _active_drawer_input_by_placeholder_script(self, placeholder: str) -> str:
        return f"""
        () => {{
            const expectedPlaceholder = {placeholder!r};
            const visible = (el) => {{
                if (!el) return false;
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            }};
            const drawers = Array.from(document.querySelectorAll(".el-drawer")).filter(visible);
            for (const drawer of drawers.reverse()) {{
                const input = Array.from(drawer.querySelectorAll("input"))
                    .find((el) => visible(el) && el.getAttribute("placeholder") === expectedPlaceholder);
                if (input) return input;
            }}
            return null;
        }}
        """

    def _active_drawer_input_visible_by_placeholder(self, placeholder: str) -> bool:
        return bool(
            self.cdp.evaluate(
                f"""
                () => {{
                    const finder = {self._active_drawer_input_by_placeholder_script(placeholder)};
                    return Boolean(finder());
                }}
                """
            )
        )

    def _active_drawer_input_value_by_placeholder(self, placeholder: str) -> str:
        value = self.cdp.evaluate(
            f"""
            () => {{
                const finder = {self._active_drawer_input_by_placeholder_script(placeholder)};
                const input = finder();
                return input ? String(input.value || "") : "";
            }}
            """
        )
        return str(value or "")

    def _active_drawer_select_visible_by_placeholder_text(self, placeholder: str) -> bool:
        finder = self._active_drawer_select_by_placeholder_text_script(placeholder)
        return bool(
            self.cdp.evaluate(
                f"""
                () => {{
                    const findSelect = {finder};
                    return Boolean(findSelect());
                }}
                """
            )
        )

    def _active_drawer_select_by_placeholder_text_script(self, placeholder: str) -> str:
        return f"""
        () => {{
            const expectedPlaceholder = {placeholder!r};
            const clean = (value) => String(value || "").replace(/\\s+/g, " ").trim();
            const visible = (el) => {{
                if (!el) return false;
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            }};
            const drawers = Array.from(document.querySelectorAll(".el-drawer")).filter(visible);
            for (const drawer of drawers.reverse()) {{
                const select = Array.from(drawer.querySelectorAll(".el-select"))
                    .find((el) => visible(el)
                        && Array.from(el.querySelectorAll(".el-select__placeholder"))
                            .some((placeholderElement) => visible(placeholderElement)
                                && clean(
                                    placeholderElement.innerText
                                    || placeholderElement.textContent
                                ) === expectedPlaceholder));
                if (select) return select;
            }}
            return null;
        }}
        """

    def _active_drawer_select_search_input_by_placeholder_text_script(
        self,
        placeholder: str,
    ) -> str:
        select_finder = self._active_drawer_select_by_placeholder_text_script(placeholder)
        return f"""
        () => {{
            const findSelect = {select_finder};
            const visible = (el) => {{
                if (!el) return false;
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            }};
            const select = findSelect();
            return select
                ? Array.from(select.querySelectorAll('input[role="combobox"], input'))
                    .find(visible) || null
                : null;
        }}
        """

    def _select_search_input_control_id(self, input_script: str) -> str:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            value = self.cdp.evaluate(
                f"""
                () => {{
                    const findInput = {input_script};
                    const input = findInput();
                    return input ? String(input.getAttribute("aria-controls") || "") : "";
                }}
                """
            )
            control_id = str(value or "").strip()
            if control_id:
                return control_id
            time.sleep(0.2)
        raise TimeoutError("existing proxy select input did not expose an aria-controls id")

    def _wait_first_visible_enabled_select_dropdown_item(self) -> None:
        finder = self._first_visible_enabled_select_dropdown_item_script()
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            if self.cdp.evaluate(
                f"""
                () => {{
                    const findItem = {finder};
                    return Boolean(findItem());
                }}
                """
            ):
                return
            time.sleep(0.2)
        raise TimeoutError("no visible enabled existing-proxy dropdown item appeared")

    def _first_visible_enabled_select_dropdown_item_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                if (!el) return false;
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            };
            const poppers = Array.from(document.querySelectorAll(
                ".el-select__popper, .el-select-dropdown, .el-popper"
            )).filter(visible);
            for (const popper of poppers.reverse()) {
                const item = Array.from(
                    popper.querySelectorAll(".el-select-dropdown__item")
                ).find((el) => visible(el)
                    && !el.classList.contains("is-disabled")
                    && el.getAttribute("aria-disabled") !== "true");
                if (item) return item;
            }
            return null;
        }
        """

    def _create_environment_existing_proxy_selected_text(self, control_id: str) -> str:
        value = self.cdp.evaluate(
            self._active_drawer_select_selected_text_by_control_id_script(control_id)
        )
        return str(value or "").strip()

    def _active_drawer_select_selected_text_by_control_id_script(
        self,
        control_id: str,
    ) -> str:
        return f"""
        () => {{
            const expectedControlId = {control_id!r};
            const clean = (value) => String(value || "").replace(/\\s+/g, " ").trim();
            const visible = (el) => {{
                if (!el) return false;
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            }};
            const drawers = Array.from(document.querySelectorAll(".el-drawer")).filter(visible);
            for (const drawer of drawers.reverse()) {{
                const input = Array.from(drawer.querySelectorAll('input[role="combobox"]'))
                    .find((candidate) =>
                        candidate.getAttribute("aria-controls") === expectedControlId
                    );
                if (!input) continue;
                const select = input.closest(".el-select");
                if (!select) continue;
                const selected = Array.from(select.querySelectorAll(
                    ".el-select__selected-item, .el-select__selected-item span"
                ))
                    .filter(visible)
                    .map((el) => clean(el.innerText || el.textContent))
                    .find(Boolean);
                if (selected) return selected;
            }}
            return "";
        }}
        """

    def _wait_create_environment_existing_proxy_selected_text(
        self,
        control_id: str,
    ) -> str:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            selected_text = self._create_environment_existing_proxy_selected_text(control_id)
            if selected_text:
                return selected_text
            time.sleep(0.2)
        raise TimeoutError("existing proxy did not become selected")

    def _active_drawer_form_button_script(self, label_text: str, button_text: str) -> str:
        return f"""
        () => {{
            const finder = {self._active_drawer_form_item_script(label_text)};
            const item = finder();
            if (!item) return null;
            const expectedButton = {button_text!r};
            const clean = (value) => String(value || "").replace(/\\s+/g, " ").trim();
            const visible = (el) => {{
                if (!el) return false;
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            }};
            return Array.from(item.querySelectorAll("button"))
                .find((button) => visible(button) && clean(button.innerText || button.textContent) === expectedButton)
                || null;
        }}
        """

    def _active_drawer_form_button_visible(self, label_text: str, button_text: str) -> bool:
        return bool(
            self.cdp.evaluate(
                f"""
                () => {{
                    const finder = {self._active_drawer_form_button_script(label_text, button_text)};
                    return Boolean(finder());
                }}
                """
            )
        )

    def _wait_create_environment_proxy_values(self, expected_ip: str, expected_port: str) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        last_values = ("", "")
        while time.time() < deadline:
            last_values = self.create_environment_proxy_values()
            if last_values == (expected_ip, expected_port):
                return
            time.sleep(0.2)
        raise TimeoutError(
            "create environment proxy values did not become expected: "
            f"expected={(expected_ip, expected_port)}, actual={last_values}"
        )

    def _active_drawer_form_select_script(self, label_text: str) -> str:
        return f"""
        () => {{
            const finder = {self._active_drawer_form_item_script(label_text)};
            const item = finder();
            if (!item) return null;
            const visible = (el) => {{
                if (!el) return false;
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0
                    && rect.left < window.innerWidth
                    && rect.right > 0;
            }};
            return Array.from(item.querySelectorAll(".el-select__wrapper, .el-select"))
                .find((el) => visible(el)) || null;
        }}
        """

    def _active_drawer_form_select_value_script(self, label_text: str) -> str:
        return f"""
        () => {{
            const finder = {self._active_drawer_form_item_script(label_text)};
            const item = finder();
            if (!item) return "";
            const clean = (value) => String(value || "").replace(/\\s+/g, " ").trim();
            const visible = (el) => {{
                if (!el) return false;
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0
                    && !String(el.className || "").includes("is-hidden");
            }};
            const preferred = Array.from(item.querySelectorAll(
                ".el-select__placeholder, .el-select__selected-item span, .el-select__selected-item"
            ))
                .filter((el) => visible(el))
                .map((el) => clean(el.innerText || el.textContent))
                .filter(Boolean);
            if (preferred.length) return preferred[0];
            const select = Array.from(item.querySelectorAll(".el-select, .el-select__wrapper")).find((el) => visible(el));
            return clean(select ? (select.innerText || select.textContent) : "");
        }}
        """

    def _active_drawer_collapse_header_script(self, text: str) -> str:
        return f"""
        () => {{
            const expectedText = {text!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const drawers = Array.from(document.querySelectorAll(".el-drawer"))
                .filter(visible);
            for (const drawer of drawers.reverse()) {{
                const button = Array.from(drawer.querySelectorAll(".el-collapse-item__header, button"))
                    .find((el) => visible(el) && (el.innerText || el.textContent || "").trim() === expectedText);
                if (button && !button.classList.contains("is-active")) return button;
                if (button) return button;
            }}
            return null;
        }}
        """

    def _collapsed_active_drawer_collapse_header_script(self, text: str) -> str:
        return f"""
        () => {{
            const expectedText = {text!r};
            const visible = (el) => {{
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0
                    && rect.left < window.innerWidth
                    && rect.right > 0;
            }};
            const drawers = Array.from(document.querySelectorAll(".el-drawer"))
                .filter(visible);
            for (const drawer of drawers.reverse()) {{
                const items = Array.from(drawer.querySelectorAll(".el-collapse-item"));
                for (const item of items) {{
                    const header = item.querySelector(".el-collapse-item__header");
                    if (!header || !visible(header)) continue;
                    if ((header.innerText || header.textContent || "").trim() !== expectedText) continue;
                    if (item.classList.contains("is-active") || header.classList.contains("is-active")) return null;
                    return header;
                }}
            }}
            return null;
        }}
        """

    def _active_drawer_collapse_item_expanded_script(self, header_text: str, content_text: str) -> str:
        return f"""
        () => {{
            const expectedHeader = {header_text!r};
            const expectedContent = {content_text!r};
            const clean = (value) => String(value || "").replace(/\\s+/g, " ").trim();
            const visible = (el) => {{
                if (!el) return false;
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0
                    && rect.left < window.innerWidth
                    && rect.right > 0;
            }};
            const drawers = Array.from(document.querySelectorAll(".el-drawer")).filter(visible);
            for (const drawer of drawers.reverse()) {{
                const items = Array.from(drawer.querySelectorAll(".el-collapse-item"));
                for (const item of items) {{
                    const header = item.querySelector(".el-collapse-item__header");
                    if (!header || !visible(header)) continue;
                    if (clean(header.innerText || header.textContent) !== expectedHeader) continue;
                    if (!item.classList.contains("is-active") && !header.classList.contains("is-active")) {{
                        return false;
                    }}
                    const content = item.querySelector(".el-collapse-item__content") || item;
                    return Boolean(visible(content) && clean(content.innerText || content.textContent).includes(expectedContent));
                }}
            }}
            return false;
        }}
        """

    def _active_drawer_form_item_script(self, label_text: str) -> str:
        return f"""
        () => {{
            const expectedLabel = {label_text!r};
            const clean = (value) => String(value || "").replace(/\\s+/g, " ").trim();
            const visible = (el) => {{
                if (!el) return false;
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0
                    && rect.left < window.innerWidth
                    && rect.right > 0;
            }};
            const drawers = Array.from(document.querySelectorAll(".el-drawer")).filter(visible);
            for (const drawer of drawers.reverse()) {{
                const items = Array.from(drawer.querySelectorAll(".el-form-item"));
                for (const item of items) {{
                    const label = item.querySelector("label, .el-form-item__label");
                    if (!label || clean(label.innerText || label.textContent) !== expectedLabel) continue;
                    return item;
                }}
            }}
            return null;
        }}
        """

    def _active_drawer_form_radio_button_script(self, label_text: str, option_text: str) -> str:
        return f"""
        () => {{
            const finder = {self._active_drawer_form_item_script(label_text)};
            const item = finder();
            if (!item) return null;
            const expectedOption = {option_text!r};
            const clean = (value) => String(value || "").replace(/\\s+/g, " ").trim();
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            return Array.from(item.querySelectorAll(".el-radio-button, label, span"))
                .find((el) => visible(el) && clean(el.innerText || el.textContent) === expectedOption) || null;
        }}
        """

    def _active_drawer_form_radio_button_selected_script(self, label_text: str, option_text: str) -> str:
        return f"""
        () => {{
            const finder = {self._active_drawer_form_radio_button_script(label_text, option_text)};
            const button = finder();
            return Boolean(button && String(button.className || "").includes("is-active"));
        }}
        """

    def _active_drawer_form_checkbox_script(self, label_text: str, option_text: str) -> str:
        return f"""
        () => {{
            const finder = {self._active_drawer_form_item_script(label_text)};
            const item = finder();
            if (!item) return null;
            const expectedOption = {option_text!r};
            const clean = (value) => String(value || "").replace(/\\s+/g, " ").trim();
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            return Array.from(item.querySelectorAll(".el-checkbox, label"))
                .find((el) => visible(el) && clean(el.innerText || el.textContent) === expectedOption) || null;
        }}
        """

    def _active_drawer_form_checkbox_checked_script(self, label_text: str, option_text: str) -> str:
        return f"""
        () => {{
            const finder = {self._active_drawer_form_checkbox_script(label_text, option_text)};
            const checkbox = finder();
            return Boolean(checkbox && String(checkbox.className || "").includes("is-checked"));
        }}
        """

    def _active_drawer_switch_by_text_script(self, text: str) -> str:
        return f"""
        () => {{
            const expectedText = {text!r};
            const clean = (value) => String(value || "").replace(/\\s+/g, " ").trim();
            const visible = (el) => {{
                if (!el) return false;
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0
                    && rect.left < window.innerWidth
                    && rect.right > 0;
            }};
            const drawers = Array.from(document.querySelectorAll(".el-drawer")).filter(visible);
            for (const drawer of drawers.reverse()) {{
                const items = Array.from(drawer.querySelectorAll(".el-form-item"))
                    .filter((el) => visible(el) && clean(el.innerText || el.textContent).includes(expectedText))
                    .map((el) => {{
                        const rect = el.getBoundingClientRect();
                        return {{ el, area: rect.width * rect.height }};
                    }})
                    .sort((left, right) => left.area - right.area)
                    .map((item) => item.el);
                for (const item of items) {{
                    const switchEl = item.classList.contains("el-switch")
                        ? item
                        : item.querySelector(".el-switch");
                    if (switchEl && visible(switchEl)) return switchEl;
                }}
            }}
            return null;
        }}
        """

    def _active_drawer_switch_by_text_enabled_script(self, text: str) -> str:
        return f"""
        () => {{
            const finder = {self._active_drawer_switch_by_text_script(text)};
            const switchEl = finder();
            if (!switchEl) return false;
            const input = switchEl.querySelector("input");
            return String(switchEl.className || "").includes("is-checked")
                || switchEl.getAttribute("aria-checked") === "true"
                || Boolean(input && input.checked);
        }}
        """

    def _create_environment_data_sync_selected_options_script(self) -> str:
        return f"""
        () => {{
            const finder = {self._active_drawer_form_item_script("数据同步")};
            const item = finder();
            if (!item) return [];
            const knownOptions = {list(self.CREATE_ENVIRONMENT_DATA_SYNC_OPTIONS)!r};
            const clean = (value) => String(value || "").replace(/\\s+/g, " ").trim();
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            return Array.from(item.querySelectorAll(".el-checkbox"))
                .filter((el) => visible(el) && String(el.className || "").includes("is-checked"))
                .map((el) => clean(el.innerText || el.textContent))
                .filter((text) => knownOptions.includes(text));
        }}
        """

    def _create_environment_one_way_sync_switch_script(self) -> str:
        return f"""
        () => {{
            const expectedText = {self.CREATE_ENVIRONMENT_ONE_WAY_SYNC_TEXT!r};
            const finder = {self._active_drawer_form_item_script("数据同步")};
            const item = finder();
            if (!item) return null;
            const clean = (value) => String(value || "").replace(/\\s+/g, " ").trim();
            const visible = (el) => {{
                if (!el) return false;
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0
                    && rect.left < window.innerWidth
                    && rect.right > 0;
            }};
            const candidates = Array.from(item.querySelectorAll(".el-switch, label, div, span"))
                .filter((el) => visible(el) && clean(el.innerText || el.textContent).includes(expectedText));
            for (const candidate of candidates) {{
                const switchEl = candidate.classList.contains("el-switch")
                    ? candidate
                    : candidate.querySelector(".el-switch");
                if (switchEl && visible(switchEl)) return switchEl;
            }}
            return null;
        }}
        """

    def _create_environment_one_way_sync_enabled_script(self) -> str:
        return f"""
        () => {{
            const finder = {self._create_environment_one_way_sync_switch_script()};
            const switchEl = finder();
            return Boolean(switchEl && String(switchEl.className || "").includes("is-checked"));
        }}
        """

    def _create_environment_one_way_sync_whitelist_form_item_script(self) -> str:
        return f"""
        () => {{
            const expectedLabel = {self.CREATE_ENVIRONMENT_ONE_WAY_SYNC_WHITELIST_LABEL!r};
            const clean = (value) => String(value || "").replace(/\\s+/g, " ").trim();
            const visible = (el) => {{
                if (!el) return false;
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0
                    && rect.left < window.innerWidth
                    && rect.right > 0;
            }};
            const drawers = Array.from(document.querySelectorAll(".el-drawer")).filter(visible);
            for (const drawer of drawers.reverse()) {{
                const items = Array.from(drawer.querySelectorAll(".el-form-item")).filter(visible);
                for (const item of items) {{
                    const label = item.querySelector("label, .el-form-item__label");
                    if (label && clean(label.innerText || label.textContent) === expectedLabel) return item;
                }}
            }}
            return null;
        }}
        """

    def _create_environment_one_way_sync_whitelist_visible_script(self) -> str:
        return f"""
        () => {{
            const finder = {self._create_environment_one_way_sync_whitelist_form_item_script()};
            return Boolean(finder());
        }}
        """

    def _create_environment_one_way_sync_whitelist_select_script(self) -> str:
        return f"""
        () => {{
            const finder = {self._create_environment_one_way_sync_whitelist_form_item_script()};
            const item = finder();
            if (!item) return null;
            return item.querySelector(".el-select, .el-select__wrapper");
        }}
        """

    def _create_environment_one_way_sync_whitelist_values_script(self) -> str:
        return f"""
        () => {{
            const finder = {self._create_environment_one_way_sync_whitelist_form_item_script()};
            const item = finder();
            if (!item) return [];
            const clean = (value) => String(value || "").replace(/\\s+/g, " ").trim();
            const visible = (el) => {{
                if (!el) return false;
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            }};
            const values = [];
            for (const selector of [
                ".el-tag__content",
                ".el-select__tags-text",
                ".el-select__selected-item",
                ".el-select__wrapper",
            ]) {{
                for (const el of Array.from(item.querySelectorAll(selector)).filter(visible)) {{
                    const text = clean(el.innerText || el.textContent);
                    if (text && text !== "×" && text !== "请选择" && !values.includes(text)) values.push(text);
                }}
            }}
            return values;
        }}
        """

    def _click_first_create_environment_one_way_sync_whitelist_close_script(self) -> str:
        return f"""
        () => {{
            const finder = {self._create_environment_one_way_sync_whitelist_form_item_script()};
            const item = finder();
            if (!item) return false;
            const visible = (el) => {{
                if (!el) return false;
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            }};
            const fireClick = (el) => {{
                for (const type of ["pointerdown", "mousedown", "mouseup", "click"]) {{
                    el.dispatchEvent(new MouseEvent(type, {{bubbles: true, cancelable: true, view: window}}));
                }}
            }};
            const close = Array.from(item.querySelectorAll(".el-tag .el-tag__close, .el-tag .el-icon-close"))
                .find((el) => visible(el) && !el.closest(".el-select-dropdown__item"));
            if (!close) return false;
            fireClick(close);
            return true;
        }}
        """

    def _create_environment_fingerprint_settings_expanded(self) -> bool:
        return bool(
            self.cdp.evaluate(
                """
                () => {
                    const moreFingerprintLabels = __MORE_FINGERPRINT_LABELS__;
                    const visible = (el) => {
                        const style = window.getComputedStyle(el);
                        const rect = el.getBoundingClientRect();
                        return style.display !== "none"
                            && style.visibility !== "hidden"
                            && rect.width > 0
                            && rect.height > 0
                            && rect.left < window.innerWidth
                            && rect.right > 0;
                    };
                    const drawers = Array.from(document.querySelectorAll(".el-drawer")).filter(visible);
                    for (const drawer of drawers.reverse()) {
                        const items = Array.from(drawer.querySelectorAll(".el-collapse-item"));
                        for (const item of items) {
                            const header = item.querySelector(".el-collapse-item__header");
                            if (!header || !visible(header)) continue;
                            if ((header.innerText || header.textContent || "").trim() !== "指纹设置") continue;
                            if (!item.classList.contains("is-active") && !header.classList.contains("is-active")) {
                                return false;
                            }
                            const content = item.querySelector(".el-collapse-item__content");
                            const contentText = content ? (content.innerText || content.textContent || "") : "";
                            return Boolean(
                                content
                                && visible(content)
                                && moreFingerprintLabels.some((label) => contentText.includes(label))
                            );
                        }
                    }
                    return false;
                }
                """.replace("__MORE_FINGERPRINT_LABELS__", repr(list(self.MORE_FINGERPRINT_LABELS)))
            )
        )

    def _more_fingerprint_button_script(self) -> str:
        return """
        () => {
            const moreFingerprintLabels = __MORE_FINGERPRINT_LABELS__;
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0
                    && rect.left < window.innerWidth
                    && rect.right > 0;
            };
            const clean = (value) => String(value || "").replace(/\\s+/g, " ").trim();
            const drawers = Array.from(document.querySelectorAll(".el-drawer")).filter(visible);
            for (const drawer of drawers.reverse()) {
                const activeFingerprintItems = Array.from(drawer.querySelectorAll(".el-collapse-item.is-active"))
                    .filter((item) => {
                        const header = item.querySelector(".el-collapse-item__header");
                        return header && clean(header.innerText || header.textContent) === "指纹设置";
                    });
                for (const item of activeFingerprintItems) {
                    const content = item.querySelector(".el-collapse-item__content") || item;
                    const button = Array.from(content.querySelectorAll(".tw-cursor-pointer"))
                        .find((el) =>
                            visible(el)
                            && moreFingerprintLabels.includes(clean(el.innerText || el.textContent))
                            && String(el.className || "").includes("tw-cursor-pointer")
                        );
                    if (button) return button;
                }
                const button = Array.from(drawer.querySelectorAll(".tw-cursor-pointer"))
                    .find((el) =>
                        visible(el)
                        && moreFingerprintLabels.includes(clean(el.innerText || el.textContent))
                        && String(el.className || "").includes("tw-cursor-pointer")
                    );
                if (button) return button;
            }
            return null;
        }
        """.replace("__MORE_FINGERPRINT_LABELS__", repr(list(self.MORE_FINGERPRINT_LABELS)))

    def _browser_kernel_ui_mode(self) -> str:
        mode = self.cdp.evaluate(
            """
            () => {
                const visible = (el) => {
                    const rect = el.getBoundingClientRect();
                    return rect.width > 0 && rect.height > 0;
                };
                const drawers = Array.from(document.querySelectorAll(".el-drawer")).filter(visible);
                for (const drawer of drawers.reverse()) {
                    const labels = Array.from(drawer.querySelectorAll("label, .el-form-item__label"))
                        .filter((el) => visible(el) && (el.innerText || el.textContent || "").trim() === "浏览器内核");
                    for (const label of labels) {
                        const formItem = label.closest(".el-form-item");
                        if (!formItem) continue;
                        const dropdownButtons = Array.from(
                            formItem.querySelectorAll('.el-dropdown button, button[aria-haspopup="menu"], button[aria-pressed]')
                        ).filter(visible);
                        if (dropdownButtons.length > 0) return "dropdown_buttons";
                        const wrapper = formItem.querySelector(".el-select__wrapper");
                        if (wrapper && visible(wrapper)) return "select";
                    }
                }
                return "";
            }
            """
        )
        return str(mode or "").strip()

    def _browser_kernel_select_visible(self) -> bool:
        return bool(self._browser_kernel_ui_mode())

    def _browser_kernel_engine_button_script(self, button_prefixes: list[str]) -> str:
        return f"""
        () => {{
            const prefixes = {button_prefixes!r}.map((item) => String(item || "").trim().toLowerCase()).filter(Boolean);
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const clean = (value) => String(value || "").trim().toLowerCase();
            const drawers = Array.from(document.querySelectorAll(".el-drawer")).filter(visible);
            for (const drawer of drawers.reverse()) {{
                const labels = Array.from(drawer.querySelectorAll("label, .el-form-item__label"))
                    .filter((el) => visible(el) && (el.innerText || el.textContent || "").trim() === "浏览器内核");
                for (const label of labels) {{
                    const formItem = label.closest(".el-form-item");
                    if (!formItem) continue;
                    const buttons = Array.from(
                        formItem.querySelectorAll('.el-dropdown button, button[aria-haspopup="menu"], button[aria-pressed]')
                    ).filter((el) => visible(el) && !el.disabled);
                    for (const prefix of prefixes) {{
                        const exact = buttons.find((btn) => clean(btn.innerText || btn.textContent).startsWith(prefix));
                        if (exact) return exact;
                    }}
                    for (const prefix of prefixes) {{
                        const partial = buttons.find((btn) => clean(btn.innerText || btn.textContent).includes(prefix));
                        if (partial) return partial;
                    }}
                }}
            }}
            return null;
        }}
        """

    def _browser_kernel_engine_button_expanded(self, button_prefixes: list[str]) -> bool:
        return bool(
            self.cdp.evaluate(
                f"""
                () => {{
                    const finder = {self._browser_kernel_engine_button_script(button_prefixes)};
                    const button = finder();
                    if (!button) return false;
                    return button.getAttribute("aria-expanded") === "true";
                }}
                """
            )
        )

    def _browser_kernel_dropdown_menu_option_script(
        self,
        button_prefixes: list[str],
        option_candidates: list[str],
    ) -> str:
        return f"""
        () => {{
            const candidates = {option_candidates!r}.map((item) => String(item || "").trim()).filter(Boolean);
            const lowerCandidates = candidates.map((item) => item.toLowerCase());
            const visible = (el) => {{
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            }};
            const clean = (value) => String(value || "").trim();
            const finder = {self._browser_kernel_engine_button_script(button_prefixes)};
            const button = finder();
            const menus = [];
            const controlledId = button?.getAttribute("aria-controls") || "";
            if (controlledId) {{
                const controlled = document.getElementById(controlledId);
                if (controlled && visible(controlled)) menus.push(controlled);
            }}
            const visiblePoppers = Array.from(document.querySelectorAll(".el-dropdown__popper, .el-popper"))
                .filter(visible)
                .reverse();
            for (const popper of visiblePoppers) {{
                if (!menus.includes(popper)) menus.push(popper);
            }}
            for (const menu of menus) {{
                const items = Array.from(menu.querySelectorAll('.el-dropdown-menu__item, [role="menuitem"]'))
                    .filter((el) => visible(el) && el.getAttribute("aria-disabled") !== "true");
                for (const candidate of lowerCandidates) {{
                    const exact = items.find((item) => clean(item.innerText || item.textContent).toLowerCase() === candidate);
                    if (exact) return exact;
                }}
                for (const candidate of lowerCandidates) {{
                    const partial = items.find((item) => clean(item.innerText || item.textContent).toLowerCase().includes(candidate));
                    if (partial) return partial;
                }}
            }}
            return null;
        }}
        """

    def _browser_kernel_select_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };
            const drawers = Array.from(document.querySelectorAll(".el-drawer")).filter(visible);
            for (const drawer of drawers.reverse()) {
                const labels = Array.from(drawer.querySelectorAll("label, .el-form-item__label"))
                    .filter((el) => visible(el) && (el.innerText || el.textContent || "").trim() === "浏览器内核");
                for (const label of labels) {
                    const formItem = label.closest(".el-form-item");
                    const wrapper = formItem?.querySelector(".el-select__wrapper");
                    if (wrapper && visible(wrapper)) return wrapper;
                }
            }
            return null;
        }
        """

    def _create_environment_group_select_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };
            const drawers = Array.from(document.querySelectorAll(".el-drawer")).filter(visible);
            for (const drawer of drawers.reverse()) {
                const labels = Array.from(drawer.querySelectorAll("label, .el-form-item__label"))
                    .filter((el) => visible(el) && (el.innerText || el.textContent || "").trim() === "环境分组");
                for (const label of labels) {
                    const formItem = label.closest(".el-form-item");
                    const select = formItem?.querySelector(".el-select");
                    const wrapper = select?.querySelector(".el-select__wrapper");
                    if (wrapper && visible(wrapper)) return wrapper;
                    if (select && visible(select)) return select;
                }
            }
            return null;
        }
        """

    def _create_environment_set_tag_button_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };
            const drawers = Array.from(document.querySelectorAll(".el-drawer")).filter(visible);
            for (const drawer of drawers.reverse()) {
                const candidates = Array.from(drawer.querySelectorAll("button, div, span"))
                    .filter((el) => visible(el) && (el.innerText || el.textContent || "").trim().startsWith("设置标签"));
                for (const candidate of candidates) {
                    return candidate.closest("button") || candidate.closest(".tw-cursor-pointer") || candidate;
                }
            }
            return null;
        }
        """

    def _create_environment_tag_select_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };
            const popovers = Array.from(document.querySelectorAll(".create-env-tag-popover, .el-popover, .el-popper"))
                .filter((popover) => visible(popover) && (popover.innerText || "").includes("标签"));
            for (const popover of popovers.reverse()) {
                const input = Array.from(popover.querySelectorAll("input"))
                    .find((el) => visible(el) && (el.getAttribute("placeholder") || "").includes("请选择/输入创建标签"));
                if (input) return input.closest(".el-input") || input;
            }
            const drawers = Array.from(document.querySelectorAll(".el-drawer")).filter(visible);
            for (const drawer of drawers.reverse()) {
                const input = Array.from(drawer.querySelectorAll("input"))
                    .find((el) => visible(el) && (el.getAttribute("placeholder") || "").includes("请选择/输入创建标签"));
                if (input) return input.closest(".el-select") || input.closest(".el-input") || input;
                const labels = Array.from(drawer.querySelectorAll("label, .el-form-item__label"))
                    .filter((el) => visible(el) && (el.innerText || el.textContent || "").includes("标签"));
                for (const label of labels) {
                    const formItem = label.closest(".el-form-item");
                    const select = formItem?.querySelector(".el-select");
                    const wrapper = select?.querySelector(".el-select__wrapper");
                    if (wrapper && visible(wrapper)) return wrapper;
                    if (select && visible(select)) return select;
                }
            }
            return null;
        }
        """

    def _create_environment_tag_input_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };
            const popovers = Array.from(document.querySelectorAll(".create-env-tag-popover, .el-popover, .el-popper"))
                .filter((popover) => visible(popover) && (popover.innerText || "").includes("标签"));
            for (const popover of popovers.reverse()) {
                const input = Array.from(popover.querySelectorAll("input"))
                    .find((el) => visible(el) && (el.getAttribute("placeholder") || "").includes("请选择/输入创建标签"));
                if (input) return input;
            }
            const drawers = Array.from(document.querySelectorAll(".el-drawer")).filter(visible);
            for (const drawer of drawers.reverse()) {
                const input = Array.from(drawer.querySelectorAll("input"))
                    .find((el) => visible(el) && (el.getAttribute("placeholder") || "").includes("请选择/输入创建标签"));
                if (input) return input;
                const labels = Array.from(drawer.querySelectorAll("label, .el-form-item__label"))
                    .filter((el) => visible(el) && (el.innerText || el.textContent || "").includes("标签"));
                for (const label of labels) {
                    const formItem = label.closest(".el-form-item");
                    const input = formItem?.querySelector("input");
                    if (input && visible(input)) return input;
                }
            }
            return null;
        }
        """

    def _create_environment_tag_option_script(self, tag_name: str) -> str:
        return f"""
        () => {{
            const expectedText = {tag_name!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const popovers = Array.from(document.querySelectorAll(".create-env-tag-popover, .el-popover, .el-popper"))
                .filter((popover) => visible(popover) && (popover.innerText || "").includes(expectedText));
            for (const popover of popovers.reverse()) {{
                const candidates = Array.from(popover.querySelectorAll("li, div, span"))
                    .filter((el) => visible(el) && (el.innerText || el.textContent || "").trim() === expectedText)
                    .map((el) => {{
                        const rect = el.getBoundingClientRect();
                        return {{ el, area: rect.width * rect.height }};
                    }})
                    .sort((left, right) => left.area - right.area);
                if (candidates.length) return candidates[0].el;
            }}
            return null;
        }}
        """

    def _create_environment_selected_tag_close_script(self, tag_name: str) -> str:
        return f"""
        () => {{
            const expectedText = {tag_name!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const clean = (value) => String(value || "").trim();
            const popovers = Array.from(document.querySelectorAll(".create-env-tag-popover, .el-popover, .el-popper"))
                .filter((popover) => visible(popover) && (popover.innerText || "").includes(expectedText));
            for (const popover of popovers.reverse()) {{
                const chips = Array.from(popover.querySelectorAll(".el-tag.is-closable"))
                    .filter((chip) => visible(chip) && !chip.closest(".el-select-dropdown__item"));
                for (const chip of chips) {{
                    const content = chip.querySelector(".el-tag__content, .tw-truncate");
                    const text = clean(content?.innerText || content?.textContent || chip.innerText || chip.textContent);
                    if (text !== expectedText) continue;
                    const close = Array.from(chip.querySelectorAll(".el-tag__close, .el-icon-close, i, svg"))
                        .find(visible);
                    return close || chip;
                }}
            }}
            return null;
        }}
        """

    def _open_create_environment_tag_select_script(self) -> str:
        return f"""
        () => {{
            const finder = {self._create_environment_tag_select_script()};
            const wrapper = finder();
            if (!wrapper) return false;
            const input = wrapper.matches?.("input") ? wrapper : wrapper.querySelector("input");
            const targets = [
                wrapper,
                input,
                wrapper.querySelector?.(".el-select__caret"),
            ].filter(Boolean);
            for (const target of targets) {{
                for (const type of ["pointerdown", "mousedown", "mouseup", "click"]) {{
                    target.dispatchEvent(new MouseEvent(type, {{
                        bubbles: true,
                        cancelable: true,
                        view: window,
                    }}));
                }}
                target.focus?.();
            }}
            return true;
        }}
        """

    def _open_create_environment_group_select_script(self) -> str:
        return f"""
        () => {{
            const finder = {self._create_environment_group_select_script()};
            const wrapper = finder();
            if (!wrapper) return false;
            const input = wrapper.querySelector("input");
            if (input) {{
                input.value = "";
                input.dispatchEvent(new Event("input", {{ bubbles: true }}));
                input.dispatchEvent(new Event("change", {{ bubbles: true }}));
            }}
            const targets = [
                wrapper,
                input,
                wrapper.querySelector(".el-select__caret"),
            ].filter(Boolean);
            for (const target of targets) {{
                for (const type of ["pointerdown", "mousedown", "mouseup", "click"]) {{
                    target.dispatchEvent(new MouseEvent(type, {{
                        bubbles: true,
                        cancelable: true,
                        view: window,
                    }}));
                }}
                target.focus?.();
            }}
            return true;
        }}
        """

    def _batch_group_modify_mode_script(self, modify_mode: str) -> str:
        return f"""
        () => {{
            const expectedText = {modify_mode!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const overlays = Array.from(document.querySelectorAll(".el-dialog, .el-drawer"))
                .filter((overlay) => visible(overlay) && (overlay.innerText || "").includes("设置环境分组"));
            for (const overlay of overlays.reverse()) {{
                const radios = Array.from(overlay.querySelectorAll(".el-radio, label, span"))
                    .filter((el) => visible(el) && (el.innerText || el.textContent || "").trim() === expectedText);
                for (const radio of radios) {{
                    return radio.closest(".el-radio") || radio;
                }}
            }}
            return null;
        }}
        """

    def _batch_tag_modify_mode_script(self, modify_mode: str) -> str:
        return f"""
        () => {{
            const expectedText = {modify_mode!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const overlays = Array.from(document.querySelectorAll(".el-dialog, .el-drawer"))
                .filter((overlay) => visible(overlay) && (overlay.innerText || "").includes("设置标签"));
            for (const overlay of overlays.reverse()) {{
                const radios = Array.from(overlay.querySelectorAll(".el-radio, label"))
                    .filter((el) => visible(el) && (el.innerText || el.textContent || "").trim() === expectedText);
                for (const radio of radios) {{
                    return radio.closest(".el-radio") || radio;
                }}
            }}
            return null;
        }}
        """

    def _batch_group_modify_mode_selected_script(self, modify_mode: str) -> str:
        return f"""
        () => {{
            const expectedText = {modify_mode!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const overlays = Array.from(document.querySelectorAll(".el-dialog, .el-drawer"))
                .filter((overlay) => visible(overlay) && (overlay.innerText || "").includes("设置环境分组"));
            for (const overlay of overlays.reverse()) {{
                const radios = Array.from(overlay.querySelectorAll(".el-radio"))
                    .filter((el) => visible(el) && (el.innerText || el.textContent || "").trim() === expectedText);
                for (const radio of radios) {{
                    const input = radio.querySelector("input");
                    if (radio.classList.contains("is-checked") || input?.checked) return true;
                }}
            }}
            return false;
        }}
        """

    def _batch_tag_modify_mode_selected_script(self, modify_mode: str) -> str:
        return f"""
        () => {{
            const expectedText = {modify_mode!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const overlays = Array.from(document.querySelectorAll(".el-dialog, .el-drawer"))
                .filter((overlay) => visible(overlay) && (overlay.innerText || "").includes("设置标签"));
            for (const overlay of overlays.reverse()) {{
                const radios = Array.from(overlay.querySelectorAll(".el-radio"))
                    .filter((el) => visible(el) && (el.innerText || el.textContent || "").trim() === expectedText);
                for (const radio of radios) {{
                    const input = radio.querySelector("input");
                    if (radio.classList.contains("is-checked") || input?.checked) return true;
                }}
            }}
            return false;
        }}
        """

    def _batch_environment_group_select_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };
            const overlays = Array.from(document.querySelectorAll(".el-dialog, .el-drawer"))
                .filter((overlay) => visible(overlay) && (overlay.innerText || "").includes("设置环境分组"));
            for (const overlay of overlays.reverse()) {
                const labels = Array.from(overlay.querySelectorAll("label, .el-form-item__label"))
                    .filter((el) => visible(el) && (el.innerText || el.textContent || "").trim() === "环境分组");
                for (const label of labels) {
                    const formItem = label.closest(".el-form-item");
                    const select = formItem?.querySelector(".el-select");
                    const wrapper = select?.querySelector(".el-select__wrapper");
                    if (wrapper && visible(wrapper)) return wrapper;
                    if (select && visible(select)) return select;
                }
            }
            return null;
        }
        """

    def _batch_environment_tag_select_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };
            const overlays = Array.from(document.querySelectorAll(".el-dialog, .el-drawer"))
                .filter((overlay) => visible(overlay) && (overlay.innerText || "").includes("设置标签"));
            for (const overlay of overlays.reverse()) {
                const input = Array.from(overlay.querySelectorAll("input"))
                    .find((el) =>
                        visible(el)
                        && el.getAttribute("type") !== "radio"
                        && (el.getAttribute("placeholder") || "").includes("请选择/输入创建标签")
                    );
                if (input) return input.closest(".el-select") || input.closest(".el-input") || input;
                const labels = Array.from(overlay.querySelectorAll("label, .el-form-item__label"))
                    .filter((el) => visible(el) && (el.innerText || el.textContent || "").trim() === "选择标签");
                for (const label of labels) {
                    const formItem = label.closest(".el-form-item");
                    const select = formItem?.querySelector(".el-select");
                    const wrapper = select?.querySelector(".el-select__wrapper");
                    if (wrapper && visible(wrapper)) return wrapper;
                    if (select && visible(select)) return select;
                }
            }
            return null;
        }
        """

    def _batch_environment_tag_input_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };
            const overlays = Array.from(document.querySelectorAll(".el-dialog, .el-drawer"))
                .filter((overlay) => visible(overlay) && (overlay.innerText || "").includes("设置标签"));
            for (const overlay of overlays.reverse()) {
                const input = Array.from(overlay.querySelectorAll("input"))
                    .find((el) =>
                        visible(el)
                        && el.getAttribute("type") !== "radio"
                        && (el.getAttribute("placeholder") || "").includes("请选择/输入创建标签")
                    );
                if (input) return input;
                const labels = Array.from(overlay.querySelectorAll("label, .el-form-item__label"))
                    .filter((el) => visible(el) && (el.innerText || el.textContent || "").trim() === "选择标签");
                for (const label of labels) {
                    const formItem = label.closest(".el-form-item");
                    const input = Array.from(formItem?.querySelectorAll("input") || [])
                        .find((el) => visible(el) && el.getAttribute("type") !== "radio");
                    if (input && visible(input)) return input;
                }
            }
            return null;
        }
        """

    def _open_batch_environment_group_select_script(self) -> str:
        return f"""
        () => {{
            const finder = {self._batch_environment_group_select_script()};
            const wrapper = finder();
            if (!wrapper) return false;
            const input = wrapper.querySelector("input");
            if (input) {{
                input.value = "";
                input.dispatchEvent(new Event("input", {{ bubbles: true }}));
                input.dispatchEvent(new Event("change", {{ bubbles: true }}));
            }}
            const targets = [
                wrapper,
                input,
                wrapper.querySelector(".el-select__caret"),
            ].filter(Boolean);
            for (const target of targets) {{
                for (const type of ["pointerdown", "mousedown", "mouseup", "click"]) {{
                    target.dispatchEvent(new MouseEvent(type, {{
                        bubbles: true,
                        cancelable: true,
                        view: window,
                    }}));
                }}
                target.focus?.();
            }}
            return true;
        }}
        """

    def _open_batch_environment_tag_select_script(self) -> str:
        return f"""
        () => {{
            const finder = {self._batch_environment_tag_select_script()};
            const wrapper = finder();
            if (!wrapper) return false;
            const input = wrapper.matches?.("input") ? wrapper : wrapper.querySelector("input");
            const targets = [
                wrapper,
                input,
                wrapper.querySelector?.(".el-select__caret"),
            ].filter(Boolean);
            for (const target of targets) {{
                for (const type of ["pointerdown", "mousedown", "mouseup", "click"]) {{
                    target.dispatchEvent(new MouseEvent(type, {{
                        bubbles: true,
                        cancelable: true,
                        view: window,
                    }}));
                }}
                target.focus?.();
            }}
            return true;
        }}
        """

    def _dropdown_option_visible_script(self, text: str) -> str:
        return f"""
        () => {{
            const expectedText = {text!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const poppers = Array.from(document.querySelectorAll(".el-select__popper, .el-popper"))
                .filter(visible);
            for (const popper of poppers) {{
                const item = Array.from(popper.querySelectorAll(".el-select-dropdown__item, li, span, div"))
                    .find((el) => visible(el) && (el.innerText || el.textContent || "").trim() === expectedText);
                if (item) return true;
            }}
            return false;
        }}
        """

    def _batch_environment_group_selected_values_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };
            const clean = (value) => String(value || "").trim();
            const overlays = Array.from(document.querySelectorAll(".el-dialog, .el-drawer"))
                .filter((overlay) => visible(overlay) && (overlay.innerText || "").includes("设置环境分组"));
            for (const overlay of overlays.reverse()) {
                const labels = Array.from(overlay.querySelectorAll("label, .el-form-item__label"))
                    .filter((el) => visible(el) && clean(el.innerText || el.textContent) === "环境分组");
                for (const label of labels) {
                    const formItem = label.closest(".el-form-item");
                    const select = formItem?.querySelector(".el-select");
                    if (!select || !visible(select)) continue;
                    const values = [];
                    const tagSelectors = [
                        ".el-tag__content",
                        ".el-select__tags-text",
                        ".el-select__selected-item",
                        ".el-select__selection span",
                    ];
                    for (const selector of tagSelectors) {
                        for (const item of Array.from(select.querySelectorAll(selector)).filter(visible)) {
                            const text = clean(item.innerText || item.textContent);
                            if (text && text !== "×" && !values.includes(text)) values.push(text);
                        }
                    }
                    const poppers = Array.from(document.querySelectorAll(".el-select__popper, .el-popper"))
                        .filter(visible);
                    for (const popper of poppers) {
                        for (const item of Array.from(popper.querySelectorAll(".el-select-dropdown__item.is-selected"))
                            .filter(visible)) {
                            const text = clean(item.innerText || item.textContent);
                            if (text && !values.includes(text)) values.push(text);
                        }
                    }
                    const inputValue = clean(select.querySelector("input")?.value);
                    if (inputValue && !values.includes(inputValue)) values.push(inputValue);
                    return values.filter((item) => (
                        item
                        && !["请选择", "请选择环境分组"].includes(item)
                        && !/^\\+\\s*\\d+$/.test(item)
                    ));
                }
            }
            return [];
        }
        """

    def _batch_environment_tag_selected_values_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };
            const clean = (value) => String(value || "").trim();
            const overlays = Array.from(document.querySelectorAll(".el-dialog, .el-drawer"))
                .filter((overlay) => visible(overlay) && (overlay.innerText || "").includes("设置标签"));
            for (const overlay of overlays.reverse()) {
                const input = Array.from(overlay.querySelectorAll("input"))
                    .find((el) =>
                        visible(el)
                        && el.getAttribute("type") !== "radio"
                        && (el.getAttribute("placeholder") || "").includes("请选择/输入创建标签")
                    );
                const formItems = Array.from(overlay.querySelectorAll(".el-form-item"))
                    .filter((item) => visible(item) && clean(item.innerText || item.textContent).includes("选择标签"));
                const formItem = input?.closest(".el-form-item") || formItems[formItems.length - 1];
                const select = input?.closest(".el-select") || formItem?.querySelector(".el-select");
                if (!select || !visible(select)) continue;
                const values = [];
                const tagSelectors = [
                    ".el-tag__content",
                    ".el-tag__content .tw-truncate",
                    ".el-select__tags-text",
                    ".el-select__selected-item",
                    ".el-select__selection span",
                ];
                const roots = [select, formItem].filter(Boolean);
                for (const root of roots) {
                    for (const selector of tagSelectors) {
                        for (const item of Array.from(root.querySelectorAll(selector)).filter(visible)) {
                            const text = clean(item.innerText || item.textContent);
                            if (text && text !== "×" && !values.includes(text)) values.push(text);
                        }
                    }
                }
                if (!values.length && formItem) {
                    for (const item of Array.from(formItem.querySelectorAll("span, div")).filter(visible)) {
                        const text = clean(item.innerText || item.textContent);
                        if (
                            text
                            && text !== "×"
                            && text !== "选择标签"
                            && text !== "请选择/输入创建标签"
                            && !text.includes("请选择/输入创建标签")
                            && !values.includes(text)
                        ) values.push(text);
                    }
                }
                const poppers = Array.from(document.querySelectorAll(".el-select__popper, .el-popper"))
                    .filter(visible);
                for (const popper of poppers) {
                    for (const item of Array.from(popper.querySelectorAll(".el-select-dropdown__item.is-selected"))
                        .filter(visible)) {
                        const text = clean(item.innerText || item.textContent);
                        if (text && !values.includes(text)) values.push(text);
                    }
                }
                const inputValue = clean(input?.value);
                if (inputValue && !values.includes(inputValue)) values.push(inputValue);
                return values.filter((item) => (
                    item
                    && !["请选择", "请选择/输入创建标签"].includes(item)
                    && !/^\\+\\s*\\d+$/.test(item)
                ));
            }
            return [];
        }
        """

    def _create_environment_group_selected_values_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };
            const clean = (value) => String(value || "").trim();
            const drawers = Array.from(document.querySelectorAll(".el-drawer")).filter(visible);
            for (const drawer of drawers.reverse()) {
                const labels = Array.from(drawer.querySelectorAll("label, .el-form-item__label"))
                    .filter((el) => visible(el) && clean(el.innerText || el.textContent) === "环境分组");
                for (const label of labels) {
                    const formItem = label.closest(".el-form-item");
                    const select = formItem?.querySelector(".el-select");
                    if (!select || !visible(select)) continue;
                    const values = [];
                    const tagSelectors = [
                        ".el-tag__content",
                        ".el-select__tags-text",
                        ".el-select__selected-item",
                        ".el-select__selection span",
                    ];
                    for (const selector of tagSelectors) {
                        for (const item of Array.from(select.querySelectorAll(selector)).filter(visible)) {
                            const text = clean(item.innerText || item.textContent);
                            if (text && text !== "×" && !values.includes(text)) values.push(text);
                        }
                    }
                    const poppers = Array.from(document.querySelectorAll(".el-select__popper, .el-popper"))
                        .filter(visible);
                    for (const popper of poppers) {
                        for (const item of Array.from(popper.querySelectorAll(".el-select-dropdown__item.is-selected"))
                            .filter(visible)) {
                            const text = clean(item.innerText || item.textContent);
                            if (text && !values.includes(text)) values.push(text);
                        }
                    }
                    const inputValue = clean(select.querySelector("input")?.value);
                    if (inputValue && !values.includes(inputValue)) values.push(inputValue);
                    return values.filter((item) => (
                        item
                        && !["请选择", "请选择环境分组"].includes(item)
                        && !/^\\+\\s*\\d+$/.test(item)
                    ));
                }
            }
            return [];
        }
        """

    def _active_environment_name_input_value_script(self) -> str:
        return f"""
        () => {{
            const selector = {self.locator("environment_name_input")!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const overlays = Array.from(document.querySelectorAll(".el-drawer, .el-dialog"))
                .filter(visible);
            for (const overlay of overlays.reverse()) {{
                const input = Array.from(overlay.querySelectorAll(selector)).find(visible);
                if (input) return input.value || "";
            }}
            return "";
        }}
        """

    def _create_environment_group_chip_values_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            };
            const clean = (value) => String(value || "").replace(/×/g, "").trim();
            const drawers = Array.from(document.querySelectorAll(".el-drawer")).filter(visible);
            for (const drawer of drawers.reverse()) {
                const labels = Array.from(drawer.querySelectorAll("label, .el-form-item__label"))
                    .filter((el) => visible(el) && clean(el.innerText || el.textContent) === "环境分组");
                for (const label of labels) {
                    const formItem = label.closest(".el-form-item");
                    const select = formItem?.querySelector(".el-select");
                    if (!select || !visible(select)) continue;
                    const values = [];
                    const chips = Array.from(select.querySelectorAll(".el-tag, .el-select__selected-item"))
                        .filter((chip) => visible(chip) && !chip.closest(".el-select-dropdown__item"));
                    for (const chip of chips) {
                        const text = clean(chip.innerText || chip.textContent);
                        if (
                            text
                            && !["请选择", "请选择环境分组"].includes(text)
                            && !/^\\+\\s*\\d+$/.test(text)
                            && !values.includes(text)
                        ) values.push(text);
                    }
                    return values;
                }
            }
            return [];
        }
        """

    def _click_first_create_environment_group_close_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            };
            const clean = (value) => String(value || "").trim();
            const fireClick = (el) => {
                for (const type of ["pointerdown", "mousedown", "mouseup", "click"]) {
                    el.dispatchEvent(new MouseEvent(type, {
                        bubbles: true,
                        cancelable: true,
                        view: window,
                    }));
                }
            };
            const drawers = Array.from(document.querySelectorAll(".el-drawer")).filter(visible);
            for (const drawer of drawers.reverse()) {
                const labels = Array.from(drawer.querySelectorAll("label, .el-form-item__label"))
                    .filter((el) => visible(el) && clean(el.innerText || el.textContent) === "环境分组");
                for (const label of labels) {
                    const formItem = label.closest(".el-form-item");
                    const select = formItem?.querySelector(".el-select");
                    if (!select || !visible(select)) continue;
                    const chips = Array.from(select.querySelectorAll(".el-tag, .el-select__selected-item"))
                        .filter((chip) => visible(chip) && !chip.closest(".el-select-dropdown__item"))
                        .filter((chip) => !/^\\+\\s*\\d+$/.test(clean(chip.innerText || chip.textContent)));
                    for (const chip of chips) {
                        const close = Array.from(chip.querySelectorAll(".el-tag__close, .el-icon-close, i, svg"))
                            .find(visible);
                        if (close) {
                            fireClick(close);
                            return true;
                        }
                    }
                    const allCloseButtons = Array.from(select.querySelectorAll(".el-tag__close, .el-icon-close, i, svg"))
                        .filter((el) => visible(el) && !el.closest(".el-select-dropdown__item"));
                    if (allCloseButtons.length) {
                        fireClick(allCloseButtons[0]);
                        return true;
                    }
                }
            }
            return false;
        }
        """

    def _create_environment_tag_selected_values_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };
            const clean = (value) => String(value || "").trim();
            const isRealTag = (value) => (
                value
                && value !== "×"
                && !["请选择", "请选择/输入创建标签"].includes(value)
                && !/^设置标签\\(\\d+\\)$/.test(value)
                && !/^\\+\\s*\\d+$/.test(value)
            );
            const unique = (values) => Array.from(new Set(values.filter(isRealTag)));
            const popovers = Array.from(document.querySelectorAll(".create-env-tag-popover, .el-popover, .el-popper"))
                .filter((popover) => visible(popover) && (popover.innerText || "").includes("标签"));
            for (const popover of popovers.reverse()) {
                const selectedChips = Array.from(popover.querySelectorAll(".el-tag.is-closable"))
                    .filter(visible)
                    .filter((el) => !el.closest(".el-select-dropdown__item"))
                    .map((el) => {
                        const content = el.querySelector(".el-tag__content, .tw-truncate");
                        return clean(content?.innerText || content?.textContent || el.innerText || el.textContent);
                    });
                const selected = unique(selectedChips);
                if (selected.length) return selected;
            }
            const drawers = Array.from(document.querySelectorAll(".el-drawer")).filter(visible);
            for (const drawer of drawers.reverse()) {
                const input = Array.from(drawer.querySelectorAll("input"))
                    .find((el) => visible(el) && (el.getAttribute("placeholder") || "").includes("请选择/输入创建标签"));
                const select = input?.closest(".el-select");
                if (!select || !visible(select)) continue;
                const values = [];
                const tagSelectors = [
                    ".el-tag__content",
                    ".el-select__tags-text",
                    ".el-select__selected-item",
                    ".el-select__selection span",
                ];
                for (const selector of tagSelectors) {
                    for (const item of Array.from(select.querySelectorAll(selector)).filter(visible)) {
                        const text = clean(item.innerText || item.textContent);
                        if (text && text !== "×" && !values.includes(text)) values.push(text);
                    }
                }
                return unique(values);
            }
            return [];
        }
        """

    def _select_dropdown_option_script(self, text: str) -> str:
        return f"""
        () => {{
            const expectedText = {text!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const poppers = Array.from(document.querySelectorAll(".el-select__popper, .el-popper"))
                .filter(visible);
            for (const popper of poppers) {{
                const item = Array.from(popper.querySelectorAll(".el-select-dropdown__item, li, span, div"))
                    .find((el) => visible(el) && (el.innerText || el.textContent || "").trim() === expectedText);
                if (item) return item.closest(".el-select-dropdown__item") || item;
            }}
            return null;
        }}
        """

    def _is_browser_kernel_selected(self, kernel_label: str) -> bool:
        spec = self._parse_browser_kernel_label(kernel_label)
        display_candidates = list(spec["display_candidates"])
        button_prefixes = list(spec["button_prefixes"])
        version = str(spec["version"] or "")
        return bool(
            self.cdp.evaluate(
                f"""
                () => {{
                    const displayCandidates = {display_candidates!r}.map((v) => String(v || "").trim().toLowerCase()).filter(Boolean);
                    const buttonPrefixes = {button_prefixes!r}.map((v) => String(v || "").trim().toLowerCase()).filter(Boolean);
                    const hasVersion = {"true" if version else "false"};
                    const visible = (el) => {{
                        const rect = el.getBoundingClientRect();
                        return rect.width > 0 && rect.height > 0;
                    }};
                    const clean = (value) => String(value || "").trim().toLowerCase();
                    const drawers = Array.from(document.querySelectorAll(".el-drawer")).filter(visible);
                    for (const drawer of drawers.reverse()) {{
                        const labels = Array.from(drawer.querySelectorAll("label, .el-form-item__label"))
                            .filter((el) => visible(el) && (el.innerText || el.textContent || "").trim() === "浏览器内核");
                        for (const label of labels) {{
                            const formItem = label.closest(".el-form-item");
                            if (!formItem) continue;
                            const dropdownButtons = Array.from(
                                formItem.querySelectorAll('.el-dropdown button, button[aria-haspopup="menu"], button[aria-pressed]')
                            ).filter(visible);
                            if (dropdownButtons.length > 0) {{
                                const activeButton = dropdownButtons.find((btn) => btn.getAttribute("aria-pressed") === "true");
                                if (!activeButton) return false;
                                const activeText = clean(activeButton.innerText || activeButton.textContent);
                                if (hasVersion) {{
                                    return displayCandidates.some((c) => activeText === c || activeText.includes(c));
                                }}
                                return buttonPrefixes.some((p) => activeText.startsWith(p));
                            }}
                            const itemText = clean(formItem.innerText || formItem.textContent);
                            if (displayCandidates.some((c) => itemText.includes(c))) return true;
                        }}
                    }}
                    return false;
                }}
                """
            )
        )

    def _wait_create_environment_kernel_selected(self, kernel_label: str) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            if self._is_browser_kernel_selected(kernel_label):
                return
            time.sleep(0.3)
        raise TimeoutError(f"create environment kernel was not selected: {kernel_label}")

    def _batch_action_element_script(self, action_text: str) -> str:
        return f"""
        () => {{
            const expectedText = {action_text!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const candidates = Array.from(document.querySelectorAll("div,span"))
                .filter((el) => visible(el) && (el.innerText || el.textContent || "").trim() === expectedText);
            for (const candidate of candidates) {{
                const clickable = candidate.closest(".tw-cursor-pointer") || candidate.parentElement;
                if (clickable && clickable.classList.contains("tw-cursor-pointer") && visible(clickable)) return clickable;
            }}
            for (const candidate of candidates) {{
                const childClickable = Array.from(candidate.querySelectorAll(".tw-cursor-pointer"))
                    .find((el) => visible(el) && (el.innerText || el.textContent || "").trim() === expectedText);
                if (childClickable) return childClickable;
            }}
            for (const candidate of candidates) {{
                const clickable = candidate.parentElement;
                if (clickable && visible(clickable)) return clickable;
            }}
            return null;
        }}
        """

    def _batch_more_operation_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };
            return Array.from(document.querySelectorAll(".el-sub-menu__title"))
                .find((el) => visible(el) && (el.innerText || el.textContent || "").trim() === "更多操作") || null;
        }
        """

    def _batch_more_menu_item_script(self, text: str) -> str:
        return f"""
        () => {{
            const expectedText = {text!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const poppers = Array.from(document.querySelectorAll(".el-popper, .el-menu--popup-container"))
                .filter(visible);
            for (const popper of poppers) {{
                const item = Array.from(popper.querySelectorAll(".el-menu-item, li, div"))
                    .find((el) => visible(el) && (el.innerText || el.textContent || "").trim() === expectedText);
                if (item) return item;
            }}
            return null;
        }}
        """

    def _batch_more_menu_item_exists_script(self, text: str) -> str:
        finder = self._batch_more_menu_item_script(text)
        return f"""
        () => {{
            const findItem = {finder};
            return Boolean(findItem());
        }}
        """

    def _visible_dropdown_item_script(self, text: str) -> str:
        return f"""
        () => {{
            const expectedText = {text!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const poppers = Array.from(document.querySelectorAll(".el-dropdown__popper, .el-popper"))
                .filter((el) => visible(el));
            for (const popper of poppers) {{
                const item = Array.from(popper.querySelectorAll(".el-dropdown-menu__item, li, button, span"))
                    .find((el) => visible(el) && (el.innerText || el.textContent || "").trim() === expectedText);
                if (item) return item;
            }}
            return null;
        }}
        """

    def _visible_dropdown_item_exists_script(self, text: str) -> str:
        finder = self._visible_dropdown_item_script(text)
        return f"""
        () => {{
            const findItem = {finder};
            return Boolean(findItem());
        }}
        """

    def _batch_action_visible_script(self, action_text: str) -> str:
        finder = self._batch_action_element_script(action_text)
        return f"""
        () => {{
            const findAction = {finder};
            return Boolean(findAction());
        }}
        """

    def _visible_locator_script(self, locator_name: str) -> str:
        return f"""
        () => {{
            const selector = {self.locator(locator_name)!r};
            const visible = (el) => {{
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            }};
            const candidates = Array.from(document.querySelectorAll(selector))
                .filter(visible)
                .map((el) => {{
                    const rect = el.getBoundingClientRect();
                    return {{ el, area: rect.width * rect.height }};
                }})
                .sort((left, right) => left.area - right.area);
            return candidates[0]?.el || null;
        }}
        """

    def _visible_text_element_script(self, text: str, locator_name: str = "visible_text_candidates") -> str:
        return f"""
        () => {{
            const selector = {self.locator(locator_name)!r};
            const expectedText = {text!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const candidates = Array.from(document.querySelectorAll(selector))
                .filter((el) => visible(el) && (el.innerText || el.textContent || "").trim() === expectedText)
                .map((el) => {{
                    const rect = el.getBoundingClientRect();
                    return {{ el, area: rect.width * rect.height }};
                }})
                .sort((left, right) => left.area - right.area);
            return candidates[0]?.el || null;
        }}
        """

    def _visible_menu_item_script(self, text: str) -> str:
        return f"""
        () => {{
            const selector = {self.locator("environment_menu_candidates")!r};
            const expectedText = {text!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const candidates = Array.from(document.querySelectorAll(selector))
                .filter((el) => visible(el) && (el.innerText || el.textContent || "").trim() === expectedText)
                .map((el) => {{
                    const rect = el.getBoundingClientRect();
                    return {{ el, visibleArea: Math.max(0, rect.width) * Math.max(0, Math.min(rect.bottom, window.innerHeight) - Math.max(rect.top, 0)) }};
                }})
                .sort((left, right) => right.visibleArea - left.visibleArea);
            return candidates[0]?.el || null;
        }}
        """

    def _dispatch_visible_menu_item_click_script(self, text: str) -> str:
        return f"""
        () => {{
            const expectedText = {text!r};
            const visible = (el) => {{
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            }};
            const candidates = Array.from(document.querySelectorAll(".el-menu-item, li, a, button, div"))
                .filter((el) => visible(el) && (el.innerText || el.textContent || "").trim() === expectedText)
                .map((el) => {{
                    const rect = el.getBoundingClientRect();
                    return {{ el, x: rect.x, y: rect.y, area: rect.width * rect.height }};
                }})
                .sort((left, right) => left.x - right.x || left.y - right.y || left.area - right.area);
            const target = candidates[0]?.el;
            if (!target) return false;
            for (const type of ["pointerdown", "mousedown", "mouseup", "click"]) {{
                target.dispatchEvent(new MouseEvent(type, {{
                    bubbles: true,
                    cancelable: true,
                    view: window,
                }}));
            }}
            return true;
        }}
        """

    def _create_environment_submit_button_script(self) -> str:
        # APP 3.0.6 uses a split control, not an Element Plus footer. The main
        # action has data-testid=create-env; its preferences arrow is separate.
        return f"""
        () => {{
            const overlaySelector = ".el-drawer, .el-dialog, .el-message-box";
            const nameInputSelector = {self.locator("environment_name_input")!r};
            const batchCountSelector = {self.locator("batch_create_count_input")!r};
            const visible = (el) => {{
                if (!el) return false;
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none" && style.visibility !== "hidden"
                    && Number(style.opacity || "1") > 0.01
                    && el.getAttribute("aria-hidden") !== "true"
                    && rect.width > 0 && rect.height > 0;
            }};
            const overlays = Array.from(document.querySelectorAll(".el-drawer, .el-dialog"))
                .filter(visible).reverse();
            for (const overlay of overlays) {{
                const owns = (el) => el.closest(overlaySelector) === overlay;
                const headerText = Array.from(overlay.querySelectorAll(".el-drawer__header, .el-dialog__header"))
                    .filter(owns).map((el) => (el.innerText || el.textContent || "").trim()).join(" ");
                const dedicated = Array.from(overlay.querySelectorAll("button[data-testid='create-env']"))
                    .find((el) => owns(el) && visible(el));
                const hasCreateInput = Boolean(overlay.querySelector(nameInputSelector)
                    || overlay.querySelector(batchCountSelector));
                const createTitle = ["创建环境", "批量创建", "批量创建环境"]
                    .includes(headerText.replace(/\\s+/g, ""));
                if (!createTitle && !dedicated
                    && !(headerText === "" && hasCreateInput)) continue;
                if (dedicated) return dedicated;
                const buttons = Array.from(overlay.querySelectorAll("button"))
                    .filter((el) => owns(el) && visible(el)
                        && !el.matches("[data-testid='create-env-preferences-toggle'], .el-dropdown__caret-button"));
                // Older APP builds use a plain “确定” button. Keep this fallback
                // local to create flows: edit/delete dialogs retain their rules.
                for (const text of ["创建环境", "确定"]) {{
                    const button = buttons.find((el) => (el.innerText || el.textContent || "").trim() === text);
                    if (button) return button;
                }}
            }}
            return null;
        }}
        """

    def _create_environment_submit_button_state(self) -> dict:
        value = self.cdp.evaluate(self._create_environment_submit_button_state_script())
        return value if isinstance(value, dict) else {}

    def _create_environment_submit_button_state_script(self) -> str:
        return f"""
        () => {{
            const button = ({self._create_environment_submit_button_script()})();
            if (!button) return {{ visible: false, loading: false, disabled: false }};
            const ariaDisabled = button.getAttribute("aria-disabled");
            return {{
                visible: true,
                text: (button.innerText || button.textContent || "").trim(),
                testId: button.getAttribute("data-testid"),
                loading: button.classList.contains("is-loading")
                    || button.getAttribute("aria-busy") === "true"
                    || Boolean(button.querySelector(".is-loading, .el-icon-loading, [class*='loading']")),
                disabled: Boolean(button.disabled) || ariaDisabled === "true"
                    || button.classList.contains("is-disabled"),
                className: String(button.className || ""),
                ariaDisabled,
            }};
        }}
        """

    def _active_overlay_button_script(self, text: str) -> str:
        return f"""
        () => {{
            const overlaySelector = {self.locator("blocking_overlay")!r};
            const buttonSelector = {self.locator("button")!r};
            const expectedText = {text!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const overlays = Array.from(document.querySelectorAll(overlaySelector))
                .filter((el) => visible(el));
            for (const overlay of overlays.reverse()) {{
                const button = Array.from(overlay.querySelectorAll(buttonSelector))
                    .find((el) => visible(el) && (el.innerText || el.textContent || "").trim() === expectedText);
                if (button) return button;
            }}
            return null;
        }}
        """

    def _create_environment_drawer_visible(self) -> bool:
        return bool(self.cdp.evaluate(self._create_environment_drawer_visible_script()))

    def _active_overlay_button_state(self, text: str) -> dict:
        value = self.cdp.evaluate(self._active_overlay_button_state_script(text))
        return value if isinstance(value, dict) else {}

    def _create_environment_button_state_script(self) -> str:
        return f"""
        () => {{
            const selector = {self.locator("create_button")!r};
            const button = document.querySelector(selector);
            if (!button) return {{ visible: false, enabled: false }};
            const style = window.getComputedStyle(button);
            const rect = button.getBoundingClientRect();
            const visible = style.display !== "none"
                && style.visibility !== "hidden"
                && Number(style.opacity || "1") > 0.01
                && rect.width > 0
                && rect.height > 0;
            const enabled = !button.disabled
                && button.getAttribute("aria-disabled") !== "true"
                && !button.classList.contains("is-disabled");
            return {{ visible, enabled }};
        }}
        """

    def _create_environment_drawer_visible_script(self) -> str:
        return f"""
        () => {{
            const nameInputSelector = {self.locator("environment_name_input")!r};
            const batchCountInputSelector = {self.locator("batch_create_count_input")!r};
            const visible = (el) => {{
                if (!el) return false;
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && Number(style.opacity || "1") > 0.01
                    && el.getAttribute("aria-hidden") !== "true"
                    && !el.classList.contains("is-leave")
                    && rect.width > 0
                    && rect.height > 0
                    && rect.right > 0
                    && rect.bottom > 0
                    && rect.left < window.innerWidth
                    && rect.top < window.innerHeight;
            }};
            return Array.from(document.querySelectorAll(".el-drawer"))
                .filter(visible)
                .some((drawer) => {{
                    const text = drawer.innerText || drawer.textContent || "";
                    return text.includes("创建环境")
                        || text.includes("批量创建")
                        || Boolean(drawer.querySelector(nameInputSelector))
                        || Boolean(drawer.querySelector(batchCountInputSelector));
                }});
        }}
        """

    def _active_overlay_button_state_script(self, text: str) -> str:
        return f"""
        () => {{
            const overlaySelector = {self.locator("blocking_overlay")!r};
            const buttonSelector = {self.locator("button")!r};
            const expectedText = {text!r};
            const visible = (el) => {{
                if (!el) return false;
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && Number(style.opacity || "1") > 0.01
                    && rect.width > 0
                    && rect.height > 0;
            }};
            const overlays = Array.from(document.querySelectorAll(overlaySelector))
                .filter(visible);
            for (const overlay of overlays.reverse()) {{
                const button = Array.from(overlay.querySelectorAll(buttonSelector))
                    .find((el) => visible(el) && (el.innerText || el.textContent || "").trim() === expectedText);
                if (!button) continue;
                const className = String(button.className || "");
                const ariaDisabled = button.getAttribute("aria-disabled");
                const loading = button.classList.contains("is-loading")
                    || Boolean(button.querySelector(".is-loading, .el-icon-loading, [class*='loading']"));
                const disabled = Boolean(button.disabled)
                    || ariaDisabled === "true"
                    || button.classList.contains("is-disabled");
                return {{
                    visible: true,
                    text: (button.innerText || button.textContent || "").trim(),
                    disabled,
                    loading,
                    className,
                    ariaDisabled,
                }};
            }}
            return {{ visible: false, loading: false, disabled: false }};
        }}
        """

    def _message_box_button_script(self, text: str) -> str:
        return f"""
        () => {{
            const messageBoxSelector = {self.locator("message_box")!r};
            const buttonSelector = {self.locator("button")!r};
            const expectedText = {text!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const boxes = Array.from(document.querySelectorAll(messageBoxSelector))
                .filter(visible);
            for (const box of boxes.reverse()) {{
                const button = Array.from(box.querySelectorAll(buttonSelector))
                    .find((el) => visible(el) && (el.innerText || el.textContent || "").trim() === expectedText);
                if (button) return button;
            }}
            return null;
        }}
        """

    def _forbidden_open_environment_dialog_visible_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            };
            return Array.from(document.querySelectorAll(".el-message-box, .el-dialog"))
                .some((overlay) => visible(overlay) && (overlay.innerText || overlay.textContent || "").includes("禁止打开环境"));
        }
        """

    def _forbidden_open_environment_dialog_close_button_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            };
            const overlays = Array.from(document.querySelectorAll(".el-message-box, .el-dialog"))
                .filter((overlay) => visible(overlay) && (overlay.innerText || overlay.textContent || "").includes("禁止打开环境"));
            for (const overlay of overlays.reverse()) {
                const closeButton = Array.from(overlay.querySelectorAll("button"))
                    .find((button) => visible(button) && (button.innerText || button.textContent || "").trim() === "关闭");
                if (closeButton) return closeButton;
                const headerClose = overlay.querySelector(".el-message-box__headerbtn, .el-dialog__headerbtn, button[aria-label='Close']");
                if (headerClose && visible(headerClose)) return headerClose;
            }
            return null;
        }
        """

    def _open_environment_failure_dialog_visible_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            };
            const clean = (value) => String(value || "").replace(/\\s+/g, " ").trim();
            return Array.from(document.querySelectorAll(".el-message-box, .el-dialog"))
                .some((overlay) => visible(overlay) && clean(overlay.innerText || overlay.textContent).includes("打开环境失败"));
        }
        """

    def _open_environment_failure_dialog_text_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            };
            const clean = (value) => String(value || "").replace(/\\s+/g, " ").trim();
            const overlays = Array.from(document.querySelectorAll(".el-message-box, .el-dialog"))
                .filter((overlay) => visible(overlay) && clean(overlay.innerText || overlay.textContent).includes("打开环境失败"));
            return overlays.length ? clean(overlays[overlays.length - 1].innerText || overlays[overlays.length - 1].textContent) : "";
        }
        """

    def _open_environment_failure_dialog_close_button_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            };
            const clean = (value) => String(value || "").replace(/\\s+/g, " ").trim();
            const overlays = Array.from(document.querySelectorAll(".el-message-box, .el-dialog"))
                .filter((overlay) => visible(overlay) && clean(overlay.innerText || overlay.textContent).includes("打开环境失败"));
            for (const overlay of overlays.reverse()) {
                const buttons = Array.from(overlay.querySelectorAll("button")).filter(visible);
                const preferred = buttons.find((button) => {
                    const text = clean(button.innerText || button.textContent);
                    return text === "确定" || text === "确认" || text === "关闭";
                });
                if (preferred) return preferred;
                const headerClose = overlay.querySelector(".el-message-box__headerbtn, .el-dialog__headerbtn, button[aria-label='Close']");
                if (headerClose && visible(headerClose)) return headerClose;
            }
            return null;
        }
        """

    def _environment_action_rect(self, name: str, action_text: str) -> dict:
        script = f"""
        () => {{
            const expectedName = {name!r};
            const expectedAction = {action_text!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const rows = Array.from(document.querySelectorAll(".el-table__row, tbody tr"))
                .filter((row) => visible(row) && (row.innerText || "").includes(expectedName));
            const row = rows[0];
            if (!row) return null;
            const button = Array.from(row.querySelectorAll("button"))
                .find((el) => visible(el) && (el.innerText || el.textContent || "").trim() === expectedAction);
            if (!button) return null;
            const rect = button.getBoundingClientRect();
            return {{ x: rect.x, y: rect.y, width: rect.width, height: rect.height }};
        }}
        """
        rect = self.cdp.evaluate(script)
        if not rect:
            raise RuntimeError(f"environment action was not found: name={name}, action={action_text}")
        return rect

    def _selected_environment_count(self) -> int:
        script = """
        () => {
            const visible = (el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };
            return Array.from(document.querySelectorAll(".el-checkbox.is-checked"))
                .filter((el) => visible(el) && !el.closest("thead")).length;
        }
        """
        return int(self.cdp.evaluate(script) or 0)

    def _wait_selected_count(self, expected_count: int) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            if self._selected_environment_count() == expected_count:
                return
            time.sleep(0.2)
        raise TimeoutError(f"selected environment count did not become {expected_count}")

    def _pid_from_open_env_request(self, request: dict[str, str]) -> int:
        # APP 打开环境时 /open_env 请求体里带内核主进程 PID，后续用该 PID 读取命令行和 CDP 端口。
        post_data = request.get("post_data", "")
        try:
            payload = json.loads(post_data)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"open_env request body is not valid JSON: {post_data}") from exc
        pid = str(payload.get("pid", "")).strip()
        if not pid.isdigit():
            raise RuntimeError(f"open_env request did not contain a valid pid: {post_data}")
        return int(pid)

    def wait_environment_action_text(
        self,
        name: str,
        action_text: str,
        timeout_seconds: int | None = None,
    ) -> None:
        default_key = "environment_open_seconds" if action_text == "关闭" else "environment_close_seconds"
        default_value = 90 if action_text in {"打开", "关闭"} else 60
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, default_key, default_value)
        with self.phase_timing(
            "environment.wait_action_text",
            name=name,
            action_text=action_text,
            timeout_seconds=timeout_seconds,
        ):
            deadline = time.time() + timeout_seconds
            while time.time() < deadline:
                if self.environment_action_text(name) == action_text:
                    return
                time.sleep(0.5)
            raise TimeoutError(f"environment action text did not become {action_text}: {name}")

    def _environment_row(self, name: str) -> dict:
        for row in self._environment_rows():
            if row.get("name") == name:
                return row
        raise RuntimeError(f"environment row was not found: {name}")

    def _environment_row_by_serial(self, serial: str) -> dict:
        for row in self._environment_rows():
            if str(row.get("serial", "")).strip() == str(serial).strip():
                return row
        raise RuntimeError(f"environment row was not found by serial: {serial}")

    def _environment_cell_text_by_header_and_serial_script(self, serial: str, header_text: str) -> str:
        return f"""
        () => {{
            const expectedSerial = {str(serial).strip()!r};
            const expectedHeader = {header_text!r};
            const normalizeHeader = (value) => {{
                const text = String(value || "")
                    .replace(/\\s+/g, "")
                    .replace(/升序/g, "")
                    .replace(/降序/g, "")
                    .replace(/排序/g, "")
                    .replace(/[▲▼]/g, "")
                    .trim();
                const aliases = {{
                    "环境序号": ["环境序号", "序号"],
                    "环境名称": ["环境名称", "名称"],
                    "环境分组": ["环境分组", "分组"],
                    "备注": ["备注"],
                    "标签": ["标签"],
                    "操作": ["操作"],
                }};
                for (const [canonical, values] of Object.entries(aliases)) {{
                    if (values.some((item) => text === item || text.includes(item))) return canonical;
                }}
                return text;
            }};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const clean = (value) => String(value || "").trim();
            const headers = Array.from(document.querySelectorAll(".el-table__header th, thead th"))
                .filter(visible)
                .map((th) => normalizeHeader(th.innerText || th.textContent));
            const serialIndex = headers.findIndex((text) => text === "环境序号");
            const targetIndex = headers.findIndex((text) => text === normalizeHeader(expectedHeader));
            if (targetIndex < 0) return "";
            const rows = Array.from(document.querySelectorAll(".el-table__row, tbody tr"))
                .filter(visible);
            for (const row of rows) {{
                const cells = Array.from(row.querySelectorAll("td"))
                    .filter(visible)
                    .map((cell) => clean(cell.innerText || cell.textContent));
                const rowSerial = serialIndex >= 0 ? cells[serialIndex] : cells[0];
                const fallbackSerialMatch = cells.slice(0, 3).includes(expectedSerial);
                if (rowSerial !== expectedSerial && !fallbackSerialMatch) continue;
                return cells[targetIndex] || "";
            }}
            return "";
        }}
        """

    def _environment_tag_values_by_serial_script(self, serial: str) -> str:
        return f"""
        () => {{
            const expectedSerial = {str(serial).strip()!r};
            const normalizeHeader = (value) => {{
                const text = String(value || "")
                    .replace(/\\s+/g, "")
                    .replace(/升序/g, "")
                    .replace(/降序/g, "")
                    .replace(/排序/g, "")
                    .replace(/[▲▼]/g, "")
                    .trim();
                const aliases = {{
                    "环境序号": ["环境序号", "序号"],
                    "环境名称": ["环境名称", "名称"],
                    "环境分组": ["环境分组", "分组"],
                    "备注": ["备注"],
                    "标签": ["标签"],
                    "操作": ["操作"],
                }};
                for (const [canonical, values] of Object.entries(aliases)) {{
                    if (values.some((item) => text === item || text.includes(item))) return canonical;
                }}
                return text;
            }};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const clean = (value) => String(value || "").trim();
            const headers = Array.from(document.querySelectorAll(".el-table__header th, thead th"))
                .filter(visible)
                .map((th) => normalizeHeader(th.innerText || th.textContent));
            const serialIndex = headers.findIndex((text) => text === "环境序号");
            const tagIndex = headers.findIndex((text) => text === "标签");
            if (tagIndex < 0) return [];

            const rows = Array.from(document.querySelectorAll(".el-table__row, tbody tr"))
                .filter(visible);
            for (const row of rows) {{
                const cells = Array.from(row.querySelectorAll("td")).filter(visible);
                const cellTexts = cells.map((cell) => clean(cell.innerText || cell.textContent));
                const rowSerial = serialIndex >= 0 ? cellTexts[serialIndex] : cellTexts[0];
                const fallbackSerialMatch = cellTexts.slice(0, 3).includes(expectedSerial);
                if (rowSerial !== expectedSerial && !fallbackSerialMatch) continue;

                const tagCell = cells[tagIndex];
                if (!tagCell) return [];
                const tagTexts = Array.from(tagCell.querySelectorAll(".el-tag"))
                    .filter(visible)
                    .map((tag) => {{
                        const content = tag.querySelector(".el-tag__content, .tw-truncate");
                        return clean(content?.innerText || content?.textContent || tag.innerText || tag.textContent);
                    }});
                if (tagTexts.length) return Array.from(new Set(tagTexts));

                return clean(tagCell.innerText || tagCell.textContent)
                    .split(/\\n|,|，|、|；|;|\\//)
                    .map((item) => clean(item))
                    .filter(Boolean);
            }}
            return [];
        }}
        """

    def _assert_response_success(self, response: dict[str, str | int], action_name: str) -> None:
        status = int(response.get("status", 0) or 0)
        if not 200 <= status < 300:
            raise RuntimeError(f"{action_name} request failed: status={status}, response={response}")

    @staticmethod
    def _proxy_host_port_from_quick_input(proxy_address: str) -> tuple[str, str]:
        value = str(proxy_address or "").strip()
        parsed = urlsplit(value if "://" in value else f"//{value}")
        try:
            port = parsed.port
        except ValueError as exc:
            raise ValueError(f"proxy quick input has an invalid port: {proxy_address}") from exc
        if not parsed.hostname or port is None:
            raise ValueError(f"proxy quick input must contain host and port: {proxy_address}")
        return parsed.hostname, str(port)

    @staticmethod
    def _serials_match_sort(serials: list[int], direction: str) -> bool:
        if direction == "ascending":
            return all(left <= right for left, right in zip(serials, serials[1:]))
        if direction == "descending":
            return all(left >= right for left, right in zip(serials, serials[1:]))
        return False

    @classmethod
    def _serials_without_leading_sort_exceptions(cls, serials: list[int], direction: str) -> list[int]:
        # 置顶环境会固定在列表首行，不参与普通“环境序号”升降序；排序断言只校验置顶行之后的普通行。
        candidate = list(serials)
        while len(candidate) >= 2 and not cls._serials_match_sort(candidate, direction):
            candidate = candidate[1:]
        return candidate

    @staticmethod
    def _unique_non_empty(values: list[str]) -> list[str]:
        result: list[str] = []
        for value in values:
            text = str(value).strip()
            if text and text not in result:
                result.append(text)
        return result

    def _parse_environment_group_text(self, group_text: str) -> list[str]:
        text = str(group_text).strip()
        if not text:
            return []
        normalized = (
            text.replace("，", "\n")
            .replace(",", "\n")
            .replace("、", "\n")
            .replace("；", "\n")
            .replace(";", "\n")
            .replace("/", "\n")
        )
        groups = []
        for item in normalized.splitlines():
            value = re.sub(r"\s*等\s*\d+\s*个\s*$", "", item).strip()
            if not value or value == "查看":
                continue
            groups.append(value)
        return self._unique_non_empty(groups)

    def _parse_environment_tag_text(self, tag_text: str) -> list[str]:
        text = str(tag_text).strip()
        if not text or text == "--":
            return []
        normalized = (
            text.replace("查看", "\n")
            .replace(",", "\n")
            .replace("，", "\n")
            .replace("、", "\n")
            .replace("；", "\n")
            .replace(";", "\n")
            .replace("/", "\n")
        )
        return self._normal_tag_values([item.strip() for item in normalized.splitlines()])

    def _normal_tag_values(self, tag_values: list[str]) -> list[str]:
        tags = []
        for value in tag_values:
            text = str(value).strip()
            if (
                not text
                or text == "--"
                or text == "×"
                or text in {"请选择", "请选择/输入创建标签"}
                or text.startswith("设置标签(")
                or text.startswith("+")
            ):
                continue
            tags.append(text)
        return self._unique_non_empty(tags)

    def _environment_rows(self, *, wait_for_loading: bool = True) -> list[dict]:
        if wait_for_loading:
            self._wait_before_read_environment_list()
        # Element Plus 表格列可能动态隐藏/冻结；这里读取可见 tr/td，并约定 cells[1] 是环境名称列。
        script = """
        () => {
            const visible = (el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };
            return Array.from(document.querySelectorAll(".el-table__row, tbody tr"))
                .filter((row) => visible(row))
                .map((row) => {
                    let cells = Array.from(row.querySelectorAll("td"))
                        .map((cell) => (cell.innerText || cell.textContent || "").trim())
                        .filter(Boolean);
                    if (cells.length === 0) {
                        cells = Array.from(row.querySelectorAll(".cell"))
                            .map((cell) => (cell.innerText || cell.textContent || "").trim())
                            .filter(Boolean);
                    }
                    const buttons = Array.from(row.querySelectorAll("button"))
                        .map((button) => (button.innerText || button.textContent || "").trim())
                        .filter(Boolean);
                    return {
                        serial: cells[0] || "",
                        name: cells[1] || "",
                        remark: cells[2] || "",
                        group: cells[3] || "",
                        cells,
                        action: buttons.find((text) => ["打开", "关闭"].includes(text)) || "",
                    };
                })
                .filter((row) => row.name);
        }
        """
        value = self.cdp.evaluate(script)
        return value if isinstance(value, list) else []

    def _wait_for_environment_list(self, timeout_seconds: int | None = None) -> None:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "page_seconds", 10)
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            try:
                if self._environment_list_shell_visible() or self._environment_rows(wait_for_loading=False):
                    return
            except Exception:
                pass
            time.sleep(0.5)
        raise TimeoutError("environment list did not appear")

    def _wait_for_table_not_loading(self, timeout_seconds: int | None = None) -> None:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "search_result_seconds", 10)
        deadline = time.time() + timeout_seconds
        stable_not_loading_count = 0
        while time.time() < deadline:
            try:
                if not self._environment_table_loading_visible():
                    stable_not_loading_count += 1
                    if stable_not_loading_count >= 2:
                        return
                else:
                    stable_not_loading_count = 0
            except Exception:
                return
            time.sleep(0.3)
        raise TimeoutError("environment table is still loading")

    def _wait_before_read_environment_list(self, timeout_seconds: int | None = None) -> None:
        timeout_seconds = timeout_seconds or config_timeout_seconds(self.config, "search_result_seconds", 10)
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            try:
                if not self._environment_table_loading_visible():
                    return
            except Exception:
                return
            time.sleep(0.2)
        raise TimeoutError("environment table is still loading before reading list content")

    def _wait_for_environment_list_not_loading_with_refresh_retry(
        self,
        *,
        timeout_seconds: int | None = None,
        refresh_retries: int | None = None,
    ) -> None:
        timeout_seconds = timeout_seconds or self.ENVIRONMENT_LIST_LOADING_SECONDS
        refresh_retries = (
            self.ENVIRONMENT_LIST_LOADING_REFRESH_RETRIES
            if refresh_retries is None
            else refresh_retries
        )
        last_error: Exception | None = None
        for attempt in range(refresh_retries + 1):
            try:
                self._wait_for_table_not_loading(timeout_seconds=timeout_seconds)
                return
            except TimeoutError as exc:
                last_error = exc
                if attempt >= refresh_retries:
                    break
                self._trigger_environment_list_refresh()
        raise TimeoutError(
            "environment table loading did not finish after search refresh retries: "
            f"timeout_seconds={timeout_seconds}, refresh_retries={refresh_retries}, last_error={last_error}"
        )

    def _trigger_environment_list_refresh(self) -> None:
        self.cdp.click_element_by_script(self._search_button_script())

    def _environment_table_loading_visible(self) -> bool:
        return bool(
            self.cdp.evaluate(
                """
                () => {
                    const visible = (el) => {
                        const style = window.getComputedStyle(el);
                        const rect = el.getBoundingClientRect();
                        return style.display !== "none"
                            && style.visibility !== "hidden"
                            && Number(style.opacity || "1") > 0.01
                            && rect.width > 0
                            && rect.height > 0
                            && rect.right > 0
                            && rect.bottom > 0
                            && rect.left < window.innerWidth
                            && rect.top < window.innerHeight;
                    };
                    const loadingSelectors = [
                        ".el-table .el-loading-mask",
                        ".el-table .el-loading-spinner",
                        ".el-loading-mask",
                        ".el-loading-spinner",
                    ];
                    const loadingElements = loadingSelectors
                        .flatMap((selector) => Array.from(document.querySelectorAll(selector)))
                        .filter(visible);
                    if (loadingElements.length > 0) return true;
                    return Array.from(document.querySelectorAll(".el-table, table"))
                        .filter(visible)
                        .some((table) => (table.innerText || table.textContent || "").includes("正在加载中"));
                }
                """
            )
        )

    def _environment_list_shell_visible(self) -> bool:
        return bool(
            self.cdp.evaluate(
                """
                () => {
                    const visible = (el) => {
                        const style = window.getComputedStyle(el);
                        const rect = el.getBoundingClientRect();
                        return style.display !== "none"
                            && style.visibility !== "hidden"
                            && rect.width > 0
                            && rect.height > 0;
                    };
                    const titleVisible = Array.from(document.querySelectorAll(".title, .tool-bar-lf"))
                        .some((el) => visible(el) && (el.innerText || el.textContent || "").includes("环境管理"));
                    const createVisible = Array.from(document.querySelectorAll("button, div, span, a"))
                        .some((el) => visible(el) && (el.innerText || el.textContent || "").trim() === "创建环境");
                    const tableVisible = Array.from(document.querySelectorAll(".el-table, table")).some(visible);
                    return titleVisible && createVisible && tableVisible;
                }
                """
            )
        )

    def _wait_for_create_drawer_overlay_closed(self) -> None:
        previous = getattr(self, "_overlay_close_min_seconds", 0.0)
        self._overlay_close_min_seconds = 25.0
        try:
            self._wait_for_overlay_closed()
        finally:
            self._overlay_close_min_seconds = previous

    def _wait_for_overlay_closed(self, timeout_seconds: float | None = None) -> None:
        base_seconds = config_timeout_seconds(getattr(self, "config", None), "page_seconds", 10)
        min_seconds = float(getattr(self, "_overlay_close_min_seconds", 0.0) or 0.0)
        wait_seconds = (
            float(timeout_seconds)
            if timeout_seconds is not None
            else max(float(base_seconds), min_seconds)
        )
        deadline = time.time() + wait_seconds
        while time.time() < deadline:
            visible_overlay_count = self.cdp.evaluate(
                """
                () => {
                    const visible = (el) => {
                        const style = window.getComputedStyle(el);
                        const rect = el.getBoundingClientRect();
                        return style.display !== "none"
                            && style.visibility !== "hidden"
                            && Number(style.opacity || "1") > 0.01
                            && el.getAttribute("aria-hidden") !== "true"
                            && !el.classList.contains("is-leave")
                            && rect.width > 0
                            && rect.height > 0
                            && rect.right > 0
                            && rect.bottom > 0
                            && rect.left < window.innerWidth
                            && rect.top < window.innerHeight;
                    };
                    for (const activityDlg of Array.from(document.querySelectorAll(".popup-activity-dialog")).filter(visible)) {
                        const dRect = activityDlg.getBoundingClientRect();
                        const hotzone = Array.from(activityDlg.querySelectorAll(".tw-cursor-pointer, [style*='cursor']"))
                            .find((el) => {
                                if (!visible(el)) return false;
                                const r = el.getBoundingClientRect();
                                return r.width < dRect.width * 0.5
                                    && (r.top - dRect.top) < 120
                                    && (r.right - dRect.left) > dRect.width * 0.6;
                            });
                        if (hotzone) hotzone.click();
                    }
                    return Array.from(document.querySelectorAll(".el-drawer, .el-dialog, .el-message-box"))
                        .filter(
                            (el) => visible(el)
                                && !el.classList.contains("popup-activity-dialog")
                                && !(el.innerText || el.textContent || "").includes("快速入门")
                        ).length;
                }
                """
            )
            if int(visible_overlay_count or 0) == 0:
                return
            time.sleep(0.3)
        raise TimeoutError("overlay did not close")

    def _wait_for_message_box_closed(self) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            visible_count = self.cdp.evaluate(
                """
                () => {
                    const visible = (el) => {
                        const rect = el.getBoundingClientRect();
                        return rect.width > 0 && rect.height > 0;
                    };
                    return Array.from(document.querySelectorAll(".el-message-box"))
                        .filter(visible).length;
                }
                """
            )
            if int(visible_count or 0) == 0:
                return
            time.sleep(0.2)
        raise TimeoutError("message box did not close")

    def _wait_environment_group_detail_text(self, base_text: str = "", button_rect: dict | None = None) -> str:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        compressed_text = str(base_text or "").strip()
        rect_payload = json.dumps(button_rect or {})
        last_text = ""
        while time.time() < deadline:
            text = self.cdp.evaluate(
                """
                () => {
                    const buttonRect = __BUTTON_RECT__;
                    const visible = (el) => {
                        const rect = el.getBoundingClientRect();
                        return rect.width > 0 && rect.height > 0;
                    };
                    const nearButton = (el) => {
                        if (!buttonRect || buttonRect.x === undefined) return true;
                        const rect = el.getBoundingClientRect();
                        const buttonCenterX = buttonRect.x + buttonRect.width / 2;
                        const popoverCenterX = rect.x + rect.width / 2;
                        const xClose = Math.abs(popoverCenterX - buttonCenterX) <= Math.max(260, rect.width);
                        const verticalDistance = Math.min(
                            Math.abs(rect.bottom - buttonRect.y),
                            Math.abs(rect.y - (buttonRect.y + buttonRect.height))
                        );
                        return xClose && verticalDistance <= 45;
                    };
                    const groupPopovers = Array.from(document.querySelectorAll(
                        ".el-popover, .el-popper, .el-tooltip__popper"
                    )).filter((el) => {
                        const ariaLabel = (el.getAttribute("aria-label") || "").trim();
                        const isGroupPopover = ariaLabel === "环境分组" || Boolean(el.querySelector(".view-more-main"));
                        return visible(el) && isGroupPopover && nearButton(el);
                    });
                    for (const popover of groupPopovers.reverse()) {
                        const main = popover.querySelector(".view-more-main");
                        const text = (main?.innerText || main?.textContent || "").trim();
                        if (text) return text;
                    }
                    return "";
                }
                """
                .replace("__BUTTON_RECT__", rect_payload)
            )
            last_text = str(text or "").strip()
            # 只接受与当前按钮位置匹配且包含 .view-more-main 的环境分组浮层。
            if last_text and last_text != compressed_text:
                return last_text
            time.sleep(0.2)
        raise TimeoutError(f"environment group detail did not appear: {last_text}")

    def _wait_no_environment_group_popover(self) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            visible_count = self.cdp.evaluate(
                """
                () => {
                    const visible = (el) => {
                        const rect = el.getBoundingClientRect();
                        return rect.width > 0 && rect.height > 0;
                    };
                    return Array.from(document.querySelectorAll(
                        ".el-popover, .el-popper, .el-tooltip__popper"
                    )).filter((el) => {
                        const ariaLabel = (el.getAttribute("aria-label") || "").trim();
                        const isGroupPopover = ariaLabel === "环境分组" || Boolean(el.querySelector(".view-more-main"));
                        return visible(el) && isGroupPopover;
                    }).length;
                }
                """
            )
            if int(visible_count or 0) == 0:
                return
            time.sleep(0.2)
        raise TimeoutError("old environment group popover did not close")

    def _dismiss_environment_group_popover(self, button_script: str | None = None) -> None:
        # “查看”浮层不会响应 Escape。读取完成后再次点击当前行自己的触发器切换关闭，
        # 再把真实鼠标移走并等待 Element Plus 离场动画结束，避免下一行仍命中旧 popper。
        if button_script:
            self.cdp.click_element_by_script(button_script)
        self.cdp._page().mouse.move(1, 1)
        self._wait_no_environment_group_popover()

    def _element_rect_by_script(self, script: str) -> dict:
        rect = self.cdp.evaluate(
            f"""
            () => {{
                const finder = {script};
                const element = finder();
                if (!element) return null;
                const rect = element.getBoundingClientRect();
                return {{
                    x: rect.x,
                    y: rect.y,
                    width: rect.width,
                    height: rect.height,
                    top: rect.top,
                    right: rect.right,
                    bottom: rect.bottom,
                    left: rect.left,
                }};
            }}
            """
        )
        if not rect:
            raise TimeoutError("element rect was not available")
        return rect

    def _wait_edit_environment_drawer_visible(self) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            visible = self.cdp.evaluate(
                """
                () => {
                    const visible = (el) => {
                        const rect = el.getBoundingClientRect();
                        return rect.width > 0 && rect.height > 0;
                    };
                    return Array.from(document.querySelectorAll(".el-drawer"))
                        .some((drawer) => visible(drawer) && (drawer.innerText || "").includes("编辑环境"));
                }
                """
            )
            if visible:
                return
            time.sleep(0.3)
        raise TimeoutError("edit environment drawer did not appear")

    def _wait_more_filter_drawer_visible(self) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            visible = self.cdp.evaluate(
                """
                () => {
                    const visible = (el) => {
                        const rect = el.getBoundingClientRect();
                        return rect.width > 0 && rect.height > 0;
                    };
                    return Array.from(document.querySelectorAll(".el-drawer"))
                        .some((drawer) => (
                            visible(drawer)
                            && (drawer.innerText || "").includes("立即筛选")
                            && (drawer.innerText || "").includes("标签")
                        ));
                }
                """
            )
            if visible:
                return
            time.sleep(0.3)
        raise TimeoutError("more filter drawer did not appear")

    def _wait_quick_edit_environment_name_dialog_visible(self) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            visible = self.cdp.evaluate(
                """
                () => {
                    const visible = (el) => {
                        const rect = el.getBoundingClientRect();
                        return rect.width > 0 && rect.height > 0;
                    };
                    return Array.from(document.querySelectorAll(".env-update-dialog, .el-dialog"))
                        .some((dialog) => visible(dialog) && (dialog.innerText || "").includes("编辑环境名称"));
                }
                """
            )
            if visible:
                return
            time.sleep(0.3)
        raise TimeoutError("quick edit environment name dialog did not appear")

    def _wait_export_environment_dialog_visible(self) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            visible = self.cdp.evaluate(
                """
                () => {
                    const visible = (el) => {
                        const rect = el.getBoundingClientRect();
                        return rect.width > 0 && rect.height > 0;
                    };
                    return Array.from(document.querySelectorAll(".el-dialog"))
                        .some((dialog) => visible(dialog) && (dialog.innerText || "").includes("导出环境"));
                }
                """
            )
            if visible:
                return
            time.sleep(0.3)
        raise TimeoutError("export environment dialog did not appear")

    def _wait_batch_set_group_dialog_visible(self) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            visible = self.cdp.evaluate(
                """
                () => {
                    const visible = (el) => {
                        const rect = el.getBoundingClientRect();
                        return rect.width > 0 && rect.height > 0;
                    };
                    return Array.from(document.querySelectorAll(".el-dialog, .el-drawer"))
                        .some((overlay) => visible(overlay) && (overlay.innerText || "").includes("设置环境分组"));
                }
                """
            )
            if visible:
                return
            time.sleep(0.3)
        raise TimeoutError("batch set environment group dialog did not appear")

    def _wait_batch_edit_tag_dialog_visible(self) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            visible = self.cdp.evaluate(
                """
                () => {
                    const visible = (el) => {
                        const rect = el.getBoundingClientRect();
                        return rect.width > 0 && rect.height > 0;
                    };
                    return Array.from(document.querySelectorAll(".el-dialog, .el-drawer"))
                        .some((overlay) => visible(overlay) && (overlay.innerText || "").includes("设置标签"));
                }
                """
            )
            if visible:
                return
            time.sleep(0.3)
        raise TimeoutError("batch edit environment tag dialog did not appear")

    def _wait_batch_group_modify_mode_selected(self, modify_mode: str) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            selected = self.cdp.evaluate(self._batch_group_modify_mode_selected_script(modify_mode))
            if selected:
                return
            time.sleep(0.2)
        raise TimeoutError(f"batch group modify mode was not selected: {modify_mode}")

    def _wait_batch_tag_modify_mode_selected(self, modify_mode: str) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            selected = self.cdp.evaluate(self._batch_tag_modify_mode_selected_script(modify_mode))
            if selected:
                return
            time.sleep(0.2)
        raise TimeoutError(f"batch tag modify mode was not selected: {modify_mode}")

    def _wait_tag_management_dialog_visible(self) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            visible = self.cdp.evaluate(
                """
                () => {
                    const visible = (el) => {
                        const rect = el.getBoundingClientRect();
                        return rect.width > 0 && rect.height > 0;
                    };
                    return Array.from(document.querySelectorAll(".el-dialog"))
                        .some((dialog) => visible(dialog) && (dialog.innerText || "").includes("标签管理"));
                }
                """
            )
            if visible:
                return
            time.sleep(0.3)
        raise TimeoutError("tag management dialog did not appear")

    def _wait_column_settings_dialog_visible(self) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            visible = self.cdp.evaluate(
                """
                () => {
                    const dialogTitles = __DIALOG_TITLES__;
                    const visible = (el) => {
                        const rect = el.getBoundingClientRect();
                        return rect.width > 0 && rect.height > 0;
                    };
                    return Array.from(document.querySelectorAll(".el-dialog"))
                        .some((dialog) => visible(dialog) && dialogTitles.some((title) => (dialog.innerText || "").includes(title)));
                }
                """.replace("__DIALOG_TITLES__", repr(list(self.COLUMN_SETTINGS_DIALOG_TITLES)))
            )
            if visible:
                return
            time.sleep(0.3)
        raise TimeoutError("column settings dialog did not appear")

    def _wait_column_settings_field_before(self, source_text: str, target_text: str) -> None:
        self._wait_column_settings_field_relative(source_text, target_text, before=True)

    def _wait_column_settings_field_after(self, source_text: str, target_text: str) -> None:
        self._wait_column_settings_field_relative(source_text, target_text, before=False)

    def _wait_column_settings_field_relative(self, source_text: str, target_text: str, before: bool) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        source = self._canonical_environment_header(source_text)
        target = self._canonical_environment_header(target_text)
        while time.time() < deadline:
            order = self._column_settings_field_order()
            try:
                source_index = order.index(source)
                target_index = order.index(target)
            except ValueError:
                source_index = -1
                target_index = -1
            if source_index >= 0 and target_index >= 0:
                if before and source_index < target_index:
                    return
                if not before and source_index > target_index:
                    return
            time.sleep(0.3)
        relation = "before" if before else "after"
        raise TimeoutError(f"column settings field was not moved {relation}: source={source_text}, target={target_text}")

    def _column_settings_field_order(self) -> list[str]:
        value = self.cdp.evaluate(
            """
            () => {
                const dialogTitles = __DIALOG_TITLES__;
                const visible = (el) => {
                    const rect = el.getBoundingClientRect();
                    return rect.width > 0 && rect.height > 0;
                };
                const dialogs = Array.from(document.querySelectorAll(".el-dialog"))
                    .filter((dialog) => visible(dialog) && dialogTitles.some((title) => (dialog.innerText || "").includes(title)));
                const dialog = dialogs[dialogs.length - 1];
                if (!dialog) return [];
                return Array.from(dialog.querySelectorAll(".sortable"))
                    .filter(visible)
                    .map((item) => (item.innerText || item.textContent || "").trim())
                    .filter(Boolean);
            }
            """.replace("__DIALOG_TITLES__", repr(list(self.COLUMN_SETTINGS_DIALOG_TITLES)))
        )
        if not isinstance(value, list):
            return []
        return [self._canonical_environment_header(str(item)) for item in value if str(item).strip()]

    @classmethod
    def _canonical_environment_header(cls, text: str) -> str:
        clean = (
            str(text or "")
            .replace("升序", "")
            .replace("降序", "")
            .replace("排序", "")
            .replace("▲", "")
            .replace("▼", "")
            .strip()
        )
        compact = "".join(clean.split())
        for canonical, aliases in cls._ENVIRONMENT_HEADER_ALIASES.items():
            if any(compact == alias or compact.find(alias) >= 0 for alias in aliases):
                return canonical
        return clean

    def _quick_edit_environment_name_input_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            };
            const dialogs = Array.from(document.querySelectorAll(".env-update-dialog, .el-dialog"))
                .filter((dialog) => visible(dialog) && (dialog.innerText || "").includes("编辑环境名称"));
            for (const dialog of dialogs) {
                const input = Array.from(dialog.querySelectorAll("input"))
                    .find((el) => visible(el) && el.getAttribute("placeholder") === "请填写环境名称");
                if (input) return input;
            }
            return null;
        }
        """

    def _confirm_edit_save_message_if_present(self) -> None:
        deadline = time.time() + config_timeout_seconds(self.config, "page_seconds", 10)
        while time.time() < deadline:
            visible = self.cdp.evaluate(
                """
                () => {
                    const visible = (el) => {
                        const rect = el.getBoundingClientRect();
                        return rect.width > 0 && rect.height > 0;
                    };
                    return Array.from(document.querySelectorAll(".el-message-box"))
                        .some((box) => visible(box) && (box.innerText || "").includes("是否确定保存编辑"));
                }
                """
            )
            if visible:
                self.cdp.click_element_by_script(
                    """
                    () => {
                        const visible = (el) => {
                            const rect = el.getBoundingClientRect();
                            return rect.width > 0 && rect.height > 0;
                        };
                        const boxes = Array.from(document.querySelectorAll(".el-message-box"))
                            .filter((box) => visible(box) && (box.innerText || "").includes("是否确定保存编辑"));
                        const box = boxes[boxes.length - 1];
                        if (!box) return null;
                        return Array.from(box.querySelectorAll("button"))
                            .find((button) => visible(button) && (button.innerText || button.textContent || "").trim() === "确定")
                            || null;
                    }
                    """
                )
                return
            time.sleep(0.2)

    def _confirm_message_box_if_present(self) -> None:
        deadline = time.time() + 2
        while time.time() < deadline:
            visible = self.cdp.evaluate(
                """
                () => {
                    const visible = (el) => {
                        const rect = el.getBoundingClientRect();
                        return rect.width > 0 && rect.height > 0;
                    };
                    return Array.from(document.querySelectorAll(".el-message-box"))
                        .some(visible);
                }
                """
            )
            if visible:
                try:
                    self.cdp.click_element_by_script(self._message_box_button_script("确认"), timeout=3000)
                except TimeoutError:
                    self.cdp.click_element_by_script(self._message_box_button_script("确定"), timeout=3000)
                self._wait_for_message_box_closed()
                return
            time.sleep(0.2)

    def _tag_exists_in_management_dialog(self, tag_name: str) -> bool:
        return bool(
            self.cdp.evaluate(
                f"""
                () => {{
                    const expectedName = {tag_name!r};
                    const visible = (el) => {{
                        const rect = el.getBoundingClientRect();
                        return rect.width > 0 && rect.height > 0;
                    }};
                    const dialogs = Array.from(document.querySelectorAll(".el-dialog"))
                        .filter((dialog) => visible(dialog) && (dialog.innerText || "").includes("标签管理"));
                    for (const dialog of dialogs.reverse()) {{
                        const rows = Array.from(dialog.querySelectorAll(".el-table__row, tbody tr"))
                            .filter((row) => visible(row));
                        if (rows.some((row) => (row.innerText || "").includes(expectedName))) return true;
                    }}
                    return false;
                }}
                """
            )
        )

    def _active_overlay_visible(self) -> bool:
        return bool(
            self.cdp.evaluate(
                """
                () => {
                    const visible = (el) => {
                        const rect = el.getBoundingClientRect();
                        return rect.width > 0 && rect.height > 0;
                    };
                    return Array.from(document.querySelectorAll(".el-drawer, .el-dialog, .el-message-box"))
                        .some(visible);
                }
                """
            )
        )

    def _table_empty_text_visible(self) -> bool:
        script = """
        () => {
            const empty = document.querySelector(".el-table__empty-text, .el-empty__description");
            if (!empty) return false;
            const rect = empty.getBoundingClientRect();
            return rect.width > 0 && rect.height > 0;
        }
        """
        return bool(self.cdp.evaluate(script))

    def _click_visible_text(self, text: str) -> None:
        script = f"""
        () => {{
            const expectedText = {text!r};
            const visible = (el) => {{
                const rect = el.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0;
            }};
            const candidates = Array.from(document.querySelectorAll("li,button,div,span,a"))
                .filter((el) => visible(el) && (el.innerText || el.textContent || "").trim() === expectedText)
                .map((el) => {{
                    const rect = el.getBoundingClientRect();
                    return {{ x: rect.x, y: rect.y, width: rect.width, height: rect.height, area: rect.width * rect.height }};
                }});
            candidates.sort((left, right) => left.area - right.area);
            return candidates[0] || null;
        }}
        """
        rect = self.cdp.evaluate(script)
        if not rect:
            raise RuntimeError(f"visible text was not found: {text}")
        self.cdp.click_at(float(rect["x"]) + float(rect["width"]) / 2, float(rect["y"]) + float(rect["height"]) / 2)

    def _click_menu_item_by_text(self, text: str) -> None:
        rect = self.cdp.evaluate(self._menu_item_rect_script(text))
        if not rect:
            raise RuntimeError(f"menu item was not found: {text}")
        self.cdp.click_at(float(rect["x"]) + float(rect["width"]) / 2, float(rect["y"]) + float(rect["height"]) / 2)

    def _click_known_left_menu_position(self, text: str) -> None:
        if text == "环境管理":
            self.cdp.click_at(130, 135)

    def _environment_management_menu_item_script(self) -> str:
        return """
        () => {
            const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            };
            const icon = Array.from(document.querySelectorAll(".icon-env-management"))
                .find(visible);
            const iconMenu = icon?.closest(".el-menu-item, li");
            if (iconMenu && visible(iconMenu)) return iconMenu;
            return Array.from(document.querySelectorAll(".el-menu-item, li"))
                .find((el) => visible(el) && (el.innerText || el.textContent || "").trim() === "环境管理")
                || null;
        }
        """

    def _menu_item_rect_script(self, text: str) -> str:
        return f"""
        () => {{
            const expectedText = {text!r};
            const visible = (el) => {{
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== "none"
                    && style.visibility !== "hidden"
                    && rect.width > 0
                    && rect.height > 0;
            }};
            const candidates = Array.from(document.querySelectorAll(".el-menu-item, li, a, button, div"))
                .filter((el) => visible(el))
                .filter((el) => {{
                    const text = (el.innerText || el.textContent || "").trim();
                    return text === expectedText;
                }})
                .map((el) => {{
                    const clickable = el.closest(".el-menu-item, li, a, button") || el;
                    const rect = clickable.getBoundingClientRect();
                    return {{
                        x: rect.x,
                        y: rect.y,
                        width: rect.width,
                        height: rect.height,
                        area: rect.width * rect.height,
                    }};
                }})
                .filter((rect) => rect.x < 260 && rect.width > 20 && rect.height > 20)
                .sort((left, right) => left.x - right.x || left.y - right.y || right.area - left.area);
            return candidates[0] || null;
        }}
        """
