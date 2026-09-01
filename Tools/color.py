"""
终端 ANSI 颜色码常量定义。

提供 Color 类，集中管理前景色、背景色、样式修饰与复位码，
供项目中所有需要彩色终端输出的模块复用。
用法示例：
    from Tools.color import Color
    print(f"{Color.RED}错误信息{Color.RESET}")
"""


class Color:
    """ANSI 终端颜色/样式常量集合，全部为类属性，直接 Color.XXX 访问。"""
    # ===== 标准前景色（亮色系列，保持原有习惯）=====
    BLACK    = "\033[30m"   # 黑色
    RED      = "\033[91m"   # 亮红
    GREEN    = "\033[92m"   # 亮绿
    YELLOW   = "\033[93m"   # 亮黄
    BLUE     = "\033[94m"   # 亮蓝
    MAGENTA  = "\033[95m"   # 亮紫（品红）
    CYAN     = "\033[96m"   # 亮青
    WHITE    = "\033[97m"   # 亮白
    # ===== 标准深色调（30-37 系列）=====
    DARK_BLACK   = "\033[30m"  # 深黑
    DARK_RED     = "\033[31m"  # 深红
    DARK_GREEN   = "\033[32m"  # 深绿
    DARK_YELLOW  = "\033[33m"  # 深黄
    DARK_BLUE    = "\033[34m"  # 深蓝
    DARK_MAGENTA = "\033[35m"  # 深紫
    DARK_CYAN    = "\033[36m"  # 深青
    DARK_WHITE   = "\033[37m"  # 深白（浅灰）
    # ===== 样式修饰 =====
    BOLD      = "\033[1m"   # 加粗
    DIM       = "\033[2m"   # 暗淡
    ITALIC    = "\033[3m"   # 斜体
    UNDERLINE = "\033[4m"   # 下划线
    BLINK     = "\033[5m"   # 闪烁（部分终端不支持）
    REVERSE   = "\033[7m"   # 反显（前景/背景互换）
    HIDDEN    = "\033[8m"   # 隐藏
    # ===== 背景色 =====
    BG_BLACK   = "\033[40m"  # 背景黑
    BG_RED     = "\033[41m"  # 背景红
    BG_GREEN   = "\033[42m"  # 背景绿
    BG_YELLOW  = "\033[43m"  # 背景黄
    BG_BLUE    = "\033[44m"  # 背景蓝
    BG_MAGENTA = "\033[45m"  # 背景紫
    BG_CYAN    = "\033[46m"  # 背景青
    BG_WHITE   = "\033[47m"  # 背景白
    # ===== 亮色背景（100-107 系列）=====
    BG_BRIGHT_BLACK   = "\033[100m"  # 亮背景黑
    BG_BRIGHT_RED     = "\033[101m"  # 亮背景红
    BG_BRIGHT_GREEN   = "\033[102m"  # 亮背景绿
    BG_BRIGHT_YELLOW  = "\033[103m"  # 亮背景黄
    BG_BRIGHT_BLUE    = "\033[104m"  # 亮背景蓝
    BG_BRIGHT_MAGENTA = "\033[105m"  # 亮背景紫
    BG_BRIGHT_CYAN    = "\033[106m"  # 亮背景青
    BG_BRIGHT_WHITE   = "\033[107m"  # 亮背景白
    # ===== 复位 =====
    RESET         = "\033[0m"   # 全部复位
    RESET_COLOR   = "\033[39m"  # 仅复位前景色
    RESET_BG      = "\033[49m"  # 仅复位背景色