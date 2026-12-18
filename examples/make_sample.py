"""Draw examples/sample.png: a small flow chart with boxes, labels, an arrow, a dashed line and a shaded icon."""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

SANS = "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"
BOLD = "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"


def main() -> None:
    image = Image.new("RGB", (1280, 720), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    title, label = ImageFont.truetype(BOLD, 40), ImageFont.truetype(SANS, 28)
    draw.text((640, 70), "Sample pipeline", font=title, fill=(30, 30, 30), anchor="mm")
    boxes = [((120, 260, 400, 420), (219, 234, 254), "Input image"),
             ((500, 260, 780, 420), (220, 252, 231), "Refine"),
             ((880, 260, 1160, 420), (254, 243, 199), "Editable slide")]
    for box, fill, text in boxes:
        draw.rounded_rectangle(box, 18, fill=fill, outline=(55, 65, 81), width=3)
        draw.text(((box[0] + box[2]) // 2, (box[1] + box[3]) // 2), text, font=label, fill=(17, 24, 39), anchor="mm")
    for x0, x1 in ((400, 500), (780, 880)):
        draw.line((x0, 340, x1 - 14, 340), fill=(55, 65, 81), width=4)
        draw.polygon([(x1, 340), (x1 - 18, 330), (x1 - 18, 350)], fill=(55, 65, 81))
    for x in range(260, 1020, 24):
        draw.line((x, 520, x + 12, 520), fill=(220, 38, 38), width=3)
    draw.text((640, 560), "feedback (dashed)", font=label, fill=(220, 38, 38), anchor="mm")
    draw.ellipse((600, 140, 680, 220), fill=(96, 165, 250), outline=(30, 64, 175), width=3)
    draw.polygon([(640, 155), (662, 200), (618, 200)], fill=(255, 255, 255))
    image.save(Path(__file__).with_name("sample.png"))


if __name__ == "__main__":
    main()
