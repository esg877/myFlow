"""myFlow — ditado por voz local (clone do Wispr Flow).

Aperte a hotkey (padrão: Ctrl+Shift+Espaço) para começar a gravar,
aperte de novo para parar. O texto transcrito e limpo é colado no app ativo.

Estados: IDLE (hexágono azul) -> RECORDING (vermelho) -> PROCESSING (âmbar) -> IDLE.
Desativado: hexágono cinza. Menu da bandeja: Ativado / Configurações / Sair.
"""

import json
import logging
import math
import os
import queue
import sys
import threading
import time
import tkinter as tk
from logging.handlers import RotatingFileHandler
from pathlib import Path

# pacote comum compartilhado (../_shared/applocal)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "_shared" / "applocal"))

from PIL import Image, ImageChops, ImageDraw
from applocal import TrayController

import autostart
import diagnose
import hotkeys
import meeting
import sounds

from cleaner import Cleaner, GeminiCleaner, quick_clean
from injector import inject_text
from overlay import Overlay
from recorder import Recorder, SAMPLE_RATE
from settings_ui import open_settings
from transcriber import GeminiTranscriber, Transcriber

CONFIG_PATH = Path(__file__).parent / "config.json"

log = logging.getLogger("myflow")


def _log_path() -> Path:
    """Arquivo de log FORA da pasta do app: a pasta sincroniza via Dropbox e um .log
    mudando o tempo todo geraria churn/conflitos de sync entre as máquinas."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
    else:
        base = Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local" / "state")))
    directory = base / "myFlow"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / "myflow.log"


def _quit_flag() -> Path:
    """Marcador "o usuário clicou em Sair": enquanto existir, o watchdog.py (tarefa
    agendada que reinicia o app se ele cair) não o sobe de novo. Apagado em main()."""
    return _log_path().parent / "parado_pelo_usuario"


def setup_logging() -> None:
    """Console + arquivo rotativo. O arquivo é essencial no autostart (pythonw.exe
    não tem console — sem ele, erros em produção são invisíveis)."""
    log.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [myFlow] %(levelname)s %(message)s", "%d/%m %H:%M:%S")
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    try:
        handlers.append(RotatingFileHandler(_log_path(), maxBytes=512_000, backupCount=1,
                                            encoding="utf-8"))
    except OSError:
        pass  # sem arquivo de log, segue só com o console
    for handler in handlers:
        handler.setFormatter(fmt)
        log.addHandler(handler)
    sys.excepthook = lambda *exc: log.error("Exceção não tratada", exc_info=exc)
    threading.excepthook = lambda args: log.error(
        "Exceção não tratada na thread %s", args.thread.name if args.thread else "?",
        exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

IDLE, RECORDING, PROCESSING = "idle", "recording", "processing"
STATE_COLORS = {IDLE: (30, 120, 220), RECORDING: (220, 50, 50), PROCESSING: (230, 160, 40)}
DISABLED_COLOR = (130, 130, 130)
STATE_LABELS = {IDLE: "ocioso", RECORDING: "gravando...", PROCESSING: "processando..."}


def _mix(c1: tuple, c2: tuple, t: float) -> tuple:
    return tuple(round(a + (b - a) * t) for a, b in zip(c1, c2))


def make_icon(color: tuple[int, int, int]) -> Image.Image:
    """Hexágono glossy: gradiente vertical, reflexo diagonal e borda clara (renderizado em 256px)."""
    size = 256
    cx = cy = size // 2
    r = int(size * 0.42)
    hexagon = [
        (cx + r * math.cos(math.radians(60 * i - 90)), cy + r * math.sin(math.radians(60 * i - 90)))
        for i in range(6)
    ]
    light = _mix(color, (255, 255, 255), 0.45)
    dark = _mix(color, (0, 0, 40), 0.30)
    border = _mix(color, (255, 255, 255), 0.80)

    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).polygon(hexagon, fill=255)

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    gradient = Image.new("RGBA", (size, size))
    gdraw = ImageDraw.Draw(gradient)
    for y in range(size):
        gdraw.line([(0, y), (size, y)], fill=_mix(light, dark, y / size) + (255,))
    img.paste(gradient, (0, 0), mask)

    # reflexo: faixa branca translúcida na parte superior, com corte diagonal
    gloss = Image.new("L", (size, size), 0)
    ImageDraw.Draw(gloss).polygon(
        [(0, 0), (size, 0), (size, int(size * 0.34)), (0, int(size * 0.56))], fill=75)
    img.paste(Image.new("RGBA", (size, size), (255, 255, 255, 255)),
              (0, 0), ImageChops.multiply(gloss, mask))

    draw = ImageDraw.Draw(img)
    draw.line(hexagon + hexagon[:2], fill=border + (255,), width=int(size * 0.05), joint="curve")

    return img.resize((64, 64), Image.LANCZOS)


class MyFlowApp:
    def __init__(self, base_config: dict, machine_overrides: dict):
        # base_config = config.json (sincronizado via Dropbox); overrides = ajustes desta máquina.
        # self.config (efetivo) é a fusão dos dois; só o base é gravado em disco pelo painel.
        self.base_config = base_config
        self.machine_overrides = machine_overrides
        self.config = diagnose.deep_merge(base_config, machine_overrides)
        self.state = IDLE
        self.enabled = True
        self.send_to_mainbrain = False   # destino do ditado: app ativo (False) | inbox do MainBrain (True)
        self._state_lock = threading.Lock()
        self._ui_queue: queue.Queue = queue.Queue()

        # push-to-talk: pareamento press/release da hotkey (protegido por _state_lock)
        self._key_down = False           # tecla principal fisicamente pressionada (filtra auto-repeat)
        self._press_started_recording = False
        self._press_time = 0.0
        self._recording_started = 0.0

        self.root = tk.Tk()
        self.root.withdraw()
        self.overlay = Overlay(self.root)

        self.recorder = Recorder()
        self.transcriber = self._make_transcriber(self.config)
        self.cleaner = self._make_cleaner(self.config)
        # modo reunião: independente da máquina de estados do ditado (ver meeting.py)
        self.meeting = meeting.MeetingController(self)

        self.tray = TrayController(
            "myFlow", letter="", status_fn=self._tray_status,
            icon_fn=self._tray_icon, tooltip_fn=self._tray_tooltip,
            items=[
                {"text": "Ativado", "on_click": self._toggle_enabled,
                 "checked": lambda: self.enabled},
                {"text": "Ditar para o MainBrain", "on_click": self._toggle_mainbrain,
                 "checked": lambda: self.send_to_mainbrain},
                "SEP",
                *self.meeting.menu_items(),
                "SEP",
                {"text": "Configurações...", "on_click": self._menu_settings},
                "SEP",
                {"text": "Sair", "on_click": self._menu_quit},
            ],
        )

    @staticmethod
    def _make_transcriber(config: dict) -> "Transcriber | GeminiTranscriber":
        w = config["whisper"]
        local = Transcriber(
            model=w["model"], device=w["device"], compute_type=w["compute_type"],
            language=config["language"], beam_size=w.get("beam_size", 1),
        )
        if config.get("transcriber", "whisper") == "gemini":
            g = config.get("gemini", {})
            return GeminiTranscriber(
                g.get("api_key", ""), g.get("model", "gemini-2.5-flash-lite"),
                config["language"], fallback=local,
                timeout_seconds=g.get("transcribe_timeout_seconds", 45),
            )
        return local

    @staticmethod
    def _make_cleaner(config: dict) -> "Cleaner | GeminiCleaner | None":
        g = config.get("gemini", {})
        if g.get("enabled"):
            return GeminiCleaner(g.get("api_key", ""), g.get("model", "gemini-2.5-flash-lite"),
                                 g.get("timeout_seconds", 20))
        o = config["ollama"]
        if o["enabled"]:
            return Cleaner(o["url"], o["model"], o["timeout_seconds"], o.get("options"))
        return None

    # ---- estado / UI ----

    # status/ícone/tooltip para o TrayController (applocal). O hexágono é o de sempre.
    def _tray_status(self) -> str:
        return "disabled" if not self.enabled else self.state

    def _tray_icon(self, status: str) -> Image.Image:
        color = DISABLED_COLOR if status == "disabled" else STATE_COLORS[status]
        icon = make_icon(color)
        return meeting.badge(icon) if self.meeting.is_recording else icon

    def _tray_tooltip(self, status: str) -> str:
        label = "desativado" if status == "disabled" else STATE_LABELS[status]
        return f"myFlow — {label}{self.meeting.tooltip()}"

    def _refresh_icon(self) -> None:
        self.tray.refresh()

    def _set_state(self, state: str) -> None:
        self.state = state
        self._refresh_icon()
        if self.config.get("overlay", True):
            self._ui_queue.put(lambda: self.overlay.set_state(state))

    def _beep(self, freq: int) -> None:
        if self.config.get("beeps", True):
            sounds.beep(freq)

    # ---- fluxo principal ----

    def on_hotkey_press(self) -> None:
        """Tap curto = liga/desliga (toggle); segurar = push-to-talk (solta e transcreve)."""
        if not self.enabled:
            return
        with self._state_lock:
            if self._key_down:
                return  # auto-repeat do teclado enquanto a tecla está segurada
            self._key_down = True
            if self.state == IDLE:
                self._start_recording()
                self._press_started_recording = True
                self._press_time = time.monotonic()
            elif self.state == RECORDING:
                self._stop_and_process()
            # em PROCESSING a hotkey é ignorada

    def on_hotkey_release(self) -> None:
        # dispara em todo release da tecla principal (mesmo sem modificadores);
        # _key_down garante que só reagimos ao release pareado com um press da hotkey
        with self._state_lock:
            if not self._key_down:
                return
            self._key_down = False
            held = time.monotonic() - self._press_time
            if (self.state == RECORDING and self._press_started_recording
                    and held >= self.config.get("hold_threshold_seconds", 0.5)):
                self._stop_and_process()  # push-to-talk; tap curto segue no modo toggle
            self._press_started_recording = False

    def _start_recording(self) -> None:
        """Chamar com _state_lock adquirido."""
        self._set_state(RECORDING)
        self.recorder.start()
        self._recording_started = time.monotonic()
        self._beep(880)

    def _stop_and_process(self) -> None:
        """Chamar com _state_lock adquirido."""
        audio = self.recorder.stop()
        self._beep(440)
        self._set_state(PROCESSING)
        threading.Thread(target=self._process, args=(audio,), daemon=True).start()

    def _process(self, audio) -> None:
        try:
            min_samples = self.config.get("min_recording_seconds", 0.4) * SAMPLE_RATE
            if len(audio) < min_samples:
                log.info("Gravação curta demais, ignorada.")
                return
            text = self.transcriber.transcribe(audio)
            gemini_cleaned = self.transcriber.cleaned_last
            log.info("%s: %r", "Gemini" if gemini_cleaned else "Whisper", text)
            if not text:
                return
            text = quick_clean(text, self.config.get("fillers"))
            log.info("Regex:   %r", text)
            if self.cleaner and not gemini_cleaned:
                # o Gemini já transcreve limpo; passar de novo pelo LLM seria redundante
                text = self.cleaner.clean(text)
                log.info("LLM:     %r", text)
            if self.send_to_mainbrain:
                self._send_to_mainbrain(text)
            else:
                inject_text(text)
        except Exception:
            log.exception("Erro no processamento")
        finally:
            with self._state_lock:
                self._set_state(IDLE)

    def _watchdog(self) -> None:
        """Para a gravação sozinho se ela passar do limite (hotkey esquecida ligada:
        o áudio cresceria sem fim e o Whisper em CPU levaria minutos)."""
        with self._state_lock:
            max_s = self.config.get("max_recording_seconds", 120)
            if (self.state == RECORDING and max_s
                    and time.monotonic() - self._recording_started > max_s):
                log.warning("Gravação atingiu o limite de %ss; parando e transcrevendo.", max_s)
                self._stop_and_process()
        self.root.after(500, self._watchdog)

    # ---- menu da bandeja (chamado na thread do pystray) ----

    def _toggle_enabled(self) -> None:
        with self._state_lock:
            self.enabled = not self.enabled
            if not self.enabled and self.state == RECORDING:
                self.recorder.stop()  # descarta a gravação em andamento
                self._set_state(IDLE)  # também esconde o overlay
        self.tray.refresh()  # atualiza ícone + checkbox do menu

    def _toggle_mainbrain(self) -> None:
        self.send_to_mainbrain = not self.send_to_mainbrain
        log.info("Destino do ditado: %s",
                 "MainBrain (inbox)" if self.send_to_mainbrain else "app ativo")
        self.tray.refresh()

    def _send_to_mainbrain(self, text: str) -> None:
        """Envia o ditado como nota na inbox do MainBrain. Se a base não responder,
        copia para o clipboard para não perder o texto."""
        import urllib.request
        url = self.config.get("mainbrain", {}).get("inbox_url", "http://127.0.0.1:8000")
        url = url.rstrip("/") + "/api/inbox/upload"
        name = f"voz-{time.strftime('%Y%m%d-%H%M%S')}.md"
        body = json.dumps({"name": name, "content": text}).encode("utf-8")
        req = urllib.request.Request(url, data=body,
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                data = json.loads(r.read().decode("utf-8"))
            if not data.get("success"):
                raise RuntimeError(data.get("error", "resposta sem 'success'"))
            log.info("→ MainBrain: %s", data.get("name", name))
        except Exception as e:  # noqa: BLE001
            log.warning("Falha ao enviar ao MainBrain (%s). Texto copiado para o clipboard.", e)
            try:
                import pyperclip
                pyperclip.copy(text)
            except Exception:
                pass

    def _menu_settings(self) -> None:
        # o painel edita o config base (sem os overrides da máquina, que não devem ir pro Dropbox)
        self._ui_queue.put(lambda: open_settings(self.root, self.base_config, self._apply_config))

    def _register_meeting_hotkey(self) -> None:
        hotkey = meeting.settings(self.config)["hotkey"]
        if not hotkey:
            return
        try:
            hotkeys.register_extra(hotkey, self.meeting.hotkey_pressed)
        except Exception as exc:  # noqa: BLE001 — atalho inválido não pode impedir o app de subir
            log.warning("Atalho do modo reunião %r não registrado: %s", hotkey, exc)

    def _menu_quit(self) -> None:
        try:
            # antes de tudo: se o encerramento travar adiante, o watchdog já sabe que foi pedido
            _quit_flag().write_text(time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8")
        except OSError:
            log.warning("Não gravei o marcador de saída; o watchdog pode reabrir o app.")
        try:
            self.meeting.shutdown()  # fecha o arquivo de uma gravação em andamento
        except Exception:
            log.exception("Erro ao encerrar o modo reunião")
        hotkeys.unregister_all()
        self.tray.stop()
        self._ui_queue.put(self.root.quit)

    # ---- aplicação de novas configurações (thread principal, via painel) ----

    def _apply_config(self, new_base: dict) -> None:
        old = self.config
        self.base_config = new_base
        self.config = diagnose.deep_merge(new_base, self.machine_overrides)
        new_config = self.config
        CONFIG_PATH.write_text(json.dumps(new_base, ensure_ascii=False, indent=2), encoding="utf-8")

        if (new_config["hotkey"] != old["hotkey"]
                or meeting.settings(new_config)["hotkey"] != meeting.settings(old)["hotkey"]):
            hotkeys.unregister_all()
            hotkeys.register(new_config["hotkey"], self.on_hotkey_press, self.on_hotkey_release)
            self._register_meeting_hotkey()  # o unregister_all acima também o removeu

        if (new_config["whisper"] != old["whisper"]
                or new_config["language"] != old["language"]
                or new_config.get("transcriber", "whisper") != old.get("transcriber", "whisper")
                or new_config.get("gemini") != old.get("gemini")):
            self.transcriber = self._make_transcriber(new_config)
            threading.Thread(target=self.transcriber.load, daemon=True).start()

        self.cleaner = self._make_cleaner(new_config)
        if self.cleaner:
            threading.Thread(target=self.cleaner.prewarm, daemon=True).start()

        if not new_config.get("overlay", True):
            self.overlay.set_state(IDLE)  # esconde, caso o usuário tenha desativado agora

        log.info("Configurações salvas. Atalho: %s", new_config["hotkey"])

    # ---- ciclo de vida ----

    def _poll_ui_queue(self) -> None:
        while True:
            try:
                callback = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                callback()
            except Exception:
                # nunca deixar uma exceção matar o polling: sem ele, o menu da
                # bandeja (Configurações/Sair) para de responder até reiniciar
                log.exception("Erro em callback da UI")
        self.root.after(150, self._poll_ui_queue)

    def run(self) -> None:
        autostart.refresh()  # re-registra se a pasta do app foi movida
        hotkey = self.config["hotkey"]
        log.info("Carregando modelo Whisper '%s'...", self.config["whisper"]["model"])
        self.transcriber.load()
        if self.cleaner:
            threading.Thread(target=self.cleaner.prewarm, daemon=True).start()
        hotkeys.register(hotkey, self.on_hotkey_press, self.on_hotkey_release)
        self._register_meeting_hotkey()
        log.info("Pronto! Toque %s para gravar (toque de novo para parar), "
                 "ou segure enquanto fala e solte para transcrever.", hotkey)
        self.tray.run_detached()
        self.meeting.resume_pending()  # recupera/reenvia reuniões de sessões anteriores
        self._poll_ui_queue()
        self._watchdog()
        self.root.mainloop()


def main() -> None:
    setup_logging()
    try:
        _quit_flag().unlink(missing_ok=True)  # app aberto de novo: o watchdog volta a valer
    except OSError:
        pass
    base_config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    machine_overrides = diagnose.ensure_machine_config(base_config)
    MyFlowApp(base_config, machine_overrides).run()


if __name__ == "__main__":
    main()
