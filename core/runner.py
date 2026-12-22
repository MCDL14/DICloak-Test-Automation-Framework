from __future__ import annotations

import io
import logging
import re
import sys
import time
import unittest
from pathlib import Path
from typing import Any

from core.app import AppManager, AppStartupError, assert_test_app_cdp_target, wait_for_test_app_cdp_target
from core.case_module import get_test_case_module, normalize_case_module, supported_case_modules_text
from core.cdp_driver import CDPConnectionError, CDPDriver
from core.circuit_breaker import BreakerName, CircuitBreakerRegistry
from core.feishu import FeishuNotifier
from core.precheck import EnvironmentPrechecker, is_cdp_port_open, is_local_cdp_host
from core.result import AutomationTextRunner, RunResult
from core.runtime_services import (
    RuntimeServiceError,
    RuntimeServiceManager,
    collect_required_runtime_services,
)


class ExitCode:
    SUCCESS = 0
    TEST_FAILED = 1
    CONFIG_OR_PRECHECK_ERROR = 2
    APP_OR_CDP_ERROR = 3
    USER_INTERRUPTED = 130


_SENSITIVE_STARTUP_ERROR = re.compile(
    r"--(?:dicloak-debug-token|private-key)(?:[=\s]|$)"
    r"|[\"']?(?:token|x[-_]token|(?:access|refresh|debug)[-_]token|x[-_]http[-_]key|"
    r"member_http_api_key|member_api_token|http_api_key|api[-_]key|authorization|password|private[-_]key(?:[-_]path)?)[\"']?\s*[:=]"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|[A-Za-z0-9_-]{30,}\.[A-Za-z0-9_-]{40,}",
    re.IGNORECASE,
)


def _safe_startup_failure_detail(exc: AppStartupError | CDPConnectionError | OSError) -> str:
    """Keep diagnostics useful without logging subprocess commands or credentials."""
    if isinstance(exc, OSError):
        # OSError may embed argv, file contents, or credential paths. Do not echo
        # its message or filename, even when notification is disabled.
        errno_detail = f"，系统错误码 {exc.errno}" if isinstance(exc.errno, int) else ""
        return (
            f"APP 启动或 CDP 连接发生系统错误（{type(exc).__name__}{errno_detail}），"
            "请检查可执行文件、工作目录、文件权限与端口状态；原始系统错误内容已隐藏"
        )
    message = str(exc).strip()
    if _SENSITIVE_STARTUP_ERROR.search(message):
        return (
            f"{type(exc).__name__}：错误信息包含启动凭证或其他敏感参数，已隐藏；"
            "请检查凭证签发配置、APP 启动权限与 CDP 端口状态"
        )
    # Keep a single bounded log record; never emit an exception chain/traceback.
    message = " ".join(message.split())[:1200] or "未提供错误详情"
    return f"{type(exc).__name__}：{message}"


