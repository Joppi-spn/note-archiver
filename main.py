import sys
from pathlib import Path

import customtkinter as ctk

from infra.config_manager import ConfigManager
from ui.main_window import MainWindow


def application_dir() -> Path:
    """
    配置文件的落点目录：
    - 打包成 exe 后取可执行文件所在目录（用户配置文件就放在 exe 旁边，升级/重装程序不丢配置）；
    - 开发运行时取项目根目录。
    绝不能直接用 __file__，因为 onefile 模式下它指向临时解压目录 _MEIPASS。
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def set_app_user_model_id() -> None:
    """
    给进程设置独立 AppUserModelID，Windows 任务栏才会用程序自身图标，
    而不是沿用宿主解释器（开发时的 python.exe）的 Python 图标。
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("NoteArchiver.Desktop.1")
    except Exception:
        # 仅影响任务栏图标的分组与展示，失败不阻断启动
        pass


def main() -> None:
    set_app_user_model_id()
    ctk.set_appearance_mode("System")

    config_manager = ConfigManager(str(application_dir() / "config.json"))
    # 首次启动时自动生成默认配置文件，保证设置弹窗有可写入的落点
    config_manager.load()

    app = MainWindow(config_manager)
    app.mainloop()


if __name__ == "__main__":
    main()
