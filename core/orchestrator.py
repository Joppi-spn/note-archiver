import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, Optional, Protocol, Sequence

from core.prompt_builder import PromptBuilder
from core.vault_manager import VaultManagerError


class OrchestratorError(Exception):
    """自定义异常：面向界面层的“生成/解析失败”业务错误，与网络异常区分开"""
    pass


class AIClientProtocol(Protocol):
    """客户端协议（结构化鸭子类型）：只要具备该方法即可注入，便于用假客户端做离线自测"""

    def generate_note_json(self, system_prompt: str, user_text: str,
                           image_data_urls: Optional[Sequence[str]] = None) -> str:
        ...


class VaultProtocol(Protocol):
    """仓库管理器协议：编排器只依赖这几个能力，不关心具体实现"""

    def get_existing_folders(self, max_depth: int = 4) -> Sequence[str]:
        ...

    def get_existing_notes(self, max_count: int = 60, max_depth: int = 4) -> Sequence[str]:
        ...

    def find_similar_note(self, relative_path: str) -> Optional[str]:
        ...

    def resolve_note_path(self, relative_path: str) -> Any:
        ...


@dataclass
class NoteResult:
    """AI 整理结果的数据模型：推荐路径 + 结构化 Markdown 正文（+ 可能已存在的相近笔记）"""
    recommended_path: str
    markdown_content: str
    similar_note: Optional[str] = None


class NoteOrchestrator:
    """核心业务层：串联“读取目录上下文 → 调 AI → 解析校验 JSON → 输出可归档结果”"""

    def __init__(self, client: AIClientProtocol, vault: VaultProtocol,
                 prompt_builder: Optional[PromptBuilder] = None):
        self.client = client
        self.vault = vault
        self.prompt_builder = prompt_builder or PromptBuilder()

    def generate(self, user_text: str,
                 image_data_urls: Optional[Sequence[str]] = None) -> NoteResult:
        """
        纯同步方法：内部不做任何界面操作。
        耗时特性由调用方（UI 后台线程）负责，Core 层保持可被任意前端复用。
        """
        text = user_text.strip()
        images = list(image_data_urls) if image_data_urls else []

        if not text and not images:
            raise OrchestratorError("请先输入碎片文字或附带一张学习截图。")
        if not text:
            # 纯截图场景：给模型一句明确指令，避免 user 消息为空
            text = "请识别图片中的学习内容，并按规则整理成结构化笔记。"

        # 1. 读取仓库现有目录与已有笔记，作为“优先复用”的上下文
        folders = list(self.vault.get_existing_folders())
        notes = list(self.vault.get_existing_notes())
        system_prompt = self.prompt_builder.build_system_prompt(folders, notes)

        # 2. 调用 AI 客户端（网络异常由客户端翻译后抛出，这里不重复包装）
        raw_response = self.client.generate_note_json(system_prompt, text, images)

        # 3. 解析 JSON 契约并做字段级校验
        data = self._extract_json(raw_response)
        content = str(data.get("markdown_content") or "").strip()
        if not content:
            raise OrchestratorError("AI 未返回有效的笔记正文，请重试。")

        raw_path = str(data.get("recommended_path") or "").strip()
        path = self._ensure_safe_path(raw_path)

        # 4. 再兜一道重复建档检测：模型没听话时由本地相似度判断，交给界面确认是否改为追加
        similar_note = self.vault.find_similar_note(path)

        return NoteResult(recommended_path=path, markdown_content=content, similar_note=similar_note)

    @staticmethod
    def _extract_json(raw_response: str) -> Dict[str, Any]:
        """
        容错解析：模型偶尔会用 ```json 包裹或前后多说一句话，
        因此先剥围栏，再依次尝试“整体解析”与“截取首尾花括号解析”。
        """
        cleaned = raw_response.strip()
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE).strip()

        candidates = [cleaned]
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start != -1 and end > start:
            candidates.append(cleaned[start:end + 1])

        for candidate in candidates:
            try:
                data = json.loads(candidate)
            except json.JSONDecodeError:
                continue
            if isinstance(data, dict):
                return data

        raise OrchestratorError("AI 返回的内容不是合法 JSON，请重试。")

    def _ensure_safe_path(self, raw_path: str) -> str:
        """
        复用 VaultManager 的同一套路径规则做预校验：
        合法就原样交给界面展示；非法则退回安全的兜底路径，绝不把危险路径交给写盘环节。
        """
        if raw_path:
            try:
                self.vault.resolve_note_path(raw_path)
                return raw_path.strip().replace("\\", "/").strip("/")
            except VaultManagerError:
                pass
        return self._fallback_path()

    @staticmethod
    def _fallback_path() -> str:
        """AI 路径不可用时的兜底归档位置：时间戳命名，保证既合法又不易冲突"""
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        return f"未分类/{stamp} 随手记"


