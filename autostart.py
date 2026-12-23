"""Registro do myFlow na inicialização — agora sobre o pacote comum `applocal`.

Mantém a MESMA API pública de antes (is_enabled / set_enabled / refresh), para os
chamadores (settings_ui, myflow) não precisarem mudar. Toda a lógica de registro
(HKCU\\...\\Run no Windows, .desktop XDG no Linux) vive em `applocal.autostart`.
"""
import sys
from pathlib import Path

# pacote comum compartilhado (../_shared/applocal)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "_shared" / "applocal"))
from applocal import autostart as _a

APP_NAME = "myFlow"
_SCRIPT = str(Path(__file__).resolve().parent / "myflow.py")


def is_enabled() -> bool:
    return _a.is_enabled(APP_NAME)


def set_enabled(enable: bool) -> None:
    if enable:
        _a.enable(APP_NAME, _SCRIPT)
    else:
        _a.disable(APP_NAME)


def refresh() -> None:
    """Re-registra o autostart se a pasta do app (ou o Python) mudou de lugar."""
    _a.refresh(APP_NAME, _SCRIPT)
