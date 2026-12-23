"""Painel de configurações do myFlow (Tkinter)."""

import threading
import tkinter as tk
import tkinter.font as tkfont
from tkinter import messagebox, ttk

FONT_SIZE = 11


def _bump_fonts() -> None:
    """Aumenta as fontes padrão do Tk (9 no Windows) para melhorar a leitura do painel."""
    for name in ("TkDefaultFont", "TkTextFont", "TkFixedFont", "TkHeadingFont", "TkMenuFont"):
        font = tkfont.nametofont(name)
        if abs(font.cget("size")) < FONT_SIZE:
            font.configure(size=FONT_SIZE)

import requests

import autostart
import hotkeys
import meeting

WHISPER_MODELS = ["tiny", "base", "small", "medium", "large-v3"]
LANGUAGES = ["pt", "en", "es", "fr", "de", "it", "auto"]

_open_window: tk.Toplevel | None = None


def open_settings(root: tk.Tk, config: dict, on_save) -> None:
    """Abre a janela de configurações (única). on_save(new_config) é chamado ao salvar."""
    global _open_window
    if _open_window is not None and _open_window.winfo_exists():
        _open_window.lift()
        _open_window.focus_force()
        return

    _bump_fonts()
    win = tk.Toplevel(root)
    _open_window = win
    win.title("myFlow — Configurações")
    win.resizable(False, False)
    win.attributes("-topmost", True)

    pad = {"padx": 8, "pady": 3}
    # duas abas (o painel não caberia na altura da tela com tudo empilhado)
    outer = ttk.Frame(win, padding=(10, 10, 10, 8))
    outer.pack(fill="both", expand=True)
    tabs = ttk.Notebook(outer)
    tabs.pack(fill="both", expand=True)
    body = ttk.Frame(tabs, padding=6)
    tabs.add(body, text="  Ditado  ")
    mbody = ttk.Frame(tabs, padding=6)
    tabs.add(mbody, text="  Reunião  ")

    # ---- Geral ----
    geral = ttk.LabelFrame(body, text="Geral", padding=8)
    geral.pack(fill="x", **pad)

    hotkey_var = tk.StringVar(value=config["hotkey"])
    ttk.Label(geral, text="Atalho (liga/desliga gravação):").grid(row=0, column=0, sticky="w")
    hotkey_entry = ttk.Entry(geral, textvariable=hotkey_var, width=24)
    hotkey_entry.grid(row=0, column=1, sticky="w", padx=4)

    def capture_into(var: tk.StringVar, btn: ttk.Button) -> None:
        """Lê a próxima combinação de teclas pressionada e a grava em `var`."""
        btn.config(text="Pressione o atalho...", state="disabled")

        def worker():
            hk = hotkeys.read_hotkey()  # bloqueia: sempre em thread
            win.after(0, lambda: (var.set(hk) if hk else None,
                                  btn.config(text="Capturar", state="normal")))

        threading.Thread(target=worker, daemon=True).start()

    capture_btn = ttk.Button(geral, text="Capturar")
    capture_btn.config(command=lambda: capture_into(hotkey_var, capture_btn))
    capture_btn.grid(row=0, column=2, padx=4)

    lang_var = tk.StringVar(value=config["language"])
    ttk.Label(geral, text="Idioma da transcrição:").grid(row=1, column=0, sticky="w")
    ttk.Combobox(geral, textvariable=lang_var, values=LANGUAGES, width=8, state="readonly").grid(
        row=1, column=1, sticky="w", padx=4)

    beeps_var = tk.BooleanVar(value=config.get("beeps", True))
    ttk.Checkbutton(geral, text="Sons de início/fim de gravação", variable=beeps_var).grid(
        row=2, column=0, columnspan=2, sticky="w")

    min_rec_var = tk.DoubleVar(value=config.get("min_recording_seconds", 0.4))
    ttk.Label(geral, text="Gravação mínima (s):").grid(row=3, column=0, sticky="w")
    ttk.Spinbox(geral, textvariable=min_rec_var, from_=0.1, to=3.0, increment=0.1, width=6).grid(
        row=3, column=1, sticky="w", padx=4)

    max_rec_var = tk.IntVar(value=config.get("max_recording_seconds", 120))
    ttk.Label(geral, text="Gravação máxima (s):").grid(row=4, column=0, sticky="w")
    ttk.Spinbox(geral, textvariable=max_rec_var, from_=10, to=600, increment=10, width=6).grid(
        row=4, column=1, sticky="w", padx=4)
    ttk.Label(geral, text="(ao atingir, para e transcreve sozinho)").grid(row=4, column=2, sticky="w")

    overlay_var = tk.BooleanVar(value=config.get("overlay", True))
    ttk.Checkbutton(geral, text="Indicador na tela enquanto grava/processa",
                    variable=overlay_var).grid(row=5, column=0, columnspan=2, sticky="w")

    autostart_var = tk.BooleanVar(value=autostart.is_enabled())
    ttk.Checkbutton(geral, text="Iniciar junto com o Windows", variable=autostart_var).grid(
        row=6, column=0, columnspan=2, sticky="w")

    # ---- Transcrição ----
    wf = ttk.LabelFrame(body, text="Transcrição", padding=8)
    wf.pack(fill="x", **pad)

    transcriber_var = tk.StringVar(value=config.get("transcriber", "whisper"))
    tradios = ttk.Frame(wf)
    tradios.grid(row=0, column=0, columnspan=3, sticky="w")
    ttk.Radiobutton(tradios, text="Whisper local (100% offline, roda em CPU)",
                    variable=transcriber_var, value="whisper").pack(anchor="w")
    ttk.Radiobutton(tradios, text="Gemini (nuvem, rápido p/ ditados longos — o ÁUDIO sai da máquina; "
                    "sem internet, cai no Whisper)", variable=transcriber_var, value="gemini").pack(anchor="w")
    ttk.Label(tradios, text="O Gemini usa a API key configurada na seção de limpeza abaixo.").pack(anchor="w")

    ttk.Separator(wf, orient="horizontal").grid(row=1, column=0, columnspan=3, sticky="ew", pady=4)

    wmodel_var = tk.StringVar(value=config["whisper"]["model"])
    ttk.Label(wf, text="Whisper — modelo:").grid(row=2, column=0, sticky="w")
    ttk.Combobox(wf, textvariable=wmodel_var, values=WHISPER_MODELS, width=12, state="readonly").grid(
        row=2, column=1, sticky="w", padx=4)
    ttk.Label(wf, text="(base = rápido, small = equilíbrio, medium = preciso e lento)").grid(
        row=2, column=2, sticky="w")

    beam_var = tk.IntVar(value=config["whisper"].get("beam_size", 1))
    ttk.Label(wf, text="Whisper — beam size:").grid(row=3, column=0, sticky="w")
    ttk.Spinbox(wf, textvariable=beam_var, from_=1, to=5, width=6).grid(row=3, column=1, sticky="w", padx=4)
    ttk.Label(wf, text="(1 = rápido, 5 = um pouco mais preciso)").grid(row=3, column=2, sticky="w")

    # ---- Vícios de fala ----
    ff = ttk.LabelFrame(body, text="Vícios de fala removidos (um por linha)", padding=8)
    ff.pack(fill="x", **pad)
    fillers_text = tk.Text(ff, height=5, width=44)
    fillers_text.pack(fill="x")
    fillers_text.insert("1.0", "\n".join(config.get("fillers", [])))

    # ---- Limpeza por LLM ----
    of = ttk.LabelFrame(body, text="Limpeza por LLM (além da limpeza rápida por regex)", padding=8)
    of.pack(fill="x", **pad)

    o = config["ollama"]
    g = config.get("gemini", {})
    provider_var = tk.StringVar(
        value="gemini" if g.get("enabled") else ("ollama" if o["enabled"] else "none"))
    radios = ttk.Frame(of)
    radios.grid(row=0, column=0, columnspan=2, sticky="w")
    ttk.Radiobutton(radios, text="Nenhum (só regex, instantâneo)", variable=provider_var,
                    value="none").pack(anchor="w")
    ttk.Radiobutton(radios, text="Ollama (local, lento nesta máquina)", variable=provider_var,
                    value="ollama").pack(anchor="w")
    ttk.Radiobutton(radios, text="Gemini (nuvem, ~1 s — o texto sai da máquina)", variable=provider_var,
                    value="gemini").pack(anchor="w")

    ttk.Separator(of, orient="horizontal").grid(row=1, column=0, columnspan=2, sticky="ew", pady=4)

    omodel_var = tk.StringVar(value=o["model"])
    ttk.Label(of, text="Ollama — modelo:").grid(row=2, column=0, sticky="w")
    omodel_combo = ttk.Combobox(of, textvariable=omodel_var, values=[o["model"]], width=24)
    omodel_combo.grid(row=2, column=1, sticky="w", padx=4)

    url_var = tk.StringVar(value=o["url"])
    ttk.Label(of, text="Ollama — URL:").grid(row=3, column=0, sticky="w")
    ttk.Entry(of, textvariable=url_var, width=28).grid(row=3, column=1, sticky="w", padx=4)

    timeout_var = tk.IntVar(value=o.get("timeout_seconds", 90))
    ttk.Label(of, text="Ollama — timeout (s):").grid(row=4, column=0, sticky="w")
    ttk.Spinbox(of, textvariable=timeout_var, from_=10, to=600, width=6).grid(row=4, column=1, sticky="w", padx=4)

    ttk.Separator(of, orient="horizontal").grid(row=5, column=0, columnspan=2, sticky="ew", pady=4)

    gkey_var = tk.StringVar(value=g.get("api_key", ""))
    ttk.Label(of, text="Gemini — API key:").grid(row=6, column=0, sticky="w")
    ttk.Entry(of, textvariable=gkey_var, width=40, show="•").grid(row=6, column=1, sticky="w", padx=4)

    gmodel_var = tk.StringVar(value=g.get("model", "gemini-2.5-flash-lite"))
    ttk.Label(of, text="Gemini — modelo:").grid(row=7, column=0, sticky="w")
    ttk.Combobox(of, textvariable=gmodel_var, width=24,
                 values=["gemini-2.5-flash-lite", "gemini-2.5-flash"]).grid(row=7, column=1, sticky="w", padx=4)

    def load_ollama_models():
        try:
            resp = requests.get(f"{url_var.get().rstrip('/')}/api/tags", timeout=5)
            names = [m["name"] for m in resp.json().get("models", [])]
            if names and win.winfo_exists():
                win.after(0, lambda: omodel_combo.config(values=names))
        except Exception:
            pass

    threading.Thread(target=load_ollama_models, daemon=True).start()

    # ---- Aba Reunião ----
    mt = meeting.settings(config)
    default_dev = "(padrão do sistema)"

    mq = ttk.LabelFrame(mbody, text="Gravação padrão (atalho)", padding=8)
    mq.pack(fill="x", **pad)
    mhotkey_var = tk.StringVar(value=mt["hotkey"])
    ttk.Label(mq, text="Atalho:").grid(row=0, column=0, sticky="w")
    ttk.Entry(mq, textvariable=mhotkey_var, width=24).grid(row=0, column=1, sticky="w", padx=4)
    mcapture_btn = ttk.Button(mq, text="Capturar")
    mcapture_btn.config(command=lambda: capture_into(mhotkey_var, mcapture_btn))
    mcapture_btn.grid(row=0, column=2, padx=4)
    ttk.Label(mq, text="(vazio = sem atalho)").grid(row=0, column=3, sticky="w")

    mlang_var = tk.StringVar(value=mt["language"])
    ttk.Label(mq, text="Idioma:").grid(row=1, column=0, sticky="w", pady=(4, 0))
    mlangs = ttk.Frame(mq)
    mlangs.grid(row=1, column=1, columnspan=3, sticky="w", padx=4, pady=(4, 0))
    for text, value in (("Português", "pt"), ("Inglês", "en"), ("Automático", "auto")):
        ttk.Radiobutton(mlangs, text=text, value=value, variable=mlang_var).pack(side="left", padx=(0, 10))

    mmode_var = tk.StringVar(value=mt["mode"])
    ttk.Label(mq, text="Processamento:").grid(row=2, column=0, sticky="nw", pady=(4, 0))
    mmodes = ttk.Frame(mq)
    mmodes.grid(row=2, column=1, columnspan=3, sticky="w", padx=4, pady=(4, 0))
    ttk.Radiobutton(mmodes, text="Na nuvem (áudio vai ao servidor; mais rápido e preciso)",
                    value="online", variable=mmode_var).pack(anchor="w")
    ttk.Radiobutton(mmodes, text="Neste PC (Whisper; o áudio não sai da máquina)",
                    value="local", variable=mmode_var).pack(anchor="w")
    ttk.Label(mq, wraplength=520, justify="left", foreground="#555",
              text="O atalho começa a gravar na hora, sem perguntar nada, com o idioma e o "
                   "processamento acima; o cliente é definido depois, na página da reunião. "
                   "Com uma gravação em andamento, o mesmo atalho pede confirmação para parar. "
                   "Estes também são os valores iniciais do menu Gravar reunião."
              ).grid(row=3, column=0, columnspan=4, sticky="w", pady=(8, 0))

    md = ttk.LabelFrame(mbody, text="Dispositivos de áudio", padding=8)
    md.pack(fill="x", **pad)
    mmic_var = tk.StringVar(value=mt["microphone"] or default_dev)
    ttk.Label(md, text="Microfone:").grid(row=0, column=0, sticky="w")
    mmic_combo = ttk.Combobox(md, textvariable=mmic_var, width=48,
                              values=[default_dev] + ([mt["microphone"]] if mt["microphone"] else []))
    mmic_combo.grid(row=0, column=1, sticky="w", padx=4, pady=2)
    mspk_var = tk.StringVar(value=mt["speaker"] or default_dev)
    ttk.Label(md, text="Som do sistema:").grid(row=1, column=0, sticky="w")
    mspk_combo = ttk.Combobox(md, textvariable=mspk_var, width=48,
                              values=[default_dev] + ([mt["speaker"]] if mt["speaker"] else []))
    mspk_combo.grid(row=1, column=1, sticky="w", padx=4, pady=2)
    ttk.Label(md, wraplength=520, justify="left", foreground="#555",
              text="Som do sistema é a saída por onde você ouve a reunião (caixa de som ou "
                   "fone). Se ela não for a saída padrão do Windows, escolha-a aqui, senão a voz "
                   "dos outros participantes não é gravada."
              ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))

    def load_audio_devices():
        try:
            mics, speakers = meeting.list_devices()
            if win.winfo_exists():
                win.after(0, lambda: (mmic_combo.config(values=[default_dev] + mics),
                                      mspk_combo.config(values=[default_dev] + speakers)))
        except Exception:
            pass  # sem a biblioteca de captura, os campos seguem editáveis à mão

    threading.Thread(target=load_audio_devices, daemon=True).start()

    ms = ttk.LabelFrame(mbody, text="Servidor de reuniões", padding=8)
    ms.pack(fill="x", **pad)
    murl_var = tk.StringVar(value=mt["server_url"])
    ttk.Label(ms, text="Endereço:").grid(row=0, column=0, sticky="w")
    ttk.Entry(ms, textvariable=murl_var, width=50).grid(row=0, column=1, sticky="w", padx=4, pady=2)
    mtoken_var = tk.StringVar(value=mt["token"])
    ttk.Label(ms, text="Token:").grid(row=1, column=0, sticky="w")
    ttk.Entry(ms, textvariable=mtoken_var, width=50, show="•").grid(row=1, column=1, sticky="w", padx=4, pady=2)
    ttk.Label(ms, foreground="#555", text="Sem endereço, as reuniões ficam só gravadas neste PC."
              ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))
    mlive_var = tk.BooleanVar(value=bool(mt["live"]))
    ttk.Checkbutton(ms, variable=mlive_var,
                    text="Transcrição ao vivo: abrir a janela de acompanhamento ao iniciar (só na nuvem)"
                    ).grid(row=3, column=0, columnspan=2, sticky="w", pady=(6, 0))

    # ---- Botões ----
    btns = ttk.Frame(outer)
    btns.pack(fill="x", pady=(8, 0))

    def save():
        hotkey = hotkey_var.get().strip()
        try:
            hotkeys.validate(hotkey)
        except ValueError:
            messagebox.showerror("myFlow", f"Atalho inválido: {hotkey!r}", parent=win)
            return
        mhotkey = mhotkey_var.get().strip()
        if mhotkey:
            try:
                hotkeys.validate(mhotkey)
            except ValueError:
                tabs.select(mbody)
                messagebox.showerror("myFlow", f"Atalho de reunião inválido: {mhotkey!r}", parent=win)
                return
            if mhotkey.lower() == hotkey.lower():
                tabs.select(mbody)
                messagebox.showerror("myFlow", "O atalho de reunião não pode ser o mesmo do ditado.",
                                     parent=win)
                return
        if ((provider_var.get() == "gemini" or transcriber_var.get() == "gemini")
                and not gkey_var.get().strip()):
            messagebox.showerror("myFlow", "Para usar o Gemini, cole sua API key "
                                 "(gratuita em https://aistudio.google.com/apikey).", parent=win)
            return
        try:
            new_config = {
                **config,  # preserva seções que o painel não edita (meeting, mainbrain...)
                "hotkey": hotkey,
                "language": lang_var.get(),
                "transcriber": transcriber_var.get(),
                "whisper": {
                    **config["whisper"],
                    "model": wmodel_var.get(),
                    "beam_size": int(beam_var.get()),
                },
                "fillers": [ln.strip() for ln in fillers_text.get("1.0", "end").splitlines() if ln.strip()],
                "gemini": {
                    **config.get("gemini", {}),
                    "enabled": provider_var.get() == "gemini",
                    "api_key": gkey_var.get().strip(),
                    "model": gmodel_var.get().strip(),
                    "timeout_seconds": config.get("gemini", {}).get("timeout_seconds", 20),
                },
                "ollama": {
                    **config["ollama"],
                    "enabled": provider_var.get() == "ollama",
                    "model": omodel_var.get().strip(),
                    "url": url_var.get().strip(),
                    "timeout_seconds": int(timeout_var.get()),
                },
                "beeps": beeps_var.get(),
                "overlay": overlay_var.get(),
                "min_recording_seconds": float(min_rec_var.get()),
                "max_recording_seconds": int(max_rec_var.get()),
                "hold_threshold_seconds": config.get("hold_threshold_seconds", 0.5),
                "meeting": {
                    **config.get("meeting", {}),
                    "hotkey": mhotkey,
                    "language": mlang_var.get(),
                    "mode": mmode_var.get(),
                    "microphone": "" if mmic_var.get().strip() in ("", default_dev) else mmic_var.get().strip(),
                    "speaker": "" if mspk_var.get().strip() in ("", default_dev) else mspk_var.get().strip(),
                    "server_url": murl_var.get().strip().rstrip("/"),
                    "token": mtoken_var.get().strip(),
                    "live": mlive_var.get(),
                },
            }
        except tk.TclError as exc:
            messagebox.showerror("myFlow", f"Valor inválido: {exc}", parent=win)
            return
        try:
            autostart.set_enabled(autostart_var.get())
        except OSError as exc:
            messagebox.showwarning("myFlow", f"Não consegui alterar a inicialização com o Windows: {exc}", parent=win)
        on_save(new_config)
        win.destroy()

    ttk.Button(btns, text="Salvar", command=save).pack(side="right", padx=4)
    ttk.Button(btns, text="Cancelar", command=win.destroy).pack(side="right")
