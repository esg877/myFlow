"""Modo reunião do myFlow: grava microfone + áudio do sistema em disco, por horas, e
entrega a gravação ao servidor de reuniões (transcrição, ata e tarefas ficam lá).

Isolado do ditado de propósito: nada aqui toca a máquina de estados IDLE/RECORDING/
PROCESSING do myflow.py. Uma falha neste módulo não pode derrubar o ditado — por isso
`soundcard`/`soundfile` são importados sob demanda e todo ponto de entrada tem try/except.

Arquivos de cada reunião (FORA do Dropbox, em %LOCALAPPDATA%\\myFlow\\reunioes\\<data-hora>):
  audio.flac       estéreo 16 kHz 24 bits — canal 0 = microfone, canal 1 = som do sistema
  levels.json      rms e pico de cada canal a cada 0,5 s (o servidor usa para saber quem falou)
  meta.json        cliente, título, idioma, modo, horários, dispositivos, lacunas de captura
  transcript.json  só no modo local (Whisper nesta máquina; o áudio não sai do PC)

Threads: 1 por canal de captura, 1 escritor em disco e 1 "guardiã" do COM (ver _soundcard).
Tkinter só na thread principal, sempre via app._ui_queue (mesma regra do resto do app).
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import queue
import shutil
import socket
import threading
import time
import uuid
from pathlib import Path

import numpy as np

log = logging.getLogger("myflow")

RATE = 16000
BLOCK = RATE // 2          # o escritor grava (e mede níveis) em blocos de 0,5 s
MARGIN = RATE              # 1 s de folga entre o relógio e o que já foi gravado
MIC, SYS = 0, 1
CH_NAMES = ("microfone", "sistema")
SILENT = 5e-5              # pico abaixo disto = canal sem sinal algum
NO_CLIENT = "(a classificar)"   # reunião iniciada pelo atalho: o cliente é definido depois, na web

DEFAULTS = {
    "server_url": "",       # ex.: http://127.0.0.1:8710 — vazio = só grava em disco
    "token": "",
    "microphone": "",       # trecho do nome do dispositivo; vazio = padrão do sistema
    "speaker": "",          # saída cujo som será captado; vazio = padrão do sistema
    "hotkey": "",           # atalho: inicia direto a gravação padrão (só Windows por ora)
    "language": "pt",       # auto | pt | en — padrão do atalho e do diálogo
    "mode": "online",       # online (áudio vai ao servidor) | local (Whisper aqui)
    "live": True,           # no modo online: rascunho da transcrição durante a reunião
    "keep_sent_days": 7,    # cópia local de reunião já enviada
    "keep_local_days": 30,  # áudio de reunião processada localmente
}


def settings(config: dict) -> dict:
    return {**DEFAULTS, **(config.get("meeting") or {})}


def data_dir() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
    else:
        base = Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local" / "state")))
    directory = base / "myFlow" / "reunioes"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _write_json(path: Path, obj) -> None:
    """Gravação atômica: um crash no meio não deixa o arquivo pela metade."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


# ---- soundcard sob demanda ----
# No Windows o soundcard inicializa o COM na thread que o importa. Se essa thread morrer,
# as demais perdem o COM. Por isso o import acontece numa thread guardiã que nunca termina
# (e não na principal, para não interferir com Tkinter/pystray).

_sc = None
_sc_error: Exception | None = None
_sc_ready = threading.Event()
_sc_lock = threading.Lock()
_sc_started = False


def _sc_keeper() -> None:
    global _sc, _sc_error
    try:
        import warnings

        import soundcard as sc
        warnings.filterwarnings("ignore", category=sc.SoundcardRuntimeWarning)
        _sc = sc
    except Exception as exc:  # noqa: BLE001
        _sc_error = exc
    finally:
        _sc_ready.set()
    threading.Event().wait()  # mantém o COM vivo enquanto o app existir


def _soundcard():
    global _sc_started
    with _sc_lock:
        if not _sc_started:
            _sc_started = True
            threading.Thread(target=_sc_keeper, name="meeting-com", daemon=True).start()
    if not _sc_ready.wait(30) or _sc is None:
        raise RuntimeError(f"biblioteca de captura indisponível ({_sc_error or 'tempo esgotado'}); "
                           "rode: pip install soundcard soundfile")
    return _sc


