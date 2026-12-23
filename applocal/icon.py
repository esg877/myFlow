"""Ícone de bandeja: uma letra sobre fundo arredondado, cor conforme o status."""
from __future__ import annotations

from PIL import Image, ImageDraw, ImageFont

# Paleta pastel (união dos estados de myFlow e MainBrain). Estenda via `palette=`.
DEFAULT_PALETTE = {
    "idle":      (163, 196, 230, 255),   # azul suave (ocioso)
    "running":   (157, 211, 191, 255),   # menta (ativo)
    "recording": (227, 143, 143, 255),   # vermelho suave (gravando)
    "busy":      (230, 204, 160, 255),   # âmbar (processando)
    "paused":    (230, 204, 160, 255),   # âmbar (pausado)
    "error":     (227, 163, 171, 255),   # rosa suave (erro)
    "off":       (120, 122, 132, 255),   # cinza (desligado)
    "stopped":   (120, 122, 132, 255),   # cinza (parado)
}
INK = (26, 28, 34, 255)

_FONT_CANDIDATES = ("segoeuib.ttf", "arialbd.ttf", "arial.ttf", "DejaVuSans-Bold.ttf")


def make_status_icon(letter: str = "M", status: str = "running",
                     palette: dict | None = None, size: int = 64,
                     ink=INK) -> Image.Image:
    colors = {**DEFAULT_PALETTE, **(palette or {})}
    color = colors.get(status, DEFAULT_PALETTE["off"])

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([3, 3, size - 3, size - 3], radius=max(6, size // 5), fill=color)

    font = None
    for name in _FONT_CANDIDATES:
        try:
            font = ImageFont.truetype(name, int(size * 0.62))
            break
        except OSError:
            continue
    if font is None:
        font = ImageFont.load_default()

    text = (letter or "?")[:1].upper()
    bbox = d.textbbox((0, 0), text, font=font)
    w, h = bbox[2] - bbox[0], bbox[3] - bbox[1]
    d.text(((size - w) / 2 - bbox[0], (size - h) / 2 - bbox[1] - size * 0.03),
           text, fill=ink, font=font)
    return img
