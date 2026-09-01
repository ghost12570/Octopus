"""
网页抓取工具

抓取指定 URL 的页面内容，转换为纯文本/markdown 后返回，供 LLM 直接阅读。
设计要点：
1. 仅用 Python 标准库（urllib + html.parser），不引入 requests/httpx/markdownify 等第三方依赖
2. 自动处理常见编码（优先 HTTP 响应头声明的编码，回退 UTF-8）
3. 对超长内容做截断保护，避免单页撑爆上下文窗口
4. 限制超时与响应体大小，防止挂死或被超大响应拖垮
"""

import urllib.request
import urllib.error
from html.parser import HTMLParser
from io import BytesIO

# 请求超时时间（秒）
WebFetchTimeout = 30
# 单页最大抓取字节数，超过即截断（防止下载超大文件/二进制）
WebFetchMaxBytes = 2 * 1024 * 1024  # 2 MB
# 返回给 LLM 的最大字符数（截断后的文本长度上限）
WebFetchMaxTextChars = 20000

# 默认 User-Agent，部分站点会拒绝无 UA 或默认 UA 的请求
DefaultUserAgent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Octopus/1.0"


class _HTMLToText(HTMLParser):
    """
    简易 HTML → 纯文本转换器。
    - 丢弃 script/style/head 等非正文内容
    - 块级标签（p/div/li/h1-6/br 等）后补换行，保留可读性
    - 其余标签仅取其文本内容
    """

    def __init__(self):
        super().__init__()
        self._pieces: list[str] = []  # 文本片段累积
        self._skip_depth = 0  # 当前处于需跳过的标签内的深度

    def handle_starttag(self, tag, attrs):
        # 进入需丢弃内容的标签，深度 +1
        if tag in {"script", "style", "head", "noscript", "svg"}:
            self._skip_depth += 1
        # 块级/换行标签前先补一个换行，保证段落分隔
        elif tag in {"p", "div", "li", "tr", "br", "h1", "h2", "h3", "h4", "h5", "h6"}:
            self._pieces.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style", "head", "noscript", "svg"}:
            if self._skip_depth > 0:
                self._skip_depth -= 1
        elif tag in {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6"}:
            self._pieces.append("\n")

    def handle_data(self, data):
        # 处于需跳过的标签内时不收集文本
        if self._skip_depth > 0:
            return
        self._pieces.append(data)

    def get_text(self) -> str:
        # 合并片段并压缩连续空白
        text = "".join(self._pieces)
        # 把连续空白（含多行空行）压成单个空格/至多两个换行
        lines = [ln.strip() for ln in text.splitlines()]
        text = "\n".join(ln for ln in lines if ln)
        return text


def web_fetch(url: str, prompt: str = "", use_proxy: bool = False) -> str:
    """
    抓取指定 URL 的网页内容并转为纯文本返回。

    参数:
        url:    要抓取的目标 URL，必须是 http/https 协议
        prompt: 可选，告诉工具这段内容将被用来回答什么问题（当前实现仅原样返回文本，
                便于上层 LLM 自行针对 prompt 提取信息；保留参数为未来扩展留接口）
        use_proxy: 是否按公司 PAC 代理访问外网（内网域名仍直连）。默认 False 直连。

    返回:
        成功返回抓取到的纯文本（已截断到 WebFetchMaxTextChars 字符以内）；
        失败返回 "错误: ..." 字符串。
    """
    # ---- 参数校验 ----
    if not isinstance(url, str) or not url.strip():
        return "错误: url 不能为空。"
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        return f"错误: url 必须是 http/https 协议，收到 {url!r}"

    # ---- 构造请求 ----
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": DefaultUserAgent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        },
    )

    # ---- 代理(use_proxy 时按 PAC 解析, 内网域名直连) ----
    opener = None
    if use_proxy:
        try:
            from Tools.proxy_util import get_urllib_proxy_handler
            handler = get_urllib_proxy_handler(url)
            if handler is not None:
                opener = urllib.request.build_opener(handler)
        except Exception:
            opener = None
    urlopen = opener.open if opener is not None else urllib.request.urlopen

    # ---- 发起请求并读取响应 ----
    try:
        with urlopen(req, timeout=WebFetchTimeout) as resp:
            # 读取响应体，按 WebFetchMaxBytes 上限截断
            raw = resp.read(WebFetchMaxBytes)
            # 自动解压 gzip / deflate 数据
            content_encoding = resp.headers.get("Content-Encoding", "").lower()
            if "gzip" in content_encoding or raw.startswith(b"\x1f\x8b"):
                import gzip
                try:
                    raw = gzip.decompress(raw)
                except Exception:
                    pass
            elif "deflate" in content_encoding:
                import zlib
                try:
                    raw = zlib.decompress(raw)
                except Exception:
                    pass
            # 解析编码：优先 HTTP 头，其次 meta，最后回退 UTF-8
            encoding = "utf-8"
            content_type = resp.headers.get("Content-Type", "")
            # Content-Type: text/html; charset=gbk
            if "charset=" in content_type:
                encoding = content_type.split("charset=", 1)[1].split(";")[0].strip()
            html_text = _decode_bytes(raw, encoding)
    except urllib.error.HTTPError as e:
        return f"错误: HTTP {e.code} {e.reason} - {url}"
    except urllib.error.URLError as e:
        return f"错误: URL 请求失败: {e.reason} - {url}"
    except TimeoutError:
        return f"错误: 请求超时（{WebFetchTimeout}s）- {url}"
    except Exception as e:
        return f"错误: 抓取失败: {e} - {url}"

    # ---- HTML 转纯文本 ----
    parser = _HTMLToText()
    try:
        parser.feed(html_text)
    except Exception as e:
        return f"错误: 解析 HTML 失败: {e}"
    text = parser.get_text()

    # ---- 截断保护 ----
    if len(text) > WebFetchMaxTextChars:
        text = text[:WebFetchMaxTextChars] + f"\n...(已截断，原文共 {len(text)} 字符)"

    return text


def _decode_bytes(raw: bytes, encoding: str) -> str:
    """
    按指定编码解码字节流；失败时依次尝试常见编码，最终回退 UTF-8 + errors=replace。
    """
    candidates = [encoding, "utf-8", "gbk", "gb18030", "latin-1"]
    seen = set()
    for enc in candidates:
        if not enc or enc in seen:
            continue
        seen.add(enc)
        try:
            return raw.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    # 全部失败：用 UTF-8 替换非法字节，保证不抛异常
    return raw.decode("utf-8", errors="replace")