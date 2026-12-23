"""Indicador flutuante de estado: pílula sem borda na parte inferior da tela,
visível durante RECORDING (vermelho) e PROCESSING (âmbar), oculta em IDLE.

Tkinter: todos os métodos desta classe SÓ podem rodar na thread principal
(myflow encaminha as trocas de estado via _ui_queue).
"""

import tkinter as tk

_COLORS = {"recording": "#c62828", "processing": "#c98a1b"}
_TEXTS = {"recording": "●  Gravando", "processing": "●  Processando…"}
_MARGIN_BOTTOM = 64  # px acima da borda inferior (evita a barra de tarefas)


class Overlay:
    def __init__(self, root: tk.Tk):
        self._win = tk.Toplevel(root)
        self._win.withdraw()
        self._win.overrideredirect(True)  # sem borda/título; não aparece na barra de tarefas
        self._win.attributes("-topmost", True)
        try:
            self._win.attributes("-alpha", 0.88)
        except tk.TclError:
            pass  # alpha não suportado em alguns X11
        self._label = tk.Label(self._win, text="", font=("Segoe UI", 11, "bold"),
                               fg="white", bg=_COLORS["recording"], padx=16, pady=7)
        self._label.pack()
        self._visible = False

    def set_state(self, state: str) -> None:
        """Mostra a pílula para 'recording'/'processing'; qualquer outro estado oculta."""
        if state in _TEXTS:
            self._label.config(text=_TEXTS[state], bg=_COLORS[state])
            self._win.configure(bg=_COLORS[state])
            if not self._visible:
                self._place()
                self._win.deiconify()
                self._win.attributes("-topmost", True)  # reafirma após o deiconify
                self._visible = True
        elif self._visible:
            self._win.withdraw()
            self._visible = False

    def _place(self) -> None:
        self._win.update_idletasks()
        w = self._label.winfo_reqwidth()
        h = self._label.winfo_reqheight()
        x = (self._win.winfo_screenwidth() - w) // 2
        y = self._win.winfo_screenheight() - h - _MARGIN_BOTTOM
        self._win.geometry(f"+{x}+{y}")
