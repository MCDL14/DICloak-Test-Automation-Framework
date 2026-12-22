from __future__ import annotations

import time
from collections.abc import Iterable
from typing import Any

from core.local_auth_lab.settings import LocalAuthLabSettings
from pages.base_page import BasePage


class LocalAuthLabPage(BasePage):
    locator_file = "local_auth_lab_locators.yaml"

    def __init__(self, cdp_driver, config: dict[str, Any]):
        super().__init__(cdp_driver, config=config)
        self.settings = LocalAuthLabSettings.from_config(config)

    def open(self, site_id: str) -> None:
        if site_id not in {"cookie", "localstorage", "indexeddb"}:
            raise ValueError(f"unsupported local auth lab site: {site_id}")
        self.cdp.navigate(self.settings.base_urls[site_id])
        self.wait_visible("auth_status")
        status_selector = self.locator("auth_status")
        self.cdp.wait_until(
            "['未登录', '已登录', '服务不可用'].includes("
            f"(document.querySelector({status_selector!r})?.textContent || '').trim())",
            message="local auth lab page did not finish its initial session check",
        )

    def show_register(self) -> None:
        self.click("show_register")
        self.wait_visible("register_form")

    def register(self, username: str, password: str) -> None:
        self.show_register()
        self.fill("register_username", username)
        self.fill("register_password", password)
        self.fill("confirm_password", password)
        self.click("register_button")
        message_selector = self.locator("message")
        self.cdp.wait_until(
            f"(document.querySelector({message_selector!r})?.textContent || '').includes('注册成功')",
            message="registration did not complete successfully",
        )
        self.wait_for_status("未登录")

    def login(self, username: str, password: str, run_id: str = "") -> None:
        self.fill("username", username)
        self.fill("password", password)
        if run_id:
            self.fill("run_id_input", run_id)
        self.click("login_button")
        self.wait_for_status("已登录")

    def logout(self) -> None:
        self.click("logout_button")
        self.wait_for_status("未登录")

    def wait_for_status(self, expected: str, timeout_seconds: float | None = None) -> None:
        selector = self.locator("auth_status")
        self.cdp.wait_until(
            f"(document.querySelector({selector!r})?.textContent || '').trim() === {expected!r}",
            timeout_seconds,
            f"auth status did not become {expected}",
        )

    @property
    def auth_status(self) -> str:
        return self.text("auth_status")

    @property
    def current_account(self) -> str:
        return self.text("current_account")

    @property
    def token_fingerprint(self) -> str:
        return self.text("token_fingerprint")

    def visit_sites(
        self,
        site_ids: Iterable[str],
        *,
        login_credentials: dict[str, tuple[str, str]] | None = None,
        ensure_only_if_logged_out: bool = False,
        wait_after_login_seconds: float = 2.0,
        run_id_prefix: str = "auth-lab",
    ) -> dict[str, tuple[str, str]]:
        """Open each auth-lab site, optionally log in, and return `{site_id: (status, account)}`."""
        statuses: dict[str, tuple[str, str]] = {}
        for site_id in site_ids:
            self.open(site_id)
            if login_credentials and site_id in login_credentials:
                username, password = login_credentials[site_id]
                if ensure_only_if_logged_out and self.auth_status == "已登录":
                    if self.current_account != username:
                        self.logout()
                        self.login(username, password, run_id=f"{run_id_prefix}-{site_id}")
                        if wait_after_login_seconds > 0:
                            time.sleep(wait_after_login_seconds)
                else:
                    if self.auth_status == "已登录":
                        self.logout()
                    self.login(username, password, run_id=f"{run_id_prefix}-{site_id}")
                    if wait_after_login_seconds > 0:
                        time.sleep(wait_after_login_seconds)
            statuses[site_id] = (self.auth_status, self.current_account)
        return statuses
