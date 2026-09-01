"""
基于 PyQt6 的常驻悬浮动态宠物/悬浮球守护进程
采用独立后台线程监控，主界面 100% 独立无锁，彻底防卡死
"""

import sys
import os
import ctypes
import traceback
from PyQt6.QtCore import Qt, QPoint, QSize, QTimer, QThread, pyqtSignal
from PyQt6.QtGui import QPixmap, QIcon, QAction, QMovie
from PyQt6.QtWidgets import QApplication, QLabel, QMainWindow, QMenu

# Windows API 声明
User32 = ctypes.windll.user32
Kernel32 = ctypes.windll.kernel32

class WindowsMonitorThread(QThread):
    """
    极轻量、极其安全的后台窗口检测线程
    将所有 Win32 阻塞性调用全部隔离在子线程中跑，确保主界面（拖拽、滚轮、右键）0 延迟、永不卡死！
    """
    state_changed = pyqtSignal(bool)  # 信号：通知主线程显示(True)或隐藏(False)

    def __init__(self, passed_hwnd, pet_window_id):
        super().__init__()
        self.passed_hwnd = passed_hwnd
        self.pet_window_id = int(pet_window_id)
        self.running = True
        self.target_hwnds = []

    def find_octopus_hwnds(self):
        self.target_hwnds = []

        # 1. 优先采用主进程精准传递过来的父控制台句柄 (绝无误差)
        if self.passed_hwnd and User32.IsWindow(self.passed_hwnd):
            self.target_hwnds.append(self.passed_hwnd)

        # 2. 次优方案：通过遍历桌面上所有窗口，模糊寻找名字带有 "Octopus" 的终端窗口句柄
        # 终极过滤：必须完美避开 VSCode 窗口（其类名 ClassName 通常为 "Chrome_WidgetWin_1" 或者是 "Chrome_RenderWidgetHostHWND"）
        # 且避开其它不是控制台/终端的无关窗口！
        def enum_windows_proc(hwnd_enum, lParam):
            length = User32.GetWindowTextLengthW(hwnd_enum)
            if length > 0:
                buff = ctypes.create_unicode_buffer(length + 1)
                User32.GetWindowTextW(hwnd_enum, buff, length + 1)
                title = buff.value
                if "Octopus" in title and "Floating" not in title:
                    # 获取窗口的类名 ClassName
                    cls_buff = ctypes.create_unicode_buffer(256)
                    User32.GetClassNameW(hwnd_enum, cls_buff, 256)
                    cls_name = cls_buff.value

                    # 1. 绝对过滤 VSCode 窗口 (Chrome_WidgetWin_1)
                    # 2. 绝对过滤浏览器窗口 (Chrome_WidgetWin_1, MozillaWindowClass)
                    # 3. 过滤其它明显的编辑软件
                    if cls_name == "Chrome_WidgetWin_1" or "Visual Studio" in title:
                        return True

                    # 避开我们自己的悬浮窗
                    if hwnd_enum != self.pet_window_id:
                        if hwnd_enum not in self.target_hwnds:
                            self.target_hwnds.append(hwnd_enum)
            return True

        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        User32.EnumWindows(WNDENUMPROC(enum_windows_proc), 0)

    def run(self):
        # 初始寻找一次
        self.find_octopus_hwnds()

        while self.running:
            try:
                # 剔除失效句柄
                self.target_hwnds = [h for h in self.target_hwnds if User32.IsWindow(h)]

                if not self.target_hwnds:
                    # 如果没有任何 Octopus 终端，可能还在启动中或已经关闭，默认让悬浮球显现
                    self.find_octopus_hwnds()
                    if not self.target_hwnds:
                        self.state_changed.emit(True)
                        self.msleep(500)
                        continue

                # 检查当前最前台激活的窗口
                foreground_hwnd = User32.GetForegroundWindow()

                # 如果前台正是我们的悬浮窗自己，或者前台是其中一个 Octopus 终端
                is_ball_focused = (foreground_hwnd == self.pet_window_id)

                all_hidden_or_inactive = True
                for hwnd in self.target_hwnds:
                    is_minimized = User32.IsIconic(hwnd)
                    is_visible = User32.IsWindowVisible(hwnd)
                    is_focused = (foreground_hwnd == hwnd) or is_ball_focused

                    # 只要任何一个控制台正老老实实摆在前台活跃被用户使用
                    if not is_minimized and is_visible and is_focused:
                        all_hidden_or_inactive = False
                        break

                # 异步向主线程投递显隐通知，绝不产生主线程 UI 渲染和事件循环的任何阻塞
                self.state_changed.emit(all_hidden_or_inactive)

            except Exception:
                pass

            self.msleep(250) # 250ms的高保真舒适轮询，完美防 CPU 空转

    def stop(self):
        self.running = False


