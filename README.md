# NEON

NEON is a personal assistant that runs on your own computer, powered by a
local language model through [Ollama](https://ollama.com).

You chat with Neon in the terminal or in its own window, by typing or by voice. For each
message the model either replies directly or calls a *skill* (a tool) and then answers using
the result. In voice mode you press Enter and speak; Neon writes down what it heard, answers,
prints the reply and reads it aloud. Speech recognition and the voice both run offline on your
computer. The window (`python cli.py --gui`) has a glowing orb that shows at a glance whether
Neon is idle, listening, thinking or speaking. OS automation comes in a later version.

Built-in skills:

| Skill          | What it does                                                         |
| -------------- | -------------------------------------------------------------------- |
| `get_datetime` | Current local date, time, weekday and timezone                       |
| `calculator`   | Safe arithmetic (parsed with `ast`, never `eval()`)                  |
| `add_note`     | Saves a note to `data/notes.json`                                    |
| `list_notes`   | Lists your saved notes                                               |
| `web_search`   | Not set up yet: says so plainly, and never pretends to have searched |

## How it works

```mermaid
flowchart LR
    user([You]) -- "types a message" --> cli["cli.py<br/>terminal chat"]
    user -- "presses Enter and speaks" --> mic
    user -- "types, or presses F2 and speaks" --> window
    subgraph gui ["neon.gui: the window (--gui)"]
        window["NeonWindow<br/>tkinter: orb, status line, chat, mic button"] -- "clicks and keys" --> assistant["Assistant<br/>idle, listening, thinking, speaking"]
        assistant -. "what to show" .-> window
        assistant -- "slow work" --> workers[["background workers<br/>the window never waits"]]
    end
    workers -- "push-to-talk" --> listen
    workers -- "message" --> agent
    workers -- "reply" --> tts
    subgraph voice ["neon.voice: voice mode (--voice)"]
        mic["Microphone<br/>sounddevice"] -- "audio blocks" --> listen["listen()<br/>stops after 1 s of silence or 15 s"]
        listen -- "recording" --> stt{{"SpeechToText"}}
        stt --- whisper["FasterWhisperSTT<br/>offline Whisper model"]
        tts{{"TextToSpeech"}} --- winvoice["WindowsSpeech<br/>built-in Windows voice"]
    end
    stt -- "what you said, as text" --> cli
    cli -- "reply" --> tts
    tts -- "spoken reply" --> user
    config[".env → neon.config"] -.-> cli
    cli --> agent["neon.core.Agent<br/>agent loop"]
    agent -- "history + skill schemas" --> llm{{"neon.llm.LLMProvider"}}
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
  so it can correct itself; they never crash Neon. Neon never claims an action it did not
  do: if the model's reply says something was opened, closed, launched or turned up, but
  no skill that changes things (`@skill(action=True)`) succeeded in that turn, the reply is
  replaced with an honest one ("Sorry, I can't do that yet, ..." or the skill's error).
- **`neon/llm/`**: the `LLMProvider` interface plus two providers. `OllamaProvider` uses
  `/api/chat` with native tool calling. If a model writes its tool call as JSON in plain
  text instead, Neon parses that leniently, and if a model does not support tools at all,
  Neon describes the tools in the prompt and parses the JSON answer. `MockProvider` is an
  offline stand-in used by the tests and by `NEON_PROVIDER=mock`.
- **`neon/skills/`**: the plugin system. Every module in this folder is imported at start-up
  and every function decorated with `@skill` is registered with its name, description and
  JSON-schema parameters, which are passed to the model.
- **`neon/memory/`**: the conversation history, saved to `data/history.json` after every
  turn (atomically, so the file is never half-written).
- **`neon/voice/`**: voice mode. `audio.py` decides when you have finished speaking (it
  measures the loudness of each short block of microphone audio, so it can be tested with
  fake audio), `microphone.py` records with `sounddevice`, `stt.py` turns speech into text
  with faster-whisper, `tts.py` speaks with the built-in Windows voice, `session.py` runs one
  push-to-talk turn, and `check.py` is `--voice-check`. `mock.py` has `MockSTT`, `MockTTS`
  and `FakeMicrophone` for the tests.
- **`neon/gui/`**: the window. `window.py` draws it with tkinter (Python's own GUI toolkit);
  everything else is plain Python that is tested without a screen: `assistant.py` holds the
  chat, the orb's state, the status line and the mic button, and runs the model, speech
  recognition and speaking on background threads (`worker.py`) so the window never freezes;
  `states.py` is the idle/listening/thinking/speaking state machine, `orb.py` works out what
  the orb looks like in every frame, and `recording.py` lets a second press of the mic button
  end a recording early.
- **`cli.py`**: the terminal chat (text and voice), and `--gui` opens the window.

```text
NEON/
├── cli.py                 terminal chat; --gui opens the window
├── neon/
│   ├── config.py          .env loading
│   ├── storage.py         atomic JSON files
│   ├── core/              agent loop, system prompt, wiring
│   ├── llm/               provider interface, Ollama, mock, lenient JSON parsing
│   ├── memory/            conversation history
│   ├── skills/            registry + built-in skills
│   ├── voice/             microphone, silence detection, speech-to-text, speech output
│   └── gui/               the window: orb, chat, push-to-talk
├── tests/                 pytest suite (no Ollama, network, microphone or speaker needed)
├── .env.example           copy to .env
└── pyproject.toml
```

## Setup

You need **Python 3.11 or newer** (tested on 3.11 and 3.14) and, for real answers,
**Ollama**.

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

### 2. Install Ollama and download a model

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

### 3. Chat with Neon

```bash
python cli.py
```

No Ollama yet? Try the offline mock provider. It only understands simple requests, but
it runs the whole loop with the real skills:

```bash
python cli.py --provider mock
```

```text
NEON v0.3.0 (text mode)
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

Command-line options: `--provider ollama|mock`, `--model NAME`, `--voice` (talk to Neon, see
[Voice](#voice)), `--voice-check` (test the microphone and speakers), `--gui` (open the window,
see [Window](#window)), `--env-file PATH`, `--debug` (show debug logs and tracebacks) and
`--version`.

## Voice

In voice mode you press **Enter** on an empty line and speak. Neon stops listening when you
pause for about a second (or after 15 seconds at most), shows what it heard, answers,
prints the reply and reads it aloud. Typing still works at the same prompt, so you can mix
both.

- **Speech recognition** uses [faster-whisper](https://github.com/SYSTRAN/faster-whisper)
  and runs offline on your computer. The speech model (`base.en` by default, about 145 MB)
  is downloaded once, the first time, into `data\models`. After that, voice works without
  internet.
- **Speech output** uses the voices built into Windows, so there is nothing extra to
  install. On macOS Neon uses `say`, and on Linux `espeak-ng` when it is installed. If no
  voice is available, replies are only printed.

### Set up voice on Windows

Open PowerShell the normal way: Start menu, type `PowerShell`, press Enter. Do **not**
choose "Run as administrator". Nothing here needs it, and files created as administrator
can cause permission problems later. Then run these lines one at a time:

1. Go to the NEON folder:

   ```powershell
   cd $HOME\NEON
   ```

2. Get the latest code:

   ```powershell
   git pull
   ```

3. Turn on Neon's virtual environment:

   ```powershell
   .venv\Scripts\Activate.ps1
   ```

   If PowerShell says that running scripts is disabled, run
   `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, then try again.

4. Install the voice packages (about 85 MB). They are all prebuilt for Windows, so nothing
   is compiled:

   ```powershell
   python -m pip install -e ".[voice]"
   ```

5. Test the microphone, the speech model and the voice. The first run also downloads the
   speech model:

   ```powershell
   python cli.py --voice-check
   ```

6. Talk to Neon:

   ```powershell
   python cli.py --voice
   ```

   No Ollama yet? `python cli.py --voice --provider mock` works too.

Your existing `.env` keeps working, because every voice setting is optional. `.env.example`
lists them all with explanations.

### The voice check

`python cli.py --voice-check` lists your microphones, says "NEON voice check" aloud,
records 3 seconds (say "testing one two three" when it asks), and shows what it heard. Each
line starts with `PASS`, `FAIL` or `SKIP`, and every `FAIL` is followed by a `Fix:` line
that says what to do. It looks like this:

```text
NEON voice check
Settings: speech model base.en, microphone system default, speech threshold 0.01
PASS  Voice packages: faster-whisper 1.2.1, sounddevice 0.5.6, numpy 2.5.3
PASS  Microphones: 3 found
      0: Microsoft Sound Mapper - Input
      1: Microphone Array (Realtek(R) Au (default)
      2: Headset Microphone (USB Audio)
      To use another one, set NEON_MIC_DEVICE in .env to its number or part of its name.
PASS  Speaker: said "NEON voice check" with Windows speech
      If you heard nothing, turn up the volume and check the output device (Windows Settings > System > Sound > Output).
      Voices: Microsoft David Desktop, Microsoft Zira Desktop (choose one with NEON_TTS_VOICE in .env)
PASS  Speech model: base.en loaded in 1.4 s
      Recording 3 seconds from Microphone Array (Realtek(R) Au (system default): say "testing one two three" now...
PASS  Microphone level: 3.0 s recorded (loudest 0.15, background 0.002, speech threshold 0.01)
PASS  Heard: "Testing one, two, three."
All checks passed. Start voice mode with: python cli.py --voice
```

If background noise is a problem, the check suggests a value for `NEON_SPEECH_THRESHOLD`.

### Change the speech model

Bigger models understand you better (especially with an accent or background noise) but
take longer to answer. Open `.env` in Notepad:

```powershell
notepad .env
```

Add or change this line, then save:

```text
NEON_STT_MODEL=small.en
```

Run `python cli.py --voice-check` again: it downloads the new model once and tests it.

| `NEON_STT_MODEL` | Download | Notes                                               |
| ---------------- | -------- | --------------------------------------------------- |
| `tiny.en`        | 75 MB    | Fastest, makes the most mistakes                    |
| `base.en`        | 145 MB   | Default: quick and good for short requests          |
| `small.en`       | 485 MB   | More accurate, a little slower; a good upgrade      |
| `medium.en`      | 1.5 GB   | Even more accurate, slow on a laptop without a GPU  |
| `turbo`          | 1.6 GB   | Most accurate, many languages, slow on a laptop     |

Models ending in `.en` understand English only. To speak another language, use a model
without `.en` (for example `small`) and set `NEON_STT_LANGUAGE` to its code (for example
`hi` for Hindi), or to `auto`.

To try a model for one PowerShell window only, without editing `.env`:

```powershell
$env:NEON_STT_MODEL = "small.en"
```

### How a spoken request flows

```mermaid
sequenceDiagram
    participant U as You
    participant C as cli.py
    participant M as Microphone
    participant S as Speech-to-text
    participant A as Agent
    participant T as Text-to-speech
    U->>C: Enter on an empty line
    C->>M: listen
    U->>M: "add a note call mom tomorrow"
    M-->>C: audio, until 1 s of silence
    C->>S: transcribe the recording
    S-->>C: Add a note call mom tomorrow.
    C->>A: same as a typed message
    A-->>C: Saved note #1: call mom tomorrow.
    C->>T: speak the reply
    T-->>U: the reply, read aloud
```

## Window

`python cli.py --gui` opens Neon in its own dark window. At the top a glowing orb shows what
Neon is doing, with a short status line under it; below that is the conversation, and at the
bottom a message box and a microphone button. The message box has the cursor as soon as the
window opens, so you can start typing straight away.

| The orb                             | What it means                                          |
| ----------------------------------- | ------------------------------------------------------ |
| Cyan, breathing slowly              | Ready for you                                          |
| Green, with ripples flowing out     | Listening; it swells as you speak                      |
| Violet, with arcs circling round it | Thinking (or working out what you said)                |
| Amber, pulsing                      | Reading the reply aloud                                |

| Key or click             | What it does                                                                |
| ------------------------ | --------------------------------------------------------------------------- |
| **Enter**                | Sends what you typed                                                        |
| **F2** or **Ctrl+Space** | Starts listening; press it again when you are done (or just pause)          |
| Mic button               | The same as F2; if voice input cannot start, it says why in the chat        |
| Right-click a message    | Copy it                                                                     |

`/help`, `/reset` and `/exit` work in the message box as in the terminal. Replies are read
aloud with the built-in Windows voice (set `NEON_TTS=off` in `.env` to only show them). The
model, speech recognition and speaking all run in the background, so the window never
freezes, and problems (Ollama not running, no microphone, a missing package) appear as a
short line in the chat and the status line, never as an error window.

While Neon listens, a thin **level meter** under the status line shows how loud your
microphone is. The small mark on it is the level that counts as speech: when the bar passes
the mark and turns green, Neon hears you. Neon measures the background noise each time it
starts listening and sets the mark just above it, so a quiet laptop microphone works too.
If Neon hears nothing, a red message says why and what to do (for example, Windows blocking
the microphone), names the microphone it listened to, and lists the others.

The first time voice input starts, the speech model is downloaded (about 145 MB); the status
line shows how far it has got, and you can type in the meantime. Ctrl+Space is used by some
Windows keyboards to switch the input language, which is why F2 works too.

Typing works with the normal install. To talk to Neon, install the voice packages as well
(step 4 below); until then the mic button is greyed out, and resting the mouse on it (or
clicking it) shows the exact install command.

### Set up the window on Windows

Open PowerShell the normal way: Start menu, type `PowerShell`, press Enter. Do **not** choose
"Run as administrator". If you have not set Neon up yet, do [Setup](#setup) first. Then run
these lines one at a time:

1. Go to the NEON folder:

   ```powershell
   cd $HOME\NEON
   ```

2. Get the latest code:

   ```powershell
   git pull
   ```

3. Install the window's extra. The window is built with tkinter, which comes with Python, so
   this adds no new packages:

   ```powershell
   .venv\Scripts\python.exe -m pip install -e ".[gui]"
   ```

4. To talk to Neon, install the voice packages too (about 85 MB, see [Voice](#voice)), and
   check the microphone:

   ```powershell
   .venv\Scripts\python.exe -m pip install -e ".[voice]"
   ```

   ```powershell
   .venv\Scripts\python.exe cli.py --voice-check
   ```

5. Open the window:

   ```powershell
   .venv\Scripts\python.exe cli.py --gui
   ```

   No Ollama yet? `.venv\Scripts\python.exe cli.py --gui --provider mock` works too.

Calling `.venv\Scripts\python.exe` directly uses Neon's virtual environment without turning
it on, so PowerShell's script policy does not matter. Keep the PowerShell window open while
you use Neon; closing Neon's window (or pressing Ctrl+C in PowerShell) quits.

## Configuration

Settings come from `.env` (copy `.env.example`). Real environment variables override
`.env`, and command-line options override both. `.env` is listed in `.gitignore`, so your
settings never get committed.

| Variable         | Default                  | Meaning                                                    |
| ---------------- | ------------------------ | ---------------------------------------------------------- |
| `NEON_PROVIDER`  | `ollama`                 | `ollama` for a real model, `mock` for the offline stand-in |
| `NEON_MODEL`     | `llama3.2`               | Ollama model name (must be pulled first)                   |
| `OLLAMA_HOST`    | `http://127.0.0.1:11434` | Where Ollama listens                                       |
| `OLLAMA_TIMEOUT` | `120`                    | Seconds to wait for an answer (the first can be slow)      |
| `NEON_DATA_DIR`  | `data`                   | Notes and history; relative to the `.env` file's folder    |
| `NEON_MAX_STEPS` | `6`                      | Max model calls per message (guards against tool loops)    |

Voice settings (all optional):

| Variable                  | Default   | Meaning                                                           |
| ------------------------- | --------- | ----------------------------------------------------------------- |
| `NEON_STT_MODEL`          | `base.en` | Speech model (see [Change the speech model](#change-the-speech-model)) |
| `NEON_STT_LANGUAGE`       | `en`      | Language code you speak, or `auto`; must be `en` for `.en` models |
| `NEON_MIC_DEVICE`         | (blank)   | Microphone number or part of its name; blank means the default    |
| `NEON_SILENCE_SECONDS`    | `1.0`     | Pause that ends a spoken request (0.3 to 5 seconds)               |
| `NEON_MAX_LISTEN_SECONDS` | `15`      | Longest spoken request (3 to 120 seconds)                         |
| `NEON_SPEECH_THRESHOLD`   | `0.01`    | The most a sound must be to count as speech; Neon asks for less in a quiet room |
| `NEON_TTS`                | `auto`    | `auto` reads replies aloud, `off` only prints them                |
| `NEON_TTS_VOICE`          | (blank)   | Part of a voice name, for example `Zira`; blank means the default |
| `NEON_TTS_RATE`           | `0`       | Speaking speed from -10 (slow) to 10 (fast)                       |

## Running the tests

```bash
python -m pytest
```

The suite uses `MockProvider` and a fake Ollama server (`httpx.MockTransport`), so it
needs neither Ollama nor network access. It covers the agent loop, every skill, skill
auto-registration, memory persistence, config loading, the Ollama provider and the CLI.

Voice is tested with generated audio (tones, silence and noise played through a
`FakeMicrophone`), `MockSTT` and `MockTTS`, so no microphone, speaker or speech model is
needed: silence detection, the 15-second limit, the push-to-talk loop end to end, the
voice check, and every error message. A few speech-to-text tests need `numpy`, so they are
skipped unless the voice extra is installed.

The window's logic (the orb's states and animation, the background workers, the chat, the
status line and the mic button, and every error) is tested without a screen. A few smoke
tests also open the real window: on Windows and macOS on your desktop for a moment, and on
Linux on a private virtual display when `Xvfb` is installed (`sudo apt install xvfb`). They
are skipped, with the reason, when tkinter or a display is missing.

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
- **Something looks wrong**: run `python cli.py --debug` for detailed logs.

Voice:

- **"Voice mode needs extra packages"**: run `python -m pip install -e ".[voice]"` in the
  NEON folder, with the virtual environment turned on.
- **"DLL load failed"**: install the Microsoft Visual C++ Redistributable (x64) from
  <https://aka.ms/vs/17/release/vc_redist.x64.exe>, then open a new PowerShell window.
- **Neon hears nothing, or the microphone sends only silence**: open Windows Settings >
  Privacy & security > Microphone and turn on "Microphone access" and "Let desktop apps
  access your microphone". Check that the microphone is not muted and that the right one is
  the default input (Windows Settings > System > Sound > Input), then run
  `python cli.py --voice-check`.
- **Neon listens to the wrong microphone**: the message after a failed attempt names the
  microphone Neon used and lists the others with their numbers. Put the right number in
  `.env`, for example `NEON_MIC_DEVICE=2`, and restart Neon.
- **Neon keeps listening after you stop talking**: background noise is louder than
  `NEON_SPEECH_THRESHOLD`. Run `python cli.py --voice-check` and use the value it suggests.
- **Neon cuts you off mid-sentence**: raise `NEON_SILENCE_SECONDS` (for example to `1.5`).
- **Neon mishears you**: try `NEON_STT_MODEL=small.en`, and speak close to the microphone.
- **The first voice start is slow**: the speech model is being downloaded (once).
- **You hear no reply**: check the volume and the output device, or pick another voice with
  `NEON_TTS_VOICE`. Set `NEON_TTS=off` to only print replies.

Window:

- **"The window needs tkinter"**: tkinter was left out when Python was installed. Run the
  Python installer again, choose **Modify**, tick **tcl/tk and IDLE**, and finish.
- **The mic button is grey with a line through it**: voice input is off. Click it (or press
  F2): the chat says why in red, with the fix. Usually the voice packages are missing (step 4
  of [Set up the window on Windows](#set-up-the-window-on-windows)).
- **Ctrl+Space does nothing**: your keyboard may use it to switch the input language. Press
  **F2** or click the mic button instead.
- **The level meter never reaches the mark while you talk**: speak closer to the microphone
  or turn up its volume in Windows Settings > System > Sound > Input. If the bar does not
  move at all, Windows is blocking the microphone (see "Neon hears nothing" above).
- **The window shows "Can't reach Ollama" in red**: start Ollama, or try
  `.venv\Scripts\python.exe cli.py --gui --provider mock`.
- **Something looks wrong**: every problem is written, with all its details, to
  `data\neon.log` in the NEON folder. Send that file along when you report a problem. For
  even more detail, run `.venv\Scripts\python.exe cli.py --gui --debug`.

## Your data

Notes live in `data/notes.json` and the conversation history in `data/history.json`
(both ignored by git). `data/neon.log` records problems in full (tracebacks, the microphone in
use and its sound levels) so you can send it in; it never holds recordings, and it is kept
under about 2 MB. Downloaded speech models are kept in `data/models`; delete that
folder to free the space. Recordings are never saved: audio stays in memory only until it
has been turned into text. If a file is ever damaged, Neon moves it aside as
`<name>.corrupt-<timestamp>` and starts fresh instead of failing.

## Roadmap

A wake word, a global hotkey for the window, OS automation, and a real web-search provider.
