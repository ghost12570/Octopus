# PAC (Proxy Auto-Config) 代理解析: 按目标 URL 动态决定走代理还是直连。
# 自包含模块, 供 web_fetch / bing_search / github_search 等独立网络栈复用。
#
# 企业内网(如 Bosch)用 PAC 脚本控制代理: 脚本是一个 JS 函数
# FindProxyForURL(url, host), 对每个 URL 返回
# "PROXY host:port; PROXY host2:port; DIRECT" 或 "DIRECT"。
#
# 本模块不跑 JS 引擎, 而是把 PAC 文本里的判断条件(shExpMatch/isInNet/
# isPlainHostName)提取成结构化规则, 用纯 Python 匹配。适用于 Bosch 等
# "条件以域名/IP glob 为主"的 PAC; 对含复杂 JS 逻辑的 PAC, 解析失败时
# 回退到固定主代理(宁可走代理也别断网)。
#
# 对外接口:
#     resolve_proxy(url)             -> "http://host:port" 或 None(直连)
#     get_urllib_proxy_handler(url)  -> urllib ProxyHandler 或 None
#     resolve_curlcffi_proxy(url)    -> 代理 URL 字符串 或 None
#     resolve_playwright_proxy(url)  -> {"server": "..."} 或 None

from __future__ import annotations

import ipaddress
import os
import re
import time
import urllib.request
from fnmatch import fnmatchcase
from typing import Optional
from urllib.parse import urlparse

import httpx

DEFAULT_PAC_URL = "http://rbins-ap.bosch.com/hk.pac"
_PAC_TTL = 1800
_PAC_FETCH_TIMEOUT = 8.0


class _PacCache:
    """PAC 脚本解析结果的进程内缓存。"""

    def __init__(self) -> None:
        self.loaded: bool = False
        self.timestamp: float = 0.0
        self.primary_proxy: str = ""
        self.secondary_proxy: str = ""
        # DIRECT 例外规则: 命中则直连(第一个 if 块, 含 isPlainHostName)
        self.direct_patterns: list[str] = []
        # DIRECT-then-PROXY 例外规则(第二个 if 块): 命中后仍优先直连
        self.direct_then_proxy_patterns: list[str] = []
        # DIRECT-then-PROXY 的 isInNet 网段: (network, mask) 列表
        self.direct_then_proxy_nets: list[tuple[str, str]] = []


_cache = _PacCache()
# 简易并发保护: 避免多协程首次加载时重复抓取 PAC
_load_lock: bool = False


def _now() -> float:
    """单调时钟(避免系统时间回拨影响 TTL 判断)。"""
    try:
        return time.monotonic()
    except AttributeError:  # pragma: no cover
        return time.time()


def _get_pac_url() -> str:
    """PAC 脚本 URL: 优先环境变量 PAC_URL, 回退默认 Bosch PAC。"""
    return os.environ.get("PAC_URL") or DEFAULT_PAC_URL


def set_pac_url(url: str) -> None:
    """显式设置 PAC 脚本 URL(供 settings 注入用), 同时刷新缓存。

    设置后会触发下次 resolve_proxy 重新加载 PAC。
    """
    if url:
        os.environ["PAC_URL"] = url
        _cache.loaded = False

def _sh_exp_match(host: str, pattern: str) -> bool:
    """JS shExpMatch 的 Python 实现: shell glob 匹配, 大小写不敏感。

    PAC 里 host 与 pattern 都是域名/IP, 用 fnmatch 即可;
    注意 JS 的 * 可跨任意字符(含点), fnmatch 的 * 同样如此, 行为一致。
    """
    return fnmatchcase(host.lower(), pattern.lower())


def _is_in_net(host: str, net: str, mask: str) -> bool:
    """JS isInNet 的 Python 实现: host 是否在 net/mask 网段内。

    host 若是域名则尝试解析为 IP(失败返回 False); net/mask 用 ipaddress 判断。
    """
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        # host 是域名, 无法直接判断网段; PAC 里 isInNet 多用于已确认是 IP 的场景
        return False
    try:
        network = ipaddress.ip_network(f"{net}/{mask}", strict=False)
    except ValueError:
        return False
    return addr in network


def _is_plain_host_name(host: str) -> bool:
    """JS isPlainHostName: host 不含点号(即短主机名)。"""
    return "." not in host