class AutomationRunner:
    PRIORITY_TEST_MODULES = (
        "tests.p0.environment_management.test_01_download_142_kernel",
        "tests.p0.environment_management.test_01_download_152_kernel",
        "tests.p0.firefox_kernel.test_01_download_firefox_kernel",
    )

    def __init__(self, config: dict[str, Any], logger: logging.Logger):
        self.config = config
        self.logger = logger
        self.notifier = FeishuNotifier(config, logger)
        self.breakers = CircuitBreakerRegistry()

    def run_precheck_only(self, *, attach_existing_app: bool = False) -> int:
        try:
            reuse_existing_app = self._reuse_existing_app(attach_existing_app)
        except AppStartupError as exc:
            self.logger.error("APP 包目标预检失败：%s", _safe_startup_failure_detail(exc))
            return ExitCode.CONFIG_OR_PRECHECK_ERROR
        result = EnvironmentPrechecker(self.config, self.logger).run(attach_existing_app=reuse_existing_app)
        return ExitCode.SUCCESS if result.passed else ExitCode.CONFIG_OR_PRECHECK_ERROR

    def _reuse_existing_app(self, requested: bool) -> bool:
        if not requested:
            assert_test_app_cdp_target(self.config)
            return False
        available = is_cdp_port_open(self.config)
        assert_test_app_cdp_target(self.config, listening=available)
        if available:
            self.logger.info("Attach existing APP: configured CDP port is listening; reusing APP without signing or restarting")
        else:
            self.logger.warning("连接已打开 APP：未发现配置的 CDP 端口，将先检查签发配置，再重新启动 APP；预检模式不会实际重启")
        return available

    def run(
        self,
        level: str | None = None,
        module: str | None = None,
        business_module: str | None = None,
        case: str | list[str] | tuple[str, ...] | None = None,
        attach_existing_app: bool = False,
    ) -> int:
        # Decide once per run. A later CDP attach error must not kill a user APP.
        try:
            reuse_existing_app = self._reuse_existing_app(attach_existing_app)
        except AppStartupError as exc:
            detail = _safe_startup_failure_detail(exc)
            self.logger.error("APP 包目标校验失败：%s", detail)
            self.breakers.trip(BreakerName.APP_STARTUP, detail)
            self.notifier.send_failure("APP 包目标校验失败", detail)
            return ExitCode.APP_OR_CDP_ERROR
        if self.config["run"].get("precheck_before_run", True):
            precheck = EnvironmentPrechecker(self.config, self.logger).run(attach_existing_app=reuse_existing_app)
            if not precheck.passed:
                self.notifier.send_failure(
                    "Dicloak 自动化环境预检失败",
                    "\n".join(f"{item.name}: {item.message}" for item in precheck.failed_items),
                )
                return ExitCode.CONFIG_OR_PRECHECK_ERROR

        suite = self._build_suite(level=level, module=module, case=case)
        if business_module:
            suite = self._filter_suite_by_business_module(suite, business_module)
        suite = self._prioritize_suite(suite)
        case_count = suite.countTestCases()
        self.logger.info("Discovered %s test case(s)", case_count)
        if case_count == 0:
            empty_result = RunResult(total=0)
            self.notifier.send_summary(empty_result)
            return ExitCode.SUCCESS

        try:
            required_services = collect_required_runtime_services(suite)
        except RuntimeServiceError as exc:
            self.notifier.send_failure("运行时服务依赖声明错误", str(exc))
            return ExitCode.CONFIG_OR_PRECHECK_ERROR

        runtime_services: RuntimeServiceManager | None = None
        if required_services:
            runtime_services = RuntimeServiceManager(self.config, self.logger)
            try:
                runtime_services.start(required_services)
            except RuntimeServiceError as exc:
                self.notifier.send_failure("自动化专用运行时服务启动失败", str(exc))
                runtime_services.stop()
                return ExitCode.CONFIG_OR_PRECHECK_ERROR

        app_manager = AppManager(self.config, self.logger)
        cdp_driver = CDPDriver(self.config, self.logger)
        app_started = False
        try:
            try:
                if reuse_existing_app:
                    self.logger.info("Attach existing APP mode enabled; CDP port found, skipping APP startup and shutdown")
                else:
                    if attach_existing_app:
                        if not is_local_cdp_host(self.config):
                            raise AppStartupError("CDP 端口未监听且配置不是本机地址，不能通过关闭本机 APP 恢复远端端口")
                        # Fresh credentials are prepared before forcing the old APP closed.
                        app_started = app_manager.launch_fresh(force_close_existing=True)
                    else:
                        app_started = app_manager.launch_fresh()
                    if not app_started:
                        self.notifier.send_failure(
                            "Dicloak APP 进程检测失败",
                            "启动后 30 秒内未检测到 APP 进程，将继续尝试 CDP 连接。",
                        )
                wait_for_test_app_cdp_target(self.config)
                cdp_driver.connect()
                assert_test_app_cdp_target(self.config)
                cdp_driver.wait_for_app_ready()
                cdp_driver.close()
                self.logger.info("CDP startup check passed and connection released before test execution")
            except (AppStartupError, CDPConnectionError, OSError) as exc:
                detail = _safe_startup_failure_detail(exc)
                self.logger.error("Dicloak APP 启动或 CDP 连接失败：%s", detail)
                self.breakers.trip(BreakerName.APP_STARTUP, detail)
                self.notifier.send_failure("Dicloak APP 启动或 CDP 连接失败", detail)
                return ExitCode.APP_OR_CDP_ERROR

            try:
                result = self._run_suite(suite)
                self.notifier.send_summary(result)
                return ExitCode.SUCCESS if result.success else ExitCode.TEST_FAILED
            finally:
                cdp_driver.close()
                if not attach_existing_app:
                    app_manager.close()
        finally:
            if runtime_services is not None:
                runtime_services.stop()

    def _build_suite(
        self,
        level: str | None,
        module: str | None,
        case: str | list[str] | tuple[str, ...] | None,
    ) -> unittest.TestSuite:
        tests_root = Path("tests")
        selected_level = (level or self.config["run"].get("case_level") or "P0").lower()

        case_values = self._case_values(case)
        if case_values:
            suite = self._discover_suite(tests_root)
            return self._filter_suite_by_cases(suite, case_values)

        if module:
            return self._build_module_suite(
                tests_root=tests_root,
                selected_level=selected_level,
                module=module,
                level_was_explicit=level is not None,
            )

        start_dir = tests_root / selected_level
        return self._discover_suite(start_dir)

    def _case_values(self, case: str | list[str] | tuple[str, ...] | None) -> tuple[str, ...]:
        if case is None:
            return ()
        if isinstance(case, str):
            values = (case,)
        else:
            values = tuple(case)
        return tuple(value.strip() for value in values if value and value.strip())

    def _filter_suite_by_cases(self, suite: unittest.TestSuite, cases: tuple[str, ...]) -> unittest.TestSuite:
        filtered = unittest.TestSuite()
        seen: set[str] = set()
        for test in self._iter_tests(suite):
            test_id = test.id()
            if test_id in seen:
                continue
            if any(case in test_id for case in cases):
                filtered.addTest(test)
                seen.add(test_id)
        if filtered.countTestCases() == 0:
            self.logger.warning("No test cases matched case selection: %s", ", ".join(cases))
        return filtered

    def _build_module_suite(
        self,
        tests_root: Path,
        selected_level: str,
        module: str,
        level_was_explicit: bool,
    ) -> unittest.TestSuite:
        module_value = module.strip()
        if not module_value:
            self.logger.warning("Module argument is empty")
            return unittest.TestSuite()

        module_path = self._resolve_module_path(tests_root, selected_level, module_value)
        if module_path:
            if module_path.is_file():
                self.logger.info("Running test module file: %s", module_path)
                return self._discover_suite(module_path.parent, pattern=module_path.name)
            if module_path.is_dir():
                self.logger.info("Running test module directory: %s", module_path)
                return self._discover_suite(module_path)

        start_dir = tests_root / selected_level if level_was_explicit else tests_root
        suite = self._discover_suite(start_dir)
        module_key = self._normalize_module_keyword(module_value)
        filtered = self._filter_suite(suite, module_key)
        if filtered.countTestCases() == 0:
            self.logger.warning(
                "No test cases matched module '%s'. Supported forms include: "
                "--module test_xxx.py, --module p0/test_xxx.py, --module tests/p0/test_xxx.py, "
                "or --module package.module_keyword",
                module,
            )
        return filtered

    def _discover_suite(self, start_dir: Path, pattern: str = "test_*.py") -> unittest.TestSuite:
        if not start_dir.exists():
            self.logger.warning("Test directory does not exist: %s", start_dir)
            return unittest.TestSuite()
        return unittest.defaultTestLoader.discover(
            str(start_dir.resolve()),
            pattern=pattern,
            top_level_dir=str(Path.cwd().resolve()),
        )

    def _filter_suite(self, suite: unittest.TestSuite, keyword: str) -> unittest.TestSuite:
        filtered = unittest.TestSuite()
        for test in self._iter_tests(suite):
            if keyword in test.id():
                filtered.addTest(test)
        return filtered

    def _filter_suite_by_business_module(self, suite: unittest.TestSuite, business_module: str) -> unittest.TestSuite:
        expected_module = normalize_case_module(business_module)
        filtered = unittest.TestSuite()
        if not expected_module:
            self.logger.warning(
                "Unsupported business module '%s'. Supported modules: %s",
                business_module,
                supported_case_modules_text(),
            )
            return filtered

        for test in self._iter_tests(suite):
            if get_test_case_module(test) == expected_module:
                filtered.addTest(test)

        if filtered.countTestCases() == 0:
            self.logger.warning(
                "No test cases matched business module '%s'. Supported modules: %s",
                business_module,
                supported_case_modules_text(),
            )
        else:
            self.logger.info(
                "Applied business module filter: %s, matched %s test case(s)",
                expected_module,
                filtered.countTestCases(),
            )
        return filtered

    def _iter_tests(self, suite: unittest.TestSuite):
        for item in suite:
            if isinstance(item, unittest.TestSuite):
                yield from self._iter_tests(item)
            else:
                yield item

    def _prioritize_suite(self, suite: unittest.TestSuite) -> unittest.TestSuite:
        tests = list(self._iter_tests(suite))
        if len(tests) <= 1:
            return suite

        def sort_key(test) -> tuple[int, str]:
            test_id = test.id()
            for index, module_name in enumerate(self.PRIORITY_TEST_MODULES):
                if test_id.startswith(module_name):
                    return index, test_id
            return len(self.PRIORITY_TEST_MODULES), test_id

        ordered = sorted(tests, key=sort_key)
        if ordered != tests:
            self.logger.info(
                "Applied test execution priority: %s",
                ", ".join(self.PRIORITY_TEST_MODULES),
            )
        return unittest.TestSuite(ordered)

    def _resolve_module_path(self, tests_root: Path, selected_level: str, module: str) -> Path | None:
        normalized = module.replace("\\", "/").strip("/")
        path_forms = [normalized]
        if "." in normalized and "/" not in normalized:
            path_forms.append(normalized.replace(".", "/"))

        candidates: list[Path] = []
        for path_form in path_forms:
            raw_path = Path(path_form)
            candidate_roots = [Path.cwd(), tests_root, tests_root / selected_level]
            for root in candidate_roots:
                candidates.append(root / raw_path)
                if raw_path.suffix != ".py":
                    candidates.append(root / f"{path_form}.py")

        tests_root_resolved = tests_root.resolve()
        for candidate in candidates:
            try:
                resolved = candidate.resolve()
            except OSError:
                continue
            if not self._is_inside(resolved, tests_root_resolved):
                continue
            if resolved.is_file() or resolved.is_dir():
                return resolved
        return None

    def _normalize_module_keyword(self, module: str) -> str:
        keyword = module.replace("\\", "/").strip()
        if keyword.endswith(".py"):
            keyword = keyword[:-3]
        if keyword.startswith("tests/"):
            keyword = keyword[len("tests/") :]
        return keyword.strip("/").replace("/", ".")

    def _is_inside(self, path: Path, root: Path) -> bool:
        try:
            path.relative_to(root)
        except ValueError:
            return False
        return True

    def _run_suite(self, suite: unittest.TestSuite, stream=None) -> RunResult:
        retry_times = self._retry_times()
        retry_interval_seconds = self._retry_interval_seconds()
        if retry_times > 0:
            return self._run_suite_with_retry(
                suite=suite,
                retry_times=retry_times,
                retry_interval_seconds=retry_interval_seconds,
                stream=stream,
            )

        runner = AutomationTextRunner(stream=stream or sys.stdout, verbosity=2)
        unittest_result = runner.run(suite)
        return unittest_result.run_result

    def _run_suite_with_retry(
        self,
        suite: unittest.TestSuite,
        retry_times: int,
        retry_interval_seconds: float,
        stream=None,
    ) -> RunResult:
        tests = list(self._iter_tests(suite))
        aggregate = RunResult(total=len(tests))
        max_attempts = retry_times + 1

        for test in tests:
            test_id = test.id()
            final_result: RunResult | None = None
            for attempt in range(1, max_attempts + 1):
                attempt_test = self._reload_test(test_id)
                attempt_result, attempt_output = self._run_single_test_attempt(attempt_test)
                final_result = attempt_result

                if attempt_result.success:
                    self._write_attempt_output(attempt_output, stream=stream)
                    if attempt > 1 and attempt_result.passed > 0:
                        aggregate.flaky += 1
                        self.logger.info(
                            "Test passed after retry: %s, attempt %s/%s",
                            test_id,
                            attempt,
                            max_attempts,
                        )
                    self._merge_final_test_result(aggregate, attempt_result)
                    break

                should_retry = attempt_result.errors > 0 and attempt_result.failed == 0
                if should_retry and attempt < max_attempts:
                    self.logger.warning(
                        "Test failed on attempt %s/%s: %s\n%s",
                        attempt,
                        max_attempts,
                        test_id,
                        attempt_result.failed_summary(),
                    )
                    if retry_interval_seconds > 0:
                        self.logger.info(
                            "Retrying %s after %.1f second(s)",
                            test_id,
                            retry_interval_seconds,
                        )
                        time.sleep(retry_interval_seconds)
                else:
                    self._write_attempt_output(attempt_output, stream=stream)
                    self._merge_final_test_result(aggregate, attempt_result)
                    break
            else:
                if final_result is not None:
                    self._merge_final_test_result(aggregate, final_result)

        self.logger.info(
            "Final test summary: total=%s passed=%s failed=%s errors=%s skipped=%s flaky=%s",
            aggregate.total,
            aggregate.passed,
            aggregate.failed,
            aggregate.errors,
            aggregate.skipped,
            aggregate.flaky,
        )
        return aggregate

    def _run_single_test_attempt(self, test: unittest.TestCase) -> tuple[RunResult, str]:
        output = io.StringIO()
        runner = AutomationTextRunner(stream=output, verbosity=2)
        unittest_result = runner.run(unittest.TestSuite([test]))
        return unittest_result.run_result, output.getvalue()

    def _write_attempt_output(self, output: str, stream=None) -> None:
        if output:
            target = stream or sys.stdout
            target.write(output)
            target.flush()

    def _reload_test(self, test_id: str) -> unittest.TestCase:
        suite = unittest.defaultTestLoader.loadTestsFromName(test_id)
        tests = list(self._iter_tests(suite))
        if len(tests) != 1:
            raise RuntimeError(f"Cannot reload exactly one test for retry: {test_id}")
        return tests[0]

    def _merge_final_test_result(self, aggregate: RunResult, result: RunResult) -> None:
        aggregate.passed += result.passed
        aggregate.failed += result.failed
        aggregate.errors += result.errors
        aggregate.skipped += result.skipped
        aggregate.failures.extend(result.failures)

    def _retry_times(self) -> int:
        value = self.config.get("run", {}).get("retry_times", 0)
        try:
            retry_times = int(value)
        except (TypeError, ValueError):
            self.logger.warning("Invalid run.retry_times value %r, fallback to 0", value)
            return 0
        return max(0, retry_times)

    def _retry_interval_seconds(self) -> float:
        value = self.config.get("run", {}).get("retry_interval_seconds", 0)
        try:
            retry_interval_seconds = float(value)
        except (TypeError, ValueError):
            self.logger.warning("Invalid run.retry_interval_seconds value %r, fallback to 0", value)
            return 0
        return max(0, retry_interval_seconds)
