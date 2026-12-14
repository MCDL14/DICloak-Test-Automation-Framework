from __future__ import annotations

import unittest

from pages.environment_page import EnvironmentPage


class _EnvironmentGroupPopoverProbe(EnvironmentPage):
    def __init__(self) -> None:
        self.cdp = self
        self.calls: list[object] = []

    def environment_group_text_by_serial(self, serial: str) -> str:
        self.calls.append(("base-text", serial))
        return "分组二 等 3 个\n查看"

    def _environment_group_view_button_by_serial_script(self, serial: str) -> str:
        self.calls.append(("button-script", serial))
        return f"view-button:{serial}"

    def _dismiss_environment_group_popover(self, button_script: str | None = None) -> None:
        self.calls.append(("dismiss-popover", button_script))

    def _element_rect_by_script(self, script: str) -> dict:
        self.calls.append(("rect", script))
        return {"x": 100, "y": 200, "width": 40, "height": 20}

    def click_element_by_script(self, script: str) -> None:
        self.calls.append(("click", script))

    def _wait_environment_group_detail_text(
        self,
        base_text: str = "",
        button_rect: dict | None = None,
    ) -> str:
        self.calls.append(("detail", base_text, button_rect))
        return "未分组、分组二、分组三"


class _BatchGroupOrderProbe(EnvironmentPage):
    def __init__(self) -> None:
        self.cdp = self
        self.calls: list[object] = []

    def hover_element_by_script(self, script: str) -> None:
        self.calls.append(("hover", script))

    def click_element_by_script(self, script: str) -> None:
        self.calls.append(("click", script))

    def press(self, key: str) -> None:
        self.calls.append(("press", key))

    def _batch_more_operation_script(self) -> str:
        return "more-operation"

    def _batch_more_menu_item_script(self, text: str) -> str:
        return f"menu:{text}"

    def _wait_batch_set_group_dialog_visible(self) -> None:
        self.calls.append("wait-dialog")

    def _select_batch_environment_groups(self, group_names: list[str]) -> None:
        self.calls.append(("select-groups", group_names))

    def batch_environment_group_selected_values(self) -> list[str]:
        self.calls.append("read-selected-groups")
        return ["分组三", "分组二"]

    def _wait_select_dropdown_closed(self) -> None:
        self.calls.append("wait-select-closed")

    def _select_batch_group_modify_mode(self, modify_mode: str) -> None:
        self.calls.append(("select-mode", modify_mode))

    def _active_overlay_button_script(self, text: str) -> str:
        return f"button:{text}"

    def _wait_for_overlay_closed(self) -> None:
        self.calls.append("wait-overlay-closed")

    def _wait_for_environment_list_not_loading_with_refresh_retry(self) -> None:
        self.calls.append("wait-list-loaded")


class EnvironmentGroupPopoverTests(unittest.TestCase):
    def test_group_parser_removes_collapsed_summary_and_view_action(self) -> None:
        page = object.__new__(EnvironmentPage)

        groups = page._parse_environment_group_text(
            "分组二 等 3 个\n查看\n未分组、分组二、分组三"
        )

        self.assertEqual(groups, ["分组二", "未分组", "分组三"])
        self.assertEqual(page._parse_environment_group_text("查看"), [])

    def test_serial_group_reader_uses_detail_only_and_waits_for_popover_close(self) -> None:
        page = _EnvironmentGroupPopoverProbe()

        text = page.environment_group_full_text_by_serial("4739")

        self.assertEqual(text, "未分组、分组二、分组三")
        self.assertEqual(
            page.calls,
            [
                ("base-text", "4739"),
                ("button-script", "4739"),
                ("dismiss-popover", None),
                ("rect", "view-button:4739"),
                ("click", "view-button:4739"),
                (
                    "detail",
                    "分组二 等 3 个\n查看",
                    {"x": 100, "y": 200, "width": 40, "height": 20},
                ),
                ("dismiss-popover", "view-button:4739"),
            ],
        )

    def test_batch_group_mode_is_selected_after_group_dropdown_closes(self) -> None:
        page = _BatchGroupOrderProbe()

        selected = page.batch_set_environment_groups("覆盖", ["分组三", "分组二"])

        self.assertEqual(selected, ["分组三", "分组二"])
        self.assertEqual(
            page.calls,
            [
                ("hover", "more-operation"),
                ("click", "menu:设置环境分组"),
                "wait-dialog",
                ("select-groups", ["分组三", "分组二"]),
                "read-selected-groups",
                ("press", "Escape"),
                "wait-select-closed",
                ("select-mode", "覆盖"),
                ("click", "button:确定"),
                "wait-overlay-closed",
                "wait-list-loaded",
            ],
        )

    def test_edit_environment_groups_waits_for_unresolved_group_ids_to_resolve(self) -> None:
        class _EditGroupsProbe(EnvironmentPage):
            def __init__(self) -> None:
                self.cdp = self
                self.config = {"timeouts": {"page_seconds": 3}}
                self.calls: list[object] = []
                self._reads = iter(
                    [
                        [],
                        ["1849736955234795522"],
                        ["1849736955234795522"],
                        ["未分组"],
                        ["未分组", "分组二"],
                    ]
                )

            def click_environment_more_by_serial(self, serial: str) -> None:
                self.calls.append(("more", serial))

            def click_visible_dropdown_item(self, text: str) -> None:
                self.calls.append(("menu", text))

            def _wait_edit_environment_drawer_visible(self) -> None:
                self.calls.append("wait-edit-drawer")

            def create_environment_selected_groups(self) -> list[str]:
                value = next(self._reads)
                self.calls.append(("read-groups", list(value)))
                return value

            def _select_create_environment_groups(self, group_names: list[str]) -> None:
                self.calls.append(("add-groups", list(group_names)))

            def _deselect_create_environment_groups(self, group_names: list[str]) -> None:
                self.calls.append(("remove-groups", list(group_names)))

            def _active_overlay_button_script(self, text: str) -> str:
                return f"button:{text}"

            def click_element_by_script(self, script: str) -> None:
                self.calls.append(("click", script))

            def _confirm_edit_save_message_if_present(self) -> None:
                self.calls.append("confirm-save")

            def _wait_for_overlay_closed(self) -> None:
                self.calls.append("wait-overlay-closed")

        page = _EditGroupsProbe()
        initial_groups, final_groups = page.edit_environment_groups_by_serial(
            "4739",
            add_groups=["分组二"],
        )

        self.assertEqual(initial_groups, ["未分组"])
        self.assertEqual(final_groups, ["未分组", "分组二"])
        self.assertIn(("read-groups", ["1849736955234795522"]), page.calls)
        self.assertIn(("add-groups", ["分组二"]), page.calls)

    def test_wait_edit_environment_groups_ready_times_out_on_unresolved_group_id(self) -> None:
        class _StuckGroupIdProbe(EnvironmentPage):
            def __init__(self) -> None:
                self.config = {"timeouts": {"page_seconds": 1}}

            def create_environment_selected_groups(self) -> list[str]:
                return ["1849736955234795522"]

        page = _StuckGroupIdProbe()
        with self.assertRaisesRegex(TimeoutError, "1849736955234795522"):
            page._wait_edit_environment_groups_ready(timeout_seconds=0.3)


if __name__ == "__main__":
    unittest.main()
