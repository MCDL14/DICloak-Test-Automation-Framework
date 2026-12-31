from __future__ import annotations

import unittest

from pages.environment_page import EnvironmentPage


PAGE_STYLE = """
<style>
  .el-drawer { display:block; width:760px; min-height:220px; }
  .el-form-item { display:block; min-height:44px; margin:8px 0; }
  .el-form-item__label { display:inline-block; width:125px; height:24px; }
  .el-dropdown { display:inline-block; }
  .el-dropdown button { display:inline-block; min-width:90px; height:36px; }
  .el-select__wrapper { display:inline-block; min-width:160px; height:32px; }
  .el-dropdown__popper, .el-select__popper { display:block; width:220px; min-height:40px; }
  .el-dropdown-menu__item, .el-select-dropdown__item { display:block; height:28px; cursor:pointer; }
  .hidden { display:none !important; }
</style>
"""


NEW_KERNEL_UI_HTML = f"""
{PAGE_STYLE}
<section class="el-drawer">
  <div class="el-form-item">
    <div class="el-form-item__label">浏览器内核</div>
    <div class="el-form-item__content">
      <div class="el-dropdown">
        <button id="btn-chromium" type="button" aria-pressed="true" aria-controls="menu-chromium" aria-expanded="false" aria-haspopup="menu">
          <span>Chromium 156</span>
        </button>
      </div>
      <div class="el-dropdown">
        <button id="btn-firefox" type="button" aria-pressed="false" aria-controls="menu-firefox" aria-expanded="false" aria-haspopup="menu">
          <span>Firefox</span>
        </button>
      </div>
    </div>
  </div>
</section>
<div class="el-popper el-dropdown__popper hidden" id="popper-chromium">
  <ul role="menu" id="menu-chromium">
    <li class="el-dropdown-menu__item" role="menuitem" aria-disabled="false">ChromeBrowser 156</li>
    <li class="el-dropdown-menu__item" role="menuitem" aria-disabled="false">ChromeBrowser 152</li>
    <li class="el-dropdown-menu__item" role="menuitem" aria-disabled="false">ChromeBrowser 142</li>
  </ul>
</div>
<div class="el-popper el-dropdown__popper hidden" id="popper-firefox">
  <ul role="menu" id="menu-firefox">
    <li class="el-dropdown-menu__item" role="menuitem" aria-disabled="false">Firefox 162</li>
    <li class="el-dropdown-menu__item" role="menuitem" aria-disabled="false">Firefox 158</li>
  </ul>
</div>
<script>
  const btnC = document.getElementById('btn-chromium');
  const btnF = document.getElementById('btn-firefox');
  const popC = document.getElementById('popper-chromium');
  const popF = document.getElementById('popper-firefox');

  function closeMenus() {{
    popC.classList.add('hidden');
    popF.classList.add('hidden');
    btnC.setAttribute('aria-expanded', 'false');
    btnF.setAttribute('aria-expanded', 'false');
  }}

  btnC.addEventListener('click', () => {{
    const wasOpen = btnC.getAttribute('aria-expanded') === 'true';
    closeMenus();
    btnC.setAttribute('aria-pressed', 'true');
    btnF.setAttribute('aria-pressed', 'false');
    if (!btnC.innerText.trim().match(/\\d/)) btnC.querySelector('span').textContent = 'Chromium 156';
    btnF.querySelector('span').textContent = 'Firefox';
    if (!wasOpen) {{
      popC.classList.remove('hidden');
      btnC.setAttribute('aria-expanded', 'true');
    }}
  }});

  btnF.addEventListener('click', () => {{
    const wasOpen = btnF.getAttribute('aria-expanded') === 'true';
    closeMenus();
    btnF.setAttribute('aria-pressed', 'true');
    btnC.setAttribute('aria-pressed', 'false');
    if (!btnF.innerText.trim().match(/\\d/)) btnF.querySelector('span').textContent = 'Firefox 162';
    btnC.querySelector('span').textContent = 'Chromium';
    if (!wasOpen) {{
      popF.classList.remove('hidden');
      btnF.setAttribute('aria-expanded', 'true');
    }}
  }});

  for (const li of popC.querySelectorAll('.el-dropdown-menu__item')) {{
    li.addEventListener('click', () => {{
      const ver = li.textContent.trim().match(/\\d+/)[0];
      btnC.querySelector('span').textContent = 'Chromium ' + ver;
      btnC.setAttribute('aria-pressed', 'true');
      btnF.setAttribute('aria-pressed', 'false');
      closeMenus();
    }});
  }}

  for (const li of popF.querySelectorAll('.el-dropdown-menu__item')) {{
    li.addEventListener('click', () => {{
      btnF.querySelector('span').textContent = li.textContent.trim();
      btnF.setAttribute('aria-pressed', 'true');
      btnC.setAttribute('aria-pressed', 'false');
      closeMenus();
    }});
  }}

  document.addEventListener('keydown', (e) => {{
    if (e.key === 'Escape') closeMenus();
  }});
</script>
"""


