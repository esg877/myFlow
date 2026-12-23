"""Logger rotativo, gravado na pasta de estado do SO (fora de pastas sincronizadas).

Lição do myFlow: apps que iniciam com o sistema rodam sob `pythonw` (sem console),
então log em arquivo é essencial; e ele não deve ficar dentro de pasta do Dropbox
(evita conflitos de sync).
"""
from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path


def log_dir(app_name: str) -> Path:
    """Windows: %LOCALAPPDATA%\\<app>;  Linux/macOS: ~/.local/state/<app>."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    else:
        base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    d = Path(base) / app_name
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_logger(app_name: str, filename: str | None = None, level: int = logging.INFO,
               max_bytes: int = 1_000_000, backups: int = 2,
               to_console: bool = True) -> logging.Logger:
    filename = filename or f"{app_name.lower()}.log"
    path = log_dir(app_name) / filename
    logger = logging.getLogger(app_name)
    logger.setLevel(level)

    if not any(isinstance(h, RotatingFileHandler) for h in logger.handlers):
        fh = RotatingFileHandler(path, maxBytes=max_bytes, backupCount=backups,
                                 encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(fh)
        if to_console and sys.stdout is not None:  # pythonw não tem stdout
            ch = logging.StreamHandler()
            ch.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
            logger.addHandler(ch)

    logger.log_path = path  # conveniência: caminho do arquivo
    return logger
