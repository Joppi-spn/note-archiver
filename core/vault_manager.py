from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import List, Optional, Tuple

from PIL import Image


class VaultManagerError(Exception):
    """自定义异常：专门用于向界面层汇报路径非法或文件写入失败的原因"""
    pass


class VaultManager:
    """核心业务层：负责扫描 Obsidian 目录树、校验目标路径、新建或按日期追加 Markdown 笔记"""

    # Windows 文件系统中严禁出现在文件夹或文件名中的特殊字符
    INVALID_CHARS = set(':*?"<>|')

    def __init__(self, vault_path: str, assets_dir: str = "assets"):
        # resolve() 会将路径规范化为标准的绝对路径，消除多余的斜杠或相对符号
        self.vault_root = Path(vault_path).resolve()
        self.assets_dir = assets_dir

    def get_existing_folders(self, max_depth: int = 4) -> List[str]:
        """
        扫描 Obsidian 仓库现有的文件夹目录树（供 AI 推荐路径时优先复用）。
        自动忽略隐藏文件夹（如 .obsidian, .git）和附件目录（assets）。
        """
        if not self.vault_root.exists():
            return []

        folders: List[str] = []
        # rglob("*") 会递归遍历仓库里的所有子项
        for item in self.vault_root.rglob("*"):
            if not item.is_dir():
                continue

            rel_path = item.relative_to(self.vault_root)
            parts = rel_path.parts

            # 过滤规则：跳过深度过深的目录、以点开头的隐藏目录、以及附件目录
            if len(parts) > max_depth:
                continue
            if any(part.startswith(".") or part == self.assets_dir for part in parts):
                continue

            # 统一转换为 POSIX 风格（正斜杠 /），大模型阅读和生成时最不容易出错
            folders.append(rel_path.as_posix())

        return sorted(folders)

    def get_existing_notes(self, max_count: int = 60, max_depth: int = 4) -> List[str]:
        """
        扫描仓库里已有的 .md 笔记（返回相对路径、不含后缀，最近修改的排在前面）。
        作为“优先复用已有笔记”的上下文喂给模型，避免同主题重复建档。
        """
        if not self.vault_root.exists():
            return []

        notes: List[Tuple[float, str]] = []
        for item in self.vault_root.rglob("*.md"):
            if not item.is_file():
                continue

            rel_path = item.relative_to(self.vault_root)
            parts = rel_path.parts
            if len(parts) > max_depth:
                continue
            if any(part.startswith(".") or part == self.assets_dir for part in parts):
                continue

            try:
                modified = item.stat().st_mtime
            except OSError:
                modified = 0.0
            notes.append((modified, rel_path.with_suffix("").as_posix()))

        # 最近写过的笔记优先展示，模型更容易命中“同一个知识点”
        notes.sort(key=lambda item: item[0], reverse=True)
        return [relative for _, relative in notes[:max_count]]

    def find_similar_note(self, relative_path: str) -> Optional[str]:
        """
        查找与目标路径主题相同/高度相近的已有笔记，返回其相对路径（不含后缀）。
        判定只看文件名主干：完全相同，或相似度达到阈值；同一路径本身不算“相近”。
        """
        try:
            target = self.resolve_note_path(relative_path)
        except VaultManagerError:
            return None

        target_stem = self._normalize_stem(target.stem)
        if not target_stem:
            return None

        target_rel = target.relative_to(self.vault_root).with_suffix("").as_posix()
        best_match = None
        best_ratio = 0.0

        for note_rel in self.get_existing_notes(max_count=300):
            if note_rel == target_rel:
                continue
            note_stem = self._normalize_stem(Path(note_rel).stem)
            if not note_stem:
                continue

            if note_stem == target_stem:
                ratio = 1.0
            else:
                ratio = SequenceMatcher(None, target_stem, note_stem).ratio()

            if ratio >= 0.75 and ratio > best_ratio:
                best_ratio = ratio
                best_match = note_rel

        return best_match

    @staticmethod
    def _normalize_stem(stem: str) -> str:
        """统一小写并去掉空白与常见标点，避免“力扣 206”和“力扣206”被判成两篇"""
        cleaned = "".join(char for char in stem.lower() if char.isalnum())
        return cleaned

    def resolve_note_path(self, relative_path: str) -> Path:
        """
        将用户或 AI 给出的相对路径（如 '计算机学习/算法/链表/力扣206'）
        清洗、校验并转换为仓库内的安全绝对 Path 对象。
        """
        clean_rel = relative_path.strip().replace("\\", "/").strip("/")
        if not clean_rel:
            raise VaultManagerError("归档路径不能为空。")

        # 检查是否包含 Windows 非法文件名字符
        if any(char in self.INVALID_CHARS for char in clean_rel):
            raise VaultManagerError('路径中包含 Windows 非法字符（: * ? " < > |），请修改后重试。')

        # 自动补全 .md 后缀（如果用户没写的话）
        if not clean_rel.lower().endswith(".md"):
            clean_rel += ".md"

        target_path = (self.vault_root / clean_rel).resolve()

        # 安全防线：防止路径中包含 "../../" 导致文件写到 Obsidian 仓库外面去
        if not target_path.is_relative_to(self.vault_root):
            raise VaultManagerError("安全拦截：目标路径超出了 Obsidian 仓库根目录范围。")

        return target_path

    def save_image(self, image: Image.Image, note_stem: str = "") -> str:
        """
        将原图以 PNG 落盘到附件目录（默认 assets/），返回可用于 Obsidian 双链的文件名。
        命名规则：时间戳 + 笔记主题，同秒重名时自动追加序号，绝不覆盖已有图片。
        """
        assets_path = self.vault_root / self.assets_dir
        try:
            assets_path.mkdir(parents=True, exist_ok=True)
            file_name = self._build_unique_image_name(assets_path, note_stem)
            image.save(assets_path / file_name, format="PNG")
        except OSError as err:
            raise VaultManagerError(f"原图保存失败：{err}")
        return file_name

    def _build_unique_image_name(self, assets_path: Path, note_stem: str) -> str:
        safe_stem = self._sanitize_file_stem(note_stem)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        base_name = f"{stamp}_{safe_stem}" if safe_stem else stamp

        candidate = f"{base_name}.png"
        counter = 2
        while (assets_path / candidate).exists():
            candidate = f"{base_name}_{counter}.png"
            counter += 1
        return candidate

    @staticmethod
    def _sanitize_file_stem(raw_stem: str) -> str:
        """把笔记标题清洗成合法文件名片段：剔除非法字符与空白，限制长度"""
        invalid_chars = set(':*?"<>|/\\')
        cleaned = "".join("_" if char in invalid_chars else char for char in raw_stem.strip())
        cleaned = "".join(cleaned.split())
        return cleaned[:40]

    @staticmethod
    def build_embed(file_name: str) -> str:
        """生成 Obsidian 图片双链语法，供 UI 追加到预览正文中"""
        return f"![[{file_name}]]"

    def check_note_exists(self, relative_path: str) -> Tuple[bool, str]:
        """
        供 UI 界面实时调用：预判当前输入的路径是“新建”还是“追加”。
        返回: (是否合法, 状态提示文案)
        """
        try:
            target_path = self.resolve_note_path(relative_path)
            if target_path.exists():
                return True, "➕ 目标文件已存在，将按日期追加至末尾"
            return True, "🆕 将新建笔记"
        except VaultManagerError as e:
            return False, f"⚠ {str(e)}"

    def save_markdown_note(self, relative_path: str, markdown_content: str) -> Tuple[Path, str]:
        """
        将结构化 Markdown 写入本地 Obsidian 仓库：
        - 文件不存在：自动创建中间文件夹并新建写入
        - 文件已存在：在末尾添加分隔线与当天日期标题后追加写入
        返回: (实际写入的绝对路径, 操作类型 'created' 或 'appended')
        """
        target_path = self.resolve_note_path(relative_path)
        content = markdown_content.strip()
        if not content:
            raise VaultManagerError("笔记正文内容为空，无法归档。")

        try:
            # 1. 自动递归创建不存在的中间文件夹（例如 计算机学习/算法/链表）
            target_path.parent.mkdir(parents=True, exist_ok=True)

            # 2. 分支一：文件已存在 -> 严格执行“日期追加”，绝不覆盖历史笔记
            if target_path.exists():
                today_str = datetime.now().strftime("%Y-%m-%d")
                append_block = f"\n\n---\n\n## {today_str} 补充\n\n{content}\n"
                with open(target_path, "a", encoding="utf-8") as f:
                    f.write(append_block)
                return target_path, "appended"

            # 3. 分支二：文件不存在 -> 新建文件写入
            with open(target_path, "w", encoding="utf-8") as f:
                f.write(content + "\n")
            return target_path, "created"

        except PermissionError:
            raise VaultManagerError(f"文件被占用或无写入权限，请关闭正在占用该文件的程序：{target_path.name}")
        except OSError as e:
            raise VaultManagerError(f"写入硬盘失败：{str(e)}")


