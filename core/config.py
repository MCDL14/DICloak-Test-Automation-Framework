from __future__ import annotations

import os
from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml

from core.app_cdp_token import DEFAULT_TTL_SECONDS
from core.app_packages import (
    APP_PROFILE_ENV,
    AppPackageError,
    apply_runtime_app_profile,
    load_runtime_app_profile,
)

from core.account_groups import (
    ACCOUNT_PROFILE_ENV,
    AccountGroupError,
    apply_runtime_account_profile,
    load_runtime_account_profile,
)


class ConfigError(Exception):
    """Raised when the automation config cannot be loaded or validated."""


DEFAULT_CONFIG: dict[str, Any] = {
    "test_data_file": "",
    "platform": {
        "name": "auto",
    },
    "app": {
        "exe_path": "",
        "work_dir": "",
        "startup_args": [
            "--dicloak-debug-port=9222",
            "--remote-allow-origins=*",
        ],
        "cdp_auth": {
            "enabled": True,
            "script_path": "",
            "private_key_path": "",
            "private_key_env": "DICLOAK_CDP_PRIVATE_KEY_PATH",
            "ttl_seconds": DEFAULT_TTL_SECONDS,
            "timeout_seconds": 10,
        },
        "process_name": "DICloak.exe",
        "close_existing_before_start": True,
        "process_check_timeout": 30,
        "startup_timeout": 60,
        "shutdown_timeout": 20,
    },
    "platforms": {},
    "api": {"base_url": ""},
    "cdp": {
        "host": "127.0.0.1",
        "port": 9222,
        "driver": "playwright",
        "fallback_driver": "",
        "connect_timeout": 30,
        "default_page_url_keyword": "",
    },
    # 独立的本地登录存储模拟站。默认关闭；只有显式依赖它的用例才会启动。
    "local_auth_lab": {
        "enabled": False,
        "origin_mode": "localhost",
        "host": "127.0.0.1",
        "port": 18080,
        "database_path": "test_data/local_auth_lab/auth.db",
        "credentials_path": "test_data/local_auth_lab/credentials.json",
        "template_dir": "web_templates/local_auth_lab",
        "domains": {
            "control": "sync.dicloak.localhost",
            "cookie": "cookie.dicloak.localhost",
            "localstorage": "localstorage.dicloak.localhost",
            "indexeddb": "indexeddb.dicloak.localhost",
        },
        "session": {
            "ttl_seconds": 15552000,
            "signing_secret_env": "DICLOAK_AUTH_LAB_SIGNING_SECRET",
        },
        "cookie": {
            "name": "dicloak_auth",
            "http_only": True,
            "same_site": "Lax",
            "secure": False,
            "path": "/",
        },
        "automation_api": {
            "enabled": True,
            "admin_key_env": "DICLOAK_AUTH_LAB_ADMIN_KEY",
        },
    },
    "account": {
        "username": "",
        "password": "",
        "team_name": "",
        "team_switch_timeout": 20,
    },
    "feishu": {
        "enabled": True,
        "webhook_url": "",
        "at_open_id": "",
        "at_name": "",
        "notify_on_success": False,
        "notify_on_failure": True,
        "timeout": 10,
    },
    "report": {"enabled": False, "html_file": "test_report.html", "port": 9091},
    "windows_system_proxy": {
        "host": "127.0.0.1",
        "port": "7897",
    },
    "system_proxy": {
        "host": "127.0.0.1",
        "port": "7897",
        "macos_network_service": "Wi-Fi",
        "linux_backend": "gnome",
    },
    "timeouts": {
        "element_seconds": 10,
        "script_element_seconds": 10,
        "request_seconds": 30,
        "screenshot_seconds": 5,
        "page_seconds": 10,
        "login_marker_seconds": 3,
        "search_result_seconds": 10,
        "settings_cache_dir_seconds": 15,
        "environment_open_seconds": 90,
        "environment_close_seconds": 90,
        "kernel_process_seconds": 90,
        "kernel_cdp_seconds": 30,
        "kernel_cdp_probe_seconds": 3,
        "http_probe_seconds": 2,
        "kernel_download_seconds": 300,
        "batch_import_seconds": 120,
        "batch_export_seconds": 120,
        "extension_install_seconds": 180,
    },
    "test_data": {
        "naming": {
            "prefix": "auto",
        },
        "kernel_integrity": {
            "environment_name": "142内核环境-4",
            "fallback_search_keyword": "142",
            "kernel_134_search_keyword": "134内核",
        },
        "environment_create_multi_group": {
            "group_names": ["分组三", "分组二"],
        },
        "environment_edit_single_multi_group": {
            "group_name": "分组二",
        },
        "environment_batch_edit_multi_group": {
            "target_count": 3,
            "append_group_name": "分组二",
            "overwrite_group_names": ["分组三", "分组二"],
            "reset_group_name": "未分组",
        },
        "environment_create_with_tags": {
            "tag_names": ["标签1", "标签2"],
        },
        "environment_edit_fixed_open_url": {
            "environment_name": "自动化编辑打开网址",
            "fixed_url": "https://bilibili.com",
            "url_keyword": "bilibili.com",
        },
        "environment_filter_group": {
            "group_name": "自动化分组",
        },
        "environment_filter_remark": {
            "remark_keyword": "备注UI自动化",
        },
        "environment_filter_tag": {
            "tag_name": "标签2",
        },
        "environment_batch_create": {
            "create_count": 5,
        },
        "environment_batch_create_142_kernel": {
            "create_count": 3,
        },
        "environment_batch_create_multi_group": {
            "create_count": 3,
            "group_names": ["分组三", "分组二"],
        },
        "environment_batch_create_with_tags": {
            "create_count": 3,
            "tag_names": ["标签1", "标签2"],
        },
        "environment_batch_edit_tags": {
            "target_count": 3,
            "append_tag_name": "标签7",
            "overwrite_tag_names": ["标签5", "标签1"],
            "final_tag_name": "标签1",
        },
        "environment_edit_tags": {
            "target_tag_name": "标签9",
        },
        "bookmark": {
            "storage_dir": "",
            "overwrite_file_name": "",
            "append_file_name": "",
            "overwrite_rows": [],
            "append_rows": [],
        },
        "member_export": {
            "export_dir": "",
            "export_file_name": "",
            "export_file_regex": r"^导出成员列表 - \d{12}\.xlsx$",
        },
        "case_external_member": {
            "name": "外部成员1",
            "email": "oytrhsjwe@tempmail.cn",
        },
        "api_member_edit": {
            "base_url": "https://app.dicloak.com/gin/v1/api/member/open/edit?",
            "token": "",
            "member_http_api_key": "",
            "external_member_id": "1917463861065080834",
            "internal_member": {
                "member_id": "1947196562844110850",
                "username": "MCDL007",
                "password": "M12345678",
            },
            "disuse": {
                "time": "2026-1-31 12:00:00",
                "time_zone": "Etc/GMT-8",
            },
            "disabled_login_message": "该账号已被停用。您可以联系原团队的管理员处理，或自行注册新账号",
            "status_retry": {
                "times": 3,
                "interval_seconds": 1,
            },
        },
        "proxy_custom": {
            "host": "accel.ipflygates.com",
            "port": "5001",
            "account": "",
            "password": "",
        },
        "proxy_ipfly": {
            "type": "IPFLY",
            "host": "py.ipflygates.com",
            "port": "16666",
            "account": "",
            "password": "",
            "country": "美国",
            "expected_dialog_country": "United States(US)",
            "expected_row_country": "US-United States",
            "remark": "自动化-创建动态代理IPFLY",
        },
        "batch_import": {"file_dir": "", "file_name": ""},
        "batch_export": {"export_dir": "", "export_file_name": ""},
        "packet_capture": {
            "process_name": "",
            "startup_path": "",
        },
        "local_extension": {"package_name": "", "package_path": "", "extension_name": ""},
        "extension_market": {
            "extension_name": "网页元素隐藏器",
            "extension_description": "通过网页元素隐藏器，可隐藏多个网站的敏感操作或内容，防止隐私泄露（将对绑定该扩展的所有环境生效）",
        },
        "google_extension": {
            "extension_url": "https://chromewebstore.google.com/detail/proxy-switchyomega-3-zero/pfnededegaaopdmhkdmcofjmoldfiped?hl=zh-CN",
            "extension_name": "Proxy SwitchyOmega 3 (ZeroOmega)",
            "extension_description": "轻松快捷地管理和切换多个代理设置。",
            "environment_name": "自动化扩展启用验证",
        },
        "hide_extension": {
            "extension_keyword": "ZeroOmega",
            "member_group": "全部分组",
            "environment_name": "自动化扩展启用验证",
        },
    },
    "run": {
        "case_level": "P0",
        "default_parallel": False,
        "enable_launcher_ui": False,
        "retry_times": 1,
        "retry_interval_seconds": 3,
        "precheck_before_run": True,
        "stop_on_login_failed": True,
        "screenshot_on_failure": True,
        "collect_log_on_failure": True,
        "recovery_enabled": True,
    },
    "log": {"level": "INFO", "dir": "logs", "keep_days": 14},
}


