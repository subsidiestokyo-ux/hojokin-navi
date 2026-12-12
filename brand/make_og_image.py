"""SNSでシェアされたときに出る画像（OGP、1200×630）。
LINEの背景画像（line_cover.png、2000×1270）の中央を 1.9:1 で切り抜いて作る。先に make_line_cover.py を実行しておく。"""
from pathlib import Path
from PIL import Image

OUT = Path(__file__).resolve().parent
img = Image.open(OUT / "line_cover.png")
w = img.width
h = round(w * 630 / 1200)          # 2000 → 1050
top = (img.height - h) // 2 + 20   # 文字とバッジが真ん中に来るよう少し下げる
img.crop((0, top, w, top + h)).resize((1200, 630), Image.LANCZOS).save(OUT / "og_image.png", optimize=True)
print("ok")
