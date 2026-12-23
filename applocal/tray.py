"""Bandeja genérica dirigida por config: status por cor + menu dinâmico.

Uso: monte uma lista de itens (dicts) e passe uma função que devolve o status
atual; o TrayController cuida do ícone, do tooltip e do menu.

Item = "SEP"  (separador)  ou  dict com:
  text     : str | callable() -> str
  on_click : callable() (opcional; ausência = item de cabeçalho)
  enabled  : bool | callable() -> bool   (opcional)
  checked  : callable() -> bool          (opcional; vira checkbox)
  default  : bool                        (opcional; ação do clique esquerdo)
"""
from __future__ import annotations

import pystray
from pystray import Menu, MenuItem as Item

from .icon import make_status_icon


def _as_item_callable(value):
    """Aceita valor fixo ou callable() e devolve callable(item) para o pystray."""
    if callable(value):
        return lambda item: value()
    return lambda item: value


class TrayController:
    def __init__(self, app_name: str, letter: str, status_fn,
                 items: list, palette: dict | None = None, tooltip_fn=None,
                 icon_fn=None):
        self.app_name = app_name
        self.letter = letter
        self.status_fn = status_fn          # () -> str (chave de status)
        self.items = items
        self.palette = palette
        # icon_fn(status) -> PIL.Image substitui o ícone "letra" padrão (ex.: hexágono).
        self.icon_fn = icon_fn
        self.tooltip_fn = tooltip_fn or (lambda st: f"{app_name} — {st}")
        self.icon: pystray.Icon | None = None

    def _icon_for(self, status):
        if self.icon_fn:
            return self.icon_fn(status)
        return make_status_icon(self.letter, status, self.palette)

    def _make_action(self, action):
        # pystray inspeciona co_argcount: a ação precisa ter exatamente (icon, item)
        def run(icon, item):
            action()
            self.refresh()
        return run

    def _build_menu(self) -> Menu:
        built = []
        for spec in self.items:
            if spec == "SEP":
                built.append(Menu.SEPARATOR)
                continue
            text = _as_item_callable(spec["text"])
            action = spec.get("on_click")
            wrapped = self._make_action(action) if action is not None else None
            kwargs = {}
            if "enabled" in spec:
                kwargs["enabled"] = _as_item_callable(spec["enabled"])
            if "checked" in spec:
                kwargs["checked"] = _as_item_callable(spec["checked"])
            if spec.get("default"):
                kwargs["default"] = True
            built.append(Item(text, wrapped, **kwargs))
        return Menu(*built)

    def refresh(self):
        if not self.icon:
            return
        st = self.status_fn()
        self.icon.icon = self._icon_for(st)
        self.icon.title = self.tooltip_fn(st)
        self.icon.update_menu()

    def _new_icon(self) -> pystray.Icon:
        st = self.status_fn()
        return pystray.Icon(self.app_name, self._icon_for(st),
                            self.tooltip_fn(st), menu=self._build_menu())

    def run(self):
        """Bloqueante (dono da thread). Use quando a bandeja é o loop principal."""
        self.icon = self._new_icon()
        self.icon.run()

    def run_detached(self):
        """Não-bloqueante — a bandeja roda em background. Use quando outro loop
        (ex.: Tkinter mainloop) é o dono da thread principal, como no myFlow."""
        self.icon = self._new_icon()
        self.icon.run_detached()

    def stop(self):
        if self.icon:
            self.icon.stop()
