"""Limpeza do texto transcrito: regex instantâneo (vícios de fala) e, opcionalmente,
LLM — `Cleaner` (Ollama local) ou `GeminiCleaner` (API do Gemini na nuvem)."""

import logging
import re

import requests

log = logging.getLogger("myflow")

DEFAULT_FILLERS = ["éé", "ééé", "hã", "hum", "uhm", "tipo assim"]


def quick_clean(text: str, fillers: list[str] | None = None) -> str:
    """Limpeza determinística e instantânea: remove vícios de fala e palavras duplicadas,
    ajusta espaçamento e pontuação. Nunca troca palavras."""
    if not text:
        return text
    for filler in fillers if fillers is not None else DEFAULT_FILLERS:
        # remove o vício junto com vírgulas ao redor: "oi, éé, tudo bem" -> "oi, tudo bem"
        text = re.sub(rf",?\s*\b{re.escape(filler)}\b,?", " ", text, flags=re.IGNORECASE)
    # colapsa palavra imediatamente repetida: "reunião reunião" -> "reunião"
    text = re.sub(r"\b(\w+)(\s+\1\b)+", r"\1", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    text = re.sub(r"\s{2,}", " ", text).strip(" ,")
    if text:
        text = text[0].upper() + text[1:]
        if text[-1].isalnum():
            text += "."
    return text

SYSTEM_PROMPT = """Corrija pontuação/capitalização e remova vícios de fala ("éé", "hã", "tipo assim", repetições). NÃO troque palavras nem formalize ("pra" continua "pra"). Responda só com o texto limpo.

Entrada: oi tudo bem éé eu queria tipo assim marcar uma reunião pra amanhã amanhã de manhã
Saída: Oi, tudo bem? Eu queria marcar uma reunião pra amanhã de manhã."""


class GeminiCleaner:
    """Limpeza via API do Gemini (nuvem). Rápido (~1 s), mas o texto sai da máquina."""

    def __init__(self, api_key: str, model: str = "gemini-2.5-flash-lite", timeout_seconds: int = 20):
        self._api_key = api_key
        self._model = model
        self._timeout = timeout_seconds

    def prewarm(self) -> None:
        pass  # API na nuvem, nada a pré-carregar

    def clean(self, text: str) -> str:
        """Retorna o texto limpo; em caso de erro (sem chave, sem internet), retorna o original."""
        if not text or not self._api_key:
            if not self._api_key:
                log.info("Gemini sem API key configurada; usando texto sem LLM.")
            return text
        body = {
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": [{"text": text}]}],
            "generationConfig": {"temperature": 0.2},
        }
        if "2.5" in self._model:
            # desliga o "thinking" dos modelos 2.5 — desnecessário p/ limpeza e dobra a latência
            body["generationConfig"]["thinkingConfig"] = {"thinkingBudget": 0}
        try:
            resp = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{self._model}:generateContent",
                headers={"x-goog-api-key": self._api_key},  # fora da URL: não vaza no log
                json=body,
                timeout=self._timeout,
            )
            resp.raise_for_status()
            cleaned = resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
            return cleaned if cleaned else text
        except Exception as exc:
            log.info("Gemini indisponível (%s); usando texto sem LLM.", exc)
            return text


class Cleaner:
    def __init__(self, url: str, model: str, timeout_seconds: int = 90, options: dict | None = None):
        self._url = url.rstrip("/")
        self._model = model
        self._timeout = timeout_seconds
        self._options = {"temperature": 0.2, **(options or {})}

    def prewarm(self) -> None:
        """Carrega o modelo na memória do Ollama para o primeiro ditado não pagar o tempo de load."""
        try:
            requests.post(
                f"{self._url}/api/generate",
                json={"model": self._model, "keep_alive": "30m", "options": self._options},
                timeout=self._timeout,
            )
        except Exception:
            pass

    def clean(self, text: str) -> str:
        """Retorna o texto limpo; em caso de erro no Ollama, retorna o texto original."""
        if not text:
            return text
        try:
            resp = requests.post(
                f"{self._url}/api/chat",
                json={
                    "model": self._model,
                    "stream": False,
                    "keep_alive": "30m",
                    "options": self._options,
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": text},
                    ],
                },
                timeout=self._timeout,
            )
            resp.raise_for_status()
            cleaned = resp.json()["message"]["content"].strip()
            return cleaned if cleaned else text
        except Exception as exc:
            log.info("Ollama indisponível (%s); usando transcrição crua.", exc)
            return text
