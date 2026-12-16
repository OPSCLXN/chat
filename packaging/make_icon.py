"""Genere packaging/chat.ico (meme logo que l'interface : bulle blanche sur degrade)."""
from pathlib import Path
from PIL import Image, ImageDraw

def logo(size: int) -> Image.Image:
    s = size * 4                                   # sur-echantillonnage pour lisser
    grad = Image.new("RGBA", (s, s))
    a, b = (0x7B, 0x61, 0xFF), (0xC0, 0x46, 0xD8)
    px = grad.load()
    for y in range(s):
        for x in range(s):
            t = (x + y) / (2 * (s - 1))
            px[x, y] = tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3)) + (255,)
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, s - 1, s - 1), radius=int(s * 0.3), fill=255)
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    img.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(img)
    l, t, r, bt = s * 0.24, s * 0.27, s * 0.76, s * 0.66
    d.rounded_rectangle((l, t, r, bt), radius=int(s * 0.12), fill="white")
    d.polygon([(l + s * 0.04, bt - s * 0.08), (l + s * 0.02, bt + s * 0.12), (l + s * 0.22, bt - s * 0.02)], fill="white")
    return img.resize((size, size), Image.LANCZOS)

out = Path(__file__).with_name("chat.ico")
big = logo(256)
big.save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
big.save(out.with_suffix(".png"))
print("icone :", out)
