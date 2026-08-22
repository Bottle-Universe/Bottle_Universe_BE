"""테스트용 합성 라벨 이미지 생성기.

데이터셋에 존재하는 술을 흉내낸 라벨 PNG를 만든다. 텍스트가 또렷해
실제 Vision-LLM이 읽어낼 수 있다. (실제 라벨 사진 대용/스모크 테스트용)

  python tools/make_labels.py            # samples/ 에 PNG 생성
"""
from __future__ import annotations
import os
from PIL import Image, ImageDraw, ImageFont

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT_R = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"

# (파일명, 배경, 강조선, [(텍스트, 크기, 볼드), ...])
LABELS = [
    ("macallan_fineoak_17", (28, 24, 22), (196, 158, 92), [
        ("THE MACALLAN", 46, True), ("FINE OAK", 30, False),
        ("17 YEARS OLD", 30, True), ("Single Malt Scotch Whisky", 20, False),
        ("43% ABV", 22, False)]),
    ("laphroaig_10", (18, 30, 34), (220, 220, 210), [
        ("LAPHROAIG", 48, True), ("ISLAY SINGLE MALT", 22, False),
        ("10 YEARS OLD", 30, True), ("Scotch Whisky", 20, False),
        ("40% ABV", 22, False)]),
    ("longtrail_ale", (36, 60, 34), (240, 224, 150), [
        ("LONG TRAIL", 46, True), ("ALE", 40, True),
        ("Vermont, USA", 20, False), ("5.0% ABV", 22, False)]),
    ("rainstorm_pinotgris", (40, 40, 52), (210, 205, 225), [
        ("RAINSTORM", 44, True), ("2013 PINOT GRIS", 30, True),
        ("Willamette Valley", 22, False), ("Oregon", 20, False),
        ("12.5% ABV", 22, False)]),
]

W, H = 520, 720


def make(name, bg, accent, lines, out_dir):
    img = Image.new("RGB", (W, H), bg)
    d = ImageDraw.Draw(img)
    # 라벨 테두리
    d.rectangle([26, 26, W - 26, H - 26], outline=accent, width=4)
    total = sum(sz + 26 for _, sz, _ in lines)
    y = (H - total) // 2
    for text, sz, bold in lines:
        font = ImageFont.truetype(FONT if bold else FONT_R, sz)
        w = d.textlength(text, font=font)
        d.text(((W - w) / 2, y), text, font=font, fill=accent)
        y += sz + 26
    path = os.path.join(out_dir, f"{name}.png")
    img.save(path)
    return path


def main():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out_dir = os.path.join(root, "samples")
    os.makedirs(out_dir, exist_ok=True)
    for name, bg, accent, lines in LABELS:
        print("saved", make(name, bg, accent, lines, out_dir))


if __name__ == "__main__":
    main()
