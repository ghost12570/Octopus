import subprocess
import threading
from Common.debug_log import debug

def _run_windows_notification(title: str, message: str) -> None:
    """在后台线程中利用 PowerShell WinForms 渲染一个 Apple 简约设计、圆角、半透明的精致 Toast 通知"""

    # 过滤掉标题首尾特殊符号
    title_clean = title.strip().lstrip("🐙").lstrip("🔔").lstrip("🎈").lstrip("🎉").lstrip("★").strip()
    title_escaped = title_clean.replace("'", "''").replace("\n", " ")
    message_escaped = message.replace("'", "''").replace("\n", " ")

    # 构建一个符合 Apple 简约设计美学、具有轻盈浅蓝紫色渐变与毛玻璃微反光的 Toast UI
    ps_script = f"""
    Add-Type -AssemblyName System.Windows.Forms;
    Add-Type -AssemblyName System.Drawing;

    # 1. 窗口创建与基础参数 (Apple 经典黄金比例 & 悬浮微圆角无边框设计)
    $form = New-Object System.Windows.Forms.Form;
    $form.Text = 'Octopus Toast';
    $form.Width = 340;
    $form.Height = 110;  # 增加到 110px，留出充分的纵向留白与排版美感
    $form.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::None;
    $form.ShowInTaskbar = $false;
    $form.TopMost = $true;
    $form.StartPosition = [System.Windows.Forms.FormStartPosition]::Manual;
    $form.Opacity = 0.94; # 完美半透明视感

    # 2. 定位 (贴合 Win11 右下角，留空保持离边界 20px)
    $screen = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea;
    $form.Left = $screen.Width - $form.Width - 20;
    $form.Top = $screen.Height - $form.Height - 20;

    # 3. 圆角实现 (Apple 柔和微弧度：圆角半径 12 像素)
    $gp = New-Object System.Drawing.Drawing2D.GraphicsPath;
    $r = 24; # 圆角直径
    $gp.AddArc(0, 0, $r, $r, 180, 90);
    $gp.AddArc(($form.Width - $r), 0, $r, $r, 270, 90);
    $gp.AddArc(($form.Width - $r), ($form.Height - $r), $r, $r, 0, 90);
    $gp.AddArc(0, ($form.Height - $r), $r, $r, 90, 90);
    $gp.CloseAllFigures();
    $form.Region = New-Object System.Drawing.Region($gp);

    # 4. 背景和外框容器 (将 Paint 绘图事件挂载到 Panel 或 Form 上)
    $borderPanel = New-Object System.Windows.Forms.Panel;
    $borderPanel.Dock = [System.Windows.Forms.DockStyle]::Fill;
    # 允许面板响应绘制事件以便无缝渲染渐变
    $borderPanel.add_Paint({{
        param($sender, $e)

        # 4a. 浅蓝紫色渐变：定义 Apple 经典清透亮丽色 (#B8C9F9 柔蓝色 渐变到 #E8D5FD 淡紫粉)
        $color1 = [System.Drawing.Color]::FromArgb(184, 201, 249);
        $color2 = [System.Drawing.Color]::FromArgb(232, 213, 253);

        # 使用 45 度对角线方向渲染线性渐变
        $rect = New-Object System.Drawing.Rectangle(0, 0, $form.Width, $form.Height);
        $brush = New-Object System.Drawing.Drawing2D.LinearGradientBrush($rect, $color1, $color2, 45.0);
        $e.Graphics.FillRectangle($brush, $rect);

        # 4b. 精美白灰色高雅内反光微边框 (Apple 磨砂质感立体反光细线)
        $pen = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(220, 255, 255, 255), 1.5);
        $e.Graphics.DrawPath($pen, $gp);
    }});
    $form.Controls.Add($borderPanel);

    # 5. 品牌指示点 (高辨识度：Apple 原生深色极简状态指示灯)
    $iconPanel = New-Object System.Windows.Forms.Panel;
    $iconPanel.Location = New-Object System.Drawing.Point(16, 20);
    $iconPanel.Size = New-Object System.Drawing.Point(8, 8);
    $iconPath = New-Object System.Drawing.Drawing2D.GraphicsPath;
    $iconPath.AddEllipse(0, 0, 8, 8);
    $iconPanel.Region = New-Object System.Drawing.Region($iconPath);
    # 在浅亮渐变色背景下，使用高贵稳重的暗红紫色或经典的亮橘指示点
    $iconPanel.BackColor = [System.Drawing.Color]::FromArgb(255, 110, 30); # 高对比亮橘指示点
    $borderPanel.Controls.Add($iconPanel);

    # 6. 固定品牌标题：'Octopus' (Segoe UI, Bold, 与左侧呼吸点完美搭配)
    $brandLabel = New-Object System.Windows.Forms.Label;
    $brandLabel.Text = 'Octopus';
    $brandLabel.Font = New-Object System.Drawing.Font('Segoe UI', 10, [System.Drawing.FontStyle]::Bold);
    # 在清透的浅蓝紫色渐变下，标题采用稳重高级的暗灰黑色，凸显层次
    $brandLabel.ForeColor = [System.Drawing.Color]::FromArgb(45, 45, 48);
    $brandLabel.Location = New-Object System.Drawing.Point(34, 15);
    $brandLabel.Size = New-Object System.Drawing.Point(290, 20);
    $brandLabel.BackColor = [System.Drawing.Color]::Transparent;
    $borderPanel.Controls.Add($brandLabel);

    # 7. 用户传入的 title 作为正文第一行渲染（Bold, 高亮粗体）
    $titleLabel = New-Object System.Windows.Forms.Label;
    $titleLabel.Text = '{title_escaped}';
    $titleLabel.Font = New-Object System.Drawing.Font('Segoe UI', 10, [System.Drawing.FontStyle]::Bold);
    $titleLabel.ForeColor = [System.Drawing.Color]::FromArgb(60, 60, 65); # 浓灰色，略浅于品牌，凸显段落级别
    $titleLabel.Location = New-Object System.Drawing.Point(34, 38);
    $titleLabel.Size = New-Object System.Drawing.Point(290, 20);
    $titleLabel.BackColor = [System.Drawing.Color]::Transparent;
    $borderPanel.Controls.Add($titleLabel);

    # 8. 用户传入的 message 作为详细内容渲染 (Segoe UI 确保中英文字形与原生 Emoji 100% 完美，绝对不乱码)
    $msgLabel = New-Object System.Windows.Forms.Label;
    $msgLabel.Text = '{message_escaped}';
    $msgLabel.Font = New-Object System.Drawing.Font('Segoe UI', 9.5);
    $msgLabel.ForeColor = [System.Drawing.Color]::FromArgb(85, 85, 90); # 深铅灰，保证易读性的同时兼顾雅致
    $msgLabel.Location = New-Object System.Drawing.Point(34, 58);
    $msgLabel.Size = New-Object System.Drawing.Point(290, 48); # 增大显示高度
    $msgLabel.BackColor = [System.Drawing.Color]::Transparent;
    $borderPanel.Controls.Add($msgLabel);

    # 9. 智能自动淡出销毁 (停留 10 秒)
    $timer = New-Object System.Windows.Forms.Timer;
    $timer.Interval = 10000;
    $timer.add_Tick({{
        $form.Close();
    }});
    $timer.Start();

    # 全局点击立即关闭响应 (点击任何控件或空白处均视为 Dismiss 关闭通知)
    $closeHandler = {{ $form.Close() }};
    $form.add_Click($closeHandler);
    $borderPanel.add_Click($closeHandler);
    $brandLabel.add_Click($closeHandler);
    $titleLabel.add_Click($closeHandler);
    $msgLabel.add_Click($closeHandler);
    $iconPanel.add_Click($closeHandler);

    $form.ShowDialog() | Out-Null;
    """

    try:
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = subprocess.SW_HIDE

        subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
            startupinfo=startupinfo,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True
        )
        debug("Apple Style Blue-Purple Gradient Toast 渲染完毕并优雅退出。")
    except Exception as e:
        debug(f"渲染 Apple 风格桌面通知失败: {e}", "warning")


def send_notification(title: str, message: str) -> str:
    """工具入口函数：向 Windows 系统发送 Apple 简约设计、圆角、半透明的精致桌面弹窗"""
    if not title or not message:
        return "Error: 标题(title)或内容(message)不能为空。"

    try:
        thread = threading.Thread(
            target=_run_windows_notification,
            args=(title, message),
            daemon=True
        )
        thread.start()
        return f"成功触发桌面弹窗通知，正在后台渲染：\n标题: {title}\n内容: {message}"
    except Exception as e:
        debug(f"启动通知线程失败: {e}", "error")
        return f"发送桌面通知失败: {e}"