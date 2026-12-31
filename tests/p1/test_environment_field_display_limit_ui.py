from __future__ import annotations

import unittest
from contextlib import contextmanager
from unittest import mock

from pages.global_settings_page import GlobalSettingsPage


NEW_FIELD_PERMISSION_FORM_HTML = """
<html>
  <head>
    <style>
      .el-form-item, .tip, .row, .el-dialog { display: block; width: 780px; min-height: 32px; }
      span, button, label, .el-switch, .el-checkbox { display: inline-block; min-width: 40px; min-height: 22px; }
    </style>
  </head>
  <body>
    <div class="el-form-item" id="profileFieldConfig">
      <label class="el-form-item__label">环境列表字段权限</label>
      <div class="el-form-item__content">
        <div>
          <div class="el-switch is-checked"><input type="checkbox" checked><span class="el-switch__core"></span></div>
          <span>开启后，可统一设置当前团队所有成员在[环境列表]中可见的字段信息 (不包含超管)</span>
        </div>
        <div class="tip">
          <div class="rows">
            <div class="row">
              <span>列表字段：</span>
              <span>序号 &gt; 名称</span>
              <button type="button" data-role="edit-list-fields"><span>编辑</span></button>
            </div>
            <div class="row">
              <span>搜索与筛选：</span>
              <span>环境分组, 序号/名称/备注, 环境名称（批量）, 账号信息, 标签, 代理信息, 创建时间, 最后打开时间</span>
              <button type="button" data-role="edit-search-filters"><span>编辑</span></button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <div class="el-dialog">
      <header><span class="el-dialog__title">环境列表字段权限</span></header>
      <div>
        <button type="button" data-role="tab-list">列表字段 2/10</button>
        <button type="button" data-role="tab-filter">搜索与筛选 8/8</button>
      </div>
      <div>字段显示和排序</div>
      <label class="el-checkbox"><input type="checkbox"><span>全选</span></label>
      <label class="el-checkbox is-checked"><input type="checkbox" checked><span>序号</span></label>
      <label class="el-checkbox is-checked"><input type="checkbox" checked><span>名称</span></label>
      <label class="el-checkbox"><input type="checkbox"><span>备注</span></label>
      <label class="el-checkbox"><input type="checkbox"><span>环境状态</span></label>
      <button type="button">取消</button>
      <button type="button">确定</button>
    </div>
  </body>
</html>
"""


@contextmanager
def _playwright_page():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise unittest.SkipTest("playwright is not installed") from exc
    pw = sync_playwright().start()
    browser = pw.chromium.launch(headless=True)
    try:
        page = browser.new_page()
        yield page
    finally:
        browser.close()
        pw.stop()


class EnvironmentFieldDisplayLimitUiTests(unittest.TestCase):
    def test_new_dual_row_ui_targets_list_fields_edit_button_and_value_only(self) -> None:
        with _playwright_page() as browser_page:
            browser_page.set_content(NEW_FIELD_PERMISSION_FORM_HTML)
            gs = GlobalSettingsPage(cdp_driver=mock.MagicMock(), config={})

            role = browser_page.evaluate(
                f"""
                () => {{
                    const el = ({gs._environment_field_display_limit_edit_button_script()})();
                    return el?.closest('button')?.getAttribute('data-role') || '';
                }}
                """
            )
            echoed_text = browser_page.evaluate(gs._environment_field_display_limit_text_script())
            dialog_visible = browser_page.evaluate(gs._environment_field_display_limit_dialog_visible_script())
            list_tab_ready = browser_page.evaluate(gs._environment_field_display_limit_dialog_list_tab_ready_script())
            tab_role = browser_page.evaluate(
                f"""
                () => {{
                    const el = ({gs._environment_field_display_limit_dialog_list_tab_button_script()})();
                    return el?.closest('button')?.getAttribute('data-role') || '';
                }}
                """
            )

        self.assertEqual(role, "edit-list-fields")
        self.assertEqual(echoed_text, "序号 > 名称")
        self.assertTrue(dialog_visible)
        self.assertTrue(list_tab_ready)
        self.assertEqual(tab_role, "tab-list")

        gs.cdp.evaluate.return_value = echoed_text
        self.assertEqual(
            gs._environment_field_display_limit_current_fields(),
            ["环境序号", "环境名称"],
        )

    def test_select_fields_skips_first_select_all_click_when_all_already_checked(self) -> None:
        cdp = mock.MagicMock()
        gs = GlobalSettingsPage(cdp_driver=cdp, config={})
        cdp.evaluate.side_effect = [
            {"全选": True, "序号": True, "名称": True, "备注": True},
            {"全选": False, "序号": False, "名称": False, "备注": False},
            False,
            True,
            False,
            True,
            False,
            "序号 > 名称",
        ]

        gs._select_environment_field_display_limit_fields(["环境序号", "环境名称"])

        # Only 1 click on 全选 (to uncheck all) + 2 field clicks + 1 确定 click = 4 clicks
        self.assertEqual(cdp.click_element_by_script.call_count, 4)


if __name__ == "__main__":
    unittest.main()
