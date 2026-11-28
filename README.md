# NEON

NEON is a Jarvis-style personal assistant that runs on your own Windows PC. Say
**"Hey Jarvis"**, ask for something, and Neon answers out loud, opening apps and sites,
controlling music and volume, taking notes or locking the PC for you.

Its brain is either **Claude** (through the Anthropic API: smartest, needs internet and an
API key) or a **local model through [Ollama](https://ollama.com)** (free and offline). For
each message the model either replies directly or calls a *skill* (a tool) and then
answers using the result.

Two ways to use it:

- `python voice.py`: **voice mode**. Wake word, speech recognition on your PC, a natural voice.
- `python cli.py`: **text mode** in the terminal.

Built-in skills:

| Skill             | What it does                                                          |
| ----------------- | --------------------------------------------------------------------- |
| `open_app`        | Opens an app from a fixed list (plus yours in `data/apps.json`)       |
| `open_website`    | Opens a site by name ("youtube", "srm academia") or address           |
| `browser_search`  | Shows Google, YouTube, GitHub, Wikipedia or Amazon results            |
| `media_control`   | Play/pause, next, previous, volume up/down, mute                      |
| `lock_pc`         | Locks the PC                                                          |
| `power_off`       | Shutdown, restart or sleep: **always asks you first**                 |
| `cancel_shutdown` | Cancels a shutdown that is counting down                              |
| `system_status`   | Battery level, charging, free disk space                              |
| `get_datetime`    | Current local date, time, weekday and timezone                        |
| `calculator`      | Safe arithmetic (parsed with `ast`, never `eval()`)                   |
| `add_note`        | Saves a note to `data/notes.json`                                     |
| `list_notes`      | Lists your saved notes                                                |
| `web_search`      | Stub for now: replies that web search is not connected yet            |

The PC skills work on Windows; on other systems they say so instead of failing.

### Safety

- **No shell, no arbitrary programs.** `open_app` only opens apps from its list or from
  your own `data/apps.json`. Commands are run as fixed argument lists, never through a
  shell, so nothing the model says can become a command.
- **Risky skills need a yes.** Skills declared with `confirm=...` (like `power_off`)
  ask you first: `[y/N]` in text mode, out loud in voice mode. Anything but a clear "yes"
  (or "haan") is a no, and with no way to ask, the skill is refused.
- Shutdown and restart wait 30 seconds; say "cancel shutdown" to stop them.

## How it works

```mermaid
flowchart LR
    user([You]) -- "types a message" --> cli["cli.py<br/>terminal chat"]
    user -- "Hey Jarvis..." --> voice["voice.py<br/>wake word, Whisper, TTS"]
    voice --> agent
    config[".env → neon.config"] -.-> cli
    cli --> agent["neon.core.Agent<br/>agent loop"]
    agent -- "history + skill schemas" --> llm{{"neon.llm.LLMProvider"}}
    llm --- claude["ClaudeProvider<br/>Anthropic Messages API with tool use"]
    llm --- ollama["OllamaProvider<br/>Ollama /api/chat with tools"]
    llm --- mock["MockProvider<br/>offline rules and test scripts"]
    llm -- "reply, or tool call as JSON" --> agent
    agent -- "tool call" --> registry["neon.skills.SkillRegistry<br/>auto-discovered @skill plugins"]
    registry --> skills["get_datetime, calculator,<br/>add_note, list_notes, web_search"]
    skills -- "result" --> agent
    skills <--> notes[("data/notes.json")]
    agent <--> memory[("neon.memory<br/>data/history.json")]
```

One message goes through the loop like this:

```mermaid
sequenceDiagram
    participant U as You
    participant A as Agent
    participant L as LLM provider
    participant S as Skill registry
    U->>A: what is 6*7?
    A->>L: system prompt, history and skill schemas
    L-->>A: tool call: calculator(expression="6*7")
    A->>S: run calculator
    S-->>A: 6*7 = 42
    A->>L: history plus the tool result
    L-->>A: 6 times 7 is 42.
    A-->>U: 6 times 7 is 42.
```

- **`neon/core/`**: the agent loop. It sends the conversation and the skill schemas to
  the model, runs any skills the model asks for, feeds the results back, and repeats
  until the model answers in text. A max-steps guard (`NEON_MAX_STEPS`) stops runaway
  tool loops. Unknown skills and bad arguments are reported back to the model as errors
  so it can correct itself; they never crash Neon.
- **`neon/llm/`**: the `LLMProvider` interface plus three providers. `ClaudeProvider`
  calls the Anthropic Messages API with plain `httpx` (no SDK) and converts Neon's history
  to Claude's `tool_use` / `tool_result` blocks. `OllamaProvider` uses
  `/api/chat` with native tool calling. If a model writes its tool call as JSON in plain
  text instead, Neon parses that leniently, and if a model does not support tools at all,
  Neon describes the tools in the prompt and parses the JSON answer. `MockProvider` is an
  offline stand-in used by the tests and by `NEON_PROVIDER=mock`.
- **`neon/skills/`**: the plugin system. Every module in this folder is imported at start-up
  and every function decorated with `@skill` is registered with its name, description and
  JSON-schema parameters, which are passed to the model.
- **`neon/memory/`**: the conversation history, saved to `data/history.json` after every
  turn (atomically, so the file is never half-written).
- **`neon/voice/`**: voice mode. `endpoint.py` detects when you start and stop talking,
  `devices.py` wraps the microphone, the wake word (openWakeWord), speech-to-text
  (faster-whisper, on your PC) and text-to-speech (edge-tts, with an offline pyttsx3
  backup), and `assistant.py` is the conversation loop, including follow-up questions
  without the wake word and spoken confirmations.
- **`neon/system.py`**: the only place that touches Windows (launching apps, media keys,
  locking, `shutdown`), so the skills stay simple and the tests can fake it.
- **`cli.py`**: the terminal chat. **`voice.py`**: voice mode.

```text
NEON/
├── cli.py                 terminal chat
├── neon/
│   ├── config.py          .env loading
│   ├── storage.py         atomic JSON files
│   ├── core/              agent loop, system prompt, wiring
│   ├── llm/               provider interface, Ollama, mock, lenient JSON parsing
│   ├── memory/            conversation history
│   ├── skills/            registry + built-in skills (pc.py: Windows control)
│   ├── voice/             wake word, microphone, speech-to-text, text-to-speech
│   ├── system.py          OS calls used by the PC skills
│   └── confirm.py         understanding "yes" / "no"
├── voice.py               voice mode
├── start-neon.bat         double-click launcher for voice mode (Windows)
├── tests/                 pytest suite (no Ollama or network needed)
├── .env.example           copy to .env
└── pyproject.toml
```

## Setup

You need **Python 3.11 or newer** (tested on 3.11 and 3.14) and a brain: a **Claude API
key** or **Ollama**. Voice mode also needs a microphone and speakers.

### 1. Get the code and install it

**Windows (PowerShell)**

```powershell
git clone https://github.com/Malhar150/NEON.git
cd NEON
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
Copy-Item .env.example .env
```

If PowerShell says that running scripts is disabled, allow scripts for your user once with
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, or skip activation and use
`.venv\Scripts\python.exe` instead of `python`. If `py` is not found, use `python`.

**macOS / Linux**

```bash
git clone https://github.com/Malhar150/NEON.git
cd NEON
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
cp .env.example .env
```

### 2. Choose a brain

**Option A: Claude (recommended).** Smart, follows instructions well, uses tools reliably.

1. Create an API key at <https://console.anthropic.com> and add some credit. API usage is
   billed separately from a Claude.ai subscription and charged per token; the default
   `claude-haiku-5-5` is the cheapest choice (check current prices on the console).
2. In `.env`, set:

   ```ini
   NEON_PROVIDER=claude
   ANTHROPIC_API_KEY=sk-ant-...
   ```

**Option B: a local model with Ollama.** Free and offline, but small models are less
reliable at picking the right skill.

1. Install Ollama:
   - **Windows / macOS**: download the installer from <https://ollama.com/download> and run it.
     Ollama then runs in the background (look for its icon in the tray or menu bar).
   - **Linux**: `curl -fsSL https://ollama.com/install.sh | sh`
2. Download a small model that supports tool calling:

   ```bash
   ollama pull llama3.2
   ```

   `llama3.2` (3B, about 2 GB) is the default and is quick on most laptops. For better
   judgement about when to use a skill, try `qwen3:4b` (`ollama pull qwen3:4b`, then set
   `NEON_MODEL=qwen3:4b` in `.env`); it is a little larger and slower.
3. Check that it is there: `ollama list`

### 3. Turn on voice mode

```powershell
python -m pip install -e ".[voice]"
python voice.py
```

If `pip` fails on `openwakeword` (it can lag behind new Python versions), install the
rest and use push-to-talk:
`python -m pip install numpy sounddevice faster-whisper edge-tts miniaudio pyttsx3`, then
`python voice.py --push-to-talk`.

The first start downloads the speech-recognition model (about 150 MB) and the wake-word
model. Then say **"Hey Jarvis"**, wait for "(listening...)", and talk:

```text
NEON v0.2.0 (voice mode)
Brain: claude (claude-haiku-5-5)
Say 'hey jarvis' to talk. Say 'goodbye Neon' or press Ctrl+C to quit.
  (listening...)
You> open VS Code and play lofi on YouTube
  [skill] open_app {'name': 'vs code'}
  [skill] browser_search {'query': 'lofi', 'site': 'youtube'}
Neon> Done. VS Code is open and the YouTube results for lofi are on screen.
```

- After Neon answers, it keeps listening for about 4 seconds, so you can ask a follow-up
  without the wake word.
- No wake word (or it keeps mishearing)? Use `python voice.py --push-to-talk`.
- Wrong microphone? Run `python voice.py --list-mics`, then `python voice.py --mic 2`.
- The wake word and speech recognition run **on your PC**; only the recognized text goes
  to the brain (Claude or Ollama), and the reply text goes to the voice service
  (edge-tts, Microsoft) unless you set `NEON_TTS=pyttsx3`.

**Start Neon when you log in:** press `Win + R`, type `shell:startup`, press Enter, and
put a shortcut to `start-neon.bat` in that folder.

### 4. Or chat in text mode

```bash
python cli.py
```

No Ollama yet? Try the offline mock provider. It only understands simple requests, but
it runs the whole loop with the real skills:

```bash
python cli.py --provider mock
```

```text
NEON v0.1.0 (text mode)
Model: mock (rule-based) | Data folder: C:\Users\you\NEON\data
Using the offline mock provider: replies are simple rule-based answers.
Type /help for commands, /exit to quit.
You> what is (2 + 3) * 4?
  [skill] calculator {"expression": "(2 + 3) * 4"}
Neon> (2 + 3) * 4 = 20
You> add note buy milk
  [skill] add_note {"text": "buy milk"}
Neon> Saved note #1: buy milk
You> /exit
Goodbye.
```

| Command  | What it does                                         |
| -------- | ---------------------------------------------------- |
| `/help`  | Lists the commands and the skills Neon can use       |
| `/reset` | Forgets the conversation so far (notes are kept)     |
| `/exit`  | Quits (so do `/quit`, Ctrl+C and Ctrl+D / Ctrl+Z)    |

Command-line options: `--provider ollama|mock`, `--model NAME`, `--env-file PATH`,
`--debug` (show debug logs and tracebacks) and `--version`.

## Configuration

Settings come from `.env` (copy `.env.example`). Real environment variables override
`.env`, and command-line options override both. `.env` is listed in `.gitignore`, so your
settings never get committed.

| Variable         | Default                  | Meaning                                                    |
| ---------------- | ------------------------ | ---------------------------------------------------------- |
| `NEON_PROVIDER`  | `ollama`                 | `claude`, `ollama`, or `mock` for the offline stand-in     |
| `ANTHROPIC_API_KEY` | (none)                | Your Claude API key (for `NEON_PROVIDER=claude`)           |
| `CLAUDE_MODEL`   | `claude-haiku-5-5`       | Claude model, e.g. `claude-sonnet-5-5` for harder tasks    |
| `CLAUDE_MAX_TOKENS` | `1024`                | Longest Claude reply                                       |
| `NEON_MODEL`     | `llama3.2`               | Ollama model name (must be pulled first)                   |
| `OLLAMA_HOST`    | `http://127.0.0.1:11434` | Where Ollama listens                                       |
| `OLLAMA_TIMEOUT` | `120`                    | Seconds to wait for an answer (the first can be slow)      |
| `NEON_DATA_DIR`  | `data`                   | Notes and history; relative to the `.env` file's folder    |
| `NEON_MAX_STEPS` | `6`                      | Max model calls per message (guards against tool loops)    |

Voice mode settings (all optional):

| Variable                 | Default            | Meaning                                                  |
| ------------------------ | ------------------ | -------------------------------------------------------- |
| `NEON_WAKE_WORD`         | `hey_jarvis`       | openWakeWord model name                                  |
| `NEON_WAKE_THRESHOLD`    | `0.5`              | Higher = fewer false wake-ups                            |
| `NEON_STT_MODEL`         | `base.en`          | `tiny.en` (fastest) to `small.en` (most accurate)        |
| `NEON_STT_LANGUAGE`      | `en`               | Language you speak, or `auto` (needs a non-`.en` model)  |
| `NEON_TTS`               | `edge`             | `edge` (natural, online), `pyttsx3` (offline) or `none`  |
| `NEON_TTS_VOICE`         | `en-GB-RyanNeural` | Any edge-tts voice, e.g. `en-IN-PrabhatNeural`           |
| `NEON_MIC_THRESHOLD`     | `400`              | How loud speech must be; raise it in a noisy room        |
| `NEON_FOLLOW_UP_SECONDS` | `4`                | Follow-up listening window after a reply (`0` = off)     |

### Your own apps

`open_app` knows Notepad, Calculator, Chrome, Edge, VS Code, Spotify, File Explorer,
Settings, Task Manager, Word, Excel, WhatsApp and more. Add your own in `data/apps.json`:

```json
{
  "apps": {
    "intellij": "C:\\Program Files\\JetBrains\\IntelliJ IDEA 2026.2\\bin\\idea64.exe",
    "obs": "C:\\Program Files\\obs-studio\\bin\\64bit\\obs64.exe"
  }
}
```

## Running the tests

```bash
python -m pytest
```

The suite uses `MockProvider` and a fake Ollama server (`httpx.MockTransport`), so it
needs neither Ollama nor network access. It covers the agent loop, every skill, skill
auto-registration, memory persistence, config loading, the Ollama provider and the CLI.

## Adding a new skill

1. Create a file in `neon/skills/`, for example `neon/skills/coin.py`:

   ```python
   """Skill: flip a coin."""

   import random

   from neon.skills import SkillError, skill


   @skill(
       name="flip_coin",
       description="Flip a coin one or more times and report heads or tails.",
       parameters={
           "type": "object",
           "properties": {
               "times": {"type": "integer", "description": "How many flips, 1 to 10."},
           },
       },
   )
   def flip_coin(times: int = 1) -> str:
       if not 1 <= times <= 10:
           raise SkillError("times must be between 1 and 10")
       return ", ".join(random.choice(["heads", "tails"]) for _ in range(times))
   ```

2. Restart Neon and type `/help`: `flip_coin` is listed and the model can call it. There
   is nothing to register by hand; every module in `neon/skills/` is discovered
   automatically (files whose names start with `_` are skipped).

The rules:

- **`name`**: letters, digits, `_` or `-`; it defaults to the function name.
- **`description`**: tells the model when to use the skill; it defaults to the docstring.
- **`parameters`**: a JSON schema of type `object`. Every schema property must be a
  parameter of the function, and every function parameter without a default must be
  listed in `required`. Neon checks arguments before calling the skill (required
  arguments, types and `enum`), drops unknown ones and fixes simple mix-ups such as
  `"3"` for an integer. Check other limits, such as ranges, in your code.
- **Return** a string (or any JSON-serializable value) for the model to read.
- **Raise `SkillError("...")`** for problems the model should hear about. Any other
  exception is caught as well and reported as a failed skill, so a buggy skill cannot
  crash Neon.
- **Need to store files?** Add a `context` parameter: you get a `SkillContext` whose
  `data_dir` is the configured data folder (see `neon/skills/notes.py`).

3. Add a test in `tests/`; the `registry` fixture gives you all discovered skills with a
   temporary data folder:

   ```python
   def test_flip_coin(registry):
       result = registry.execute("flip_coin", {"times": 3})
       assert result.ok
       assert result.output.count(",") == 2
   ```

## Troubleshooting

- **"Can't reach Ollama"**: open the Ollama app (or run `ollama serve`) and check
  `OLLAMA_HOST` in `.env`. To try Neon without Ollama, use `--provider mock`.
- **"The model ... is not available" / "not downloaded yet"**: run `ollama pull <model>`
  with the name from `NEON_MODEL`.
- **The first answer is slow or times out**: the model is loading into memory. Wait and try
  again, or raise `OLLAMA_TIMEOUT`.
- **The model ignores skills or calls the wrong one**: small models vary; try `qwen3:4b`.
- **"No Claude API key found" / "rejected the API key"**: put `ANTHROPIC_API_KEY=sk-ant-...`
  in `.env` (no quotes, no spaces) and check that the key is active in the console.
- **"out of credit"**: add credit at console.anthropic.com.
- **Voice: it doesn't hear me**: check the microphone with `--list-mics` / `--mic`, and
  lower `NEON_MIC_THRESHOLD`. **It cuts me off or never stops**: raise or lower it.
- **Voice: it wakes up on its own**: raise `NEON_WAKE_THRESHOLD` (for example `0.7`).
- **Voice: no sound**: edge-tts needs internet; set `NEON_TTS=pyttsx3` for the offline voice.
- **Something looks wrong**: run `python cli.py --debug` (or `voice.py --debug`) for detailed logs.

## Your data

Notes live in `data/notes.json` and the conversation history in `data/history.json`
(both ignored by git). If a file is ever damaged, Neon moves it aside as
`<name>.corrupt-<timestamp>` and starts fresh instead of failing.

## Roadmap

- A real web-search skill, so Neon can read results and answer, not just open them
- A small GUI / tray icon
- A custom "Hey Neon" wake word (needs training an openWakeWord model)
- Reminders and timers that speak up on their own
- File skills: find and open recent files, summarize documents
