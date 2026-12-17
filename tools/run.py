#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""平台入口：python tools/run.py；任务参数统一读取 config/prod.py。"""

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
import json
import math
from pathlib import Path
import sys
import tempfile
import threading

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


def log(level, message):
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] [{level}] {message}", flush=True)


class _Tee:
    """控制台实时输出与 UTF-8 批次日志使用同一份文本。"""

    def __init__(self, console, logfile, lock):
        self.console, self.logfile, self.lock = console, logfile, lock

    def write(self, text):
        with self.lock:
            self.console.write(text)
            self.logfile.write(text)
            self.console.flush()
            self.logfile.flush()
        return len(text)

    def flush(self):
        with self.lock:
            self.console.flush()
            self.logfile.flush()


def validate_settings(cfg):
    """在启动工作线程前检查平台可覆盖参数。"""
    for name in ("CHECK_ONLY", "LOG_SERIAL_DATA", "AUTO_RECOVER"):
        if not isinstance(getattr(cfg, name), bool):
            raise ValueError(f"{name} 必须是 bool")
    for name, minimum in (("REBOOT_COUNT", 1), ("MAX_RETRY", 1),
                          ("MAX_TIMEOUT_REBOOT_PER_TEST", 0),
                          ("CONSECUTIVE_FAILURE_WARNING", 1)):
        value = getattr(cfg, name)
        if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
            raise ValueError(f"{name} 必须是 >= {minimum} 的整数")
    positive = ("MAX_BOOT_TIMEOUT_SECONDS", "SERIAL_READ_TIMEOUT", "SERIAL_WRITE_TIMEOUT")
    nonnegative = ("WAIT_AFTER_BOOT", "CMD_WAIT_SEC", "POST_COLLECT_SECONDS",
                   "POST_BOOT_IDLE_GAP", "SLOW_BOOT_THRESHOLD", "CHECK_INTERVAL", "RETRY_INTERVAL")
    for name in positive + nonnegative:
        value = getattr(cfg, name)
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or value < 0 or (name in positive and value == 0)):
            raise ValueError(f"{name} 必须是有限的{'正数' if name in positive else '非负数'}")
    if not isinstance(cfg.SUCCESS_KEYWORD, str) or not cfg.SUCCESS_KEYWORD.strip():
        raise ValueError("SUCCESS_KEYWORD 必须是非空字符串")
    if cfg.SUCCESS_KEYWORD2 is not None and (
            not isinstance(cfg.SUCCESS_KEYWORD2, str) or not cfg.SUCCESS_KEYWORD2.strip()):
        raise ValueError("SUCCESS_KEYWORD2 必须是非空字符串或 None")
    if not isinstance(cfg.STOP_RECORDING_COMMAND, str) or not cfg.STOP_RECORDING_COMMAND.strip():
        raise ValueError("STOP_RECORDING_COMMAND 必须是非空字符串")
    for name in ("RECORDING_OLD_PATH", "RECORDING_NEW_PATH"):
        value = getattr(cfg, name)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} 必须是非空路径模板")
        try:
            value.format(user_id="check", license_id="check", sn="check")
        except (KeyError, ValueError, IndexError) as exc:
            raise ValueError(f"{name} 的占位符只能使用 user_id、license_id、sn") from exc
    expected = (ROOT_DIR / "artifacts").resolve()
    if not Path(cfg.BASE_OUTPUT_DIR).resolve().is_relative_to(expected):
        raise ValueError("BASE_OUTPUT_DIR 必须位于项目 artifacts/ 内")


def run_task(batch_dir):
    import config
    from config import prod as cfg
    from utils import validate_devices_config

    log("INFO", "多设备重启测试平台入口启动")
    validate_settings(cfg)
    devices = config.DEVICES_CONFIG
    if devices:
        errors = validate_devices_config(devices)
        if errors:
            raise ValueError("；".join(errors))
    log("INFO", f"运行参数校验完成；选中设备数: {len(devices)}；每台计划 {cfg.REBOOT_COUNT} 轮")
    if cfg.CHECK_ONLY:
        log("INFO", "CHECK_ONLY=True：仅检查配置，未打开串口，未执行设备测试")
        if not devices:
            log("WARN", "尚未配置设备；实际测试前请准备本机 config/devices.py")
        return {"status": "CHECK_ONLY", "hardware_test_executed": False,
                "device_count": len(devices), "ready_for_hardware_test": bool(devices),
                "reasons": [], "results": []}, 0
    if not devices:
        raise ValueError("未选择有效设备；请配置本机 config/devices.py 和 DEVICE_LIST/DEVICE_INFO")
    log("INFO", "CHECK_ONLY=False：开始真机测试，无需 Enter 确认")
    from main import main
    result = main(interactive=False, output_dir=batch_dir)
    result["hardware_test_executed"] = True
    return result, (130 if result["status"] == "INTERRUPTED" else
                    0 if result["status"] == "PASSED" else 1)


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        artifacts_dir = ROOT_DIR / "artifacts"
        artifacts_dir.mkdir(exist_ok=True)
        batch_dir = Path(tempfile.mkdtemp(
            prefix=f"run_{datetime.now():%Y%m%d_%H%M%S}_", dir=artifacts_dir))
        with (batch_dir / "console.log").open("w", encoding="utf-8") as logfile:
            lock = threading.Lock()
            with redirect_stdout(_Tee(sys.stdout, logfile, lock)), \
                    redirect_stderr(_Tee(sys.stderr, logfile, lock)):
                log("INFO", f"本批次产物目录: {batch_dir}")
                try:
                    result, exit_code = run_task(batch_dir)
                except KeyboardInterrupt:
                    result = {"status": "INTERRUPTED", "reasons": ["用户中断任务"]}
                    exit_code = 130
                except Exception as exc:
                    result = {"status": "FAILED", "reasons": [f"{type(exc).__name__}: {exc}"]}
                    exit_code = 1
                result["exit_code"] = exit_code
                result["finished_at"] = datetime.now().isoformat()
                result["artifacts_dir"] = str(batch_dir)
                (batch_dir / "result.json").write_text(
                    json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
                for reason in result.get("reasons", []):
                    log("ERROR", reason)
                log("INFO" if exit_code == 0 else "ERROR",
                    f"任务结束: {result['status']}；退出码: {exit_code}；产物: {batch_dir}")
                return exit_code
    except Exception as exc:
        log("ERROR", f"无法保存任务产物: {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
