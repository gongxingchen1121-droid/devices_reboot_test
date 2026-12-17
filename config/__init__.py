# config/__init__.py
#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""配置汇总入口；设备授权信息仅从执行机的 devices.py 读取。"""

from .prod import *  # noqa: F401,F403


def select_devices(local_devices, device_list, device_info):
    """将平台选择的 SN/设备信息与本机配置合并，不修改原始清单。"""
    if not isinstance(local_devices, list):
        raise ValueError("config/devices.py 中 DEVICES_CONFIG 必须是列表")
    if not isinstance(device_list, list) or any(
            not isinstance(sn, str) or not sn.strip() for sn in device_list):
        raise ValueError("DEVICE_LIST 必须是非空 SN 字符串组成的列表")
    if len(set(device_list)) != len(device_list):
        raise ValueError("DEVICE_LIST 包含重复 SN")

    if isinstance(device_info, dict):
        information = [device_info] if device_info else []
    elif isinstance(device_info, list):
        information = device_info
    else:
        raise ValueError("DEVICE_INFO 必须是设备信息字典或字典列表")

    by_sn = {}
    for index, device in enumerate(local_devices, 1):
        if not isinstance(device, dict) or not isinstance(device.get("sn"), str):
            raise ValueError(f"本机第 {index} 台设备必须包含字符串 sn")
        sn = device["sn"]
        if sn in by_sn:
            raise ValueError("本机设备配置包含重复 SN")
        by_sn[sn] = dict(device)

    info_sns = []
    for index, info in enumerate(information, 1):
        if not isinstance(info, dict) or not isinstance(info.get("sn"), str) or not info["sn"].strip():
            raise ValueError(f"DEVICE_INFO 第 {index} 项必须包含非空字符串 sn")
        sn = info["sn"]
        if sn in info_sns:
            raise ValueError("DEVICE_INFO 包含重复 SN")
        # 授权信息只从执行机本机配置取得，不接受平台覆盖。
        if "user_id" in info or "license_id" in info:
            raise ValueError("DEVICE_INFO 不接受授权字段；请将授权信息保存在本机 config/devices.py")
        by_sn[sn] = {**by_sn.get(sn, {}), **info}
        info_sns.append(sn)

    selected = device_list or info_sns or list(by_sn)
    if any(sn not in by_sn for sn in selected):
        raise ValueError("DEVICE_LIST 选中的设备未在 DEVICE_INFO 或本机 config/devices.py 中配置")
    return [by_sn[sn] for sn in selected]


try:
    from .devices import DEVICES_CONFIG as _LOCAL_DEVICES
except ModuleNotFoundError as exc:
    if exc.name != f"{__name__}.devices":
        raise
    _LOCAL_DEVICES = []

DEVICES_CONFIG = select_devices(_LOCAL_DEVICES, DEVICE_LIST, DEVICE_INFO)
DEVICE_SNS = [device["sn"] for device in DEVICES_CONFIG]