# ==========================================
# 模块自测入口（在临时沙盒文件夹中验证全流程，不污染真实笔记）
# ==========================================
if __name__ == "__main__":
    import shutil

    print("--- 开始测试 VaultManager ---")
    sandbox = Path("temp_test_vault")
    (sandbox / "计算机学习" / "算法").mkdir(parents=True, exist_ok=True)
    (sandbox / ".obsidian").mkdir(exist_ok=True)  # 模拟隐藏配置目录

    vm = VaultManager(str(sandbox))

    # 1. 测试目录扫描（应该能扫出 计算机学习/算法，且自动过滤 .obsidian）
    print("1. 扫描现有目录:", vm.get_existing_folders())

    # 2. 测试第一次写入（新建）
    test_rel = "计算机学习/算法/链表/力扣206"
    print("2. 写入前预判:", vm.check_note_exists(test_rel))
    path1, mode1 = vm.save_markdown_note(test_rel, "# 力扣 206\n- 第一次思路：双指针迭代")
    print(f"   第一次结果: {mode1} -> {path1.name}")

    # 3. 测试第二次写入同一路径（按日期追加）
    print("3. 再次写入前预判:", vm.check_note_exists(test_rel))
    path2, mode2 = vm.save_markdown_note(test_rel, "### 二刷感悟\n- 递归法空间复杂度为 O(n)")
    print(f"   第二次结果: {mode2} -> {path2.name}")

    # 4. 打印最终文件内容验证追加效果
    print("\n--- 最终生成的 Markdown 内容预览 ---")
    print(path2.read_text(encoding="utf-8"))

    # 5. 测试原图落盘与双链生成（连续两次，验证同秒重名自动加序号）
    print("--- 原图落盘测试 ---")
    synthetic = Image.new("RGB", (800, 600), color=(60, 179, 113))
    image_name_1 = vm.save_image(synthetic, "力扣206")
    image_name_2 = vm.save_image(synthetic, "力扣206")
    print("第一张:", image_name_1)
    print("第二张:", image_name_2, "（重名时自动追加序号）")
    print("附件目录存在:", (sandbox / "assets").is_dir())
    print("双链语法:", vm.build_embed(image_name_1))
    print("附件目录已被扫描过滤:", all(not f.startswith("assets") for f in vm.get_existing_folders()))

    # 6. 相近笔记检测（跨目录同主题）
    print("--- 相近笔记检测测试 ---")
    print("已有笔记列表:", vm.get_existing_notes())
    print("跨目录同主题 ->", vm.find_similar_note("计算机学习/算法/力扣206"))
    print("同路径不误判 ->", vm.find_similar_note("计算机学习/算法/链表/力扣206"))
    print("无关主题不误判 ->", vm.find_similar_note("英语/听力/雅思真题"))

    # 7. 清理沙盒临时目录
    shutil.rmtree(sandbox)
    print("--- 测试结束，沙盒已清理 ---")