OLD_KERNEL_UI_HTML = f"""
{PAGE_STYLE}
<section class="el-drawer">
  <div class="el-form-item">
    <label class="el-form-item__label">浏览器内核</label>
    <div class="el-form-item__content">
      <div class="el-select">
        <div class="el-select__wrapper" id="legacy-kernel-select">
          <span id="legacy-kernel-value">ChromeBrowser 152</span>
        </div>
      </div>
    </div>
  </div>
</section>
<div class="el-select__popper hidden" id="legacy-popper">
  <div class="el-select-dropdown__item">ChromeBrowser 152</div>
  <div class="el-select-dropdown__item">ChromeBrowser 142</div>
</div>
<script>
  const sel = document.getElementById('legacy-kernel-select');
  const val = document.getElementById('legacy-kernel-value');
  const pop = document.getElementById('legacy-popper');
  sel.addEventListener('click', () => pop.classList.toggle('hidden'));
  for (const item of pop.querySelectorAll('.el-select-dropdown__item')) {{
    item.addEventListener('click', () => {{
      val.textContent = item.textContent.trim();
      pop.classList.add('hidden');
    }});
  }}
</script>
"""


class _PlaywrightCdpAdapter:
    def __init__(self, pw_page) -> None:
        self._page = pw_page

    def evaluate(self, script: str):
        return self._page.evaluate(script)

    def click_element_by_script(self, script: str, timeout: int = 5000) -> None:
        handle = self._page.evaluate_handle(script)
        element = handle.as_element()
        if element is None:
            raise TimeoutError("script did not return a visible enabled element before timeout")
        element.click(timeout=timeout)

    def press(self, key: str) -> None:
        self._page.keyboard.press(key)


class EnvironmentKernelSelectionTests(unittest.TestCase):
    def test_parse_browser_kernel_label_handles_chrome_chromium_and_firefox(self) -> None:
        chrome_spec = EnvironmentPage._parse_browser_kernel_label("ChromeBrowser 142")
        self.assertEqual(chrome_spec["engine"], "chromium")
        self.assertEqual(chrome_spec["version"], "142")
        self.assertIn("ChromeBrowser 142", chrome_spec["option_candidates"])
        self.assertIn("Chromium 142", chrome_spec["display_candidates"])

        firefox_spec = EnvironmentPage._parse_browser_kernel_label("Firefox 158")
        self.assertEqual(firefox_spec["engine"], "firefox")
        self.assertEqual(firefox_spec["version"], "158")
        self.assertIn("Firefox 158", firefox_spec["option_candidates"])
        self.assertIn("Firefox 158", firefox_spec["display_candidates"])

        firefox_only = EnvironmentPage._parse_browser_kernel_label("Firefox")
        self.assertEqual(firefox_only["engine"], "firefox")
        self.assertEqual(firefox_only["version"], "")
        self.assertIn("Firefox", firefox_only["button_prefixes"])


class EnvironmentKernelSelectionDomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise unittest.SkipTest("playwright is not installed") from exc
        cls._playwright = sync_playwright().start()
        try:
            cls._browser = cls._playwright.chromium.launch(headless=True)
        except Exception as exc:
            cls._playwright.stop()
            raise unittest.SkipTest(f"chromium launch unavailable: {exc}") from exc

    @classmethod
    def tearDownClass(cls) -> None:
        cls._browser.close()
        cls._playwright.stop()

    def _new_page(self, html: str) -> tuple[EnvironmentPage, object]:
        pw_page = self._browser.new_page(viewport={"width": 1280, "height": 800})
        pw_page.set_content(html)
        env_page = object.__new__(EnvironmentPage)
        env_page.cdp = _PlaywrightCdpAdapter(pw_page)
        env_page.config = {"timeouts": {"page_seconds": 3}}
        return env_page, pw_page

    def test_new_dropdown_button_ui_switches_chromium_versions_and_firefox(self) -> None:
        env_page, pw_page = self._new_page(NEW_KERNEL_UI_HTML)
        try:
            self.assertEqual(env_page._browser_kernel_ui_mode(), "dropdown_buttons")
            self.assertTrue(env_page._browser_kernel_select_visible())

            env_page._select_create_environment_kernel("ChromeBrowser 142")
            self.assertTrue(env_page._is_browser_kernel_selected("ChromeBrowser 142"))
            self.assertTrue(env_page._is_browser_kernel_selected("Chromium 142"))
            self.assertEqual(pw_page.locator("#btn-chromium").inner_text().strip(), "Chromium 142")

            env_page._select_create_environment_kernel("Firefox 158")
            self.assertTrue(env_page._is_browser_kernel_selected("Firefox 158"))
            self.assertFalse(env_page._is_browser_kernel_selected("Firefox 162"))
            self.assertTrue(env_page._is_browser_kernel_selected("Firefox"))
            self.assertEqual(pw_page.locator("#btn-firefox").inner_text().strip(), "Firefox 158")
            self.assertEqual(pw_page.locator("#btn-firefox").get_attribute("aria-pressed"), "true")

            env_page._select_create_environment_kernel("ChromeBrowser 152")
            self.assertTrue(env_page._is_browser_kernel_selected("ChromeBrowser 152"))
            self.assertEqual(pw_page.locator("#btn-chromium").inner_text().strip(), "Chromium 152")
            self.assertEqual(pw_page.locator("#btn-chromium").get_attribute("aria-pressed"), "true")
        finally:
            pw_page.close()

    def test_legacy_select_ui_remains_compatible(self) -> None:
        env_page, pw_page = self._new_page(OLD_KERNEL_UI_HTML)
        try:
            self.assertEqual(env_page._browser_kernel_ui_mode(), "select")
            self.assertTrue(env_page._browser_kernel_select_visible())

            env_page._select_create_environment_kernel("ChromeBrowser 142")
            self.assertTrue(env_page._is_browser_kernel_selected("ChromeBrowser 142"))
            self.assertEqual(pw_page.locator("#legacy-kernel-value").inner_text().strip(), "ChromeBrowser 142")
        finally:
            pw_page.close()


if __name__ == "__main__":
    unittest.main()
