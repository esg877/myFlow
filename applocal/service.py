"""Supervisor de subprocesso: ligar / pausar / reiniciar / desligar + logs.

Generalização da lógica de bandeja do MainBrain. "Pausar" suspende o processo
(via ntdll no Windows). Logs vão para um arquivo com rotação por tamanho, com a
saída do filho forçada a UTF-8.
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000


class ProcessService:
    def __init__(self, cmd: list[str], cwd=None, log_path=None,
                 log_max_bytes: int = 1_000_000):
        self.cmd = cmd
        self.cwd = str(cwd) if cwd else None
        self.log_path = Path(log_path) if log_path else None
        self.log_max_bytes = log_max_bytes
        self.proc: subprocess.Popen | None = None
        self.paused = False
        self._logf = None
        self._nt = None
        if sys.platform == "win32":
            self._nt = ctypes.WinDLL("ntdll")
            self._nt.NtSuspendProcess.argtypes = [ctypes.c_void_p]
            self._nt.NtResumeProcess.argtypes = [ctypes.c_void_p]

    # -- estado --
    def is_running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def status(self) -> str:
        if not self.is_running():
            return "stopped"
        return "paused" if self.paused else "running"

    # -- ciclo de vida --
    def start(self):
        if self.is_running():
            return
        kwargs = {}
        if self.log_path:
            self._rotate_log()
            self._logf = open(self.log_path, "a", encoding="utf-8",
                              errors="replace", buffering=1)
            self._logf.write(f"\n===== iniciado em {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n")
            self._logf.flush()
            kwargs["stdout"] = self._logf
            kwargs["stderr"] = subprocess.STDOUT
        env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        flags = CREATE_NO_WINDOW if sys.platform == "win32" else 0
        self.proc = subprocess.Popen(self.cmd, cwd=self.cwd, env=env,
                                     creationflags=flags, **kwargs)
        self.paused = False

    def stop(self):
        if self.is_running():
            if self.paused:
                self.resume()
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None
        self.paused = False
        self._close_log()

    def restart(self):
        self.stop()
        time.sleep(0.4)
        self.start()

    # -- pausa (Windows) --
    def pause(self):
        if self.is_running() and self._nt:
            self._nt.NtSuspendProcess(int(self.proc._handle))
            self.paused = True

    def resume(self):
        if self.proc is not None and self._nt:
            self._nt.NtResumeProcess(int(self.proc._handle))
            self.paused = False

    def toggle_pause(self):
        (self.resume if self.paused else self.pause)()

    # -- logs --
    def _rotate_log(self):
        try:
            if (self.log_path and self.log_path.exists()
                    and self.log_path.stat().st_size > self.log_max_bytes):
                bak = self.log_path.with_name(self.log_path.name + ".1")
                if bak.exists():
                    bak.unlink()
                self.log_path.replace(bak)
        except OSError:
            pass

    def open_log(self):
        if not self.log_path:
            return
        if not self.log_path.exists():
            self.log_path.write_text("(sem logs ainda)\n", encoding="utf-8")
        if sys.platform == "win32":
            os.startfile(str(self.log_path))
        else:
            subprocess.Popen(["xdg-open", str(self.log_path)])

    def clear_log(self):
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        try:
            if self._logf:
                self._logf.truncate(0)
                self._logf.write(f"===== logs limpos em {stamp} =====\n")
                self._logf.flush()
            elif self.log_path:
                self.log_path.write_text(f"===== logs limpos em {stamp} =====\n",
                                         encoding="utf-8")
            if self.log_path:
                bak = self.log_path.with_name(self.log_path.name + ".1")
                if bak.exists():
                    bak.unlink()
        except OSError:
            pass

    def _close_log(self):
        if self._logf:
            try:
                self._logf.close()
            except OSError:
                pass
            self._logf = None
