"""Diagnóstico da máquina: detecta hardware e gera config.machine-<hostname>.json.

O myFlow roda isso automaticamente na primeira execução em uma máquina nova.
Para re-executar manualmente (ex.: trocou de GPU): python diagnose.py

O arquivo gerado contém apenas ajustes específicos DESTA máquina e é aplicado por cima
do config.json (compartilhado via Dropbox) na inicialização. Assim, máquinas diferentes
podem ter parâmetros diferentes sem conflito de sincronização.
"""

import json
import logging
import os
import socket
import subprocess
import sys
from pathlib import Path

import requests

log = logging.getLogger("myflow")

BASE_DIR = Path(__file__).resolve().parent
VRAM_MIN_MB = 6144  # abaixo disso, Ollama em CPU (GPUs pequenas derrubam o llama-server)


def machine_config_path() -> Path:
    return BASE_DIR / f"config.machine-{socket.gethostname()}.json"


def deep_merge(base: dict, override: dict) -> dict:
    """Novo dict com override aplicado sobre base (recursivo). Chaves iniciadas em _ são ignoradas."""
    result = dict(base)
    for key, value in override.items():
        if key.startswith("_"):
            continue
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


# ---- sondas de hardware/ambiente ----

def _gpu_info() -> tuple[str | None, int]:
    """(nome, VRAM em MB) da primeira GPU NVIDIA, ou (None, 0)."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10)
        if out.returncode == 0 and out.stdout.strip():
            name, mem = out.stdout.strip().splitlines()[0].rsplit(",", 1)
            return name.strip(), int(mem.strip())
    except Exception:
        pass
    return None, 0


def _ram_gb() -> float:
    if sys.platform == "win32":
        import ctypes

        class MemoryStatusEx(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        stat = MemoryStatusEx()
        stat.dwLength = ctypes.sizeof(stat)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
        return stat.ullTotalPhys / 2**30
    try:
        meminfo = Path("/proc/meminfo").read_text()
        kb = int(next(line for line in meminfo.splitlines() if line.startswith("MemTotal")).split()[1])
        return kb / 2**20
    except Exception:
        return 0.0


def _has_microphone() -> bool:
    try:
        import sounddevice as sd
        return any(d["max_input_channels"] > 0 for d in sd.query_devices())
    except Exception:
        return False


def _ollama_models(url: str) -> list[str] | None:
    """Lista de modelos instalados, ou None se o Ollama não responde."""
    try:
        resp = requests.get(f"{url.rstrip('/')}/api/tags", timeout=4)
        return [m["name"] for m in resp.json().get("models", [])]
    except Exception:
        return None


def _has_internet() -> bool:
    try:
        requests.head("https://www.gstatic.com/generate_204", timeout=4)
        return True
    except Exception:
        return False


# ---- diagnóstico ----

def run_diagnostic(config: dict) -> tuple[str, dict]:
    """Retorna (relatório legível, overrides para o arquivo da máquina)."""
    lines = [f"Diagnóstico de {socket.gethostname()} ({sys.platform})"]
    overrides: dict = {"_machine": socket.gethostname(),
                       "_note": "gerado por diagnose.py; re-execute-o se o hardware mudar"}

    cores = os.cpu_count() or 1
    ram = _ram_gb()
    lines.append(f"  CPU: {cores} núcleos | RAM: {ram:.0f} GB")

    gpu_name, vram = _gpu_info()
    if gpu_name:
        lines.append(f"  GPU: {gpu_name} ({vram} MB VRAM)")
        if vram < VRAM_MIN_MB:
            lines.append(f"    -> VRAM < {VRAM_MIN_MB} MB: Ollama forçado a CPU (num_gpu: 0)")
            overrides["ollama"] = {"options": {"num_gpu": 0}}
        else:
            lines.append("    -> VRAM suficiente: Ollama usará a GPU automaticamente")
    else:
        lines.append("  GPU NVIDIA: não detectada (tudo roda em CPU)")

    lines.append(f"  Microfone: {'OK' if _has_microphone() else 'NÃO ENCONTRADO — conecte um para ditar'}")

    models = _ollama_models(config["ollama"]["url"])
    if models is None:
        lines.append("  Ollama: não está rodando (necessário só se a limpeza Ollama estiver ativa)")
    else:
        lines.append(f"  Ollama: OK ({len(models)} modelos)")
        if config["ollama"]["enabled"] and config["ollama"]["model"] not in models:
            lines.append(f"    -> AVISO: modelo '{config['ollama']['model']}' não instalado; "
                         f"rode: ollama pull {config['ollama']['model']}")

    internet = _has_internet()
    lines.append(f"  Internet: {'OK' if internet else 'SEM CONEXÃO'}")
    if config.get("gemini", {}).get("enabled"):
        if not config["gemini"].get("api_key"):
            lines.append("    -> AVISO: Gemini ativo sem API key (cai no regex)")
        elif not internet:
            lines.append("    -> AVISO: Gemini ativo sem internet (cai no regex)")

    return "\n".join(lines), overrides


def ensure_machine_config(config: dict) -> dict:
    """Retorna os overrides desta máquina; na primeira execução, roda o diagnóstico e os cria."""
    path = machine_config_path()
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    log.info("Primeira execução nesta máquina — rodando diagnóstico...")
    report, overrides = run_diagnostic(config)
    path.write_text(json.dumps(overrides, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("%s", report)
    log.info("Ajustes salvos em %s", path.name)
    return overrides


if __name__ == "__main__":
    cfg = json.loads((BASE_DIR / "config.json").read_text(encoding="utf-8"))
    report, overrides = run_diagnostic(cfg)
    machine_config_path().write_text(json.dumps(overrides, ensure_ascii=False, indent=2), encoding="utf-8")
    print(report)
    print(f"\nAjustes salvos em {machine_config_path().name}")