# ==========================================
# 模块自测入口：用假客户端 + 临时沙盒离线验证，不消耗 API 额度
# 运行方式（项目根目录）：python -m core.orchestrator
# ==========================================
if __name__ == "__main__":
    import shutil
    from pathlib import Path

    from core.vault_manager import VaultManager

    class FakeClient:
        """假客户端：按顺序吐出预设回复，用来验证解析分支"""

        def __init__(self, responses):
            self.responses = list(responses)
            self.last_system_prompt = ""
            self.last_images = []

        def generate_note_json(self, system_prompt: str, user_text: str,
                               image_data_urls=None) -> str:
            self.last_system_prompt = system_prompt
            self.last_images = list(image_data_urls) if image_data_urls else []
            self.last_user_text = user_text
            return self.responses.pop(0)

    sandbox = Path("temp_test_orchestrator")
    (sandbox / "计算机学习" / "算法").mkdir(parents=True, exist_ok=True)
    (sandbox / ".obsidian").mkdir(exist_ok=True)
    (sandbox / "计算机学习" / "算法" / "力扣206.md").write_text("# 旧笔记\n- 历史内容", encoding="utf-8")

    try:
        vault = VaultManager(str(sandbox))

        print("--- 测试 1：标准 JSON 回复 + 已有笔记上下文 + 相近笔记识别 ---")
        client = FakeClient([
            '{"recommended_path": "计算机学习/算法/链表/力扣206",'
            ' "markdown_content": "# 力扣 206：反转链表\\n\\n## 1. 问题出发点\\n- 单链表反转"}'
        ])
        result = NoteOrchestrator(client, vault).generate("刷了力扣206，双指针迭代")
        print("推荐路径:", result.recommended_path)
        print("正文首行:", result.markdown_content.splitlines()[0])
        print("目录上下文已注入:", "计算机学习/算法" in client.last_system_prompt)
        print("已有笔记上下文已注入:", "计算机学习/算法/力扣206" in client.last_system_prompt)
        print("识别到相近笔记:", result.similar_note)

        print("\n--- 测试 2：围栏包裹 + 前后多余废话 ---")
        client = FakeClient([
            '好的，整理结果如下：\n```json\n{"recommended_path": "计算机学习/算法/力扣1",'
            ' "markdown_content": "# 两数之和"}\n```\n希望有帮助！'
        ])
        result = NoteOrchestrator(client, vault).generate("两数之和用哈希表")
        print("推荐路径:", result.recommended_path)
        print("正文首行:", result.markdown_content.splitlines()[0])

        print("\n--- 测试 3：非法路径自动走兜底 ---")
        client = FakeClient([
            '{"recommended_path": "../../逃出仓库/非法:名称", "markdown_content": "# 兜底测试"}'
        ])
        result = NoteOrchestrator(client, vault).generate("随手记")
        print("兜底路径:", result.recommended_path)
        print("兜底路径可写入:", vault.resolve_note_path(result.recommended_path).name)

        print("\n--- 测试 4：彻底无法解析时抛出业务异常 ---")
        try:
            NoteOrchestrator(FakeClient(["抱歉，我无法整理这段内容。"]), vault).generate("随便写点")
        except OrchestratorError as err:
            print("成功拦截 ->", err)

        print("\n--- 测试 5：空输入前置拦截 ---")
        try:
            NoteOrchestrator(FakeClient([]), vault).generate("   ")
        except OrchestratorError as err:
            print("成功拦截 ->", err)

        print("\n--- 测试 6：纯截图（无文字）自动补指令 + 图片透传 ---")
        client = FakeClient(['{"recommended_path": "计算机学习/算法/链表", "markdown_content": "# 链表图解"}'])
        result = NoteOrchestrator(client, vault).generate("", ["data:image/png;base64,AAAA"])
        print("正文首行:", result.markdown_content)
        print("图片张数:", len(client.last_images))
        print("空文字已补默认指令:", bool(client.last_user_text))

        print("\n--- 测试 7：模型直接复用已有路径时不再误报相近笔记 ---")
        client = FakeClient(['{"recommended_path": "计算机学习/算法/力扣206", "markdown_content": "# 力扣 206"}'])
        result = NoteOrchestrator(client, vault).generate("二刷力扣206")
        print("推荐路径:", result.recommended_path)
        print("相近笔记(应为 None):", result.similar_note)

    finally:
        shutil.rmtree(sandbox, ignore_errors=True)
        print("--- 测试结束，沙盒已清理 ---")
