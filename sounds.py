"""Beeps multiplataforma gerados com sounddevice (substitui o winsound)."""

import numpy as np
import sounddevice as sd

_RATE = 16000


def beep(freq: int, ms: int = 120) -> None:
    try:
        t = np.linspace(0, ms / 1000, int(_RATE * ms / 1000), False)
        tone = (0.3 * np.sin(2 * np.pi * freq * t)).astype(np.float32)
        fade = max(1, len(tone) // 10)  # rampa para evitar estalos
        tone[:fade] *= np.linspace(0, 1, fade)
        tone[-fade:] *= np.linspace(1, 0, fade)
        sd.play(tone, _RATE)
    except Exception:
        pass