def _parse_pac(text: str) -> bool:
    """解析 PAC 脚本文本, 填充 _cache。返回是否解析成功。

    解析策略: 提取 Pri_Proxy/Sec_Proxy 变量, 以及两个 if 块的例外规则。
    Bosch PAC 结构:
        - 第一个 if(...isPlainHostName || shExpMatch...) { return "DIRECT"; }
        - 第二个 if(shExpMatch... || isInNet...) { ... return "DIRECT; PROXY..."; }
        - 默认 return "PROXY Pri; PROXY Sec; DIRECT"
    对其他 PAC, 只要含 var Xxx_Proxy="..." 和 FindProxyForURL, 也能提取出代理。
    """
    global _cache
    try:
        # 提取代理变量: var Pri_Proxy="host:port";  兼容双引号/单引号
        def _var(name: str) -> str:
            m = re.search(r'var\s+' + name + r'\s*=\s*["\']([^"\']+)["\']', text)
            return m.group(1) if m else ""

        primary = _var("Pri_Proxy") or _var("PROXY")
        secondary = _var("Sec_Proxy")
        if not primary:
            # 找不到显式变量, 尝试从 return 语句里抠 PROXY host:port
            m = re.search(r'return\s+"[^"]*PROXY\s+([\w.\-]+:\d+)', text)
            if not m:
                return False
            primary = m.group(1)
        _cache.primary_proxy = primary
        _cache.secondary_proxy = secondary

        # 定位 FindProxyForURL 函数体
        fn_start = text.find("FindProxyForURL")
        fn_body = text[fn_start:] if fn_start >= 0 else text

        # 第一个 if 块(DIRECT 例外): 从函数开始到第一个 return "DIRECT"
        direct_end = fn_body.find('return "DIRECT"')
        if direct_end < 0:
            direct_end = fn_body.find("return 'DIRECT'")
        first_block = fn_body[:direct_end] if direct_end >= 0 else ""
        # 提取该块的 shExpMatch 模式
        for m in re.finditer(r'shExpMatch\s*\(\s*host\s*,\s*"([^"]+)"\s*\)', first_block):
            _cache.direct_patterns.append(m.group(1))
        # isPlainHostName 不带参数模式, 单独标记(用特殊哨兵)
        if "isPlainHostName" in first_block:
            _cache.direct_patterns.append("__PLAIN_HOST__")

        # 第二个 if 块(DIRECT-then-PROXY): 介于第一个 return "DIRECT" 之后到默认 return 之前
        second_start = direct_end if direct_end >= 0 else 0
        last_proxy = fn_body.rfind("return")
        second_block = fn_body[second_start:last_proxy] if last_proxy > second_start else ""
        for m in re.finditer(r'shExpMatch\s*\(\s*host\s*,\s*"([^"]+)"\s*\)', second_block):
            _cache.direct_then_proxy_patterns.append(m.group(1))
        for m in re.finditer(r'isInNet\s*\(\s*host\s*,\s*"([^"]+)"\s*,\s*"([^"]+)"\s*\)', second_block):
            _cache.direct_then_proxy_nets.append((m.group(1), m.group(2)))

        _cache.loaded = True
        _cache.timestamp = _now()
        return True
    except Exception:
        return False

def _load_pac(force: bool = False) -> bool:
    """加载并解析 PAC 脚本(带 TTL 缓存)。force=True 强制重新抓取。

    抓取 PAC 本身走内网直连(不套代理), 失败返回 False。
    """
    global _cache, _load_lock
    if not force and _cache.loaded and (_now() - _cache.timestamp) < _PAC_TTL:
        return True
    # 简易并发保护: 首次加载时加锁, 避免重复抓取
    if _load_lock:
        # 其他协程正在加载, 等待其完成(轮询缓存状态)
        for _ in range(40):
            if _cache.loaded and (_now() - _cache.timestamp) < _PAC_TTL:
                return True
            time.sleep(0.1)
        return _cache.loaded
    _load_lock = True
    try:
        pac_url = _get_pac_url()
        # 抓 PAC 不走代理(PAC 服务器在内网)
        resp = httpx.get(pac_url, timeout=_PAC_FETCH_TIMEOUT, follow_redirects=True)
        if resp.status_code != 200 or not resp.text:
            return _cache.loaded
        ok = _parse_pac(resp.text)
        return ok
    except Exception:
        # 抓取/解析失败: 保留旧缓存(若有), 否则未加载
        return _cache.loaded
    finally:
        _load_lock = False