REQUIRED_SECTIONS = (
    "app",
    "cdp",
    "account",
    "feishu",
    "timeouts",
    "run",
    "log",
)


def load_config(path: Path, *, ignore_runtime_profiles: bool = False) -> dict[str, Any]:
    config_path = path.expanduser()
    if not config_path.exists():
        raise ConfigError(f"config file does not exist: {config_path}")
    if not config_path.is_file():
        raise ConfigError(f"config path is not a file: {config_path}")

    loaded = _read_yaml_file(config_path, "config")

    if not isinstance(loaded, dict):
        raise ConfigError("config root must be a YAML mapping")

    validate_required_sections(loaded)
    loaded = _merge_external_test_data(config_path, loaded)
    # 旧账号配置继续沿用原批量数量；显式的新 142 配置优先。
    test_data = loaded.get("test_data", {})
    if isinstance(test_data, dict):
        if "environment_batch_create_142_kernel" not in test_data:
            legacy_batch = test_data.get("environment_batch_create_134_kernel")
            if isinstance(legacy_batch, dict):
                test_data["environment_batch_create_142_kernel"] = deepcopy(legacy_batch)
        if "proxy_ipfly" not in test_data:
            legacy_dynamic_proxy = test_data.get("proxy_nodemaven")
            if isinstance(legacy_dynamic_proxy, dict):
                migrated_proxy = deepcopy(legacy_dynamic_proxy)
                if str(migrated_proxy.get("type", "")).strip().upper() == "NODEMAVEN":
                    migrated_proxy["type"] = "IPFLY"
                if str(migrated_proxy.get("remark", "")).strip() == "自动化-创建动态代理NodeMaven":
                    migrated_proxy["remark"] = "自动化-创建动态代理IPFLY"
                test_data["proxy_ipfly"] = migrated_proxy
    merged = deep_merge(DEFAULT_CONFIG, loaded)
    profile_file = "" if ignore_runtime_profiles else str(os.environ.get(ACCOUNT_PROFILE_ENV, "") or "").strip()
    if profile_file:
        try:
            profile = load_runtime_account_profile(profile_file)
            merged = apply_runtime_account_profile(merged, profile, profile_file=profile_file)
        except AccountGroupError as exc:
            raise ConfigError(str(exc)) from exc
    merged = _apply_cdp_auth_local_override(config_path, merged)
    app_profile_file = "" if ignore_runtime_profiles else str(os.environ.get(APP_PROFILE_ENV, "") or "").strip()
    if app_profile_file:
        try:
            app_profile = load_runtime_app_profile(app_profile_file)
            merged = apply_runtime_app_profile(merged, app_profile, profile_file=app_profile_file)
        except AppPackageError as exc:
            raise ConfigError(str(exc)) from exc
    validate_config(merged)
    merged["_config_file"] = str(config_path.resolve())
    test_data_file = str(merged.get("_test_data_file", "")).strip()
    if test_data_file:
        merged["_test_data_file"] = str(Path(test_data_file).resolve())
    merged["_project_root"] = str(Path.cwd().resolve())
    return merged


