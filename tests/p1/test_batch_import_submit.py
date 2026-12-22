from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from pages.import_page import ImportPage, _BatchImportSubmitNotStarted


class _BatchImportSubmitProbe(ImportPage):
    BATCH_IMPORT_SECOND_SUBMIT_DELAY_SECONDS = 0

    def __init__(self, wait_states: list[str], delayed_states: list[str] | None = None) -> None:
        self.cdp = self
        self.wait_states = list(wait_states)
        self.delayed_states = list(delayed_states or [])
        self.calls: list[object] = []

    def _batch_import_button_script(self, text: str) -> str:
        return f"button:{text}"

    def click_element_by_script(self, script: str, timeout: int | None = None) -> None:
        self.calls.append(("click", script))

    def _wait_batch_import_submit_state(self, timeout_seconds: int) -> str:
        self.calls.append(("wait-state", timeout_seconds))
        return self.wait_states.pop(0)

    def _current_batch_import_submit_state(self) -> str:
        self.calls.append("read-delayed-state")
        return self.delayed_states.pop(0)

    def _batch_import_confirm_button_state(self) -> dict:
        return {"loading": False}


class _BatchImportRetryProbe(ImportPage):
    BATCH_IMPORT_DRAWER_REOPEN_RETRIES = 2

    def __init__(self) -> None:
        self.cdp = self
        self._selected_import_file = Path("自动化-导入环境.xlsx")
        self.calls: list[object] = []
        self.submit_attempts = 0

    def _submit_active_batch_import_drawer(self) -> None:
        self.submit_attempts += 1
        self.calls.append(("submit", self.submit_attempts))
        if self.submit_attempts < 3:
            raise _BatchImportSubmitNotStarted("idle")

    def _close_batch_import_drawer_for_retry(self) -> None:
        self.calls.append("close-drawer")

    def open_batch_import(self) -> None:
        self.calls.append("open-drawer")

    def choose_import_file(self, file_path: str | Path) -> None:
        self.calls.append(("choose-file", Path(file_path)))
        self._selected_import_file = Path(file_path)


class _BatchImportResultProbe(ImportPage):
    def __init__(self, row_snapshots: list[list[dict[str, str]]]) -> None:
        self.row_snapshots = list(row_snapshots)
        self.calls: list[str] = []

    def read_import_result(self) -> str:
        return "成功: 3 条 / 失败: 0 条"

    def import_result_rows(self) -> list[dict[str, str]]:
        self.calls.append("read-rows")
        if len(self.row_snapshots) > 1:
            return self.row_snapshots.pop(0)
        return self.row_snapshots[0]


class _BatchImportOverlayProbe(ImportPage):
    def __init__(self, *, result_visible: bool, drawer_visible: bool) -> None:
        self.result_visible = result_visible
        self.drawer_visible = drawer_visible
        self.calls: list[str] = []

    def _import_result_dialog_visible(self) -> bool:
        return self.result_visible

    def close_import_result(self) -> None:
        self.calls.append("close-result")
        self.result_visible = False

    def _batch_import_drawer_visible(self) -> bool:
        return self.drawer_visible

    def _close_batch_import_drawer_for_retry(self) -> None:
        self.calls.append("close-drawer")
        self.drawer_visible = False


class _BatchImportOverlayFallbackProbe(_BatchImportOverlayProbe):
    def __init__(self) -> None:
        super().__init__(result_visible=True, drawer_visible=False)
        self.cdp = self

    def close_import_result(self) -> None:
        self.calls.append("close-result-timeout")
        raise RuntimeError("playwright click timeout while transitioning")

    def press(self, key: str) -> None:
        self.calls.append(f"press-{key}")
        self.result_visible = False

    def _wait_import_result_closed(self) -> None:
        self.calls.append("wait-result-closed")
        if self.result_visible:
            raise TimeoutError("still visible")


class _BatchImportOverlayIndependentCleanupProbe(_BatchImportOverlayProbe):
    def __init__(self) -> None:
        super().__init__(result_visible=True, drawer_visible=True)
        self.cdp = self

    def close_import_result(self) -> None:
        self.calls.append("close-result-error")
        raise RuntimeError("button failed")

    def press(self, key: str) -> None:
        self.calls.append(f"press-{key}-error")
        raise RuntimeError("keyboard failed")


