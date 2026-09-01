"""LLM 上下文注入开关读写公共模块。

UI 进程与 Agent 进程分属不同 Python 解释器，注入开关需跨进程共享。
采用独立配置文件 config/injection_config.json 作为载体（不复用 config.json
模型大对象），由本模块统一负责读取与原子写回。Agent 在每次 LLM 请求前现读
开关，因此 UI 侧切换后下一次请求即时生效。任何异常均回退默认值，绝不抛出。
"""
from __future__ import annotations

import json
from pathlib import Path

from Common.debug_log import debug

# 配置文件路径：相对工作目录的 config/injection_config.json。
_CONFIG_PATH = Path("config") / "injection_config.json"

# 开关键名常量：供调用方单开关查询用，避免裸字符串散落各处。
KEY_CURRENT_TIME = "inject_current_time"        # 当前本地时间提醒开关
KEY_WORK_DIRECTORY = "inject_work_directory"    # 当前工作目录提醒开关
KEY_ENVIRONMENT = "inject_environment"          # 电脑环境信息提醒开关
KEY_GEOLOCATION = "inject_geolocation"          # 地理位置提醒开关（占位，采集逻辑待补）

# 默认注入配置：
# - 时间开：保持改造前行为（时间一直注入）。
# - 工作目录开：补到活动路径的请求级注入，激活位置提醒（此前仅死代码里有）。
# - 环境关：全新采集能力，由用户显式开启。
# - 地理关：仅占位开关，采集函数本次返回空串，不产出实际块。
DEFAULT_INJECTION_CONFIG = {
    KEY_CURRENT_TIME: True,
    KEY_WORK_DIRECTORY: True,
    KEY_ENVIRONMENT: False,
    KEY_GEOLOCATION: False,
}


def load_injection_config() -> dict:
    """整体加载注入开关配置，返回完整开关字典。

    文件不存在、不是合法 JSON、或字段缺失/类型非法时，一律回退
    DEFAULT_INJECTION_CONFIG，绝不抛异常（调用方按字典处理即可）。
    缺失键补默认值，非布尔值按默认值处理。
    """
    try:
        config = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError):
        return dict(DEFAULT_INJECTION_CONFIG)
    if not isinstance(config, dict):
        return dict(DEFAULT_INJECTION_CONFIG)
    # 逐键合并：仅认已知键且必须为布尔值，否则用默认值兜底。
    merged = dict(DEFAULT_INJECTION_CONFIG)
    for key in DEFAULT_INJECTION_CONFIG:
        val = config.get(key)
        if isinstance(val, bool):
            merged[key] = val
    return merged


def is_injection_enabled(key: str) -> bool:
    """查询单个注入开关是否开启。

    LLM_Com 每次请求按需调用。key 未知时回退 False。
    内部仍走 load_injection_config()（一次磁盘读），不增加额外 IO。
    """
    config = load_injection_config()
    return bool(config.get(key, DEFAULT_INJECTION_CONFIG.get(key, False)))


def save_injection_config(config: dict) -> bool:
    """原子写回注入开关配置。成功返回 True，失败返回 False。

    采用 .json.tmp -> replace 的原子替换（与权限模式/切换模型同写法），
    避免并发读到半截 JSON。仅保留已知键并强制转布尔，丢弃未知键，
    确保文件形状稳定。
    """
    # 白名单过滤：仅保留已知开关键，且必须为真布尔类型；非布尔值回退默认值，
    # 避免字符串 "false" 被 bool() 误判为 True 等隐式转换陷阱。
    if not isinstance(config, dict):
        debug("非法注入配置结构（非字典），拒绝写入", "warning")
        return False
    sanitized = {
        k: (config.get(k) if isinstance(config.get(k), bool) else DEFAULT_INJECTION_CONFIG[k])
        for k in DEFAULT_INJECTION_CONFIG
    }
    try:
        temporary_path = _CONFIG_PATH.with_suffix(".json.tmp")
        temporary_path.write_text(
            json.dumps(sanitized, ensure_ascii=False, indent=4) + "\n",
            encoding="utf-8",
        )
        temporary_path.replace(_CONFIG_PATH)
        return True
    except OSError as exc:
        debug(f"保存注入配置失败: {exc}", "error")
        return False