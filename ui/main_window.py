import queue
import sys
import threading
import time
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

from core.orchestrator import NoteOrchestrator, NoteResult, OrchestratorError
from core.vault_manager import VaultManager, VaultManagerError
from infra.config_manager import AppConfig, ConfigManager
from infra.deepseek_client import DeepSeekClient, DeepSeekClientError
from infra.image_helper import ImageHelper, ImageHelperError
from ui import (ACCENT_COLOR, ACCENT_HOVER_COLOR, COLOR_APPEND, COLOR_ERROR, COLOR_MUTED,
                COLOR_OK, COLOR_WARN, FONT_FAMILY, FONT_SIZE)
from ui.settings_dialog import SettingsDialog


class MainWindow(ctk.CTk):
    """表现层主窗口：只做界面状态与线程调度，所有业务判定都交给 Core / Infra 层"""

    LEFT_WIDTH = 440
    WINDOW_WIDTH = 960
    WINDOW_HEIGHT = 640
    # 折叠后窗口宽度 = 左右外边距 28 + 左栏右间距 7 + 左栏本体 440，保证左栏不被压缩也不被拉伸
    COLLAPSED_WIDTH = LEFT_WIDTH + 35

    def __init__(self, config_manager: ConfigManager):
        super().__init__()
        self.config_manager = config_manager
        self.config: AppConfig = config_manager.load()

        self.is_generating = False
        self.is_archiving = False
        self.is_sidebar_collapsed = False
        self.is_topmost = False
        self._expanded_geometry = None
        self._flash_job = None
        # 生成计时 / 取消：token 用于作废已取消任务的迟到结果
        self._generation_started = 0.0
        self._timer_job = None
        self._generation_token = 0
        self._cancel_event = threading.Event()
        # 上一篇归档路径，供「继续追加到上一篇」回填
        self._last_archived_path = None
        # 当前附带的原始截图（PIL.Image）与缩略图引用（必须持有，否则会被 GC 回收导致白块）
        self.current_image = None
        self._thumbnail_image = None
        self._icon_photo = None

        self.title("Note Archiver · 学习笔记归档助手")
        self.geometry(f"{self.WINDOW_WIDTH}x{self.WINDOW_HEIGHT}")
        self.minsize(760, 560)
        self._apply_window_icon()

        self._build_layout()
        self._refresh_connection_status()

        # 后台线程不直接碰 Tk：只把结果投进队列，由主线程定时取出并刷新界面
        self._task_queue: "queue.Queue[tuple]" = queue.Queue()
        self._poll_job = self.after(80, self._drain_task_queue)

    # ------------------------------------------------------------------
    # 界面搭建
    # ------------------------------------------------------------------
    def _apply_window_icon(self) -> None:
        """设置标题栏与任务栏图标：打包后从 PyInstaller 解压目录取，开发时从项目 assets 取"""
        candidate_dirs = []
        bundle_dir = getattr(sys, "_MEIPASS", None)
        if bundle_dir:
            candidate_dirs.append(Path(bundle_dir) / "assets")
        candidate_dirs.append(Path(__file__).resolve().parent.parent / "assets")

        for assets_dir in candidate_dirs:
            icon_path = assets_dir / "app_icon.ico"
            png_path = assets_dir / "app_icon.png"
            if not icon_path.is_file() and not png_path.is_file():
                continue

            if icon_path.is_file():
                try:
                    # 同时设置本窗口与默认图标，任务栏与后续弹窗才会一致
                    self.iconbitmap(str(icon_path))
                    self.iconbitmap(default=str(icon_path))
                except Exception:
                    pass

            if png_path.is_file():
                try:
                    from PIL import ImageTk
                    # iconphoto 才能真正更新 Windows 任务栏按钮图标
                    self._icon_photo = ImageTk.PhotoImage(file=str(png_path))
                    self.iconphoto(True, self._icon_photo)
                except Exception:
                    pass
            return

    def _build_layout(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        self._build_top_bar()

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew", padx=14, pady=(0, 14))
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, minsize=self.LEFT_WIDTH, weight=0)
        body.grid_columnconfigure(1, weight=1)
        self.body = body

        self._build_left_panel(body)
        self._build_right_panel(body)

    def _build_top_bar(self) -> None:
        top_bar = ctk.CTkFrame(self, height=44, corner_radius=0, fg_color="transparent")
        top_bar.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 6))
        top_bar.grid_columnconfigure(0, weight=1)

        self.connection_label = ctk.CTkLabel(top_bar, text="● 检查仓库配置中…",
                                             font=(FONT_FAMILY, FONT_SIZE), anchor="w")
        self.connection_label.grid(row=0, column=0, sticky="w")

        self.expand_button = ctk.CTkButton(
            top_bar, text="展开预览 ▶", width=96, height=32, fg_color="transparent", border_width=1,
            text_color=("#3A3F3C", "#E6EAE8"), hover_color=("#E8EFEB", "#2A312D"),
            font=(FONT_FAMILY, FONT_SIZE), command=self._expand_sidebar)
        self.expand_button.grid(row=0, column=1, sticky="e", padx=(0, 8))
        self.expand_button.grid_remove()

        self.topmost_button = ctk.CTkButton(
            top_bar, text="📌 置顶", width=84, height=32, fg_color="transparent", border_width=1,
            text_color=("#3A3F3C", "#E6EAE8"), hover_color=("#E8EFEB", "#2A312D"),
            font=(FONT_FAMILY, FONT_SIZE), command=self._toggle_topmost)
        self.topmost_button.grid(row=0, column=2, sticky="e", padx=(0, 8))

        self.settings_button = ctk.CTkButton(
            top_bar, text="⚙ 设置", width=84, height=32, fg_color="transparent", border_width=1,
            text_color=("#3A3F3C", "#E6EAE8"), hover_color=("#E8EFEB", "#2A312D"),
            font=(FONT_FAMILY, FONT_SIZE), command=self._open_settings)
        self.settings_button.grid(row=0, column=3, sticky="e")

    def _build_left_panel(self, parent) -> None:
        left = ctk.CTkFrame(parent, corner_radius=10)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        left.grid_rowconfigure(2, weight=1)
        left.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(left, text="碎片输入", font=(FONT_FAMILY, 15, "bold"), anchor="w").grid(
            row=0, column=0, sticky="w", padx=16, pady=(14, 6))

        ctk.CTkLabel(left, text="在此输入随手记文字、刷题思路或代码片段（Ctrl+Enter 快捷生成）",
                     font=(FONT_FAMILY, 12), text_color=COLOR_MUTED, anchor="w").grid(
            row=1, column=0, sticky="w", padx=16, pady=(0, 8))

        self.input_box = ctk.CTkTextbox(left, font=(FONT_FAMILY, FONT_SIZE), wrap="word",
                                        corner_radius=8)
        self.input_box.grid(row=2, column=0, sticky="nsew", padx=16, pady=(0, 10))
        # 智能粘贴：剪贴板有图则贴图并拦截默认文本粘贴，有文本则交回 Text 组件默认处理
        self.input_box.bind("<Control-v>", self._on_ctrl_v)
        # Ctrl+Enter 快捷生成；普通 Enter 仍保留为正常换行
        self.input_box.bind("<Control-Return>", self._on_ctrl_enter)

        toolbar = ctk.CTkFrame(left, fg_color="transparent")
        toolbar.grid(row=3, column=0, sticky="ew", padx=16, pady=(0, 8))
        self.paste_button = ctk.CTkButton(
            toolbar, text="📋 粘贴截图", width=96, height=30, fg_color="transparent", border_width=1,
            text_color=("#3A3F3C", "#E6EAE8"), hover_color=("#E8EFEB", "#2A312D"),
            font=(FONT_FAMILY, 12), command=self._paste_from_clipboard)
        self.paste_button.pack(side="left", padx=(0, 8))
        self.choose_button = ctk.CTkButton(
            toolbar, text="📁 选择图片", width=96, height=30, fg_color="transparent", border_width=1,
            text_color=("#3A3F3C", "#E6EAE8"), hover_color=("#E8EFEB", "#2A312D"),
            font=(FONT_FAMILY, 12), command=self._choose_image_file)
        self.choose_button.pack(side="left", padx=(0, 8))
        self.clear_button = ctk.CTkButton(
            toolbar, text="清空", width=60, height=30, fg_color="transparent", border_width=1,
            text_color=("#3A3F3C", "#E6EAE8"), hover_color=("#E8EFEB", "#2A312D"),
            font=(FONT_FAMILY, 12), command=self._clear_all)
        self.clear_button.pack(side="left")

        # 未附带图片时的占位提示
        self.image_hint_label = ctk.CTkLabel(
            left, text="暂无附带截图，可直接 Ctrl+V 粘贴",
            font=(FONT_FAMILY, 12), text_color=COLOR_MUTED, anchor="w")
        self.image_hint_label.grid(row=4, column=0, sticky="w", padx=16, pady=(0, 8))

        # 已附带图片时的缩略图预览卡片
        self.image_card = ctk.CTkFrame(left, corner_radius=8, fg_color=("#EDF5F0", "#232B27"))
        self.image_card.grid(row=5, column=0, sticky="ew", padx=16, pady=(0, 8))
        self.image_card.grid_columnconfigure(1, weight=1)

        self.thumbnail_label = ctk.CTkLabel(self.image_card, text="")
        self.thumbnail_label.grid(row=0, column=0, rowspan=2, padx=(8, 10), pady=8)

        self.image_info_label = ctk.CTkLabel(self.image_card, text="",
                                             font=(FONT_FAMILY, 12), anchor="w")
        self.image_info_label.grid(row=0, column=1, sticky="sw", pady=(8, 0))

        self.remove_image_button = ctk.CTkButton(
            self.image_card, text="× 移除", width=60, height=24, fg_color="transparent",
            text_color=COLOR_MUTED, hover_color=("#DDEAE2", "#2E3833"),
            font=(FONT_FAMILY, 11), command=self._remove_image)
        self.remove_image_button.grid(row=1, column=1, sticky="nw", pady=(0, 8))
        self.image_card.grid_remove()

        self.keep_image_var = ctk.BooleanVar(value=False)
        self.keep_image_checkbox = ctk.CTkCheckBox(
            left, text="同时保留原图至 assets/ 并嵌入笔记", variable=self.keep_image_var,
            font=(FONT_FAMILY, 12), checkbox_width=18, checkbox_height=18,
            fg_color=ACCENT_COLOR, hover_color=ACCENT_HOVER_COLOR, state="disabled")
        self.keep_image_checkbox.grid(row=6, column=0, sticky="w", padx=16, pady=(0, 10))

        self.generate_button = ctk.CTkButton(
            left, text="✨ 生成结构化笔记", height=42, fg_color=ACCENT_COLOR,
            hover_color=ACCENT_HOVER_COLOR, font=(FONT_FAMILY, 14, "bold"),
            command=self._on_generate_clicked)
        self.generate_button.grid(row=7, column=0, sticky="ew", padx=16, pady=(0, 16))

        self.cancel_button = ctk.CTkButton(
            left, text="✕ 取消本次生成", height=32, fg_color="transparent", border_width=1,
            text_color=("#3A3F3C", "#E6EAE8"), hover_color=("#E8EFEB", "#2A312D"),
            font=(FONT_FAMILY, 12), command=self._cancel_generation)
        self.cancel_button.grid(row=8, column=0, sticky="ew", padx=16, pady=(0, 16))
        self.cancel_button.grid_remove()

    def _build_right_panel(self, parent) -> None:
        right = ctk.CTkFrame(parent, corner_radius=10)
        right.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        right.grid_rowconfigure(5, weight=1)
        right.grid_columnconfigure(0, weight=1)
        self.right_panel = right

        header = ctk.CTkFrame(right, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=16, pady=(12, 6))
        header.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(header, text="归档与预览", font=(FONT_FAMILY, 15, "bold"), anchor="w").grid(
            row=0, column=0, sticky="w")

        self.collapse_button = ctk.CTkButton(
            header, text="◀ 折叠", width=76, height=28, fg_color="transparent",
            text_color=COLOR_MUTED, hover_color=("#E8EFEB", "#2A312D"),
            font=(FONT_FAMILY, 12), command=self._collapse_sidebar)
        self.collapse_button.grid(row=0, column=1, sticky="e")

        ctk.CTkLabel(right, text="归档路径（相对仓库根目录，可手动修改）",
                     font=(FONT_FAMILY, 12), text_color=COLOR_MUTED, anchor="w").grid(
            row=1, column=0, sticky="w", padx=16, pady=(0, 4))

        self.path_entry = ctk.CTkEntry(right, font=(FONT_FAMILY, FONT_SIZE), height=34,
                                       placeholder_text="例如 计算机学习/算法/链表/力扣206")
        self.path_entry.grid(row=2, column=0, sticky="ew", padx=16)
        # 监听路径输入变化，实时显示 🆕 新建 / ➕ 追加 / ⚠ 非法
        self.path_entry.bind("<KeyRelease>", self._on_path_key_release)

        status_row = ctk.CTkFrame(right, fg_color="transparent")
        status_row.grid(row=3, column=0, sticky="ew", padx=16, pady=(6, 10))
        status_row.grid_columnconfigure(0, weight=1)

        self.path_status_label = ctk.CTkLabel(status_row, text="生成后将自动推荐归档路径",
                                              font=(FONT_FAMILY, 12), text_color=COLOR_MUTED, anchor="w")
        self.path_status_label.grid(row=0, column=0, sticky="w")

        self.continue_button = ctk.CTkButton(
            status_row, text="↩ 继续追加到上一篇", width=132, height=24, fg_color="transparent",
            text_color=COLOR_APPEND, hover_color=("#E8EFEB", "#2A312D"),
            font=(FONT_FAMILY, 11), command=self._continue_last_note)
        self.continue_button.grid(row=0, column=1, sticky="e")
        self.continue_button.grid_remove()

        ctk.CTkLabel(right, text="结构化笔记预览与微调（Markdown 源码）",
                     font=(FONT_FAMILY, 12), text_color=COLOR_MUTED, anchor="w").grid(
            row=4, column=0, sticky="w", padx=16, pady=(0, 4))

        self.preview_box = ctk.CTkTextbox(right, font=(FONT_FAMILY, FONT_SIZE), wrap="word",
                                          corner_radius=8)
        self.preview_box.grid(row=5, column=0, sticky="nsew", padx=16, pady=(0, 10))

        self.archive_button = ctk.CTkButton(
            right, text="✅ 确认归档至 Obsidian", height=42, fg_color=ACCENT_COLOR,
            hover_color=ACCENT_HOVER_COLOR, font=(FONT_FAMILY, 14, "bold"),
            command=self._on_archive_clicked, state="disabled")
        self.archive_button.grid(row=6, column=0, sticky="ew", padx=16, pady=(0, 16))

    # ------------------------------------------------------------------
    # 状态与配置
    # ------------------------------------------------------------------
    def _refresh_connection_status(self, flash_text: str = "", flash_color: str = "") -> None:
        """顶部状态栏：优先展示临时提示，否则展示当前仓库连接状态"""
        if flash_text:
            # 折叠态空间只有 475px，统一简化为“✅ 已归档”，不再挤文件名
            text = "✅ 已归档" if self.is_sidebar_collapsed else flash_text
            self._set_connection_text(text, flash_color, ellipsize=True)
            if self._flash_job is not None:
                self.after_cancel(self._flash_job)
            self._flash_job = self.after(4000, self._refresh_connection_status)
            return

        self._flash_job = None
        is_valid, message = ConfigManager.validate(self.config)
        if is_valid:
            # 仓库路径必须完整可读，不参与省略号截断
            text = "● 已连接仓库" if self.is_sidebar_collapsed else f"● 已连接仓库: {self.config.vault_path}"
            self._set_connection_text(text, COLOR_OK, ellipsize=False)
        else:
            text = "● 未配置完成" if self.is_sidebar_collapsed else f"● 未配置完成：{message}"
            self._set_connection_text(text, COLOR_WARN, ellipsize=False)

    def _set_connection_text(self, text: str, color: str, ellipsize: bool = True) -> None:
        """写入状态栏文字：连接信息不截断，只有临时操作提示才按可用宽度加省略号"""
        self.connection_label.configure(text=text, text_color=color)
        if not ellipsize:
            return

        # 先按原文完成一次布局，拿到按钮真实位置后再判断是否需要截断
        try:
            self.update_idletasks()
            self.connection_label.configure(text=self._ellipsize(text))
        except Exception:
            pass

    def _available_status_width(self) -> int:
        """状态标签左边缘到第一个可见按钮之间的实际像素宽度"""
        candidates = [self.topmost_button, self.settings_button]
        if self.is_sidebar_collapsed:
            candidates.insert(0, self.expand_button)
        visible = [btn for btn in candidates if btn.winfo_ismapped()]
        if not visible:
            return max(80, self.winfo_width() - 60)
        left_edge = min(btn.winfo_x() for btn in visible)
        return max(80, left_edge - self.connection_label.winfo_x() - 12)

    def _ellipsize(self, text: str) -> str:
        try:
            from tkinter import font as tkfont
            font = tkfont.Font(family=FONT_FAMILY, size=FONT_SIZE)
            max_width = self._available_status_width()
            if font.measure(text) <= max_width:
                return text

            shortened = text
            while shortened and font.measure(shortened + "…") > max_width:
                shortened = shortened[:-1]
            return shortened.rstrip() + "…"
        except Exception:
            return text

    def _open_settings(self) -> None:
        SettingsDialog(self, self.config_manager, self.config, on_saved=self._on_config_saved)

    def _on_config_saved(self, config: AppConfig) -> None:
        self.config = config
        self._refresh_connection_status()
        self._set_path_status("配置已更新，可以开始生成笔记", COLOR_MUTED)

    # ------------------------------------------------------------------
    # 窗口形态：右栏折叠 / 窗口置顶
    # ------------------------------------------------------------------
    def _collapse_sidebar(self) -> None:
        """隐藏右栏并把窗口收窄为轻量侧边便签，收起后归档按钮随右栏一起不可见"""
        if self.is_sidebar_collapsed:
            return

        # 记录折叠前的完整几何信息（逻辑像素），展开时原样还原
        self._expanded_geometry = self.geometry()
        self.is_sidebar_collapsed = True

        self.right_panel.grid_remove()
        # 左栏始终固定宽度，绝不再改 weight，否则折叠时会被拉伸得比原来更宽
        self.body.grid_columnconfigure(0, minsize=self.LEFT_WIDTH, weight=0)
        self.expand_button.grid()

        _, logical_height = self._parse_geometry_size(self._expanded_geometry)
        self.minsize(self.COLLAPSED_WIDTH, 480)
        # 只改宽度、高度沿用折叠前的逻辑值；必须用逻辑值传给 CTk，传 winfo_height() 会二次放大
        self.geometry(f"{self.COLLAPSED_WIDTH}x{logical_height}")
        # 窄窗口放不下完整仓库路径，切换为短状态文案，避免文字压到右侧按钮
        if self._flash_job is None:
            self._refresh_connection_status()

    def _expand_sidebar(self) -> None:
        if not self.is_sidebar_collapsed:
            return

        self.is_sidebar_collapsed = False
        self.right_panel.grid()
        self.body.grid_columnconfigure(0, minsize=self.LEFT_WIDTH, weight=0)
        self.expand_button.grid_remove()
        self.minsize(760, 560)
        # 还原折叠前的尺寸，反复切换也不会累积漂移
        self.geometry(self._expanded_geometry or f"{self.WINDOW_WIDTH}x{self.WINDOW_HEIGHT}")
        if self._flash_job is None:
            self._refresh_connection_status()

    @staticmethod
    def _parse_geometry_size(geometry_string: str) -> "tuple[int, int]":
        """从 CTk 返回的 '960x640+76+76' 中取出逻辑宽高"""
        size_part = geometry_string.split("+")[0]
        width_text, height_text = size_part.split("x")
        return int(width_text), int(height_text)

    def _toggle_topmost(self) -> None:
        """置顶开关：调用 Windows 原生 -topmost 属性，激活时按钮高亮强调色"""
        self.is_topmost = not self.is_topmost
        self.attributes("-topmost", self.is_topmost)
        if self.is_topmost:
            self.topmost_button.configure(fg_color=ACCENT_COLOR, text_color="#FFFFFF",
                                          border_width=0, hover_color=ACCENT_HOVER_COLOR)
        else:
            self.topmost_button.configure(fg_color="transparent", border_width=1,
                                          text_color=("#3A3F3C", "#E6EAE8"),
                                          hover_color=("#E8EFEB", "#2A312D"))

    # ------------------------------------------------------------------
    # 主线程结果泵：所有跨线程结果都在这里回到界面
    # ------------------------------------------------------------------
    def _drain_task_queue(self) -> None:
        try:
            while True:
                kind, payload = self._task_queue.get_nowait()
                if kind == "generate_ok":
                    self._on_generate_succeeded(payload[0], payload[1], payload[2])
                elif kind == "generate_failed":
                    self._on_generate_failed(payload[0], payload[1])
                elif kind == "archive_ok":
                    self._on_archive_succeeded(payload[0], payload[1])
                elif kind == "archive_failed":
                    self._on_archive_failed(payload)
        except queue.Empty:
            pass
        finally:
            self._poll_job = self.after(80, self._drain_task_queue)

    # ------------------------------------------------------------------
    # 图片输入（剪贴板双格式兼容、文件选择、缩略图卡片）
    # ------------------------------------------------------------------
    def _on_ctrl_v(self, event=None):
        """智能粘贴：剪贴板有图就贴图并拦截默认粘贴，否则放行纯文本粘贴"""
        try:
            clipboard_image = ImageHelper.load_from_clipboard()
        except ImageHelperError as err:
            self._set_path_status(f"⚠ {err}", COLOR_ERROR)
            return None

        if clipboard_image is None:
            return None

        self._attach_image(clipboard_image, "剪贴板截图")
        return "break"

    def _on_ctrl_enter(self, event=None):
        """Ctrl+Enter 直接触发生成，并拦截默认换行行为"""
        self._on_generate_clicked()
        return "break"

    def _on_path_key_release(self, event=None):
        self._refresh_path_status()

    def _paste_from_clipboard(self) -> None:
        try:
            clipboard_image = ImageHelper.load_from_clipboard()
        except ImageHelperError as err:
            messagebox.showwarning("粘贴截图", str(err), parent=self)
            return

        if clipboard_image is None:
            self._set_path_status("剪贴板中未检测到图片，不打断当前编辑", COLOR_WARN)
            return

        self._attach_image(clipboard_image, "剪贴板截图")

    def _choose_image_file(self) -> None:
        file_path = filedialog.askopenfilename(
            parent=self, title="选择图片",
            filetypes=[("图片文件", "*.png *.jpg *.jpeg *.webp *.bmp"), ("所有文件", "*.*")])
        if not file_path:
            return

        try:
            image = ImageHelper.load_from_file(file_path)
        except ImageHelperError as err:
            messagebox.showwarning("选择图片", str(err), parent=self)
            return

        self._attach_image(image, Path(file_path).name)

    def _attach_image(self, image, source: str) -> None:
        self.current_image = image
        thumbnail = ImageHelper.make_thumbnail(image)
        # CTkImage 必须被实例属性引用住，否则 Tk 会因对象回收显示空白
        self._thumbnail_image = ctk.CTkImage(light_image=thumbnail, dark_image=thumbnail,
                                             size=(thumbnail.width, thumbnail.height))
        self.thumbnail_label.configure(image=self._thumbnail_image, text="")
        self.image_info_label.configure(text=f"{image.width}×{image.height} · {source}")

        self.image_hint_label.grid_remove()
        self.image_card.grid()
        self.keep_image_checkbox.configure(state="normal")
        self.keep_image_var.set(True)

    def _remove_image(self) -> None:
        self.current_image = None
        self._thumbnail_image = None
        self.image_card.grid_remove()
        self.image_hint_label.grid()
        self.keep_image_var.set(False)
        self.keep_image_checkbox.configure(state="disabled")

    # ------------------------------------------------------------------
    # 生成流程（网络请求全部在后台线程）
    # ------------------------------------------------------------------
    def _on_generate_clicked(self) -> None:
        if self.is_generating:
            return

        user_text = self.input_box.get("1.0", "end").strip()
        if not user_text and self.current_image is None:
            messagebox.showinfo("提示", "请先输入碎片文字或粘贴一张学习截图。", parent=self)
            return

        is_valid, message = ConfigManager.validate(self.config)
        if not is_valid:
            messagebox.showwarning("配置未完成", f"{message}\n请先在右上角「⚙ 设置」中完成配置。",
                                   parent=self)
            return

        image = self.current_image
        keep_image = bool(self.keep_image_var.get()) and image is not None

        self.is_generating = True
        # 每次生成分配一个 token，取消后迟到的结果会被 token 校验丢弃
        self._generation_token += 1
        token = self._generation_token
        self._cancel_event.clear()
        self._generation_started = time.time()
        self._set_generating_state(True)
        threading.Thread(target=self._generate_worker, args=(token, user_text, image, keep_image),
                         daemon=True).start()

    def _generate_worker(self, token: int, user_text: str, image, keep_image: bool) -> None:
        """后台线程：只做纯计算、网络请求与图片编码，绝不直接操作任何 Tk 控件"""
        try:
            image_urls = [ImageHelper.to_data_url(image)] if image is not None else []
            client = DeepSeekClient(api_key=self.config.api_key,
                                    base_url=self.config.base_url,
                                    model_name=self.config.model_name)
            vault = VaultManager(self.config.vault_path, self.config.assets_dir)
            result = NoteOrchestrator(client, vault).generate(user_text, image_urls)

            warning = ""
            if keep_image and image is not None:
                # 先落盘原图再拼双链，保证预览里看到的图片路径真实存在
                try:
                    file_name = vault.save_image(image, Path(result.recommended_path).stem)
                    result.markdown_content = (result.markdown_content.rstrip()
                                               + f"\n\n{vault.build_embed(file_name)}\n")
                except VaultManagerError as err:
                    warning = f"原图保存失败，笔记正文已生成但未嵌入图片：{err}"
        except (DeepSeekClientError, OrchestratorError, VaultManagerError) as err:
            self._task_queue.put(("generate_failed", (token, str(err))))
            return
        except Exception as err:
            self._task_queue.put(("generate_failed", (token, f"生成过程中发生未知错误：{err}")))
            return

        # 用户已取消：结果直接丢弃，不写入任何界面控件
        if token != self._generation_token:
            return
        self._task_queue.put(("generate_ok", (token, result, warning)))

    def _on_generate_failed(self, token: int, message: str) -> None:
        if token != self._generation_token:
            return
        self.is_generating = False
        self._set_generating_state(False)
        # 失败时左侧原文、截图与右侧已有内容全部保留，用户可直接重试
        messagebox.showerror("生成失败", message, parent=self)

    def _on_generate_succeeded(self, token: int, result: NoteResult, warning: str = "") -> None:
        if token != self._generation_token:
            return
        self.is_generating = False
        self._set_generating_state(False)

        # 生成完成后若右栏处于折叠状态，自动展开以便查看结果
        self._expand_sidebar()

        self.path_entry.delete(0, "end")
        self.path_entry.insert(0, result.recommended_path)
        self.preview_box.delete("1.0", "end")
        self.preview_box.insert("1.0", result.markdown_content)

        self.archive_button.configure(state="normal")

        # 本地相似度兜底：模型仍推荐了新路径、但仓库里已存在同主题笔记时，交给用户决定
        if result.similar_note:
            use_existing = messagebox.askyesno(
                "可能已有同主题笔记",
                f"检测到仓库里已有相近笔记：\n{result.similar_note}\n\n"
                f"是否改为追加到这篇？\n"
                f"选择「否」将按推荐路径新建：{result.recommended_path}",
                parent=self)
            if use_existing:
                self.path_entry.delete(0, "end")
                self.path_entry.insert(0, result.similar_note)

        self._refresh_path_status()

        if warning:
            messagebox.showwarning("部分完成", warning, parent=self)

    def _set_generating_state(self, generating: bool) -> None:
        if generating:
            self.generate_button.configure(text="⏳ 正在整理中… 0s", state="disabled")
            self.archive_button.configure(state="disabled")
            self.clear_button.configure(state="disabled")
            self.paste_button.configure(state="disabled")
            self.choose_button.configure(state="disabled")
            self.remove_image_button.configure(state="disabled")
            self.keep_image_checkbox.configure(state="disabled")
            self.input_box.configure(state="disabled")
            # 生成期间露出取消入口，并让按钮与取消按钮之间的间距收紧
            self.cancel_button.grid()
            self.generate_button.grid_configure(pady=(0, 8))
            self._tick_generation_timer()
        else:
            self._stop_timer()
            self.cancel_button.grid_remove()
            self.generate_button.grid_configure(pady=(0, 16))
            self.generate_button.configure(text="✨ 生成结构化笔记", state="normal")
            self.input_box.configure(state="normal")
            self.clear_button.configure(state="normal")
            self.paste_button.configure(state="normal")
            self.choose_button.configure(state="normal")
            self.remove_image_button.configure(state="normal")
            self.keep_image_checkbox.configure(state="normal" if self.current_image is not None
                                               else "disabled")
            self.archive_button.configure(state="normal" if self.preview_box.get("1.0", "end").strip()
                                          else "disabled")

    def _tick_generation_timer(self) -> None:
        """每 0.5s 刷新一次按钮上的已等待秒数，让长时间请求可见"""
        if not self.is_generating:
            self._timer_job = None
            return
        elapsed = int(time.time() - self._generation_started)
        self.generate_button.configure(text=f"⏳ 正在整理中… {elapsed}s")
        self._timer_job = self.after(500, self._tick_generation_timer)

    def _stop_timer(self) -> None:
        if self._timer_job is not None:
            try:
                self.after_cancel(self._timer_job)
            except Exception:
                pass
            self._timer_job = None

    def _cancel_generation(self) -> None:
        """取消只作废本次结果并立即恢复界面，已发出的网络请求由客户端超时自然结束"""
        if not self.is_generating:
            return
        self._cancel_event.set()
        # token 前进一位，后台线程稍后返回的结果会被 _on_generate_* 丢弃
        self._generation_token += 1
        self.is_generating = False
        self._set_generating_state(False)
        self._set_path_status("已取消本次生成，输入内容已保留", COLOR_MUTED)

    # ------------------------------------------------------------------
    # 归档流程（写盘同样放后台线程，局域网/同步盘不会冻结界面）
    # ------------------------------------------------------------------
    def _on_archive_clicked(self) -> None:
        if self.is_archiving:
            return

        relative_path = self.path_entry.get().strip()
        content = self.preview_box.get("1.0", "end").strip()
        if not relative_path:
            messagebox.showwarning("路径为空", "归档路径不能为空，请填写或点击生成自动推荐。", parent=self)
            return
        if not content:
            messagebox.showwarning("内容为空", "笔记正文为空，无法归档。", parent=self)
            return

        is_valid, message = ConfigManager.validate(self.config)
        if not is_valid:
            messagebox.showwarning("配置未完成", f"{message}\n请先在右上角「⚙ 设置」中完成配置。",
                                   parent=self)
            return

        self.is_archiving = True
        self.archive_button.configure(text="⏳ 正在归档…", state="disabled")
        threading.Thread(target=self._archive_worker, args=(relative_path, content), daemon=True).start()

    def _archive_worker(self, relative_path: str, content: str) -> None:
        try:
            vault = VaultManager(self.config.vault_path, self.config.assets_dir)
            saved_path, mode = vault.save_markdown_note(relative_path, content)
        except VaultManagerError as err:
            self._task_queue.put(("archive_failed", str(err)))
            return
        except Exception as err:
            self._task_queue.put(("archive_failed", f"归档过程中发生未知错误：{err}"))
            return

        self._task_queue.put(("archive_ok", (saved_path.name, mode)))

    def _on_archive_failed(self, message: str) -> None:
        self.is_archiving = False
        self.archive_button.configure(text="✅ 确认归档至 Obsidian", state="normal")
        # 写盘失败时保留右侧预览与路径，用户改完可再次点击归档
        messagebox.showerror("归档失败", message, parent=self)

    def _on_archive_succeeded(self, file_name: str, mode: str) -> None:
        self.is_archiving = False
        self.archive_button.configure(text="✅ 确认归档至 Obsidian", state="normal")

        action = "已追加至" if mode == "appended" else "已新建"
        self._refresh_connection_status(f"✅ {action} {file_name}", COLOR_OK)

        # 保留路径并记住上一篇，便于连续往同一篇里追加
        archived_path = self.path_entry.get().strip()
        if archived_path:
            self._last_archived_path = archived_path
            self.continue_button.grid()

        self.input_box.delete("1.0", "end")
        self.preview_box.delete("1.0", "end")
        self.archive_button.configure(state="disabled")
        self._remove_image()
        self._refresh_path_status()

    def _continue_last_note(self) -> None:
        """把上一篇归档路径回填到输入框，下一次归档将直接追加进同一篇笔记"""
        if not self._last_archived_path:
            return
        self.path_entry.delete(0, "end")
        self.path_entry.insert(0, self._last_archived_path)
        self._refresh_path_status()

    # ------------------------------------------------------------------
    # 路径状态提示
    # ------------------------------------------------------------------
    def _refresh_path_status(self) -> None:
        """复用 VaultManager 的预判能力，界面只负责把结果显示成颜色标签"""
        relative_path = self.path_entry.get().strip()
        if not relative_path:
            self._set_path_status("请填写归档路径", COLOR_MUTED)
            return

        try:
            vault = VaultManager(self.config.vault_path, self.config.assets_dir)
        except Exception as err:
            self._set_path_status(f"⚠ 仓库路径不可用：{err}", COLOR_ERROR)
            return

        is_legal, message = vault.check_note_exists(relative_path)
        self._set_path_status(message, COLOR_APPEND if is_legal and message.startswith("➕")
                              else (COLOR_OK if is_legal else COLOR_ERROR))

    def _set_path_status(self, text: str, color: str) -> None:
        self.path_status_label.configure(text=text, text_color=color)

    def _clear_all(self) -> None:
        self.input_box.delete("1.0", "end")
        self.preview_box.delete("1.0", "end")
        self.path_entry.delete(0, "end")
        self._last_archived_path = None
        self.continue_button.grid_remove()
        self.archive_button.configure(state="disabled")
        self._remove_image()
        self._set_path_status("生成后将自动推荐归档路径", COLOR_MUTED)

    def destroy(self) -> None:
        # 先停掉结果泵与计时器，避免窗口销毁后 after 回调继续触发 TclError
        self._stop_timer()
        if self._poll_job is not None:
            try:
                self.after_cancel(self._poll_job)
            except Exception:
                pass
            self._poll_job = None
        super().destroy()


# ==========================================
# 模块自测入口：直接启动主窗口（使用项目根目录的 config.json）
# 运行方式（项目根目录）：python -m ui.main_window
# ==========================================
if __name__ == "__main__":
    from pathlib import Path

    ctk.set_appearance_mode("System")
    manager = ConfigManager(str(Path(__file__).resolve().parent.parent / "config.json"))
    manager.load()
    MainWindow(manager).mainloop()