class BatchImportSubmitTests(unittest.TestCase):
    def test_first_click_loading_does_not_click_again(self) -> None:
        page = _BatchImportSubmitProbe(["loading"])

        page._submit_active_batch_import_drawer()

        self.assertEqual(page.calls, [("click", "button:确定"), ("wait-state", 3)])

    def test_idle_first_click_uses_second_confirm_and_accepts_result(self) -> None:
        page = _BatchImportSubmitProbe(["idle", "result"], ["idle"])

        page._submit_active_batch_import_drawer()

        self.assertEqual(
            page.calls,
            [
                ("click", "button:确定"),
                ("wait-state", 3),
                "read-delayed-state",
                ("click", "button:确定"),
                ("wait-state", 3),
            ],
        )

    def test_late_loading_before_second_click_prevents_duplicate_submit(self) -> None:
        page = _BatchImportSubmitProbe(["idle"], ["loading"])

        page._submit_active_batch_import_drawer()

        self.assertEqual(
            page.calls,
            [
                ("click", "button:确定"),
                ("wait-state", 3),
                "read-delayed-state",
            ],
        )

    def test_submit_reopens_drawer_and_reuploads_after_two_idle_attempts(self) -> None:
        page = _BatchImportRetryProbe()

        page.submit_import()

        self.assertEqual(
            page.calls,
            [
                ("submit", 1),
                "close-drawer",
                "open-drawer",
                ("choose-file", Path("自动化-导入环境.xlsx")),
                ("submit", 2),
                "close-drawer",
                "open-drawer",
                ("choose-file", Path("自动化-导入环境.xlsx")),
                ("submit", 3),
            ],
        )

    def test_wait_import_result_ignores_placeholder_rows_until_statuses_are_terminal(self) -> None:
        pending_rows = [
            {"line": "4", "result": "--", "reason": "", "cells": "4\n--"},
            {"line": "5", "result": "成功", "reason": "--", "cells": "5\n成功\n--"},
            {"line": "6", "result": "成功", "reason": "--", "cells": "6\n成功\n--"},
        ]
        complete_rows = [
            {"line": str(line), "result": "成功", "reason": "--", "cells": f"{line}\n成功\n--"}
            for line in (4, 5, 6)
        ]
        page = _BatchImportResultProbe([pending_rows, complete_rows])

        with patch("pages.import_page.time.sleep", return_value=None):
            rows = page.wait_import_result(expected_count=3, timeout_seconds=1)

        self.assertEqual([row["result"] for row in rows], ["成功", "成功", "成功"])
        self.assertEqual(page.calls, ["read-rows", "read-rows"])

    def test_close_import_overlays_closes_result_before_drawer(self) -> None:
        page = _BatchImportOverlayProbe(result_visible=True, drawer_visible=True)

        page.close_import_overlays()

        self.assertEqual(page.calls, ["close-result", "close-drawer"])

    def test_close_import_overlays_is_idempotent_when_nothing_is_open(self) -> None:
        page = _BatchImportOverlayProbe(result_visible=False, drawer_visible=False)

        page.close_import_overlays()

        self.assertEqual(page.calls, [])

    def test_close_import_result_falls_back_to_escape_during_transition(self) -> None:
        page = _BatchImportOverlayFallbackProbe()

        closed = page.close_import_result_if_visible()

        self.assertTrue(closed)
        self.assertEqual(
            page.calls,
            ["close-result-timeout", "press-Escape", "wait-result-closed"],
        )

    def test_drawer_cleanup_still_runs_when_result_dialog_cleanup_fails(self) -> None:
        page = _BatchImportOverlayIndependentCleanupProbe()

        with self.assertRaisesRegex(RuntimeError, "result_dialog"):
            page.close_import_overlays()

        self.assertEqual(
            page.calls,
            ["close-result-error", "press-Escape-error", "close-drawer"],
        )

    def test_wait_batch_import_drawer_ready_waits_for_loading_and_numeric_select(self) -> None:
        states = [
            {"visible": True, "hasFileInput": True, "loadingCount": 2, "hasUnresolvedNumericSelect": False},
            {"visible": True, "hasFileInput": True, "loadingCount": 0, "hasUnresolvedNumericSelect": True},
            {"visible": True, "hasFileInput": True, "loadingCount": 0, "hasUnresolvedNumericSelect": False},
            {"visible": True, "hasFileInput": True, "loadingCount": 0, "hasUnresolvedNumericSelect": False},
        ]

        class _DrawerReadyProbe(ImportPage):
            BATCH_IMPORT_DRAWER_POLL_SECONDS = 0

            def __init__(self) -> None:
                self.config = {}
                self.read_count = 0

            def _batch_import_drawer_ready_state(self) -> dict:
                idx = min(self.read_count, len(states) - 1)
                self.read_count += 1
                return states[idx]

        page = _DrawerReadyProbe()
        with patch("pages.import_page.time.sleep", return_value=None):
            page._wait_batch_import_drawer_ready()

        self.assertEqual(page.read_count, 4)

    def test_choose_import_file_clears_and_reuploads_when_drawer_refresh_wipes_file(self) -> None:
        class _UploadResetProbe(ImportPage):
            BATCH_IMPORT_UPLOAD_RETRIES = 2
            BATCH_IMPORT_FILE_SETTLE_SECONDS = 0.2
            BATCH_IMPORT_DRAWER_POLL_SECONDS = 0

            def __init__(self) -> None:
                self.config = {}
                self.calls: list[object] = []
                self.stable_results = [False, True]

            def _wait_batch_import_drawer_ready(self) -> None:
                self.calls.append("wait-drawer-ready")

            def _set_import_file_input(self, file_path: Path, *, clear_first: bool = False) -> None:
                self.calls.append(("set-input", file_path.name, clear_first))

            def _wait_import_file_uploaded(self, file_name: str) -> None:
                self.calls.append(("wait-uploaded", file_name))

            def _confirm_import_file_stable(self, file_name: str) -> bool:
                result = self.stable_results.pop(0)
                self.calls.append(("confirm-stable", file_name, result))
                return result

        page = _UploadResetProbe()
        page.choose_import_file("test_data/import/自动化-导入环境.xlsx")

        self.assertEqual(page._selected_import_file, Path("test_data/import/自动化-导入环境.xlsx"))
        self.assertEqual(
            page.calls,
            [
                "wait-drawer-ready",
                ("set-input", "自动化-导入环境.xlsx", False),
                ("wait-uploaded", "自动化-导入环境.xlsx"),
                ("confirm-stable", "自动化-导入环境.xlsx", False),
                "wait-drawer-ready",
                ("set-input", "自动化-导入环境.xlsx", True),
                ("wait-uploaded", "自动化-导入环境.xlsx"),
                ("confirm-stable", "自动化-导入环境.xlsx", True),
            ],
        )

    def test_submit_reuploads_file_before_confirm_if_wiped_before_click(self) -> None:
        class _PreSubmitGuardProbe(_BatchImportSubmitProbe):
            def __init__(self) -> None:
                super().__init__(["loading"])
                self._selected_import_file = Path("自动化-导入环境.xlsx")
                self.file_shown = False

            def _is_import_file_uploaded(self, file_name: str) -> bool:
                self.calls.append(("check-file", file_name, self.file_shown))
                return self.file_shown

            def choose_import_file(self, file_path: str | Path) -> None:
                self.calls.append(("reupload", Path(file_path).name))
                self.file_shown = True

        page = _PreSubmitGuardProbe()
        page._submit_active_batch_import_drawer()

        self.assertEqual(
            page.calls,
            [
                ("check-file", "自动化-导入环境.xlsx", False),
                ("reupload", "自动化-导入环境.xlsx"),
                ("click", "button:确定"),
                ("wait-state", 3),
            ],
        )

    def test_drawer_ready_and_file_uploaded_scripts_in_real_dom(self) -> None:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            self.skipTest(f"playwright not installed: {exc}")

        loading_html = """
        <html><body>
          <div class="el-drawer" style="display:block; width:700px; height:600px;">
            <div>批量导入</div>
            <div class="el-loading-mask" style="display:block; width:100px; height:100px;"></div>
            <input type="file" name="file">
            <div class="el-select" style="display:inline-block; width:160px; height:36px;">2115339041253519361</div>
            <div>将文件拖至此处 或点击上传</div>
          </div>
        </body></html>
        """
        ready_html = """
        <html><body>
          <div class="el-drawer" style="display:block; width:700px; height:600px;">
            <div>批量导入</div>
            <input type="file" name="file">
            <div class="el-select" style="display:inline-block; width:160px; height:36px;">未分组 (3个扩展)</div>
            <div>自动化-导入环境.xlsx 重新上传</div>
          </div>
        </body></html>
        """
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                browser_page = browser.new_page(viewport={"width": 1000, "height": 800})
                page = ImportPage(cdp_driver=None, config={})

                browser_page.set_content(loading_html)
                loading_state = browser_page.evaluate(page._batch_import_drawer_ready_state_script())
                self.assertEqual(
                    loading_state,
                    {
                        "visible": True,
                        "hasFileInput": True,
                        "loadingCount": 1,
                        "hasUnresolvedNumericSelect": True,
                    },
                )
                self.assertFalse(browser_page.evaluate(page._import_file_uploaded_script("自动化-导入环境.xlsx")))

                browser_page.set_content(ready_html)
                ready_state = browser_page.evaluate(page._batch_import_drawer_ready_state_script())
                self.assertEqual(
                    ready_state,
                    {
                        "visible": True,
                        "hasFileInput": True,
                        "loadingCount": 0,
                        "hasUnresolvedNumericSelect": False,
                    },
                )
                self.assertTrue(browser_page.evaluate(page._import_file_uploaded_script("自动化-导入环境.xlsx")))
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()
