# myFlow

Ditado por voz local para Windows e Linux Mint — um clone do Wispr Flow usando
[faster-whisper](https://github.com/SYSTRAN/faster-whisper) para transcrição e limpeza
do texto (pontuação, capitalização, vícios de fala) por regex instantâneo, com LLM opcional:
[Ollama](https://ollama.com) (local) ou API do Gemini (nuvem).

A transcrição pode ser 100% local (Whisper) ou via Gemini na nuvem — muito mais rápida para
ditados longos, transcreve e limpa numa chamada só, e **envia o áudio da voz ao Google**;
qualquer erro (sem internet, sem chave) cai automaticamente no Whisper local.

## Como usar

### Windows

```
copy config.example.json config.json
pip install -r requirements.txt
python myflow.py
```

### Linux Mint

```bash
sudo apt install python3-tk python3-pip xclip
# Ollama (se for usar a limpeza por LLM): curl -fsSL https://ollama.com/install.sh | sh
cp config.example.json config.json
pip3 install -r requirements.txt
python3 myflow.py
```

### Primeira execução em uma máquina nova

Copie `config.example.json` para `config.json`, instale as dependências e rode.
O `config.json` guarda suas chaves e por isso fica fora do git. Na primeira execução o app:
1. Roda um **diagnóstico automático** (GPU/VRAM, RAM, CPU, microfone, Ollama, internet) e grava os
   ajustes específicos da máquina em `config.machine-<hostname>.json` — ex.: GPU com pouca VRAM
   força o Ollama para CPU. Para re-rodar (trocou de hardware): `python diagnose.py`.
2. Baixa o modelo Whisper (~460 MB para o `small`).

O `config.json` vale para todas as máquinas (se a pasta for sincronizada entre elas); o `config.machine-*.json`
é aplicado por cima dele e cada máquina usa só o seu.

### Mudou a pasta de lugar?

Pode mover à vontade — os caminhos internos são relativos. O registro de autostart guarda caminho
absoluto, mas o app o corrige sozinho na primeira execução manual após a mudança.

Notas do Linux:
- A hotkey global usa `pynput`, que funciona na **sessão X11** (padrão do Mint/Cinnamon).
  Em Wayland, hotkeys globais e o auto-colar não funcionam.
- O `xclip` é necessário para o clipboard (`pyperclip`).
- Em alguns terminais o colar é Ctrl+Shift+V; nesses apps o texto fica no clipboard, é só colar manualmente.

## Uso

1. Espere aparecer `Pronto!` no terminal (na primeira execução o modelo Whisper é baixado, ~460 MB).
2. Clique no campo de texto de qualquer aplicativo.
3. Aperte **Ctrl+Shift+Espaço** → beep agudo, começa a gravar (pílula vermelha "Gravando"
   aparece na parte de baixo da tela).
4. Fale.
5. Aperte **Ctrl+Shift+Espaço** de novo → beep grave, o texto é transcrito, limpo e colado no app ativo.

**Push-to-talk**: em vez de dois toques, você pode **segurar** o atalho enquanto fala e soltar
no final — soltar já para e transcreve. Toques rápidos (< 0,5 s) continuam funcionando como
liga/desliga. Se a gravação for esquecida ligada, ela para sozinha ao atingir a gravação
máxima configurada (padrão: 120 s) e transcreve o que tem.

O hexágono na bandeja mostra o estado: azul = ocioso, vermelho = gravando, âmbar = processando, cinza = desativado.
Menu de contexto do ícone: **Ativado** (liga/desliga o app), **Configurações...** (painel completo), **Sair**.

## Iniciar com o sistema

Marque "Iniciar junto com o Windows" no painel de configurações. No Windows registra em
`HKCU\Software\Microsoft\Windows\CurrentVersion\Run` (com `pythonw.exe`, sem console);
no Linux cria `~/.config/autostart/myflow.desktop` (padrão XDG).

## Configuração

Tudo é editável pelo painel (menu da bandeja → Configurações...): atalho (com botão de captura),
idioma, modelo Whisper, beam size, lista de vícios de fala, provedor de limpeza
(Nenhum / Ollama / Gemini) e inicialização com o sistema.
O arquivo `config.json` guarda os mesmos valores:

| Chave | Descrição |
|---|---|
| `hotkey` | Atalho global de liga/desliga (sintaxe da lib `keyboard`, ex: `"f8"`, `"ctrl+alt+space"`) |
| `language` | Idioma da transcrição (`"pt"`) |
| `transcriber` | `"whisper"` (local, offline) ou `"gemini"` (nuvem: rápido, o áudio sai da máquina, fallback local automático; usa a `gemini.api_key`) |
| `whisper.model` | `base` (rápido), `small` (padrão), `medium` (mais preciso, ~3x mais lento em CPU) |
| `whisper.beam_size` | `1` (padrão, rápido) a `5` (um pouco mais preciso e mais lento) |
| `fillers` | Vícios de fala removidos instantaneamente por regex após a transcrição |
| `ollama.enabled` | `true` passa o texto pelo LLM local (+~9 s com o 7B nesta CPU) |
| `gemini.enabled` | `true` usa a API do Gemini na nuvem (~1 s; requer `gemini.api_key` — gratuita em aistudio.google.com/apikey). **O texto ditado é enviado ao Google.** |
| `ollama.model` | Modelo do Ollama usado na limpeza |
| `beeps` | Beeps de início/fim de gravação |
| `overlay` | Pílula "Gravando/Processando…" na parte inferior da tela |
| `min_recording_seconds` | Gravações mais curtas que isso são descartadas |
| `max_recording_seconds` | Ao atingir, a gravação para e transcreve sozinha (proteção contra hotkey esquecida ligada) |
| `hold_threshold_seconds` | Segurar o atalho por mais que isso vira push-to-talk (soltar = transcrever); só no config, não no painel |

Ajustes específicos de hardware (ex.: `ollama.options.num_gpu: 0` para GPUs com pouca VRAM,
que derrubam o llama-server) **não ficam no config.json** — o diagnóstico automático os grava
em `config.machine-<hostname>.json`, aplicado por cima do config na inicialização.

## Logs

Além do console, tudo é gravado em um arquivo rotativo — essencial quando o app inicia com o
sistema (`pythonw.exe` não tem console): `%LOCALAPPDATA%\myFlow\myflow.log` no Windows,
`~/.local/state/myFlow/myflow.log` no Linux. O arquivo fica fora da pasta do app de propósito
(a pasta sincroniza via Dropbox).

## Latência esperada (CPU)

- Whisper `small` com `beam_size` 1: ~0,7 s por segundo de fala.
- Transcrição via Gemini (`transcriber: "gemini"`): ~3 s quase independente da duração
  (já sai limpa — a etapa de limpeza por LLM é pulada; o regex ainda roda). Áudios acima
  de ~7,5 min excedem o limite da API e vão direto para o Whisper local.
- Limpeza regex (pontuação do próprio Whisper + remoção de vícios): instantânea.
- Gemini Flash-Lite (nuvem): +~0,5–1,5 s por frase. Melhor custo-benefício se privacidade não for exigência.
- Ollama local: +~9 s por frase com qwen2.5 7B em CPU.
  Modelos menores (1.5b) são mais rápidos porém reescrevem demais o texto — por isso o padrão é regex.
- Se o LLM escolhido falhar (sem internet, sem chave, Ollama parado), o app cola o texto da limpeza regex.

## Arquitetura

```
hotkey (toggle) → recorder.py (mic 16 kHz) → transcriber.py (faster-whisper local)
              → cleaner.py (regex instantâneo + LLM opcional: Ollama local ou Gemini nuvem)
              → injector.py (clipboard + Ctrl+V)
```

- [myflow.py](myflow.py) — app principal: bandeja do sistema, hotkey, máquina de estados
- [overlay.py](overlay.py) — pílula flutuante de estado (gravando/processando)
- [settings_ui.py](settings_ui.py) — painel de configurações (Tkinter)
- [hotkeys.py](hotkeys.py) — hotkey global, captura de atalho e Ctrl+V (`keyboard` no Windows, `pynput` no Linux)
- [sounds.py](sounds.py) — beeps multiplataforma (sounddevice)
- [autostart.py](autostart.py) — inicialização com o sistema (registro no Windows, `.desktop` no Linux)
- [diagnose.py](diagnose.py) — diagnóstico de hardware e geração do `config.machine-*.json`
- [recorder.py](recorder.py) — captura do microfone (sounddevice)
- [transcriber.py](transcriber.py) — STT: `Transcriber` (faster-whisper local, int8) e `GeminiTranscriber` (nuvem, com fallback no local)
- [cleaner.py](cleaner.py) — limpeza: `quick_clean` (regex), `Cleaner` (Ollama) e `GeminiCleaner` (API Gemini); qualquer falha de LLM cai no texto do regex
- [meeting.py](meeting.py) — gravação de reuniões (microfone + som do sistema) para um servidor próprio, opcional
- [applocal/](applocal) — bandeja, autostart e logs (pacote comum a outros apps locais)
- [injector.py](injector.py) — cola o texto no app ativo preservando o clipboard

## Licença

[MIT](LICENSE)
