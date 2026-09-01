r"""从 LLMRouter 的 data/config.json 生成 Octopus 的 config/config.json。

为什么需要这个脚本
- Octopus 业务代码（LLM_Com / Display / UIStateMacinie / permission_mode 等）
  全部用 Path("config") / "config.json" 读模型配置，按 value.ModelID 识别模型条目，
  键名本身不参与业务逻辑，因此直接用真实模型名作为键，便于 /model 选择器阅读。
- LLMRouter 的 schema 是 endpoints 数组 + active_endpoint_id，与 Octopus 不同。
- Octopus 不持有真 api_key：所有 model 的 base_url 统一指向本地 LLMRouter 代理
  (http://127.0.0.1:8000/v1)，api_key 用占位符 "sk-router"（代理会自己挑真 key）。

键名规则：直接用 ModelID（真实模型名）；同名模型来自不同 provider 时，
用 "provider/ModelID" 区分（首个端点保留裸名）。model_select 指向
LLMRouter active_endpoint_id 对应的键。

用法（在 Octopus 项目根）：
    .venv\Scripts\python.exe Tools\build_config_from_router.py
    .venv\Scripts\python.exe Tools\build_config_from_router.py --router-config D:\other\config.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Octopus 项目根 = 本文件上溯两级（Tools/build_config_from_router.py -> Tools -> Octopus）
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_OUTPUT_PATH = _PROJECT_ROOT / "config" / "config.json"

# LLMRouter 本地代理地址（Start.bat 启动后监听 127.0.0.1:8000）
_DEFAULT_PROXY_BASE_URL = "http://127.0.0.1:8000/v1"
_DEFAULT_PROXY_KEY = "sk-router"

# Octopus 字段缺省值（业务侧会按需 fallback，但显式给值更稳）
_DEFAULT_CAPABILITIES = {
    "max_output_tokens": 8192,
    "context_tokens": 128000,
    "supports_vision": False,
    "supports_input_cache": False,
    "reasoning_effort": "auto",
}


def _to_octopus_model(endpoint: dict) -> dict:
    """把 LLMRouter 单个 endpoint 转成 Octopus 的模型节点。

    - ModelID 保留 LLMRouter 的 model 字段（路由 key）
    - base_url 全部指向本地代理，让 LLMRouter 注入真 key
    - api_key 用占位符，Octopus 业务代码不会打印
    """
    context_len = int(endpoint.get("context_len") or _DEFAULT_CAPABILITIES["context_tokens"])
    return {
        "ModelID": endpoint.get("model", ""),
        "provider": endpoint.get("provider", "unknown"),
        "base_url": _DEFAULT_PROXY_BASE_URL,
        "api_key": _DEFAULT_PROXY_KEY,
        "upstream_format": endpoint.get("upstream_format", "openai"),
        "capabilities": {
            "context_tokens": context_len,
            "max_output_tokens": min(
                _DEFAULT_CAPABILITIES["max_output_tokens"],
                context_len,
            ),
            "supports_vision": False,
            "supports_input_cache": bool(endpoint.get("supports_input_cache", False)),
            "reasoning_effort": endpoint.get("reasoning_effort", "auto"),
        },
    }


def build(router_config: dict) -> dict:
    """读取 LLMRouter 完整 config，生成 Octopus 风格 config。"""
    endpoints = router_config.get("endpoints") or []
    active_id = router_config.get("active_endpoint_id")

    # 只导出 enabled=true 的端点（disabled 的是用户在 LLMRouter UI 里关掉的）
    enabled = [ep for ep in endpoints if ep.get("enabled", True)]
    if not enabled:
        raise ValueError("LLMRouter config 里没有任何 enabled 的 endpoint")

    # 键名 = 真实模型名；同名（不同 provider）时用 "provider/ModelID" 区分，
    # 首个出现的端点保留裸名，后续重名加 provider 前缀。
    models: dict[str, dict] = {}
    keys_by_endpoint_id: dict[str, str] = {}
    seen: set[str] = set()
    for ep in enabled:
        model_id = str(ep.get("model") or "").strip()
        if not model_id:
            continue
        key = model_id if model_id not in seen else f"{ep.get('provider', 'unknown')}/{model_id}"
        # 极端情况：provider/ModelID 也重复，追加数字后缀保证键唯一
        if key in seen:
            suffix = 2
            while f"{key}#{suffix}" in seen:
                suffix += 1
            key = f"{key}#{suffix}"
        seen.add(key)
        models[key] = _to_octopus_model(ep)
        keys_by_endpoint_id[ep.get("id", "")] = key

    if not models:
        raise ValueError("LLMRouter config 里没有任何有效 model 字段的 endpoint")

    # model_select 指向 LLMRouter active_endpoint_id 对应的键；
    # 找不到时退到第一个键，保证 Octopus 启动时不报缺字段。
    selected = next(iter(models))
    if active_id and active_id in keys_by_endpoint_id:
        selected = keys_by_endpoint_id[active_id]

    # 顶层附加 Octopus 其他模块期望的字段（permission_mode / ui 等都给默认）
    return {
        "model_select": selected,
        "permission_mode": "auto",
        "ui": {
            "tool_result_max_lines": 10,
        },
        **models,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate Octopus config from LLMRouter config")
    parser.add_argument(
        "--router-config",
        default=r"E:\MyTools\LLMRouter\data\config.json",
        help="Path to LLMRouter data/config.json",
    )
    args = parser.parse_args()

    src = Path(args.router_config)
    if not src.is_file():
        print(f"[ERR] LLMRouter config not found: {src}", file=sys.stderr)
        return 1

    try:
        router = json.loads(src.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[ERR] failed to parse {src}: {exc}", file=sys.stderr)
        return 1

    out = build(router)

    _OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    _OUTPUT_PATH.write_text(
        json.dumps(out, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    # 统计时排除 model_select 等非模型键，与业务读取方口径一致
    model_count = len([k for k, v in out.items() if k != "model_select" and isinstance(v, dict)])
    print(f"[OK] wrote {_OUTPUT_PATH} (models={model_count}, model_select={out['model_select']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
