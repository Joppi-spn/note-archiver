import json
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Tuple


@dataclass
class AppConfig:
    """应用程序配置的数据模型（强类型结构，比裸字典更不容易写错字段名）"""
    vault_path: str = ""
    assets_dir: str = "assets"
    api_key: str = ""
    base_url: str = "https://api.deepseek.com"
    model_name: str = "deepseek-flash"


class ConfigManager:
    """基础设施层：负责本地 config.json 的读取、保存与基础有效性校验"""

    def __init__(self, config_file: str = "config.json"):
        # 使用 pathlib 处理文件路径，天然兼容 Windows 的反斜杠
        self.config_path = Path(config_file)

    def load(self) -> AppConfig:
        """
        从本地加载配置。
        如果 config.json 不存在（比如首次启动），自动创建一个默认空配置文件并返回默认配置。
        """
        if not self.config_path.exists():
            default_config = AppConfig()
            self.save(default_config)
            return default_config

        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                data = json.load(f)

            # 逐个字段安全读取，防止旧版本配置文件缺少某个字段时报错
            return AppConfig(
                vault_path=data.get("vault_path", "").strip(),
                assets_dir=data.get("assets_dir", "assets").strip() or "assets",
                api_key=data.get("api_key", "").strip(),
                base_url=data.get("base_url", "https://api.deepseek.com").strip(),
                model_name=data.get("model_name", "deepseek-flash").strip() or "deepseek-flash"
            )
        except (json.JSONDecodeError, OSError) as e:
            print(f"[警告] 读取配置文件异常 ({e})，将使用默认配置。")
            return AppConfig()

    def save(self, config: AppConfig) -> None:
        """将配置对象持久化写入本地 config.json"""
        # asdict 会自动把 AppConfig 数据类转换成标准的 Python 字典
        data = asdict(config)
        with open(self.config_path, "w", encoding="utf-8") as f:
            # ensure_ascii=False 保证中文路径（如 "D:\我的笔记"）直接可读，不被转义成乱码
            json.dump(data, f, ensure_ascii=False, indent=2)

    @staticmethod
    def validate(config: AppConfig) -> Tuple[bool, str]:
        """
        校验当前配置是否具备正常工作的条件。
        返回: (是否合法, 提示信息)
        """
        if not config.vault_path:
            return False, "尚未设置 Obsidian 仓库路径。"

        vault = Path(config.vault_path)
        if not vault.exists() or not vault.is_dir():
            return False, f"指定的 Obsidian 路径不存在或不是文件夹：{config.vault_path}"

        if not config.api_key or config.api_key.startswith("sk-your-"):
            return False, "尚未填写有效的 DeepSeek API Key。"

        return True, "配置校验通过！"


# ==========================================
# 模块自测入口（仅在直接运行本文件时执行）
# ==========================================
if __name__ == "__main__":
    print("--- 开始测试 ConfigManager ---")
    manager = ConfigManager("test_config.json")

    # 1. 测试首次加载自动创建
    cfg = manager.load()
    print("首次加载配置:", cfg)

    # 2. 测试校验空配置
    is_valid, msg = manager.validate(cfg)
    print(f"空配置校验结果: {is_valid} -> {msg}")

    # 3. 清理临时测试文件
    Path("test_config.json").unlink(missing_ok=True)
    print("--- 测试结束，临时文件已清理 ---")