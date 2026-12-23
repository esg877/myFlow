"""Watchdog do myFlow (Windows): sobe o app de novo se o processo sumiu.

Não faz parte do app — é executado pela tarefa agendada "myFlow Watchdog" (a cada 2 min,
via pythonw, sem janela; instalada por instalar_watchdog.ps1). Não importa nada pesado:
roda centenas de vezes por dia.

O myFlow DEVE estar rodando quando as duas condições valem:
  1. "Iniciar junto com o Windows" está ligado (painel de Configurações), e
  2. o usuário não clicou em "Sair" na bandeja (marcador `parado_pelo_usuario`,
     criado por myflow._menu_quit e apagado no próximo start do app).
Fora disso o watchdog não faz nada. Cada reinício fica registrado em
%LOCALAPPDATA%\\myFlow\\watchdog.log.
"""

import os
import subprocess
import sys
import time
from pathlib import Path

import psutil

APP_DIR = Path(__file__).resolve().parent
SCRIPT = APP_DIR / "myflow.py"
# mesma pasta de myflow._log_path() / myflow._quit_flag() — manter em sincronia
STATE_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "myFlow"
QUIT_FLAG = STATE_DIR / "parado_pelo_usuario"
LOG = STATE_DIR / "watchdog.log"

# logo após o login o próprio autostart (HKCU\...\Run) ainda vai subir o app; agir antes
# criaria uma segunda instância (dois hooks de teclado = cada ditado colado duas vezes)
LOGON_GRACE_SECONDS = 180

DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000


def _log(message: str) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        if LOG.exists() and LOG.stat().st_size > 200_000:
            LOG.write_text("".join(LOG.read_text(encoding="utf-8").splitlines(True)[-200:]),
                           encoding="utf-8")
        with LOG.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%d/%m %H:%M:%S')} {message}\n")
    except OSError:
        pass


def _same_file(arg: str, cwd: str | None) -> bool:
    path = Path(arg)
    if not path.is_absolute():
        if cwd is None:
            return True  # não deu para resolver: na dúvida, considera que é o app
        path = Path(cwd) / path
    return os.path.normcase(os.path.abspath(path)) == os.path.normcase(str(SCRIPT))


def is_running() -> bool:
    """Há algum python/pythonw executando ESTE myflow.py? (a máquina tem outros apps de
    bandeja em pythonw, então só o nome do processo não basta)"""
    for proc in psutil.process_iter(["name"]):
        name = (proc.info["name"] or "").lower()
        if not name.startswith("python"):
            continue
        # linha de comando só dos python*: pedir a de todos os processos custa ~3 s
        try:
            cmdline = proc.cmdline()
        except (psutil.Error, OSError):
            continue
        args = [a for a in cmdline if a.lower().endswith("myflow.py")]
        if not args:
            continue
        try:
            cwd = proc.cwd()
        except (psutil.Error, OSError):
            cwd = None
        if any(_same_file(a, cwd) for a in args):
            return True
    return False


def _session_age_seconds() -> float:
    """Idade do explorer.exe mais novo do usuário — aproximação de 'há quanto tempo logou'."""
    me = psutil.Process().username()
    newest = 0.0
    for proc in psutil.process_iter(["name"]):
        if (proc.info["name"] or "").lower() != "explorer.exe":
            continue
        try:
            if proc.username() == me:
                newest = max(newest, proc.create_time())
        except (psutil.Error, OSError):
            continue
    return time.time() - newest if newest else float("inf")


def _autostart_enabled() -> bool:
    sys.path.insert(0, str(APP_DIR))
    import autostart  # só aqui: puxa o applocal (pystray/PIL), caro para rodar a cada 2 min
    return autostart.is_enabled()


def start() -> int:
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    cmd = [str(pythonw if pythonw.exists() else exe), str(SCRIPT)]
    flags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    try:
        # fora do job da tarefa agendada, para o app não morrer com ela
        proc = subprocess.Popen(cmd, cwd=str(APP_DIR), close_fds=True,
                                creationflags=flags | CREATE_BREAKAWAY_FROM_JOB)
    except OSError:
        proc = subprocess.Popen(cmd, cwd=str(APP_DIR), close_fds=True, creationflags=flags)
    return proc.pid


def main() -> None:
    if is_running():
        return
    if QUIT_FLAG.exists():
        return  # o usuário fechou pelo menu; quem reabre é ele
    if _session_age_seconds() < LOGON_GRACE_SECONDS:
        return
    if not _autostart_enabled():
        return
    pid = start()
    _log(f"myFlow não estava rodando; reiniciado (PID {pid}).")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001 — pythonw não tem console; o log é o único rastro
        _log(f"ERRO no watchdog: {exc!r}")
        raise
