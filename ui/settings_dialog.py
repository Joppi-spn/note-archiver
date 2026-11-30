from tkinter import filedialog
from typing import Callable, Optional

import customtkinter as ctk

from infra.config_manager import AppConfig, ConfigManager
from ui import ACCENT_COLOR, ACCENT_HOVER_COLOR, COLOR_ERROR, COLOR_MUTED, FONT_FAMILY, FONT_SIZE


class SettingsDialog(ctk.CTkToplevel):
    """
    表现层：配置弹窗。
    只负责收集输入并调用 ConfigManager 完成校验与持久化，自身不做任何路径判断逻辑。
    """

    def __init__(self, master, config_manager: ConfigManager, config: AppConfig,
                 on_saved: Optional[Callable[[AppConfig], None]] = None):
        super().__init__(master)
        self.config_manager = config_manager
        self.current_config = config
        self.on_saved = on_saved

        self.title("设置")
        self.geometry("520x360")
        self.resizable(False, False)
        self.transient(master)
        self.grab_set()

        self._build_widgets()
        self._center_on_parent(master)
        self.after(120, self.vault_entry.focus_set)

    def _build_widgets(self) -> None:
        self.grid_columnconfigure(1, weight=1)

        title = ctk.CTkLabel(self, text="仓库与模型配置", font=(FONT_FAMILY, 16, "bold"), anchor="w")
        title.grid(row=0, column=0, columnspan=3, sticky="w", padx=18, pady=(16, 10))

        # 1. Obsidian 仓库根目录
        ctk.CTkLabel(self, text="Obsidian 仓库", font=(FONT_FAMILY, FONT_SIZE), anchor="w").grid(
            row=1, column=0, sticky="w", padx=(18, 8), pady=8)
        self.vault_entry = ctk.CTkEntry(self, font=(FONT_FAMILY, FONT_SIZE), height=32)
        self.vault_entry.grid(row=1, column=1, sticky="ew", pady=8)
        self.vault_entry.insert(0, self.current_config.vault_path)
        ctk.CTkButton(self, text="浏览…", width=64, height=32, fg_color="transparent", border_width=1,
                      text_color=("#3A3F3C", "#E6EAE8"), hover_color=("#E8EFEB", "#2A312D"),
                      font=(FONT_FAMILY, FONT_SIZE), command=self._choose_vault_dir).grid(
            row=1, column=2, sticky="e", padx=(8, 18), pady=8)

        # 2. 附件目录名
        ctk.CTkLabel(self, text="附件目录名", font=(FONT_FAMILY, FONT_SIZE), anchor="w").grid(
            row=2, column=0, sticky="w", padx=(18, 8), pady=8)
        self.assets_entry = ctk.CTkEntry(self, font=(FONT_FAMILY, FONT_SIZE), height=32,
                                         placeholder_text="assets")
        self.assets_entry.grid(row=2, column=1, columnspan=2, sticky="ew", padx=(0, 18), pady=8)
        self.assets_entry.insert(0, self.current_config.assets_dir)

        # 3. DeepSeek API Key
        ctk.CTkLabel(self, text="API Key", font=(FONT_FAMILY, FONT_SIZE), anchor="w").grid(
            row=3, column=0, sticky="w", padx=(18, 8), pady=8)
        self.key_entry = ctk.CTkEntry(self, font=(FONT_FAMILY, FONT_SIZE), height=32, show="*",
                                      placeholder_text="sk-...")
        self.key_entry.grid(row=3, column=1, columnspan=2, sticky="ew", padx=(0, 18), pady=8)
        self.key_entry.insert(0, self.current_config.api_key)

        # 4. Base URL
        ctk.CTkLabel(self, text="接口 Base URL", font=(FONT_FAMILY, FONT_SIZE), anchor="w").grid(
            row=4, column=0, sticky="w", padx=(18, 8), pady=8)
        self.base_entry = ctk.CTkEntry(self, font=(FONT_FAMILY, FONT_SIZE), height=32)
        self.base_entry.grid(row=4, column=1, columnspan=2, sticky="ew", padx=(0, 18), pady=8)
        self.base_entry.insert(0, self.current_config.base_url)

        self.hint_label = ctk.CTkLabel(self, text="配置仅保存在本地 config.json，不会上传。",
                                       font=(FONT_FAMILY, 12), text_color=COLOR_MUTED, anchor="w")
        self.hint_label.grid(row=5, column=0, columnspan=3, sticky="ew", padx=18, pady=(6, 4))

        button_row = ctk.CTkFrame(self, fg_color="transparent")
        button_row.grid(row=6, column=0, columnspan=3, sticky="e", padx=18, pady=(4, 16))
        ctk.CTkButton(button_row, text="取消", width=88, height=34, fg_color="transparent", border_width=1,
                      text_color=("#3A3F3C", "#E6EAE8"), hover_color=("#E8EFEB", "#2A312D"),
                      font=(FONT_FAMILY, FONT_SIZE), command=self.destroy).pack(side="left", padx=(0, 10))
        ctk.CTkButton(button_row, text="保存", width=96, height=34, fg_color=ACCENT_COLOR,
                      hover_color=ACCENT_HOVER_COLOR, font=(FONT_FAMILY, FONT_SIZE),
                      command=self._validate_and_save).pack(side="left")

    def _center_on_parent(self, master) -> None:
        """模态窗居中于主窗口，避免多屏环境下弹到屏幕角落"""
        self.update_idletasks()
        try:
            x = master.winfo_rootx() + (master.winfo_width() - self.winfo_width()) // 2
            y = master.winfo_rooty() + (master.winfo_height() - self.winfo_height()) // 3
            self.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        except Exception:
            # 窗口尚未完成布局时偶发的 TclError 不影响主流程
            pass

    def _choose_vault_dir(self) -> None:
        current = self.vault_entry.get().strip()
        selected = filedialog.askdirectory(parent=self, title="选择 Obsidian 仓库根目录",
                                           initialdir=current or None)
        if selected:
            self.vault_entry.delete(0, "end")
            self.vault_entry.insert(0, selected)

    def _validate_and_save(self) -> None:
        config = AppConfig(
            vault_path=self.vault_entry.get().strip(),
            assets_dir=self.assets_entry.get().strip() or "assets",
            api_key=self.key_entry.get().strip(),
            base_url=self.base_entry.get().strip() or "https://api.deepseek.com",
            model_name=self.current_config.model_name,
        )

        is_valid, message = ConfigManager.validate(config)
        if not is_valid:
            # 校验失败不关闭弹窗，用户已填写的内容原样保留
            self.hint_label.configure(text=f"⚠ {message}", text_color=COLOR_ERROR)
            return

        try:
            self.config_manager.save(config)
        except OSError as err:
            self.hint_label.configure(text=f"⚠ 保存配置失败：{err}", text_color=COLOR_ERROR)
            return

        if self.on_saved:
            self.on_saved(config)
        self.destroy()


# ==========================================
# 模块自测入口：手动验证弹窗布局与保存流程
# ==========================================
if __name__ == "__main__":
    from pathlib import Path

    ctk.set_appearance_mode("System")

    root = ctk.CTk()
    root.geometry("600x400")
    root.title("SettingsDialog 自测")

    temp_config_path = Path("temp_test_config.json")
    manager = ConfigManager(str(temp_config_path))

    def handle_saved(cfg: AppConfig) -> None:
        print("保存成功 ->", cfg.vault_path, "|", cfg.assets_dir, "| Key 长度:", len(cfg.api_key))

    ctk.CTkButton(root, text="打开设置弹窗", fg_color=ACCENT_COLOR, hover_color=ACCENT_HOVER_COLOR,
                  command=lambda: SettingsDialog(root, manager, manager.load(), handle_saved)
                  ).pack(pady=40)

    root.mainloop()
    temp_config_path.unlink(missing_ok=True)
