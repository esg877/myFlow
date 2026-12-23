"""applocal — kit comum para apps de desktop locais.

Peças reaproveitadas de myFlow e MainBrain:
- icon:      ícone de bandeja "letra + cor por status".
- logs:      logger rotativo em pasta de estado do SO (fora do Dropbox).
- autostart: iniciar com o sistema (registro no Windows / .desktop no Linux).
- tray:      bandeja genérica, dirigida por config (status + menu dinâmico).
- service:   supervisor de subprocesso (ligar/pausar/reiniciar/desligar + logs).
"""
from . import autostart, logs
from .icon import DEFAULT_PALETTE, make_status_icon
from .service import ProcessService
from .tray import TrayController

__all__ = [
    "autostart", "logs",
    "make_status_icon", "DEFAULT_PALETTE",
    "ProcessService", "TrayController",
]
__version__ = "0.1.0"