def _apply_cdp_auth_local_override(config_path: Path, config: dict[str, Any]) -> dict[str, Any]:
    """Apply node-local signing paths, never account data or a signing token."""
    override_path = config_path.with_name(config_path.name + ".cdp-auth.local.yaml")
    if not override_path.exists():
        return config
    loaded = _read_yaml_file(override_path, "CDP node-local override")
    if set(loaded) - {"private_key_path", "script_path"}:
        raise ConfigError("CDP 本机覆盖文件只允许 private_key_path 和 script_path，不允许账号、TTL 或其它配置")
    key_path = loaded.get("private_key_path")
    script_path = loaded.get("script_path", "")
    if not isinstance(key_path, str) or not key_path.strip() or not isinstance(script_path, str):
        raise ConfigError("CDP 本机覆盖文件必须包含非空私钥路径，script_path 必须为字符串")
    paths = {"private_key_path": key_path.strip(), "script_path": script_path.strip()}
    app = config.get("app", {})
    if not isinstance(app, dict) or not isinstance(app.get("cdp_auth", {}), dict):
        raise ConfigError("app.cdp_auth must be a YAML mapping")
    app.setdefault("cdp_auth", {}).update(paths)
    platforms = config.get("platforms", {})
    if not isinstance(platforms, dict):
        raise ConfigError("platforms must be a YAML mapping")
    for platform in platforms.values():
        if not isinstance(platform, dict):
            continue
        platform_app = platform.get("app", platform)
        if not isinstance(platform_app, dict):
            continue
        if not isinstance(platform_app.get("cdp_auth", {}), dict):
            raise ConfigError("platform app.cdp_auth must be a YAML mapping")
        platform_app.setdefault("cdp_auth", {}).update(paths)
    config["_app_cdp_auth_override_file"] = str(override_path.resolve())
    return config