def describe_devices(cfg: dict) -> tuple[str, str]:
    """Nomes do microfone e da saída que seriam usados agora (para mostrar no diálogo)."""
    sc = _soundcard()
    mic = sc.get_microphone(cfg["microphone"]) if cfg["microphone"] else sc.default_microphone()
    spk = sc.get_speaker(cfg["speaker"]) if cfg["speaker"] else sc.default_speaker()
    return mic.name, spk.name


def list_devices() -> tuple[list[str], list[str]]:
    """Nomes dos microfones e das saídas de som disponíveis (para o painel de configurações)."""
    sc = _soundcard()
    return [m.name for m in sc.all_microphones()], [s.name for s in sc.all_speakers()]


# ---- gravador ----

class MeetingRecorder:
    def __init__(self, folder: Path, meta: dict, mic_name: str = "", speaker_name: str = ""):
        self.folder = folder
        self.meta = meta
        self._names = (mic_name, speaker_name)
        self._buf: list[list[np.ndarray]] = [[], []]
        self._buf_len = [0, 0]
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._writer_thread: threading.Thread | None = None
        self._t0 = 0.0
        self.frames_written = 0
        self.events: list[dict] = []
        self.rms: list[list[float]] = [[], []]
        self.peak: list[list[float]] = [[], []]
        self.devices = ["", ""]
        self.error: str | None = None
        self.live: "LiveFeeder | None" = None   # derivação para o rascunho ao vivo (opcional)

    # -- API --

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self._t0 if self._t0 else 0.0

    def max_peak(self, ch: int, last_seconds: float | None = None) -> float:
        peaks = self.peak[ch]
        if last_seconds:
            peaks = peaks[-int(last_seconds * RATE / BLOCK):]
        return max(peaks, default=0.0)

    def start(self) -> None:
        import soundfile  # noqa: F401 — falha cedo (e com mensagem clara) se não instalado
        _soundcard()
        self.folder.mkdir(parents=True, exist_ok=True)
        self._t0 = time.monotonic()
        self._save_sidecars()
        for ch in (MIC, SYS):
            th = threading.Thread(target=self._capture, args=(ch,), name=f"meeting-{CH_NAMES[ch]}",
                                  daemon=True)
            th.start()
            self._threads.append(th)
        self._writer_thread = threading.Thread(target=self._writer, name="meeting-writer", daemon=True)
        self._writer_thread.start()

    def stop(self) -> None:
        """Encerra a captura e fecha o arquivo. Bloqueia por ~1 s."""
        self._stop.set()
        if self._writer_thread:
            self._writer_thread.join(timeout=30)

    # -- captura (1 thread por canal) --

    def _open(self, ch: int):
        sc = _soundcard()
        name = self._names[ch]
        if ch == MIC:
            try:
                dev = sc.get_microphone(name) if name else sc.default_microphone()
            except Exception:  # noqa: BLE001 — nome configurado não existe mais
                dev = sc.default_microphone()
        else:
            try:
                spk = sc.get_speaker(name) if name else sc.default_speaker()
            except Exception:  # noqa: BLE001
                spk = sc.default_speaker()
            dev = sc.get_microphone(id=spk.id, include_loopback=True)
        self.devices[ch] = dev.name
        return dev

    def _capture(self, ch: int) -> None:
        while not self._stop.is_set():
            try:
                dev = self._open(ch)
                with dev.recorder(samplerate=RATE, channels=1, blocksize=RATE // 10) as rec:
                    while not self._stop.is_set():
                        data = rec.record(numframes=RATE // 10)
                        mono = np.asarray(data, dtype=np.float32).reshape(-1)
                        with self._lock:
                            self._buf[ch].append(mono)
                            self._buf_len[ch] += len(mono)
            except Exception as exc:  # noqa: BLE001 — dispositivo removido, driver etc.
                if self._stop.is_set():
                    break
                log.warning("Reunião: falha na captura do %s (%s); tentando de novo.", CH_NAMES[ch], exc)
                self._add_event(ch, "erro_captura", self.elapsed, 0.0, str(exc)[:200])
                self._stop.wait(2.0)

    def _take(self, ch: int, n: int) -> tuple[np.ndarray, int]:
        """Retira n amostras do buffer do canal; completa com zeros o que faltar."""
        parts, got = [], 0
        with self._lock:
            buf = self._buf[ch]
            while buf and got < n:
                head = buf[0]
                need = n - got
                if len(head) <= need:
                    parts.append(buf.pop(0))
                    got += len(head)
                else:
                    parts.append(head[:need])
                    buf[0] = head[need:]
                    got += need
            self._buf_len[ch] -= got
            # buffer crescendo sem parar (relógio do dispositivo adiantado): descarta o excesso
            if self._buf_len[ch] > 3 * RATE:
                drop = self._buf_len[ch] - RATE
                dropped = 0
                while buf and dropped + len(buf[0]) <= drop:
                    dropped += len(buf.pop(0))
                self._buf_len[ch] -= dropped
        missing = n - got
        if missing:
            parts.append(np.zeros(missing, dtype=np.float32))
        return (np.concatenate(parts) if parts else np.zeros(n, dtype=np.float32)), missing

    def _add_event(self, ch: int, kind: str, t: float, dur: float, detail: str = "") -> None:
        last = self.events[-1] if self.events else None
        if (last and last["channel"] == CH_NAMES[ch] and last["type"] == kind
                and abs(last["t"] + last["dur"] - t) < 0.75):
            last["dur"] = round(last["dur"] + dur, 2)  # emenda lacunas contíguas
            return
        self.events.append({"channel": CH_NAMES[ch], "type": kind, "t": round(t, 2),
                            "dur": round(dur, 2), **({"detail": detail} if detail else {})})

    # -- escrita em disco (1 thread) --

    def _write_block(self, f, n: int) -> None:
        t = self.frames_written / RATE
        cols = []
        for ch in (MIC, SYS):
            arr, missing = self._take(ch, n)
            if missing >= n // 2:  # faltou dado de verdade (não só a folga do relógio)
                self._add_event(ch, "lacuna", t + (n - missing) / RATE, missing / RATE)
            ac = arr - arr.mean()  # sem o offset DC (webcams têm), que mascararia o silêncio
            self.rms[ch].append(round(float(np.sqrt(np.mean(ac ** 2))), 6))
            self.peak[ch].append(round(float(np.abs(ac).max()), 6))
            cols.append(arr)
        stereo = np.stack(cols, axis=1)
        f.write(stereo)
        self.frames_written += n
        if self.live is not None:
            try:  # o ao vivo é descartável: nunca pode atrasar nem derrubar a gravação
                self.live.push(t, stereo, (self.rms[MIC][-1], self.rms[SYS][-1]))
            except Exception:  # noqa: BLE001
                pass

    def _writer(self) -> None:
        try:
            import soundfile as sf
            last_save = time.monotonic()
            with sf.SoundFile(str(self.folder / "audio.flac"), "w", samplerate=RATE, channels=2,
                              format="FLAC", subtype="PCM_24") as f:
                while not self._stop.is_set():
                    due = int(self.elapsed * RATE) - self.frames_written - MARGIN
                    while due >= BLOCK:
                        self._write_block(f, BLOCK)
                        due -= BLOCK
                    if time.monotonic() - last_save > 15:
                        f.flush()
                        self._save_sidecars()
                        last_save = time.monotonic()
                    self._stop.wait(0.25)
                for th in self._threads:
                    th.join(timeout=3)
                due = int(self.elapsed * RATE) - self.frames_written
                while due >= BLOCK:
                    self._write_block(f, BLOCK)
                    due -= BLOCK
                rest = min(max(self._buf_len), max(due, 0))
                if rest > 0:
                    self._write_block(f, rest)
        except Exception as exc:  # noqa: BLE001
            self.error = str(exc)
            log.exception("Reunião: erro ao gravar em disco")
        finally:
            self.meta["status"] = "finalizada"
            self.meta["ended_at"] = dt.datetime.now().astimezone().isoformat(timespec="seconds")
            if self.error:
                self.meta["error"] = self.error
            self._save_sidecars()

    def _save_sidecars(self) -> None:
        self.meta["duration"] = round(self.frames_written / RATE, 1)
        self.meta["devices"] = {"microfone": self.devices[MIC], "sistema": self.devices[SYS]}
        self.meta["events"] = self.events
        try:
            _write_json(self.folder / "levels.json",
                        {"block_seconds": BLOCK / RATE, "rms": self.rms, "peak": self.peak})
            _write_json(self.folder / "meta.json", self.meta)
        except OSError:
            log.exception("Reunião: não consegui salvar meta/levels")


# ---- ao vivo: trechos de ~10 s para o rascunho da transcrição no servidor ----

class LiveFeeder:
    """Recebe do escritor os mesmos blocos de 0,5 s que vão para o disco, junta-os em
    trechos de 8 a 14 s cortados num instante de silêncio, e os envia ao servidor, que
    devolve o rascunho da transcrição na página de acompanhamento.

    Regra de ouro: isto é um RASCUNHO e é descartável. `push()` nunca bloqueia (fila com
    descarte), o envio roda em thread própria, e qualquer falha de rede só faz o trecho se
    perder — a gravação em disco e o envio final não passam por aqui."""

    MIN_S, MAX_S = 8.0, 14.0

    def __init__(self, cfg: dict, meta: dict):
        self.base = cfg["server_url"].rstrip("/")
        self.headers = {"Authorization": f"Bearer {cfg['token']}"}
        self.uid = meta["uid"]
        self.meta = {k: meta.get(k, "") for k in ("uid", "client", "title", "language", "started_at")}
        self._blocks: queue.Queue = queue.Queue(maxsize=600)   # 5 min de folga
        self._stop = threading.Event()
        self._started = False
        self.sent = self.failed = self.dropped = 0
        self._thread = threading.Thread(target=self._run, name="meeting-live", daemon=True)

    @property
    def url(self) -> str:
        return f"{self.base}/ao-vivo/{self.uid}"

    def start(self) -> None:
        self._thread.start()

    def push(self, t: float, stereo: np.ndarray, rms: tuple[float, float]) -> None:
        """Chamado pela thread que grava em disco: tem que voltar na hora."""
        try:
            self._blocks.put_nowait((t, stereo, rms))
        except queue.Full:
            self.dropped += 1

    def stop(self, wait: float = 0.0) -> None:
        """Pede o encerramento; com `wait`, espera esse tanto pelo envio do que falta."""
        self._stop.set()
        if wait and self._thread.is_alive():
            self._thread.join(timeout=wait)

    def _post(self, requests, path: str, **kwargs):
        headers = kwargs.pop("headers", self.headers)
        r = requests.post(f"{self.base}/api/meetings/live/{path}", headers=headers,
                          timeout=20, **kwargs)
        r.raise_for_status()
        return r

    def _send(self, requests, t0: float, blocks: list[np.ndarray]) -> None:
        import io

        import soundfile as sf
        if self._blocks.qsize() > 60:  # mais de 30 s atrasado: pula este trecho para alcançar
            self.dropped += len(blocks)
            return
        try:
            if not self._started:
                self._post(requests, "start", json={"meta": self.meta})
                self._started = True
            buf = io.BytesIO()
            sf.write(buf, np.concatenate(blocks), RATE, format="FLAC", subtype="PCM_24")
            self._post(requests, f"{self.uid}/chunk", params={"t0": round(t0, 2)}, data=buf.getvalue(),
                       headers={**self.headers, "Content-Type": "audio/flac"})
            self.sent += 1
        except Exception as exc:  # noqa: BLE001
            self.failed += 1
            if self.failed in (1, 10, 100):
                log.warning("Reunião: trecho ao vivo não enviado (%s). A gravação segue normal.", exc)
            if "404" in str(exc):
                self._started = False  # servidor não conhece a sessão: recria no próximo trecho

    def _run(self) -> None:
        try:
            import requests
            acc: list[np.ndarray] = []
            t0 = 0.0
            ref = [0.0, 0.0]
            while True:
                try:
                    t, stereo, rms = self._blocks.get(timeout=0.5)
                except queue.Empty:
                    if self._stop.is_set():
                        break
                    continue
                if not acc:
                    t0 = t
                acc.append(stereo)
                ref = [max(ref[ch], rms[ch]) for ch in (MIC, SYS)]
                dur = sum(len(b) for b in acc) / RATE
                quiet = all(rms[ch] < max(0.15 * ref[ch], 1e-5) for ch in (MIC, SYS))
                if dur >= self.MAX_S or (dur >= self.MIN_S and quiet):
                    self._send(requests, t0, acc)
                    acc = []
            if sum(len(b) for b in acc) >= RATE:
                self._send(requests, t0, acc)
            if self._started:
                self._post(requests, f"{self.uid}/end")
        except Exception:  # noqa: BLE001
            log.exception("Reunião: a transcrição ao vivo parou (a gravação não é afetada)")


# ---- modo local: Whisper nesta máquina ----

def mixdown(stereo: np.ndarray) -> np.ndarray:
    """Estéreo (mic, sistema) -> mono, com ganho automático por canal. O som do sistema
    costuma vir muito baixo (acompanha o volume do Windows), então cada canal é
    normalizado antes da soma; canal sem sinal fica de fora. O ganho do microfone é
    limitado: se você só ouviu, amplificar demais transformaria o ruído de fundo em chiado
    por cima da voz dos outros. O canal do sistema é digital (sem ruído), então pode subir."""
    out = np.zeros(len(stereo), dtype=np.float32)
    for ch, max_gain in zip(range(stereo.shape[1]), (8.0, 2000.0)):
        x = stereo[:, ch] - float(stereo[:, ch].mean()) if len(stereo) else stereo[:, ch]
        ref = float(np.percentile(np.abs(x[::7]), 99.9)) if len(x) else 0.0
        if ref > SILENT:
            out += x * min(0.5 / ref, max_gain)
    return np.clip(out, -1.0, 1.0)


def transcribe_local(folder: Path, whisper_cfg: dict, language: str) -> None:
    import soundfile as sf
    from faster_whisper import WhisperModel
    data, _sr = sf.read(str(folder / "audio.flac"), dtype="float32", always_2d=True)
    model = WhisperModel(whisper_cfg["model"], device=whisper_cfg["device"],
                         compute_type=whisper_cfg["compute_type"],
                         cpu_threads=max(1, (os.cpu_count() or 4) // 2))  # deixa CPU pro ditado
    segments, info = model.transcribe(
        mixdown(data), language=None if language == "auto" else language, vad_filter=True,
        beam_size=whisper_cfg.get("beam_size", 1), condition_on_previous_text=False)
    out = [{"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip(),
            "avg_logprob": round(s.avg_logprob, 3), "no_speech_prob": round(s.no_speech_prob, 3),
            "compression_ratio": round(s.compression_ratio, 2)} for s in segments]
    _write_json(folder / "transcript.json",
                {"engine": f"whisper-{whisper_cfg['model']}", "language": info.language,
                 "segments": out})


# ---- envio ao servidor ----

def upload(folder: Path, cfg: dict) -> str | None:
    """Envia a reunião; devolve a URL dela no servidor (None se não há servidor configurado).
    Idempotente: o servidor reconhece a reunião pelo `uid` e não duplica."""
    import requests
    base = cfg["server_url"].rstrip("/")
    if not base:
        return None
    meta = _read_json(folder / "meta.json", {})
    headers = {"Authorization": f"Bearer {cfg['token']}"}
    body = {"meta": meta, "levels": _read_json(folder / "levels.json"),
            "transcript": _read_json(folder / "transcript.json")}
    r = requests.post(f"{base}/api/meetings", json=body, headers=headers, timeout=120)
    r.raise_for_status()
    mid = r.json()["id"]
    if meta.get("mode") != "local":  # no modo local o áudio não sai desta máquina
        with open(folder / "audio.flac", "rb") as fh:
            r = requests.put(f"{base}/api/meetings/{mid}/audio", data=fh,
                             headers={**headers, "Content-Type": "audio/flac"}, timeout=3600)
            r.raise_for_status()
    requests.post(f"{base}/api/meetings/{mid}/process", headers=headers, timeout=120).raise_for_status()
    meta.update(status="enviada", server_id=mid, sent_at=dt.datetime.now().isoformat(timespec="seconds"))
    _write_json(folder / "meta.json", meta)
    return f"{base}/reuniao/{mid}"


# ---- controlador (cola com o myflow.py) ----

def badge(img):
    """Ponto vermelho no canto do ícone da bandeja enquanto uma reunião está sendo gravada."""
    from PIL import ImageDraw
    img = img.copy()
    w, h = img.size
    r = int(w * 0.24)
    draw = ImageDraw.Draw(img)
    draw.ellipse([w - 2 * r - 1, h - 2 * r - 1, w - 1, h - 1], fill=(225, 30, 30, 255),
                 outline=(255, 255, 255, 255), width=max(2, w // 22))
    return img


class MeetingController:
    def __init__(self, app):
        self.app = app
        self.rec: MeetingRecorder | None = None
        self._dialog = None
        self._work_lock = threading.Lock()   # um pós-processamento/envio por vez
        self._warned: set[str] = set()
        self._last_hotkey = 0.0

    @property
    def cfg(self) -> dict:
        return settings(self.app.config)

    @property
    def is_recording(self) -> bool:
        return self.rec is not None

    # -- bandeja --

    def menu_items(self) -> list:
        return [
            {"text": lambda: "Parar gravação da reunião" if self.is_recording else "Gravar reunião...",
             "on_click": self.toggle},
            {"text": "Abrir reuniões no navegador", "on_click": self._open_web,
             "enabled": lambda: bool(self.cfg["server_url"])},
        ]

    def tooltip(self) -> str:
        rec = self.rec
        if rec is None:
            return ""
        m, s = divmod(int(rec.elapsed), 60)
        return f" | reunião {m:02d}:{s:02d}"

    def toggle(self) -> None:  # thread do pystray
        self.app._ui_queue.put(self.stop if self.is_recording else self._open_dialog)

    def hotkey_pressed(self) -> None:  # thread do hook de teclado
        """Atalho: inicia direto a gravação padrão (idioma e processamento do config), sem
        diálogo. Com gravação em andamento, pede confirmação antes de parar — um toque
        acidental não pode encerrar uma reunião."""
        now = time.monotonic()
        if now - self._last_hotkey < 1.5:
            return  # auto-repeat do teclado: sem isto, o 2º evento já cairia no "parar?"
        self._last_hotkey = now
        self.app._ui_queue.put(self._confirm_stop if self.is_recording else self._quick_start)

    def _quick_start(self) -> None:
        cfg = self.cfg
        if self.start(NO_CLIENT, "", cfg["language"], cfg["mode"]):
            lang = {"pt": "português", "en": "inglês"}.get(cfg["language"], "idioma automático")
            where = "neste PC" if cfg["mode"] == "local" else "na nuvem"
            self._notify(f"Gravando reunião ({lang}, processamento {where}). "
                         "Defina o cliente depois, na página da reunião.")

    def _open_web(self) -> None:
        import webbrowser
        webbrowser.open(self.cfg["server_url"])

    def _notify(self, text: str) -> None:
        log.info("Reunião: %s", text)
        try:
            self.app.tray.icon.notify(text, "myFlow — reunião")
        except Exception:  # noqa: BLE001 — notificação é cortesia; nunca pode quebrar o fluxo
            pass

    # -- diálogo de início (thread principal) --

    def _confirm_stop(self) -> None:
        from tkinter import messagebox
        if messagebox.askyesno("myFlow", "Parar a gravação da reunião?", parent=self.app.root):
            self.stop()

    def _open_dialog(self) -> None:
        import tkinter as tk
        from tkinter import messagebox, ttk

        from settings_ui import _bump_fonts

        if self.is_recording:
            return
        if self._dialog is not None and self._dialog.winfo_exists():
            self._dialog.lift()
            self._dialog.focus_force()
            return
        cfg = self.cfg
        try:
            mic_name, spk_name = describe_devices(cfg)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("myFlow", f"Não consegui acessar os dispositivos de áudio:\n{exc}",
                                 parent=self.app.root)
            return

        _bump_fonts()
        win = tk.Toplevel(self.app.root)
        self._dialog = win
        win.title("myFlow — Gravar reunião")
        win.resizable(False, False)
        win.attributes("-topmost", True)
        body = ttk.Frame(win, padding=12)
        body.pack(fill="both", expand=True)

        clients = _read_json(data_dir() / "clientes.json", [])
        client_var = tk.StringVar(value=clients[0] if clients else "")
        title_var = tk.StringVar()
        lang_var = tk.StringVar(value=cfg["language"])
        mode_var = tk.StringVar(value=cfg["mode"])

        ttk.Label(body, text="Cliente / caso:").grid(row=0, column=0, sticky="w", pady=3)
        client_box = ttk.Combobox(body, textvariable=client_var, values=clients, width=36)
        client_box.grid(row=0, column=1, sticky="w", padx=6)
        ttk.Label(body, text="Assunto (opcional):").grid(row=1, column=0, sticky="w", pady=3)
        ttk.Entry(body, textvariable=title_var, width=38).grid(row=1, column=1, sticky="w", padx=6)
        ttk.Label(body, text="Idioma:").grid(row=2, column=0, sticky="w", pady=3)
        langs = ttk.Frame(body)
        langs.grid(row=2, column=1, sticky="w", padx=6)
        for text, value in (("Automático", "auto"), ("Português", "pt"), ("Inglês", "en")):
            ttk.Radiobutton(langs, text=text, value=value, variable=lang_var).pack(side="left", padx=(0, 10))
        ttk.Label(body, text="Processamento:").grid(row=3, column=0, sticky="nw", pady=3)
        modes = ttk.Frame(body)
        modes.grid(row=3, column=1, sticky="w", padx=6)
        ttk.Radiobutton(modes, text="Online (áudio vai ao servidor; mais rápido)", value="online",
                        variable=mode_var).pack(anchor="w")
        ttk.Radiobutton(modes, text="Local (áudio fica neste PC; ~40 min por hora gravada)",
                        value="local", variable=mode_var).pack(anchor="w")
        ttk.Label(body, foreground="#555", justify="left",
                  text=f"Microfone: {mic_name}\nSom do sistema: {spk_name}"
                  ).grid(row=4, column=0, columnspan=2, sticky="w", pady=(10, 2))
        ttk.Label(body, foreground="#a33", text="Lembre de avisar os participantes da gravação."
                  ).grid(row=5, column=0, columnspan=2, sticky="w", pady=(0, 8))

        def go():
            client = client_var.get().strip()
            if not client:
                messagebox.showerror("myFlow", "Informe o cliente ou caso.", parent=win)
                return
            win.destroy()
            self.start(client, title_var.get().strip(), lang_var.get(), mode_var.get())

        btns = ttk.Frame(body)
        btns.grid(row=6, column=0, columnspan=2, sticky="e")
        ttk.Button(btns, text="Gravar", command=go).pack(side="right", padx=4)
        ttk.Button(btns, text="Cancelar", command=win.destroy).pack(side="right")
        win.bind("<Return>", lambda e: go())
        win.bind("<Escape>", lambda e: win.destroy())
        client_box.focus_set()

    # -- gravação --

    def start(self, client: str, title: str, language: str, mode: str) -> bool:
        from tkinter import messagebox
        if self.is_recording:
            return False
        cfg = self.cfg
        now = dt.datetime.now().astimezone()
        meta = {"uid": uuid.uuid4().hex, "client": client, "title": title, "language": language,
                "mode": mode, "started_at": now.isoformat(timespec="seconds"),
                "machine": socket.gethostname(), "status": "gravando"}
        rec = MeetingRecorder(data_dir() / now.strftime("%Y%m%d-%H%M%S"), meta,
                              cfg["microphone"], cfg["speaker"])
        if mode == "online" and cfg["live"] and cfg["server_url"]:
            rec.live = LiveFeeder(cfg, meta)
        try:
            rec.start()
        except Exception as exc:  # noqa: BLE001
            log.exception("Reunião: não consegui iniciar a gravação")
            messagebox.showerror("myFlow", f"Não consegui iniciar a gravação:\n{exc}",
                                 parent=self.app.root)
            return False
        self.rec = rec
        self._warned.clear()
        if client != NO_CLIENT:
            clients = [client] + [c for c in _read_json(data_dir() / "clientes.json", []) if c != client]
            _write_json(data_dir() / "clientes.json", clients[:200])
        log.info("Reunião: gravando (%s) em %s", client, rec.folder)
        self.app._beep(660)
        self.app.tray.refresh()
        self.app.root.after(5000, self._tick)
        if rec.live is not None:
            rec.live.start()
            url = rec.live.url
            # abrir o navegador pode levar segundos: fora da thread principal
            threading.Thread(target=lambda: __import__("webbrowser").open(url),
                             name="meeting-browser", daemon=True).start()
        return True

    def _tick(self) -> None:
        """A cada 5 s durante a gravação: atualiza o tempo na bandeja e avisa de canal mudo."""
        rec = self.rec
        if rec is None:
            return
        try:
            self.app.tray.refresh()
            if rec.elapsed > 45:
                if "sistema" not in self._warned and rec.max_peak(SYS) < SILENT:
                    self._warned.add("sistema")
                    self._notify("Nenhum som do sistema captado até agora. Confira se o áudio da "
                                 f"reunião sai por: {rec.devices[SYS] or 'saída padrão'}.")
                if "microfone" not in self._warned and rec.max_peak(MIC) < SILENT:
                    self._warned.add("microfone")
                    self._notify("O microfone não captou nada até agora. Confira se está ligado.")
            if rec.error and "erro" not in self._warned:
                self._warned.add("erro")
                self._notify(f"Erro na gravação: {rec.error}")
        except Exception:  # noqa: BLE001
            log.exception("Reunião: erro no tick")
        self.app.root.after(5000, self._tick)

    def stop(self) -> None:
        rec, self.rec = self.rec, None
        if rec is None:
            return
        self.app._beep(330)
        self.app.tray.refresh()
        threading.Thread(target=self._finish, args=(rec,), name="meeting-finish", daemon=True).start()

    def _finish(self, rec: MeetingRecorder) -> None:
        rec.stop()
        if rec.live is not None:
            rec.live.stop(wait=25)  # deixa sair o último trecho e o aviso de fim
        m, s = divmod(int(rec.frames_written / RATE), 60)
        log.info("Reunião: gravação encerrada (%02d:%02d) em %s", m, s, rec.folder)
        self._process(rec.folder, announce=True)

    def _process(self, folder: Path, announce: bool = False) -> None:
        """Pós-gravação: transcrição local (se for o modo) e envio. Qualquer falha deixa a
        reunião em disco para nova tentativa no próximo início do app."""
        with self._work_lock:
            try:
                meta = _read_json(folder / "meta.json")
                if not meta or meta.get("status") == "enviada":
                    return
                if meta.get("mode") == "local" and not (folder / "transcript.json").exists():
                    if announce:
                        self._notify("Reunião gravada. Transcrevendo neste PC — pode demorar.")
                    transcribe_local(folder, self.app.config["whisper"], meta.get("language", "auto"))
                url = upload(folder, self.cfg)
                if url:
                    self._notify("Reunião enviada. A ata fica pronta em alguns minutos.")
                elif announce:
                    self._notify(f"Reunião salva em {folder}. Servidor de reuniões não configurado.")
            except Exception as exc:  # noqa: BLE001
                log.exception("Reunião: falha no pós-processamento de %s", folder)
                if announce:
                    self._notify(f"Reunião gravada, mas não enviada ({exc}). Tento de novo depois.")

    # -- ciclo de vida --

    def resume_pending(self) -> None:
        """No início do app: recupera gravações interrompidas por queda, reenvia pendentes e
        apaga cópias locais vencidas."""
        def work():
            time.sleep(20)  # não disputa CPU/rede com a carga do Whisper no startup
            cfg = self.cfg
            for folder in sorted(p for p in data_dir().iterdir() if p.is_dir()):
                try:
                    if self.rec is not None and folder == self.rec.folder:
                        continue
                    meta = _read_json(folder / "meta.json")
                    if not meta:
                        continue
                    if meta.get("status") == "gravando":  # o app caiu durante a gravação
                        meta.update(status="finalizada", interrupted=True)
                        _write_json(folder / "meta.json", meta)
                        log.warning("Reunião: gravação interrompida recuperada em %s", folder)
                    if meta.get("status") != "enviada":
                        if cfg["server_url"]:
                            self._process(folder)
                        continue
                    days = cfg["keep_local_days"] if meta.get("mode") == "local" else cfg["keep_sent_days"]
                    age = (time.time() - (folder / "meta.json").stat().st_mtime) / 86400
                    if age > days:
                        shutil.rmtree(folder, ignore_errors=True)
                        log.info("Reunião: cópia local vencida removida (%s)", folder.name)
                except Exception:  # noqa: BLE001
                    log.exception("Reunião: erro ao revisar %s", folder)
        threading.Thread(target=work, name="meeting-resume", daemon=True).start()

    def shutdown(self) -> None:
        """Ao sair do app: fecha o arquivo da gravação em andamento (o envio fica para o
        próximo início)."""
        rec, self.rec = self.rec, None
        if rec is not None:
            rec.stop()
            if rec.live is not None:
                rec.live.stop(wait=3)