def _fallback_proxy() -> Optional[str]:
    """PAC 加载失败时的兜底: 返回固定主代理(保证宁可走代理也别断网)。

    若连兜底代理都未知(从未加载成功且无默认值), 返回 None。
    """
    if _cache.primary_proxy:
        return f"http://{_cache.primary_proxy}"
    # 完全未知代理: 返回 Bosch 默认主代理作为最后兜底
    return "http://rb-proxy-apac.bosch.com:8080"


def _host_matches_direct(host: str) -> bool:
    """判断 host 是否命中 DIRECT 例外规则(应直连)。"""
    host_l = host.lower()
    for pat in _cache.direct_patterns:
        if pat == "__PLAIN_HOST__":
            if _is_plain_host_name(host):
                return True
        elif _sh_exp_match(host_l, pat):
            return True
    return False


def _load_global_proxy_setting() -> Optional[str]:
    """从 config/setting.json 读取并解析全局代理 URL（当启用代理时）。"""
    from pathlib import Path
    import json
    setting_path = Path("config") / "setting.json"
    try:
        if setting_path.is_file():
            data = json.loads(setting_path.read_text(encoding="utf-8"))
            proxy_cfg = data.get("proxy", {})
            if proxy_cfg.get("enable"):
                return proxy_cfg.get("https_proxy") or proxy_cfg.get("http_proxy")
    except Exception:
        pass
    return None


def resolve_proxy(url: str) -> Optional[str]:
    """按 PAC 脚本解析目标 URL 应用的代理。

    返回 "http://host:port" 表示走该代理; 返回 None 表示直连。
    PAC 加载失败时回退到固定主代理(fallback, 不返回 None)。
    如果全局配置 setting.json 中启用了自定义代理（如 Px 代理 3128 端口），
    且 PAC 解析结果认为本域名需要代理（不为 None），则优先返回全局配置的代理，
    以便通过 Px 进行 NTLM 自动认证中继，防止 407 错误。
    """
    if not _load_pac():
        resolved = _fallback_proxy()
    else:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if not host:
            resolved = _fallback_proxy()
        # 第一个 if 块: 命中 DIRECT 例外 -> 直连
        elif _host_matches_direct(host):
            resolved = None
        else:
            # 第二个 if 块: 命中内网域名 + IP 段 -> 仍直连(Bosch PAC 返回 DIRECT; PROXY...)
            hit_internal = any(
                _sh_exp_match(host, p) for p in _cache.direct_then_proxy_patterns
            )
            if hit_internal:
                # 进一步判断是否在 isInNet 网段内; 命中则直连
                resolved = None
                for net, mask in _cache.direct_then_proxy_nets:
                    if _is_in_net(host, net, mask):
                        resolved = None
                        break
            else:
                # 默认: 走主代理
                resolved = f"http://{_cache.primary_proxy}" if _cache.primary_proxy else _fallback_proxy()

    # 如果需要代理（即 resolved 不为 None），且用户配置了全局 Px 代理，则将目标重定向至 Px 代理进行凭据中继
    if resolved is not None:
        global_proxy = _load_global_proxy_setting()
        if global_proxy:
            return global_proxy

    return resolved

def get_urllib_proxy_handler(url: str):
    """返回针对 url 的 urllib ProxyHandler; None 表示直连(不装代理)。

    供 web_fetch / github_search 等基于 urllib 的独立网络栈复用。
    """
    proxy = resolve_proxy(url)
    if not proxy:
        return None
    # urllib ProxyHandler 接受 {"http": "...", "https": "..."} 或单 URL
    return urllib.request.ProxyHandler({"http": proxy, "https": proxy})


def resolve_playwright_proxy(url: str) -> Optional[dict]:
    """返回 Playwright launch(proxy=...) 所需的代理参数; None 表示直连。

    Playwright 接受 {"server": "http://host:port"}。
    """
    proxy = resolve_proxy(url)
    if not proxy:
        return None
    return {"server": proxy}


def resolve_curlcffi_proxy(url: str) -> Optional[str]:
    """返回 curl_cffi / requests 风格的代理 URL; None 表示直连。

    curl_cffi 的 proxies 参数接受 {"http": url, "https": url} 或单字符串。
    这里返回单字符串, 供 bing_web_search 等使用。
    """
    return resolve_proxy(url)