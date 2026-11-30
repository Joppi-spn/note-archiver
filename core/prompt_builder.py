from typing import List, Sequence


class PromptBuilder:
    """核心业务层：负责拼装发送给 DeepSeek 的系统提示词（主骨架 + 自适应裁剪 + JSON 契约）"""

    # 目录上下文裁剪阈值：控制喂给模型的目录树长度，避免挤占 token 或诱导模型创建过深目录
    MAX_FOLDERS = 80
    MAX_FOLDER_CHARS = 1800
    # 已有笔记上下文同样要控量：只给最近的一批，并限制总字符数
    MAX_NOTES = 60
    MAX_NOTE_CHARS = 1800

    SYSTEM_RULES = """你是「笔记归档助手」，负责把用户零散的学习随手记整理成可直接归档进 Obsidian 的结构化 Markdown 笔记。

## 一、整理原则
1. 只做归纳与结构化，绝不编造用户没有提到的事实、代码或结论。
2. 保留原文中的关键术语、数字与代码片段；口语可以书面化，但语义不得改变。
3. 若内容明显是刷题记录（如力扣题号），标题写成「力扣 206：反转链表」这类形式。
4. 用户只是随手记想法时，不要强行套满所有小节，只保留有实际内容的部分。
5. 若消息中附带截图，先读懂图中的文字、代码与结构再整理；图中看不清或没有的内容绝不臆造。

## 二、Markdown 主骨架（按内容自适应裁剪）
# <一句话标题>
## 1. 问题出发点
## 2. 核心思路
## 3. 关键代码 / 步骤
## 4. 易错点与复盘

- 没有内容的小节整节删除，不要留空标题，也不要写「无」。
- 代码必须放进带语言标记的围栏代码块，例如 ```python。
- 不要在正文开头重复标题层级，直接以 # 一级标题开始。

## 三、归档路径规则
1. recommended_path 是相对 Obsidian 仓库根目录的路径，不含 .md 后缀，用正斜杠 / 分隔，最多 4 层。
2. 优先复用下方「仓库现有目录」中已存在的目录，避免制造同义重复目录（如同时存在「算法」与「算法题」）。
3. 禁止使用 Windows 非法字符 : * ? " < > |，禁止出现 .. 或绝对路径。
4. 主题明确的笔记放进主题目录，例如 计算机学习/算法/链表/力扣206。
5. 若本次内容与「仓库已有笔记」中的某篇是同一主题（同一道题、同一个知识点），必须直接输出那篇已有笔记的路径，不要换目录新建。

## 四、输出契约（必须严格遵守）
只输出一个 JSON 对象，不要输出 Markdown 围栏标记、解释文字或任何多余内容，格式如下：
{
  "recommended_path": "计算机学习/算法/链表/力扣206",
  "markdown_content": "# 力扣 206：反转链表\\n\\n## 1. 问题出发点\\n..."
}
markdown_content 内部的换行必须写成 \\n 转义，保证整个回复可被严格 JSON 解析。"""

    def build_system_prompt(self, existing_folders: Sequence[str],
                            existing_notes: Sequence[str] = ()) -> str:
        """把仓库现有目录与已有笔记一起拼进系统提示词，约束模型优先复用而不是新建"""
        folder_context = self._format_folder_context(existing_folders)
        note_context = self._format_note_context(existing_notes)
        return (f"{self.SYSTEM_RULES}\n\n## 五、仓库现有目录（优先复用）\n{folder_context}"
                f"\n\n## 六、仓库已有笔记（同主题必须复用其路径）\n{note_context}")

    @staticmethod
    def _trim_lines(items: Sequence[str], max_count: int, max_chars: int) -> List[str]:
        """通用的“数量 + 字符预算”双上限裁剪，目录与笔记上下文共用"""
        cleaned: List[str] = [item.strip().strip("/") for item in items if item and item.strip()]
        deduped: List[str] = list(dict.fromkeys(cleaned))

        selected: List[str] = []
        total_chars = 0
        for item in deduped[:max_count]:
            # +2 是 "- " 前缀与换行符的开销
            if total_chars + len(item) + 2 > max_chars:
                break
            selected.append(item)
            total_chars += len(item) + 2
        return selected

    def _format_folder_context(self, folders: Sequence[str]) -> str:
        """清洗并裁剪目录列表，避免上下文过长"""
        selected = self._trim_lines(folders, self.MAX_FOLDERS, self.MAX_FOLDER_CHARS)
        if not selected:
            return "（仓库暂无可用目录，可自行创建最多 3 层的新目录）"
        return "\n".join(f"- {folder}" for folder in selected)

    def _format_note_context(self, notes: Sequence[str]) -> str:
        """清洗并裁剪已有笔记列表（最近修改优先，调用方已排好序）"""
        selected = self._trim_lines(notes, self.MAX_NOTES, self.MAX_NOTE_CHARS)
        if not selected:
            return "（仓库暂无已有笔记）"
        return "\n".join(f"- {note}" for note in selected)


# ==========================================
# 模块自测入口（仅在直接运行本文件时执行）
# ==========================================
if __name__ == "__main__":
    builder = PromptBuilder()

    print("--- 测试 1：空目录时的兜底提示 ---")
    empty_prompt = builder.build_system_prompt([])
    print(empty_prompt.split("## 五、仓库现有目录（优先复用）")[-1].strip())

    print("\n--- 测试 2：正常目录 + 去重 + 去斜杠 ---")
    sample_folders = ["计算机学习", "/计算机学习/", "计算机学习/算法", "计算机学习/算法", "英语/听力"]
    sample_notes = ["计算机学习/算法/力扣206", "计算机学习/算法/链表/力扣19", "英语/听力/雅思真题"]
    normal_prompt = builder.build_system_prompt(sample_folders, sample_notes)
    print(normal_prompt.split("## 五、仓库现有目录（优先复用）")[-1].strip())

    print("\n--- 测试 3：超长目录列表的字符预算裁剪 ---")
    huge_folders = [f"目录层级/第{i:03d}个很长的子目录名称" for i in range(200)]
    huge_prompt = builder.build_system_prompt(huge_folders)
    folder_section = huge_prompt.split("## 五、仓库现有目录（优先复用）")[-1].split("## 六、")[0]
    kept_lines = [line for line in folder_section.splitlines() if line.startswith("- ")]
    print(f"输入 200 个目录，实际保留 {len(kept_lines)} 个，目录区字符数 {len(folder_section)}")

    print("\n--- 测试 4：JSON 契约、主骨架与同主题复用规则 ---")
    print("包含 JSON 契约:", '"recommended_path"' in normal_prompt and '"markdown_content"' in normal_prompt)
    print("包含主骨架:", "## 4. 易错点与复盘" in normal_prompt)
    print("包含已有笔记上下文:", "计算机学习/算法/力扣206" in normal_prompt)
    print("包含同主题复用规则:", "必须直接输出那篇已有笔记的路径" in normal_prompt)
    print("--- 测试结束 ---")
