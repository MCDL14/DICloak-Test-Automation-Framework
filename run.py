from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from core.account_groups import ACCOUNT_PROFILE_ENV
from core.app_packages import APP_PROFILE_ENV
from core.config import ConfigError, load_config
from core.logger import setup_logger
from core.run_metadata import cli_run_start_fields, log_run_end, log_run_start
from core.runner import AutomationRunner, ExitCode


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Dicloak automation runner")
    parser.add_argument("--config", default="config/config.yaml", help="Path to YAML config file")
    parser.add_argument(
        "--account-profile",
        default="",
        help="Path to a temporary runtime account profile selected by the UI",
    )
    parser.add_argument(
        "--app-profile", default="",
        help="Path to a temporary test-APP package profile selected by the UI",
    )
    parser.add_argument("--level", default=None, help="Case level, for example P0 or P1")
    parser.add_argument("--module", default=None, help="Run cases from one module")
    parser.add_argument(
        "--business-module",
        default=None,
        help="Run cases from one business module, for example 环境管理, 火狐内核, 代理管理, 扩展管理, 环境分组管理, 成员分组管理, 成员管理, 全局设置",
    )
    parser.add_argument(
        "--case",
        action="append",
        default=None,
        help="Run one unittest case by name; repeat to run multiple selected cases",
    )
    parser.add_argument("--precheck", action="store_true", help="Only run environment precheck")
    parser.add_argument(
        "--attach-existing-app",
        action="store_true",
        help="Reuse an existing CDP listener; if absent, restart the APP with a fresh credential. Keep the APP after execution.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    run_source = _run_source_from_environment()
    if args.account_profile:
        os.environ[ACCOUNT_PROFILE_ENV] = str(Path(args.account_profile).expanduser().resolve())
    if args.app_profile:
        os.environ[APP_PROFILE_ENV] = str(Path(args.app_profile).expanduser().resolve())
    try:
        config = load_config(Path(args.config))
    except ConfigError as exc:
        print(f"[ERROR] 配置加载失败（Config error）：{exc}")
        return ExitCode.CONFIG_OR_PRECHECK_ERROR
    if config.get("_test_package_account_profile_missing") and not args.precheck:
        print("[ERROR] 测试 APP 包未选择独立测试账号组，已拒绝复用生产账号；请在 UI 配置并选择测试包账号组")
        return ExitCode.CONFIG_OR_PRECHECK_ERROR

    logger = setup_logger(config, reset=True)
    runner = AutomationRunner(config=config, logger=logger)
    start_fields = cli_run_start_fields(args)
    start_fields["source"] = run_source
    if config.get("_account_group_name"):
        start_fields["account_group"] = str(config["_account_group_name"])
    if config.get("_app_package_kind"):
        start_fields["app_package"] = str(config["_app_package_kind"])
    log_run_start(logger, **start_fields)

    try:
        if args.precheck:
            exit_code = runner.run_precheck_only(attach_existing_app=args.attach_existing_app)
        else:
            exit_code = runner.run(
                level=args.level,
                module=args.module,
                business_module=args.business_module,
                case=args.case,
                attach_existing_app=args.attach_existing_app,
            )
        log_run_end(logger, source=run_source, exit_code=exit_code, success=exit_code == ExitCode.SUCCESS)
        return exit_code
    except KeyboardInterrupt:
        logger.warning("Run interrupted by user")
        log_run_end(logger, source=run_source, exit_code=ExitCode.USER_INTERRUPTED, success=False)
        return ExitCode.USER_INTERRUPTED
    except Exception:
        log_run_end(logger, source=run_source, exit_code=1, success=False, error="unhandled_exception")
        raise


def _run_source_from_environment() -> str:
    run_source = os.environ.get("DICLOAK_RUN_SOURCE", "CLI").strip().upper()
    return run_source if run_source in {"CLI", "UI_LOCAL"} else "CLI"


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
