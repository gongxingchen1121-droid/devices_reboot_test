"""平台入口回归测试；在隔离副本中运行，禁止访问真实设备配置和串口。"""

import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
DEVICE = {"name": "test-device", "sn": "TEST_SN", "port": "COM_TEST",
          "baudrate": 115200, "user_id": "PRIVATE_USER", "license_id": "PRIVATE_LICENSE"}

# 模拟串口协议，让原有停止录像、目录重命名、reboot、关键词监听和报表流程真实运行。
DRIVER = r'''
import _thread
import os
import runpy
import serial
import sys
import time
from unittest.mock import patch

scenario = sys.argv[1]
class FakeSerial:
    def __init__(self, *args, **kwargs):
        if scenario == "open_error":
            raise serial.SerialException("simulated port unavailable")
        if scenario == "forbid_serial":
            raise AssertionError("serial must not open during configuration check")
        self.is_open = True
        self.buffer = b""
        self.reboots = 0
        self.slow = args[0] == "COM_SLOW"
    @property
    def in_waiting(self):
        return len(self.buffer)
    def write(self, data):
        if data == b"reboot\n":
            self.reboots += 1
            if scenario == "write_error":
                raise serial.SerialTimeoutException("simulated write timeout")
            if scenario == "interrupt" and self.reboots == 2:
                _thread.interrupt_main()
            if scenario != "never_boot" and (scenario != "recovered" or self.reboots > 1):
                self.buffer = b"iot on" + b"line\nSECOND_READY\n"
        return len(data)
    def flush(self):
        pass
    def reset_input_buffer(self):
        self.buffer = b""
    def read(self, count):
        # 刻意跨包拆开关键词，覆盖增量解码与滑动窗口匹配。
        if self.slow:
            time.sleep(0.02)
        chunk, self.buffer = self.buffer[:4], self.buffer[4:]
        return chunk
    def close(self):
        self.is_open = False

with patch.object(serial, "Serial", FakeSerial):
    if scenario == "excel_error":
        import pandas as pd
        with patch.object(pd.DataFrame, "to_excel", side_effect=OSError("simulated disk failure")):
            runpy.run_path("tools/run.py", run_name="__main__")
    elif scenario == "html_error":
        from reports import html_report
        with patch.object(html_report, "_load_template", side_effect=OSError("simulated missing template")):
            runpy.run_path("tools/run.py", run_name="__main__")
    else:
        runpy.run_path("tools/run.py", run_name="__main__")
'''


class PlatformTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="reboot-platform-test-")
        self.root = Path(self.temp.name)
        for folder in ("config", "core", "reports", "utils", "templates"):
            shutil.copytree(ROOT / folder, self.root / folder,
                            ignore=shutil.ignore_patterns("devices.py", "__pycache__"))
        (self.root / "tools").mkdir()
        shutil.copy2(ROOT / "tools/run.py", self.root / "tools/run.py")
        shutil.copy2(ROOT / "main.py", self.root / "main.py")
        (self.root / "driver.py").write_text(DRIVER, encoding="utf-8")
        self.default_config = (self.root / "config/prod.py").read_text(encoding="utf-8")
        self.addCleanup(self.temp.cleanup)

    def configure(self, devices=None, **overrides):
        if devices is not None:
            (self.root / "config/devices.py").write_text(
                f"DEVICES_CONFIG = {devices!r}\n", encoding="utf-8")
        with (self.root / "config/prod.py").open("w", encoding="utf-8") as fp:
            fp.write(self.default_config)
            for key, value in overrides.items():
                literal = f"float({str(value)!r})" if isinstance(value, float) and not math.isfinite(value) else repr(value)
                fp.write(f"\n{key} = {literal}\n")

    def execute(self, scenario="forbid_serial", *, direct=False):
        previous = set((self.root / "artifacts").glob("run_*/result.json"))
        command = [sys.executable, "-B", str(self.root / "tools/run.py")] if direct else [
            sys.executable, "-B", "driver.py", scenario]
        completed = subprocess.run(command, cwd=self.root.parent if direct else self.root,
                                   capture_output=True, encoding="utf-8", errors="replace", timeout=30)
        reports = list(set((self.root / "artifacts").glob("run_*/result.json")) - previous)
        self.assertTrue(reports, completed.stdout + completed.stderr)
        self.assertEqual(len(reports), 1)
        self.last_batch = reports[-1].parent
        result = json.loads(reports[-1].read_text(encoding="utf-8"))
        self.assertEqual(completed.returncode, result["exit_code"], completed.stdout)
        self.assertTrue((self.last_batch / "console.log").is_file())
        self.assertFalse((self.root / "设备测试结果报告").exists())
        self.assertNotIn("PRIVATE_USER", completed.stdout)
        self.assertNotIn("PRIVATE_LICENSE", completed.stdout)
        return completed, result

    def hardware_config(self, **overrides):
        defaults = dict(CHECK_ONLY=False, REBOOT_COUNT=1, CMD_WAIT_SEC=0, WAIT_AFTER_BOOT=0,
                        MAX_BOOT_TIMEOUT_SECONDS=1, MAX_TIMEOUT_REBOOT_PER_TEST=1,
                        POST_COLLECT_SECONDS=0, RETRY_INTERVAL=0, CHECK_INTERVAL=0)
        defaults.update(overrides)
        self.configure([DEVICE], **defaults)

    def test_default_runs_without_local_devices_from_another_working_directory(self):
        _, result = self.execute(direct=True)
        self.assertEqual(result["status"], "CHECK_ONLY")
        self.assertFalse(result["hardware_test_executed"])
        self.assertFalse(result["ready_for_hardware_test"])

    def test_check_only_does_not_open_configured_port(self):
        self.configure([DEVICE])
        _, result = self.execute()
        self.assertEqual(result["device_count"], 1)
        self.assertEqual(result["status"], "CHECK_ONLY")
        self.assertFalse(list(self.last_batch.glob("**/*.xlsx")))

    def test_repeated_runs_keep_separate_artifacts(self):
        self.execute()
        self.execute()
        self.assertEqual(len(list((self.root / "artifacts").glob("run_*/result.json"))), 2)

    def test_selection_and_device_info_merge(self):
        other = {**DEVICE, "sn": "OTHER_SN", "port": "OTHER_PORT", "name": "other"}
        self.configure([DEVICE, other], DEVICE_LIST=["TEST_SN"], DEVICE_INFO={"sn": "TEST_SN", "model": "test"})
        _, result = self.execute()
        self.assertEqual(result["device_count"], 1)

    def test_device_info_list_selects_named_devices(self):
        other = {**DEVICE, "sn": "OTHER_SN", "port": "OTHER_PORT", "name": "other"}
        self.configure([DEVICE, other], DEVICE_INFO=[{"sn": "OTHER_SN"}])
        _, result = self.execute()
        self.assertEqual(result["device_count"], 1)

    def test_local_entry_keeps_enter_confirmation(self):
        self.configure([DEVICE])
        script = '''
from unittest.mock import patch
import serial
with patch.object(serial, "Serial") as opening:
    import main
    with patch("builtins.input", side_effect=KeyboardInterrupt) as prompt:
        result = main.main()
        assert result["status"] == "INTERRUPTED"
        assert prompt.call_count == 1
        opening.assert_not_called()
'''
        completed = subprocess.run([sys.executable, "-B", "-c", script], cwd=self.root,
                                   capture_output=True, encoding="utf-8", errors="replace", timeout=30)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)

    def test_multi_device_run_waits_for_all_devices(self):
        self.hardware_config()
        other = {**DEVICE, "sn": "OTHER_SN", "port": "COM_SLOW", "name": "other"}
        (self.root / "config/devices.py").write_text(
            f"DEVICES_CONFIG = {[DEVICE, other]!r}\n", encoding="utf-8")
        _, result = self.execute("pass")
        self.assertEqual(result["status"], "PASSED")
        self.assertEqual(len(result["results"]), 2)
        self.assertTrue(all(item["pass_count"] == 1 for item in result["results"]))
        self.assertEqual(len(list(self.last_batch.glob("**/*.xlsx"))), 2)

    def test_invalid_configurations_fail_before_serial_access(self):
        for overrides in ({"REBOOT_COUNT": 0}, {"SERIAL_WRITE_TIMEOUT": 0},
                          {"MAX_BOOT_TIMEOUT_SECONDS": float("inf")},
                          {"CHECK_ONLY": "False"}, {"DEVICE_LIST": "TEST_SN"},
                          {"DEVICE_LIST": ["MISSING"]},
                          {"DEVICE_LIST": ["TEST_SN", "TEST_SN"]},
                          {"SUCCESS_KEYWORD": ""}, {"DEVICE_INFO": {"sn": "TEST_SN", "license_id": "x"}}):
            with self.subTest(overrides=overrides):
                self.configure([DEVICE], **overrides)
                _, result = self.execute()
                self.assertEqual(result["status"], "FAILED")
                self.assertEqual(result["exit_code"], 1)
                self.assertIn(next(iter(overrides)), " ".join(result["reasons"]))

    def test_hardware_mode_requires_devices(self):
        self.configure(CHECK_ONLY=False)
        _, result = self.execute()
        self.assertEqual(result["exit_code"], 1)

    def test_pass_runs_original_flow_and_creates_all_reports(self):
        self.hardware_config(SUCCESS_KEYWORD2="SECOND_READY")
        _, result = self.execute("pass")
        self.assertEqual(result["status"], "PASSED")
        self.assertEqual(result["results"][0]["pass_count"], 1)
        self.assertTrue(list(self.last_batch.glob("**/*.xlsx")))
        self.assertTrue(list(self.last_batch.glob("*.html")))
        self.assertTrue(list(self.last_batch.glob("**/serial_log_*.txt")))
        self.assertTrue(list(self.last_batch.glob("**/summary_*.txt")))

    def test_recovered_timeout_remains_fail(self):
        # 读完模拟日志需要多个轮询；恢复窗口给足时间。
        self.hardware_config(MAX_BOOT_TIMEOUT_SECONDS=0.5)
        _, result = self.execute("recovered")
        self.assertEqual(result["exit_code"], 1)
        device = result["results"][0]
        self.assertEqual(device["pass_count"], 0)
        self.assertEqual(device["fail_count"], 1)
        self.assertEqual(device["timeout_reboot_count"], 1)
        self.assertIn("恢复", device["results"][0]["失败原因"])

    def test_no_keyword_exhausts_retry_limit(self):
        self.hardware_config(MAX_BOOT_TIMEOUT_SECONDS=0.05)
        _, result = self.execute("never_boot")
        self.assertEqual(result["results"][0]["fail_count"], 1)
        self.assertEqual(result["results"][0]["timeout_reboot_count"], 1)

    def test_open_error_fails_task_without_fabricating_rounds(self):
        self.hardware_config()
        _, result = self.execute("open_error")
        self.assertEqual(result["exit_code"], 1)
        self.assertEqual(result["results"][0]["total_executed"], 0)
        self.assertIn("串口打开失败", result["results"][0]["error"])

    def test_write_error_is_error_and_excluded_from_success_rate(self):
        self.hardware_config()
        _, result = self.execute("write_error")
        device = result["results"][0]
        self.assertEqual((device["pass_count"], device["fail_count"], device["error_count"]), (0, 0, 1))
        self.assertEqual(device["success_rate"], 0)
        self.assertEqual(result["exit_code"], 1)

    def test_excel_write_failure_fails_task(self):
        self.hardware_config()
        _, result = self.execute("excel_error")
        self.assertEqual(result["exit_code"], 1)
        self.assertIn("Excel", result["results"][0]["error"])

    def test_html_generation_failure_fails_task(self):
        self.hardware_config()
        _, result = self.execute("html_error")
        self.assertEqual(result["exit_code"], 1)
        self.assertTrue(any("HTML" in reason for reason in result["reasons"]))
        self.assertTrue(list(self.last_batch.glob("**/*.xlsx")))

    def test_duplicate_ports_and_unsafe_sn_are_rejected(self):
        for devices in ([DEVICE, {**DEVICE, "sn": "OTHER_SN", "name": "other"}],
                        [{**DEVICE, "sn": "../invalid"}]):
            with self.subTest(devices=devices):
                self.configure(devices)
                _, result = self.execute()
                self.assertEqual(result["status"], "FAILED")

    def test_interrupt_keeps_partial_reports(self):
        self.hardware_config(REBOOT_COUNT=3)
        _, result = self.execute("interrupt")
        self.assertEqual(result["status"], "INTERRUPTED")
        self.assertEqual(result["exit_code"], 130)
        device = result["results"][0]
        self.assertGreaterEqual(device["pass_count"], 1)
        self.assertLess(device["total_executed"], 3)
        self.assertTrue(list(self.last_batch.glob("*_已中断.html")))


if __name__ == "__main__":
    unittest.main()
