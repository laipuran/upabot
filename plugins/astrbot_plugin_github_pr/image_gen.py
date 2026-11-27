from functools import cache
from io import BytesIO
from math import ceil
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT_DIRECTORIES = (
    Path("/usr/share/fonts/opentype/noto"),
    Path("/usr/share/fonts/truetype/noto"),
    Path("/usr/share/fonts/noto-cjk"),
)


@cache
def _font_faces() -> tuple[tuple[Path, int], tuple[Path, int]]:
    for directory in FONT_DIRECTORIES:
        regular = directory / "NotoSansCJK-Regular.ttc"
        bold = directory / "NotoSansCJK-Bold.ttc"
        if regular.is_file():
            return (regular, 2), (bold if bold.is_file() else regular, 2)
    wqy = Path("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc")
    if wqy.is_file():
        return (wqy, 0), (wqy, 0)
    raise OSError("未找到 Noto Sans CJK 或 WenQuanYi Micro Hei")


def _fit(text: str, font: ImageFont.FreeTypeFont, width: float) -> str:
    if font.getlength(text) <= width:
        return text
    # Bound the measured prefix even when GitHub sends a long repository name.
    prefix = ""
    for char in text:
        if font.getlength(prefix + char + "…") > width:
            break
        prefix += char
    return prefix + "…"


def render_label(event: str, reference: str, actor: str) -> bytes:
    (regular, regular_index), (bold, bold_index) = _font_faces()
    heading = ImageFont.truetype(bold, 28, index=bold_index)
    username = ImageFont.truetype(regular, 25, index=regular_index)
    background, accent = {
        "批准了 PR": ("#e1f4e8", "#16623b"),
        "已合并": ("#e1f4e8", "#16623b"),
        "要求修改": ("#feeee5", "#923f22"),
    }.get(event, ("#e5efff", "#22519a"))

    padding, gap, max_width = 20, 20, 416
    actor_x = padding + heading.getlength(event) + gap
    actor = _fit(actor, username, max_width - actor_x - padding)
    name, separator, number = reference.rpartition("#")
    suffix = separator + number
    reference = _fit(name, heading, max_width - 2 * padding - heading.getlength(suffix)) + suffix
    width = ceil(
        max(actor_x + username.getlength(actor), padding + heading.getlength(reference)) + padding
    )
    # QQ mobile crops very wide thumbnails. Leave room inside the observed 3:1 frame.
    height = max(112, ceil(width / 2.5))
    top_y = height / 2 - 23
    bottom_y = height / 2 + 23

    image = Image.new("RGBA", (width, height))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 0, image.width - 1, height - 1), radius=14, fill=background)
    draw.text((padding, top_y), event, font=heading, fill=accent, anchor="lm")
    draw.text((actor_x, top_y), actor, font=username, fill="#516078", anchor="lm")
    draw.text((padding, bottom_y), reference, font=heading, fill="#182438", anchor="lm")

    with BytesIO() as output:
        image.save(output, format="PNG")
        return output.getvalue()
