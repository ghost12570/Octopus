"""轻量 .env 加载器: 在 main.py 启动时最早调用, 把 .env 的 KEY=VALUE 注入 os.environ。

不依赖 python-dotenv, 手动解析。仅设置进程环境变量, 不覆盖已存在的环境变量
(除非 .env 中显式声明; 默认让环境变量优先, 避免 .env 覆盖用户临时设的值)。

用法(在 main.py 顶部):
    from Common.env_loader import load_dotenv
    load_dotenv()
"""

from __future__ import annotations

import os
from pathlib import Path


def load_dotenv(env_path: str | Path | None = None, override: bool = False) -> dict[str, str]:
    """加载 .env 文件到 os.environ。

    参数:
        env_path: .env 文件路径; None 则查找 项目根/.env(本文件上溯两级)
        override: True 时 .env 的值覆盖已有环境变量; False 时已存在的环境变量优先
    返回:
        实际设置的变量字典(便于调试/日志)
    """
    if env_path is None:
        # Common/env_loader.py -> 项目根
        env_path = Path(__file__).resolve().parent.parent / ".env"
    env_path = Path(env_path)
    if not env_path.exists():
        return {}

    loaded: dict[str, str] = {}
    try:
        text = env_path.read_text(encoding="utf-8")
    except OSError:
        return {}

    for raw_line in text.splitlines():
        line = raw_line.strip()
        # 跳过空行与注释
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if not key:
            continue
        # 默认不覆盖已有环境变量
        if not override and os.environ.get(key):
            continue
        os.environ[key] = value
        loaded[key] = value

    return loaded


if __name__ == "__main__":
    # 直接运行时打印加载结果, 便于验证
    loaded = load_dotenv()
    for k, v in loaded.items():
        # 代理密码等敏感值不打印完整
        shown = v if "TOKEN" not in k and "KEY" not in k else (v[:6] + "..." if len(v) > 6 else "***")
        print(f"  {k}={shown}")
    print(f"loaded {len(loaded)} variables from .env")