def _read_yaml_file(path: Path, label: str) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as file_obj:
            loaded = yaml.safe_load(file_obj) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {path}: {exc}") from exc
    except OSError as exc:
        raise ConfigError(f"cannot read {label} file {path}: {exc}") from exc
    if not isinstance(loaded, dict):
        raise ConfigError(f"{label} file root must be a YAML mapping: {path}")
    return loaded


def _merge_external_test_data(config_path: Path, loaded: dict[str, Any]) -> dict[str, Any]:
    merged_loaded = deepcopy(loaded)
    configured_path = str(merged_loaded.get("test_data_file", "")).strip()
    candidate = _resolve_test_data_path(config_path, configured_path)

    if not candidate.exists():
        if configured_path:
            raise ConfigError(f"test data file does not exist: {candidate}")
        return merged_loaded
    if not candidate.is_file():
        raise ConfigError(f"test data path is not a file: {candidate}")

    external = _read_yaml_file(candidate, "test data")
    external_test_data = external.get("test_data", external)
    if not isinstance(external_test_data, dict):
        raise ConfigError(f"test data root must be a YAML mapping: {candidate}")

    inline_test_data = merged_loaded.get("test_data", {})
    if inline_test_data and not isinstance(inline_test_data, dict):
        raise ConfigError("config.test_data must be a YAML mapping when provided")
    merged_loaded["test_data"] = deep_merge(inline_test_data if isinstance(inline_test_data, dict) else {}, external_test_data)
    merged_loaded["_test_data_file"] = str(candidate)
    return merged_loaded


