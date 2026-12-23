"""Insere o texto no aplicativo ativo via clipboard + Ctrl+V, preservando o clipboard anterior.

No Linux é preciso ter o xclip instalado (sudo apt install xclip) para o pyperclip funcionar.
"""

import time

import pyperclip

import hotkeys


def inject_text(text: str) -> None:
    if not text:
        return
    try:
        previous = pyperclip.paste()
    except Exception:
        previous = None

    pyperclip.copy(text)
    time.sleep(0.05)
    hotkeys.send_paste()
    time.sleep(0.3)

    if previous is not None:
        try:
            pyperclip.copy(previous)
        except Exception:
            pass
