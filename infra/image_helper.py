import base64
import io
from pathlib import Path
from typing import Optional, Tuple

from PIL import Image, ImageGrab, UnidentifiedImageError


class ImageHelperError(Exception):
    """自定义异常：把 Pillow/剪贴板的底层报错翻译成界面可直接展示的中文提示"""
    pass


class ImageHelper:
    """基础设施层：负责剪贴板取图、本地图片读取、缩略图生成与 Base64 编码"""

    # 发给模型前的最长边上限：过大只会白白消耗 token，且 deepseek 侧也会自行压缩
    MAX_API_SIDE = 1536
    # 左侧预览卡片的缩略图上限（UI_UX：约 240 × 120）
    THUMBNAIL_SIZE = (240, 120)
    SUPPORTED_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}

    @classmethod
    def load_from_clipboard(cls) -> Optional[Image.Image]:
        """
        读取 Windows 剪贴板中的图片，兼容两种常见格式：
        1. 截屏位图（ImageGrab 直接返回 PIL.Image）；
        2. 在资源管理器里 Ctrl+C 复制的图片文件（返回文件名列表）。
        剪贴板没有图片时返回 None，而不是抛异常——"没图"是正常状态。
        """
        try:
            clipboard_data = ImageGrab.grabclipboard()
        except OSError as err:
            raise ImageHelperError(f"读取剪贴板失败：{err}")

        if isinstance(clipboard_data, Image.Image):
            return clipboard_data.convert("RGB")

        if isinstance(clipboard_data, list):
            for item in clipboard_data:
                path = Path(item)
                if path.suffix.lower() in cls.SUPPORTED_SUFFIXES and path.is_file():
                    return cls.load_from_file(path)

        return None

    @classmethod
    def load_from_file(cls, file_path: str) -> Image.Image:
        """读取本地图片文件，统一转成 RGB，避免 RGBA/P 模式在后续 JPEG 编码时报错"""
        path = Path(file_path)
        if not path.is_file():
            raise ImageHelperError(f"图片文件不存在：{path}")
        if path.suffix.lower() not in cls.SUPPORTED_SUFFIXES:
            raise ImageHelperError(f"不支持的图片格式：{path.suffix}（支持 png/jpg/jpeg/webp/bmp/gif）")

        try:
            with Image.open(path) as image:
                return image.convert("RGB")
        except (UnidentifiedImageError, OSError) as err:
            raise ImageHelperError(f"图片无法解析，可能已损坏：{path.name}（{err}）")

    @classmethod
    def make_thumbnail(cls, image: Image.Image, size: Optional[Tuple[int, int]] = None) -> Image.Image:
        """
        等比缩放生成缩略图。
        thumbnail() 会保持宽高比且不会放大原图，返回新对象，不修改调用方持有的原图。
        """
        target_size = size or cls.THUMBNAIL_SIZE
        thumbnail = image.copy()
        thumbnail.thumbnail(target_size, Image.LANCZOS)
        return thumbnail

    @classmethod
    def to_base64(cls, image: Image.Image, max_side: int = None) -> str:
        """
        将图片编码为 PNG Base64 字符串（不带 data: 前缀）。
        DeepSeek 走 OpenAI 兼容协议时，data URL 由客户端层拼接。
        超过 max_side 的图片先等比缩小，控制单张图约 384 tokens 的成本上限。
        """
        limit = max_side or cls.MAX_API_SIDE
        working = image.copy()

        if max(working.size) > limit:
            working.thumbnail((limit, limit), Image.LANCZOS)

        if working.mode != "RGB":
            working = working.convert("RGB")

        buffer = io.BytesIO()
        try:
            working.save(buffer, format="PNG", optimize=True)
        except OSError as err:
            raise ImageHelperError(f"图片编码失败：{err}")

        return base64.b64encode(buffer.getvalue()).decode("ascii")

    @classmethod
    def to_data_url(cls, image: Image.Image, max_side: int = None) -> str:
        """拼装 OpenAI 多模态消息要求的 data URL 形式"""
        return f"data:image/png;base64,{cls.to_base64(image, max_side)}"

    @classmethod
    def describe(cls, image: Image.Image) -> str:
        """生成“1280×720 · 20261127.png”这类给界面展示的说明文案"""
        return f"{image.width}×{image.height}"


# ==========================================
# 模块自测入口：用内存合成图验证编解码，不依赖真实截图与网络
# ==========================================
if __name__ == "__main__":
    import tempfile

    print("--- 开始测试 ImageHelper ---")

    synthetic = Image.new("RGB", (1920, 1080), color=(60, 179, 113))
    print("1. 合成图尺寸:", ImageHelper.describe(synthetic))

    thumbnail = ImageHelper.make_thumbnail(synthetic)
    print("2. 缩略图尺寸:", ImageHelper.describe(thumbnail), "（应不大于 240×120）")

    encoded = ImageHelper.to_base64(synthetic)
    print("3. Base64 长度:", len(encoded))
    decoded = Image.open(io.BytesIO(base64.b64decode(encoded)))
    print("4. 解码回图片最长边:", max(decoded.size), "（应被限制到 1536）")

    temp_file = Path(tempfile.mkdtemp()) / "test_image.png"
    synthetic.save(temp_file)
    loaded = ImageHelper.load_from_file(str(temp_file))
    print("5. 从文件读取:", ImageHelper.describe(loaded))
    temp_file.unlink(missing_ok=True)
    temp_file.parent.rmdir()

    try:
        ImageHelper.load_from_file("not_exists.png")
    except ImageHelperError as err:
        print("6. 文件不存在拦截 ->", err)

    clipboard_image = ImageHelper.load_from_clipboard()
    print("7. 剪贴板检测:", "有图片" if clipboard_image is not None else "当前剪贴板无图片（正常）")

    print("--- 测试结束 ---")
