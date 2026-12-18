# -*- coding: utf-8 -*-
"""故障截图的校验、隐私清理、缩放与多模态编码。"""

from __future__ import annotations

import base64
import io
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Iterable

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_IMAGE_COUNT = 3
MAX_UPLOAD_BYTES = 6_000_000
MAX_MODEL_BYTES = 4_000_000
MAX_IMAGE_DIMENSION = 2_048
MAX_IMAGE_PIXELS = 16_000_000
PREVIEW_SIZE = (360, 240)


class ImageInputError(ValueError):
    """上传内容不是可安全处理的故障截图。"""


@dataclass(frozen=True)
class PreparedImage:
    """可直接发送给多模态模型并用于会话预览的图片。"""

    filename: str
    media_type: str
    content: bytes
    preview: bytes
    width: int
    height: int

    @property
    def data_url(self) -> str:
        encoded = base64.b64encode(self.content).decode("ascii")
        return f"data:{self.media_type};base64,{encoded}"

    def history_record(self) -> dict[str, object]:
        """只保存轻量预览，完整图片不进入聊天历史。"""
        return {
            "filename": self.filename,
            "width": self.width,
            "height": self.height,
            "media_type": self.media_type,
            "preview": self.preview,
        }


def _safe_filename(filename: str) -> str:
    clean = Path(str(filename or "image")).name
    clean = "".join(
        char for char in clean if char.isalnum() or char in "._-（）()"
    )
    return (clean or "image")[:100]


def _preview(image: Image.Image) -> bytes:
    preview = image.copy()
    preview.thumbnail(PREVIEW_SIZE, Image.Resampling.LANCZOS)
    if preview.mode in {"RGBA", "LA"} or "transparency" in preview.info:
        background = Image.new("RGB", preview.size, "white")
        rgba = preview.convert("RGBA")
        background.paste(rgba, mask=rgba.getchannel("A"))
        preview = background
    else:
        preview = preview.convert("RGB")
    output = io.BytesIO()
    preview.save(output, format="JPEG", quality=74, optimize=True)
    return output.getvalue()


def prepare_image(filename: str, content: bytes) -> PreparedImage:
    """校验并重新编码单张图片，不保留原始文件中的任何元数据。"""
    raw = bytes(content)
    if not raw:
        raise ImageInputError("图片内容为空。")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise ImageInputError("单张图片不能超过 6 MB。")
    try:
        with Image.open(io.BytesIO(raw)) as source:
            if source.format not in {"PNG", "JPEG", "WEBP"}:
                raise ImageInputError(
                    "仅支持 PNG、JPEG 或 WebP 图片。"
                )
            if source.width <= 0 or source.height <= 0:
                raise ImageInputError("图片尺寸无效。")
            if source.width * source.height > MAX_IMAGE_PIXELS:
                raise ImageInputError("图片像素总数不能超过 1600 万。")
            source.load()
            image = ImageOps.exif_transpose(source)
            image.thumbnail(
                (MAX_IMAGE_DIMENSION, MAX_IMAGE_DIMENSION),
                Image.Resampling.LANCZOS,
            )
            has_alpha = image.mode in {"RGBA", "LA"} or "transparency" in image.info
            if has_alpha:
                output_image = image.convert("RGBA")
                media_type = "image/png"
                extension = "png"
                save_options = {"format": "PNG", "optimize": True}
            else:
                output_image = image.convert("RGB")
                media_type = "image/jpeg"
                extension = "jpg"
                save_options = {
                    "format": "JPEG",
                    "quality": 84,
                    "optimize": True,
                }
            output = io.BytesIO()
            output_image.save(output, **save_options)
            encoded = output.getvalue()
            if len(encoded) > MAX_MODEL_BYTES:
                raise ImageInputError("图片压缩后仍超过 4 MB，请缩小截图后重试。")
            preview = _preview(image)
            safe_name = _safe_filename(filename)
            if "." in safe_name:
                safe_name = safe_name.rsplit(".", 1)[0]
            return PreparedImage(
                filename=f"{safe_name}.{extension}",
                media_type=media_type,
                content=encoded,
                preview=preview,
                width=output_image.width,
                height=output_image.height,
            )
    except ImageInputError:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError) as exc:
        raise ImageInputError("文件不是受支持的 PNG、JPEG 或 WebP 图片。") from exc


def prepare_images(items: Iterable[tuple[str, bytes]]) -> list[PreparedImage]:
    """批量校验图片数量和内容。"""
    values = list(items)
    if len(values) > MAX_IMAGE_COUNT:
        raise ImageInputError(f"每次最多上传 {MAX_IMAGE_COUNT} 张图片。")
    return [prepare_image(name, content) for name, content in values]


@lru_cache(maxsize=1)
def probe_image_data_url() -> str:
    """生成仅用于验证多模态接口的小图片，不包含任何业务或个人信息。"""
    image = Image.new("RGBA", (96, 64), (255, 255, 255, 255))
    for x in range(16, 80):
        image.putpixel((x, 31), (20, 20, 20, 255))
        image.putpixel((x, 32), (20, 20, 20, 255))
    for y in range(20, 45):
        image.putpixel((47, y), (20, 20, 20, 255))
        image.putpixel((48, y), (20, 20, 20, 255))
    output = io.BytesIO()
    image.save(output, format="PNG", optimize=True)
    return prepare_image("vision-probe.png", output.getvalue()).data_url