def _resolve_test_data_path(config_path: Path, configured_path: str) -> Path:
    if not configured_path:
        return config_path.with_name("test_data.yaml")
    candidate = Path(configured_path)
    if candidate.is_absolute():
        return candidate
    project_candidate = Path.cwd() / candidate
    if project_candidate.exists():
        return project_candidate
    config_candidate = config_path.parent / candidate
    if config_candidate.exists():
        return config_candidate
    return project_candidate


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def validate_config(config: dict[str, Any]) -> None:
    if not isinstance(config["app"].get("startup_args"), list):
        raise ConfigError("app.startup_args must be a list")

    if not isinstance(config["app"].get("cdp_auth", {}), dict):
        raise ConfigError("app.cdp_auth must be a YAML mapping")
    platforms = config.get("platforms", {})
    if not isinstance(platforms, dict):
        raise ConfigError("platforms must be a YAML mapping")
    for platform_config in platforms.values():
        if not isinstance(platform_config, dict):
            continue
        platform_app = platform_config.get("app", platform_config)
        if isinstance(platform_app, dict) and not isinstance(platform_app.get("cdp_auth", {}), dict):
            raise ConfigError("platform app.cdp_auth must be a YAML mapping")

    cdp_port = config["cdp"].get("port")
    if not isinstance(cdp_port, int) or not 1 <= cdp_port <= 65535:
        raise ConfigError("cdp.port must be an integer between 1 and 65535")

    local_auth_lab = config.get("local_auth_lab", {})
    if not isinstance(local_auth_lab, dict):
        raise ConfigError("local_auth_lab must be a YAML mapping")
    if not isinstance(local_auth_lab.get("enabled", False), bool):
        raise ConfigError("local_auth_lab.enabled must be a boolean")
    if local_auth_lab.get("enabled", False):
        origin_mode = str(local_auth_lab.get("origin_mode", "")).strip().lower()
        if origin_mode not in {"localhost", "custom_domains"}:
            raise ConfigError(
                "local_auth_lab.origin_mode must be localhost or custom_domains"
            )
        lab_port = local_auth_lab.get("port")
        if not isinstance(lab_port, int) or not 1 <= lab_port <= 65535:
            raise ConfigError("local_auth_lab.port must be an integer between 1 and 65535")
        lab_host = str(local_auth_lab.get("host", "")).strip().lower()
        if lab_host not in {"127.0.0.1", "localhost"}:
            raise ConfigError("local_auth_lab.host must be a loopback address")

    process_timeout = config["app"].get("process_check_timeout")
    if not isinstance(process_timeout, int) or process_timeout <= 0:
        raise ConfigError("app.process_check_timeout must be a positive integer")

    team_switch_timeout = config["account"].get("team_switch_timeout")
    if not isinstance(team_switch_timeout, int) or team_switch_timeout <= 0:
        raise ConfigError("account.team_switch_timeout must be a positive integer")

    for key, value in config.get("timeouts", {}).items():
        if not isinstance(value, int) or value <= 0:
            raise ConfigError(f"timeouts.{key} must be a positive integer")

    bookmark = config["test_data"]["bookmark"]
    if not isinstance(bookmark.get("overwrite_rows", []), list):
        raise ConfigError("test_data.bookmark.overwrite_rows must be a list")
    if not isinstance(bookmark.get("append_rows", []), list):
        raise ConfigError("test_data.bookmark.append_rows must be a list")


def validate_required_sections(config: dict[str, Any]) -> None:
    missing_sections = [section for section in REQUIRED_SECTIONS if section not in config]
    if missing_sections:
        raise ConfigError(f"missing required config section(s): {', '.join(missing_sections)}")


def get_value(config: dict[str, Any], dotted_key: str, default: Any = None) -> Any:
    current: Any = config
    for part in dotted_key.split("."):
        if not isinstance(current, dict) or part not in current:
            return default
        current = current[part]
    return current


def require_value(config: dict[str, Any], dotted_key: str) -> Any:
    value = get_value(config, dotted_key)
    if value in (None, ""):
        raise ConfigError(f"missing required config value: {dotted_key}")
    return value


def timeout_seconds(config: dict[str, Any], key: str, default: int) -> int:
    value = get_value(config, f"timeouts.{key}", default)
    if not isinstance(value, int) or value <= 0:
        return default
    return value


def timeout_ms(config: dict[str, Any], key: str, default_seconds: int) -> int:
    return timeout_seconds(config, key, default_seconds) * 1000


def build_path(*parts: str | Path | None) -> Path:
    clean_parts = [str(part) for part in parts if part not in (None, "")]
    if not clean_parts:
        return Path("")
    return Path(clean_parts[0]).joinpath(*clean_parts[1:])
