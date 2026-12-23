"""Abstração de hotkey global, captura de atalho e Ctrl+V por plataforma.

Windows: lib `keyboard` (hooks de baixo nível, não requer admin).
Linux:   lib `pynput` (funciona sem root no X11 — padrão do Linux Mint; em Wayland não funciona).

Formato de atalho no config: "ctrl+shift+space" (minúsculas, separado por +).
"""

import sys

_MODIFIERS = ["ctrl", "shift", "alt", "windows", "cmd"]

if sys.platform == "win32":
    import keyboard as _kb

    def register(hotkey: str, on_press, on_release=None) -> None:
        """Registra a hotkey. on_release (opcional) dispara quando a tecla PRINCIPAL do
        atalho é solta — mesmo sem os modificadores; quem gerencia o pareamento
        press/release é o chamador (myflow usa isso para o push-to-talk)."""
        _kb.add_hotkey(hotkey, on_press, suppress=False)
        if on_release is not None:
            main_key = hotkey.lower().split("+")[-1].strip()
            _kb.on_release_key(main_key, lambda event: on_release())

    def register_extra(hotkey: str, on_press) -> None:
        """Atalho adicional, só de press (modo reunião). unregister_all() também o remove."""
        _kb.add_hotkey(hotkey, on_press, suppress=False)

    def unregister_all() -> None:
        _kb.unhook_all()

    def validate(hotkey: str) -> None:
        """Levanta ValueError se o atalho for inválido."""
        _kb.parse_hotkey(hotkey)

    def read_hotkey() -> str:
        """Bloqueia até o usuário pressionar uma combinação; retorna ex.: 'ctrl+shift+space'."""
        return _kb.read_hotkey(suppress=False)

    def send_paste() -> None:
        _kb.send("ctrl+v")

else:
    import threading

    from pynput import keyboard as _pk

    _listener: "_pk.Listener | None" = None

    def _to_pynput(hotkey: str) -> str:
        # "ctrl+shift+space" -> "<ctrl>+<shift>+<space>"; caracteres soltos ficam sem <>
        parts = []
        for token in hotkey.lower().split("+"):
            token = token.strip()
            if token == "windows":
                token = "cmd"
            parts.append(token if len(token) == 1 else f"<{token}>")
        return "+".join(parts)

    def register(hotkey: str, on_press, on_release=None) -> None:
        """Registra a hotkey. on_release (opcional) dispara quando a tecla PRINCIPAL do
        atalho é solta — mesmo sem os modificadores; quem gerencia o pareamento
        press/release é o chamador (myflow usa isso para o push-to-talk)."""
        global _listener
        unregister_all()
        tokens = [t.strip() for t in hotkey.lower().split("+")]
        required_mods = set(tokens[:-1])  # _key_name já devolve nomes canônicos ("windows", não "cmd")
        main_key = tokens[-1]
        pressed_mods: set[str] = set()

        def _on_press(key):
            name = _key_name(key)
            if name in _MODIFIERS:
                pressed_mods.add(name)
            elif name == main_key and required_mods <= pressed_mods:
                on_press()

        def _on_release(key):
            name = _key_name(key)
            if name in _MODIFIERS:
                pressed_mods.discard(name)
            elif name == main_key and on_release is not None:
                on_release()

        _listener = _pk.Listener(on_press=_on_press, on_release=_on_release)
        _listener.start()

    def register_extra(hotkey: str, on_press) -> None:
        """Ainda não suportado no Linux: register() mantém um único listener, e criar outro
        aqui derrubaria a hotkey do ditado. O modo reunião segue acessível pela bandeja."""
        raise NotImplementedError("atalho extra ainda não suportado no Linux")

    def unregister_all() -> None:
        global _listener
        if _listener is not None:
            _listener.stop()
            _listener = None

    def validate(hotkey: str) -> None:
        _pk.HotKey.parse(_to_pynput(hotkey))

    def _key_name(key) -> str:
        if isinstance(key, _pk.KeyCode) and key.char:
            return key.char.lower()
        name = getattr(key, "name", str(key))
        for suffix in ("_l", "_r", "_gr"):
            name = name.removesuffix(suffix)
        return {"cmd": "windows"}.get(name, name)

    def read_hotkey() -> str:
        """Bloqueia até o usuário pressionar uma combinação; retorna ex.: 'ctrl+shift+space'."""
        pressed: set[str] = set()
        result: list[str] = []
        done = threading.Event()

        def on_press(key):
            name = _key_name(key)
            if name in _MODIFIERS:
                pressed.add(name)
            else:
                mods = [m for m in _MODIFIERS if m in pressed]
                result.append("+".join(mods + [name]))
                done.set()
                return False

        def on_release(key):
            pressed.discard(_key_name(key))

        with _pk.Listener(on_press=on_press, on_release=on_release):
            done.wait(timeout=30)
        return result[0] if result else ""

    def send_paste() -> None:
        controller = _pk.Controller()
        with controller.pressed(_pk.Key.ctrl):
            controller.tap("v")