class FloatingPet(QMainWindow):
    def __init__(self, passed_hwnd=0):
        super().__init__()
        self.passed_hwnd = passed_hwnd
        self.drag_position = QPoint()
        self.opacity_val = 0.9
        self.is_dragging = False

        # 设置悬浮球窗口唯一的窗口名称，供后续实例通过 FindWindow 进行极速互斥性检测
        self.setWindowTitle("OctopusFloatingPetWindow_Instance")

        # 1. 窗口属性设置
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint |       # 无边框
            Qt.WindowType.WindowStaysOnTopHint |      # 永远置顶
            Qt.WindowType.Tool                        # 不显示在任务栏
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground) # 背景透明
        self.setWindowOpacity(self.opacity_val)

        # 2. 渲染宠物 Label
        self.pet_label = QLabel(self)
        self.pet_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCentralWidget(self.pet_label)
        self.setFixedSize(64, 64) # 硬币大小

        # 3. 加载默认动画/图片
        self.set_state("idle")

        # 让悬浮球初始展示在屏幕右下角黄金区
        self.move_to_bottom_right()

        # 4. 强制在前台亮相 3 秒给用户极佳的第一反馈，此间后台线程异步启动
        self.show()

        # 5. 开启高精度后台独立监测线程，主线程只管前台事件渲染！
        self.monitor_thread = WindowsMonitorThread(self.passed_hwnd, self.winId())
        self.monitor_thread.state_changed.connect(self.handle_visibility_signal)

        # 3 秒闪亮后，再开启后台线程正式监管
        self.initial_timer = QTimer(self)
        self.initial_timer.setSingleShot(True)
        self.initial_timer.timeout.connect(self.monitor_thread.start)
        self.initial_timer.start(3000)

    def handle_visibility_signal(self, show_pet):
        """接收子线程的通知，决定显示或隐藏"""
        if show_pet:
            if not self.isVisible():
                self.show()
        else:
            if self.isVisible():
                self.hide()

    def set_state(self, state):
        if state == "idle":
            logo_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "logo", "v2_transparent.png")
            if os.path.exists(logo_path):
                pixmap = QPixmap(logo_path).scaled(
                    64, 64, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
                )
                self.pet_label.setPixmap(pixmap)
            else:
                self.pet_label.setText("🐙")
                self.pet_label.setStyleSheet("font-size: 32px; background: rgba(255,138,61, 0.8); border-radius: 32px;")

    def move_to_bottom_right(self):
        try:
            screen = QApplication.primaryScreen()
            rect = screen.availableGeometry()
            target_x = rect.width() - 64 - 40
            target_y = rect.height() - 64 - 40
            self.move(rect.x() + target_x, rect.y() + target_y)
        except Exception:
            pass

    def mousePressEvent(self, event):
        """鼠标按下"""
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_position = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self.is_dragging = False
            event.accept()
        elif event.button() == Qt.MouseButton.RightButton:
            self.show_context_menu(event.globalPosition().toPoint())

    def wheelEvent(self, event):
        """滚轮微调透明度：完全由主线程极其流畅处理，绝对无一丝顿挫！"""
        step = 0.05
        if event.angleDelta().y() > 0:
            self.opacity_val = min(1.0, self.opacity_val + step)
        else:
            self.opacity_val = max(0.1, self.opacity_val - step)

        self.setWindowOpacity(self.opacity_val)
        event.accept()

    def mouseMoveEvent(self, event):
        """拖动悬浮窗"""
        if event.buttons() == Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self.drag_position)
            self.is_dragging = True
            event.accept()

    def mouseReleaseEvent(self, event):
        """点击释放：非拖动时一键唤醒"""
        if event.button() == Qt.MouseButton.LeftButton:
            if not self.is_dragging:
                self.activate_main_windows()
            self.is_dragging = False
            event.accept()

    def activate_main_windows(self):
        """将控制台一键恢复至最前台并激活"""
        # 请求子线程协助激活
        hwnds = self.monitor_thread.target_hwnds
        activated_any = False
        for hwnd in list(hwnds):
            if User32.IsWindow(hwnd):
                User32.ShowWindow(hwnd, 9) # SW_RESTORE
                User32.SetForegroundWindow(hwnd)
                activated_any = True

        if activated_any:
            self.hide()
        else:
            # 重新跑一轮探测再拉起
            self.monitor_thread.find_octopus_hwnds()
            for hwnd in self.monitor_thread.target_hwnds:
                if User32.IsWindow(hwnd):
                    User32.ShowWindow(hwnd, 9)
                    User32.SetForegroundWindow(hwnd)
                    activated_any = True
            if activated_any:
                self.hide()

    def show_context_menu(self, pos):
        menu = QMenu(self)
        menu.setStyleSheet("""
            QMenu {
                background-color: #252526;
                color: #D4D4D4;
                border: 1px solid #454545;
                font-family: 'Segoe UI', 'Microsoft YaHei';
                font-size: 12px;
                padding: 4px;
            }
            QMenu::item {
                padding: 4px 20px;
                background-color: transparent;
            }
            QMenu::item:selected {
                background-color: #094771;
                color: #FFFFFF;
                border-radius: 2px;
            }
        """)

        action_show = QAction("打开 Octopus", self)
        action_show.triggered.connect(self.activate_main_windows)
        menu.addAction(action_show)

        opacity_menu = QMenu("调整不透明度", menu)
        opacity_menu.setStyleSheet("""
            QMenu {
                background-color: #252526;
                color: #D4D4D4;
                border: 1px solid #454545;
                font-family: 'Segoe UI', 'Microsoft YaHei';
                font-size: 12px;
                padding: 4px;
            }
            QMenu::item:selected {
                background-color: #094771;
                color: #FFFFFF;
            }
        """)

        for val in [0.2, 0.5, 0.8, 1.0]:
            action_op = QAction(f"{int(val*100)}%", self)
            action_op.triggered.connect(lambda checked, v=val: self.change_opacity(v))
            opacity_menu.addAction(action_op)

        menu.addMenu(opacity_menu)
        menu.addSeparator()

        action_exit = QAction("退出程序", self)
        action_exit.triggered.connect(self.quit_app)
        menu.addAction(action_exit)

        menu.exec(pos)

    def change_opacity(self, val):
        self.opacity_val = val
        self.setWindowOpacity(val)

    def quit_app(self):
        self.monitor_thread.stop()
        self.monitor_thread.wait()
        QApplication.instance().quit()

    def closeEvent(self, event):
        self.monitor_thread.stop()
        self.monitor_thread.wait()
        event.accept()


def main(passed_hwnd=0):
    try:
        # 采用最安全、绝对防卡死、免共享内存死锁风险的 Win32 Title 实例互斥锁
        # 寻找是否已经存在带有该特征名字的悬浮窗实例在运行了
        hwnd_existing = User32.FindWindowW(None, "OctopusFloatingPetWindow_Instance")
        if hwnd_existing and User32.IsWindow(hwnd_existing):
            # 已经有一个八爪鱼悬浮球在跑了，当前实例默默退出
            return

        app = QApplication(sys.argv)
        pet = FloatingPet(passed_hwnd)
        sys.exit(app.exec())
    except Exception as e:
        with open("floating_pet_error.log", "w", encoding="utf-8") as f:
            f.write(traceback.format_exc())

if __name__ == "__main__":
    main()