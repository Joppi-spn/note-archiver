from typing import List, Optional, Sequence, Union

from openai import OpenAI, AuthenticationError, APITimeoutError, APIConnectionError, APIError


class DeepSeekClientError(Exception):
    """自定义异常类：将底层复杂的网络/SDK报错，翻译成界面可直接展示的友好中文提示"""
    pass


class DeepSeekClient:
    """基础设施层：专门负责与 DeepSeek 云端 API 进行网络通信"""

    def __init__(self, api_key: str, base_url: str = "https://api.deepseek.com", model_name: str = "deepseek-flash"):
        self.model_name = model_name
        # 初始化 OpenAI 兼容客户端，设置 30 秒超时，防止网络卡死导致后台线程永远挂起
        self.client = OpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=30.0
        )

    @staticmethod
    def _build_user_content(user_text: str,
                            image_data_urls: Optional[Sequence[str]] = None) -> Union[str, List[dict]]:
        """
        构造 user 消息体：
        - 纯文字时直接传字符串，省流量也最省心；
        - 带图时按 OpenAI 多模态协议传 [文本块, 图片块...]，图片用 Base64 data URL 内联。
        """
        if not image_data_urls:
            return user_text

        content: List[dict] = [{"type": "text", "text": user_text}]
        for data_url in image_data_urls:
            content.append({"type": "image_url", "image_url": {"url": data_url}})
        return content

    def generate_note_json(self, system_prompt: str, user_text: str,
                           image_data_urls: Optional[Sequence[str]] = None) -> str:
        """
        发送系统规则与用户碎片文本（可附带截图 Base64）给 DeepSeek，要求返回严格符合约定的 JSON 字符串。
        """
        try:
            response = self.client.chat.completions.create(
                model=self.model_name,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": self._build_user_content(user_text, image_data_urls)}
                ],
                # 关键契约：强制大模型只输出合法的 JSON 对象，杜绝多余的寒暄废话
                response_format={"type": "json_object"},
                # 温度设低（0.3），保证知识归纳严谨、逻辑清晰，不随意发散
                temperature=0.3
            )

            content = response.choices[0].message.content
            if not content:
                raise DeepSeekClientError("DeepSeek 返回了空内容，请稍后重试。")
            return content.strip()

        except AuthenticationError:
            raise DeepSeekClientError("API Key 认证失败，请检查设置中的密钥是否正确。")
        except APITimeoutError:
            raise DeepSeekClientError("请求 DeepSeek 超时（超过 30 秒），请检查网络后重试。")
        except APIConnectionError:
            raise DeepSeekClientError("无法连接到 DeepSeek 服务器，请检查电脑网络连接。")
        except APIError as e:
            raise DeepSeekClientError(f"DeepSeek 服务端返回异常：{e.message}")
        except Exception as e:
            raise DeepSeekClientError(f"发生未知网络错误：{str(e)}")


# ==========================================
# 模块自测入口（仅在直接运行本文件时执行）
# ==========================================
if __name__ == "__main__":
    print("--- 测试 1：多模态消息体构造（不需要网络） ---")
    text_only = DeepSeekClient._build_user_content("纯文字输入")
    print("纯文字消息类型:", type(text_only).__name__)

    with_image = DeepSeekClient._build_user_content(
        "识别这张截图",
        image_data_urls=["data:image/png;base64,AAAA", "data:image/png;base64,BBBB"]
    )
    print("带图消息块数:", len(with_image), "| 图片块类型:", with_image[1]["type"])

    print("\n--- 测试 2：异常翻译机制 ---")
    # 用一个故意写错的 Key 测试异常捕获是否生效
    fake_client = DeepSeekClient(api_key="sk-invalid-test-key")
    try:
        fake_client.generate_note_json(
            system_prompt="请以 JSON 格式回复，包含 status 字段。",
            user_text="测试连接"
        )
    except DeepSeekClientError as err:
        print(f"成功拦截并翻译异常 -> {err}")
    print("--- 测试结束 ---")