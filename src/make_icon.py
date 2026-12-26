# -*- coding: utf-8 -*-
"""生成应用图标：深色渐变 + 内存芯片 + S 字母 + 绿色状态点。"""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
ASSETS.mkdir(exist_ok=True)


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def make_icon(size=1024):
    S = size
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))

    # 对角渐变
    grad = Image.new("RGB", (S, S))
    gpx = grad.load()
    c1, c2, c3 = (10, 18, 35), (13, 62, 104), (14, 148, 190)
    for y in range(S):
        for x in range(S):
            t = (x + y) / (2 * S)
            if t < 0.55:
                col = lerp(c1, c2, t / 0.55)
            else:
                col = lerp(c2, c3, (t - 0.55) / 0.45)
            gpx[x, y] = col

    # 圆角蒙版
    mask = Image.new("L", (S, S), 0)
    md = ImageDraw.Draw(mask)
    pad = int(S * 0.045)
    md.rounded_rectangle((pad, pad, S - pad, S - pad), radius=int(S * 0.24), fill=255)
    img.paste(grad, (0, 0), mask)

    d = ImageDraw.Draw(img)

    # 顶部柔光
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((-S * 0.25, -S * 0.55, S * 0.85, S * 0.35), fill=(125, 211, 252, 70))
    glow = glow.filter(ImageFilter.GaussianBlur(S * 0.08))
    img = Image.alpha_composite(img, Image.composite(glow, Image.new("RGBA", (S, S), (0, 0, 0, 0)), mask))
    d = ImageDraw.Draw(img)

    cx, cy = S / 2, S / 2
    # 芯片引脚
    pin_len, pin_w = int(S * 0.065), int(S * 0.042)
    chip = int(S * 0.26)  # 半宽
    pin_color = (186, 230, 253, 240)
    for i in (-1, 0, 1):
        off = i * int(S * 0.095)
        # 上下
        for sign in (-1, 1):
            x0 = cx + off
            y_outer = cy + sign * (chip + pin_len)
            y_inner = cy + sign * (chip - int(S * 0.005))
            d.rounded_rectangle(
                (x0 - pin_w // 2, min(y_outer, y_inner), x0 + pin_w // 2, max(y_outer, y_inner)),
                radius=pin_w // 2,
                fill=pin_color,
            )
        # 左右
        for sign in (-1, 1):
            y0 = cy + off
            x_outer = cx + sign * (chip + pin_len)
            x_inner = cx + sign * (chip - int(S * 0.005))
            d.rounded_rectangle(
                (min(x_outer, x_inner), y0 - pin_w // 2, max(x_outer, x_inner), y0 + pin_w // 2),
                radius=pin_w // 2,
                fill=pin_color,
            )

    # 芯片主体：深色玻璃 + 亮边
    border = int(S * 0.03)
    d.rounded_rectangle(
        (cx - chip, cy - chip, cx + chip, cy + chip),
        radius=int(S * 0.12),
        fill=(7, 17, 34, 255),
        outline=(103, 232, 249, 255),
        width=border,
    )
    # 内侧高光细线
    inset = int(S * 0.028)
    d.rounded_rectangle(
        (cx - chip + inset, cy - chip + inset, cx + chip - inset, cy + chip - inset),
        radius=int(S * 0.095),
        outline=(56, 189, 248, 90),
        width=max(2, int(S * 0.006)),
    )

    # 字母 S
    font = None
    for fp in (r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\bahnschrift.ttf", r"C:\Windows\Fonts\arialbd.ttf"):
        try:
            font = ImageFont.truetype(fp, int(S * 0.30))
            break
        except Exception:
            continue
    if font is None:
        font = ImageFont.load_default()
    text = "S"
    bbox = d.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    d.text((cx - tw / 2 - bbox[0], cy - th / 2 - bbox[1] - S * 0.008), text, font=font, fill=(240, 249, 255, 255))

    # 右下角绿色状态点
    r = int(S * 0.085)
    px, py = int(S * 0.745), int(S * 0.745)
    d.ellipse((px - r - S * 0.022, py - r - S * 0.022, px + r + S * 0.022, py + r + S * 0.022), fill=(8, 17, 33, 255))
    d.ellipse((px - r, py - r, px + r, py + r), fill=(52, 211, 153, 255))
    d.ellipse((px - r * 0.45, py - r * 0.55, px + r * 0.05, py - r * 0.05), fill=(209, 250, 229, 180))

    return img


def main():
    big = make_icon(1024)
    icon256 = big.resize((256, 256), Image.LANCZOS)
    icon256.save(ASSETS / "app.png")
    icon256.save(ASSETS / "app.ico", format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)])
    print("saved", ASSETS / "app.ico", ASSETS / "app.png")


if __name__ == "__main__":
    main()
