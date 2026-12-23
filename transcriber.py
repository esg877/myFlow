"""Transcrição: local com faster-whisper, ou na nuvem via API do Gemini
(GeminiTranscriber — mais rápido para ditados longos, com fallback no Whisper local)."""

import base64
import io
import logging
import wave

import numpy as np
import requests
from faster_whisper import WhisperModel

from recorder import SAMPLE_RATE

log = logging.getLogger("myflow")


class Transcriber:
    cleaned_last = False  # o Whisper só transcreve; a limpeza fica com o regex/LLM

    def __init__(self, model: str = "small", device: str = "cpu", compute_type: str = "int8",
                 language: str = "pt", beam_size: int = 1):
        self._model_name = model
        self._device = device
        self._compute_type = compute_type
        self._language = language
        self._beam_size = beam_size
        self._model: WhisperModel | None = None

    def load(self) -> None:
        """Carrega o modelo (baixa na primeira execução). Chamar no startup para evitar latência no primeiro ditado."""
        if self._model is None:
            self._model = WhisperModel(
                self._model_name,
                device=self._device,
                compute_type=self._compute_type,
            )

    def transcribe(self, audio: np.ndarray) -> str:
        self.load()
        segments, _info = self._model.transcribe(
            audio,
            language=self._language,
            vad_filter=True,
            beam_size=self._beam_size,
        )
        return " ".join(seg.text.strip() for seg in segments).strip()


_LANG_NAMES = {"pt": "português do Brasil", "en": "inglês", "es": "espanhol",
               "fr": "francês", "de": "alemão", "it": "italiano"}


def _to_wav_b64(audio: np.ndarray) -> str:
    """float32 [-1, 1] @ 16 kHz -> WAV PCM 16-bit em base64 (formato inline da API)."""
    pcm16 = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(pcm16.tobytes())
    return base64.b64encode(buf.getvalue()).decode("ascii")


class GeminiTranscriber:
    """Transcreve E limpa numa chamada só à API do Gemini. Qualquer erro (sem internet,
    sem chave, resposta inválida) cai no Whisper local — por isso o fallback é carregado
    no startup mesmo neste modo. O áudio da voz sai da máquina; escolha explícita do usuário."""

    # inline base64 no generateContent tem limite de ~20 MB de request
    MAX_SECONDS = 450

    def __init__(self, api_key: str, model: str, language: str, fallback: Transcriber,
                 timeout_seconds: int = 45):
        self._api_key = api_key
        self._model = model
        self._language = language
        self._fallback = fallback
        self._timeout = timeout_seconds
        self.cleaned_last = False  # True quando a última transcrição veio limpa do Gemini

    def load(self) -> None:
        self._fallback.load()  # pré-carrega o Whisper para o fallback não pagar o load

    def _prompt(self) -> str:
        lang = _LANG_NAMES.get(self._language)
        alvo = f"em {lang}" if lang else "no idioma falado"
        return (f"Transcreva o áudio {alvo}. Corrija pontuação e capitalização e remova vícios "
                'de fala ("éé", "hã", "tipo assim", palavras repetidas). NÃO troque palavras nem '
                'formalize ("pra" continua "pra"). Se não houver fala, responda vazio. '
                "Responda SÓ com a transcrição limpa.")

    def transcribe(self, audio: np.ndarray) -> str:
        self.cleaned_last = False
        if not self._api_key:
            log.info("Gemini sem API key; transcrevendo com o Whisper local.")
            return self._fallback.transcribe(audio)
        if len(audio) > self.MAX_SECONDS * SAMPLE_RATE:
            log.info("Áudio > %s s excede o limite inline do Gemini; transcrevendo local.",
                     self.MAX_SECONDS)
            return self._fallback.transcribe(audio)
        body = {
            "systemInstruction": {"parts": [{"text": self._prompt()}]},
            "contents": [{"role": "user", "parts": [
                {"inline_data": {"mime_type": "audio/wav", "data": _to_wav_b64(audio)}},
            ]}],
            "generationConfig": {"temperature": 0.1},
        }
        if "2.5" in self._model:
            # desliga o "thinking" dos modelos 2.5 — desnecessário e dobra a latência
            body["generationConfig"]["thinkingConfig"] = {"thinkingBudget": 0}
        try:
            resp = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{self._model}:generateContent",
                # chave no cabeçalho, não na URL: a URL aparece nas mensagens de erro do
                # requests e ia parar no myflow.log
                headers={"x-goog-api-key": self._api_key},
                json=body,
                timeout=self._timeout,
            )
            resp.raise_for_status()
            text = resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
            self.cleaned_last = True
            return text
        except Exception as exc:
            log.info("Gemini indisponível para transcrição (%s); usando o Whisper local.", exc)
            return self._fallback.transcribe(audio)
