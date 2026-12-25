# telegram BOT开发认准 @sad1881
"""二维码生成：依赖 segno（纯 Python，无需 Pillow），只做「文本 -> PNG 字节」。"""

from __future__ import annotations

import io

import segno


def png_bytes(text: str, scale: int = 12, border: int = 4) -> bytes:
    """把文本编成二维码 PNG。

    scale 必须够大：Telegram 会把图片缩放后再压缩，模块太小（每格 6px 以下）
    扫描时会糊成一团，用户只能点开原图才能扫。12px/模块 + 4 格静区基本能直接扫。
    静区（border）也不能省，手机摄像头靠它定位边界。
    """
    if not text:
        raise ValueError("二维码内容不能为空")
    buf = io.BytesIO()
    segno.make(text, error="m", micro=False).save(buf, kind="png", scale=scale, border=border)
    return buf.getvalue()
