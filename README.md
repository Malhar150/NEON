# NEON

NEON is a personal assistant that runs on your own computer, powered by a
local language model through [Ollama](https://ollama.com).

You chat with Neon in the terminal or in its own window, by typing or by voice. For each
message the model either replies directly or calls a *skill* (a tool) and then answers using
the result. In voice mode you press Enter and speak; Neon writes down what it heard, answers,
prints the reply and reads it aloud. Speech recognition and the voice both run offline on your
computer. The window (`python cli.py --gui`) has a glowing orb that shows at a glance whether
Neon is idle, listening, thinking or speaking. On Windows, Neon also controls the PC: it opens
and closes apps, opens folders and websites, changes the volume and brightness, controls the
music, takes screenshots, and locks or shuts down the computer (see [PC control](#pc-control)).
Neon also answers questions from the internet (free DuckDuckGo search and Open-Meteo weather, no
accounts or keys), and keeps reminders, timers and alarms (see
[Internet answers](#answers-from-the-internet) and [Reminders](#reminders-timers-and-alarms)).
For facts it looks up real answers instead of guessing: the distance and driving time between two
places, facts from Wikipedia, unit conversions and today's exchange rates (see
[Real answers](#real-answers-distances-facts-and-conversions)).
The default model is `qwen3:4b`, which is free and runs on your own computer.

Built-in skills:

| Skill          | What it does                                                         |
| -------------- | -------------------------------------------------------------------- |
| `get_datetime` | Current local date, time, weekday and timezone                       |
| `calculator`   | Safe arithmetic (parsed with `ast`, never `eval()`)                  |
| `add_note`     | Saves a note to `data/notes.json`                                    |
| `list_notes`   | Lists your saved notes                                               |
| `web_search`   | Searches the internet (DuckDuckGo) and gives the top results with their sources |
| `get_weather`  | The weather now, today and tomorrow for a city (Open-Meteo)          |
| `get_distance` | Straight-line and road distance, and driving time, between two places (Open-Meteo, OSRM) |
| `wikipedia`    | A short summary from Wikipedia, or the exact capital or population of a place |
| `convert_units` | Length, weight, temperature, volume, speed, area, time and data size (offline) |
| `convert_currency` | Money between currencies with today's rate (Frankfurter / ECB, open.er-api.com) |

Reminder skills (fully offline; they only go off while Neon is open):

| Skill             | What it does                                                         |
| ----------------- | -------------------------------------------------------------------- |
| `set_reminder`    | "Remind me in 20 minutes to drink water", "remind me at 6pm to ..."  |
| `set_timer`       | A countdown timer: "set a timer for 5 minutes"                       |
| `set_alarm`       | An alarm at a time of day: "set an alarm for 7am"                    |
| `list_reminders`  | Lists the reminders, timers and alarms still to come                 |
| `cancel_reminder` | Cancels one ("cancel the water reminder"), or all of them after a yes |

PC control skills (Windows only; anywhere else they say "PC control only works on Windows"):

| Skill               | What it does                                                             |
| ------------------- | ------------------------------------------------------------------------ |
| `open_app`          | Opens an app by name: Windows' own apps, Start Menu programs, Store apps |
| `close_app`         | Closes an open app, after you say yes                                    |
| `open_folder`       | Opens Downloads, Documents, Desktop, Pictures, Music, Videos or a path   |
| `open_website`      | Opens a website by name (`youtube`) or address (`bbc.co.uk`)             |
| `search_in_browser` | Opens Google or YouTube results for your words                           |
| `volume`            | Turns the volume up or down, sets it to a percentage, mutes or unmutes   |
| `media_control`     | Play/pause, next, previous and stop, like a keyboard's media keys        |
| `brightness`        | Turns a laptop screen's brightness up or down, or sets it                |
| `take_screenshot`   | Saves the whole screen in `Pictures\Screenshots`                         |
| `battery_status`    | The battery level, and whether it is charging                            |
| `power`             | Locks, shuts down, restarts or signs out, after you say yes              |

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
    agent -- "every message first" --> router["neon.core.router<br/>plain commands: open notepad,<br/>volume up, lock my laptop"]
    router -. "skill and arguments:<br/>runs at once, no model" .-> agent
    agent -- "anything else: history + skill schemas" --> llm{{"neon.llm.LLMProvider"}}
    llm --- ollama["OllamaProvider<br/>Ollama /api/chat with tools"]
    llm --- mock["MockProvider<br/>offline rules and test scripts"]
    llm -- "reply, or tool call as JSON" --> agent
    agent -- "tool call" --> registry["neon.skills.SkillRegistry<br/>auto-discovered @skill plugins"]
    registry --> skills["get_datetime, calculator, add_note, list_notes,<br/>web_search, get_weather, reminders and timers"]
    registry --> pcskills["PC skills: open_app, close_app, open_folder,<br/>open_website, search_in_browser, volume,<br/>media_control, brightness, take_screenshot,<br/>battery_status, power"]
    pcskills -. "Close Notepad? yes or no<br/>(terminal, window buttons or voice)" .-> user
    pcskills -- "checked arguments only" --> pc["neon.pc.System<br/>os.startfile, argument lists, ctypes,<br/>Neon's own PowerShell scripts"]
    pc --> windows([Windows])
    skills -- "result" --> agent
    pcskills -- "result" --> agent
    skills <--> notes[("data/notes.json<br/>data/reminders.json")]
    skills -- "search and weather" --> internet(["DuckDuckGo and Open-Meteo"])
    notes -. "due reminders" .-> scheduler["neon.reminders scheduler<br/>while Neon is open"]
    scheduler -. "Reminder: drink water." .-> user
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
  replaced with an honest one ("Sorry, I couldn't do that, ..." or the skill's error).
  Before any of this, `router.py` checks whether the message is a plain PC command ("open
  notepad", "volume up"); if it is, the skill runs at once without the model, and its
  result is the reply. `confirm.py` reads a yes or no answer.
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
- **`neon/pc/`**: PC control on Windows. `system.py` is the only place that talks to
  Windows (`os.startfile`, programs started with argument lists, `ctypes` and Neon's own
  PowerShell scripts); `apps.py` finds, opens and closes apps, `places.py` opens folders,
  websites and searches, and `controls.py` handles the volume, media keys, brightness,
  screenshots, the battery and power. `mock.py` is a pretend Windows PC for the tests.
- **`neon/reminders/`**: reminders, timers and alarms. `timeparse.py` understands times the
  way people say them ("in twenty minutes", "at 6pm", "tomorrow at 9am"), `book.py` keeps them
  in `data/reminders.json`, and `scheduler.py` is a background thread that makes them go off
  while Neon is open (the window shows, chimes and says them; the terminal prints them, and
  says them in voice mode).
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
│   ├── skills/            registry + built-in skills (pc.py: the PC control skills)
│   ├── pc/                PC control on Windows: apps, folders, sound, screen, power
│   ├── reminders/         reminders, timers and alarms: times, saving, going off
│   ├── voice/             microphone, silence detection, speech-to-text, speech output
│   └── gui/               the window: orb, chat, push-to-talk
├── tests/                 pytest suite (no Ollama, network, microphone or speaker needed)
├── .github/workflows/     the tests on Windows and Linux, Python 3.11 and 3.14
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
2. Download the model (about 2.5 GB, once):

   ```bash
   ollama pull qwen3:4b
   ```

   `qwen3:4b` is the default: it is free, runs on your computer, and is good at knowing when to
   use a skill. Neon turns off its slow "thinking" step, and never shows or speaks its thinking
   text. On a slow laptop you can use `llama3.2` instead (`ollama pull llama3.2`, then set
   `NEON_MODEL=llama3.2` in `.env`). If `qwen3:4b` isn't downloaded yet but `llama3.2` is, Neon
   uses `llama3.2` and tells you the command to get `qwen3:4b`. Neon never uses Ollama's online
   ("-cloud") models.

   **Have 16 GB of memory or more?** `qwen3:8b` gives better answers (about 5 GB to download,
   and a little slower). Neon suggests it at startup and in `--voice-check` when your computer
   has enough memory. To use it, run `ollama pull qwen3:8b`, then put `NEON_MODEL=qwen3:8b` in
   `.env`. The default stays `qwen3:4b`.
3. Check that it is there: `ollama list` (or run `python cli.py --voice-check`, whose last
   line checks the model).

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
NEON v0.6.0 (text mode)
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
| **Escape**               | Answers No when Neon asks a yes/no question (Yes and No buttons show too)   |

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

## PC control

On Windows, Neon does things on your PC. Type or say a command, in the terminal, in voice
mode or in the window:

| Say or type                                                      | What Neon does                                         |
| ---------------------------------------------------------------- | ------------------------------------------------------ |
| `open notepad`, `launch chrome`, `open file explorer`            | Opens the app                                          |
| `close notepad`                                                  | Asks "Close Notepad?", and closes it after a yes       |
| `open downloads`, `open documents`, `open C:\Users\you\Projects` | Opens the folder in File Explorer                      |
| `open youtube`, `open bbc.co.uk`                                 | Opens the website in your browser                      |
| `search google for python news`                                  | Opens the Google results                               |
| `play lofi beats on youtube`                                     | Opens the YouTube results, ready to play               |
| `volume up`, `volume down by 20`, `set volume to 40`, `mute`     | Changes the sound                                      |
| `pause`, `play`, `next song`, `previous song`                    | Controls the music or video that is playing            |
| `brightness 70`, `brightness up`, `dim the screen`               | Changes a laptop screen's brightness                   |
| `take a screenshot`                                              | Saves the whole screen in `Pictures\Screenshots`       |
| `battery`, `how much battery do I have left`                     | Says the battery level, and whether it is charging     |
| `lock my laptop`                                                 | Asks first, then locks the computer                    |
| `shut down`, `restart`, `sign out`                               | Asks first, then does it                               |

Polite and spoken forms work too: "Hey Neon, could you open Notepad for me?" or "set the
volume to forty percent". These plain commands run **at once, without the model**, so they
are instant and work the same with any model, even `--provider mock`. Anything else (questions,
chat, or a request in other words) goes to the model, which can use the same skills itself.

```text
You> open notepad
  [skill] open_app {"name": "notepad"}
Neon> Opened Notepad.
You> close notepad
Neon> Close Notepad?
Yes or no? y
  [skill] close_app {"name": "notepad"}
Neon> Closed Notepad.
```

**Finding apps.** Neon first looks in its own list of the apps that come with Windows (File
Explorer, Notepad, Calculator, Paint, Settings, Task Manager, Command Prompt, PowerShell,
Control Panel, Snipping Tool, Camera, Microsoft Store, Edge and more), then in the Start Menu
shortcuts (for all users and for you), and then in the apps Windows lists in Start, which
includes Store apps such as Spotify or WhatsApp. Names are matched loosely: "chrome" finds
Google Chrome and "spotfy" finds Spotify. If nothing matches, Neon says so, names the closest
apps it found, and opens nothing.

**It asks first.** Closing an app, locking, shutting down, restarting and signing out always
ask a yes/no question. In the terminal, type `y` or `n`. In the window, click **Yes** or
**No** (or type yes or no; Escape means no). When you asked by voice, Neon reads the question
aloud and listens for your yes or no. Anything but a clear yes counts as no, and so does no
answer within two minutes. Closing an app works like clicking its X, so an app with unsaved
work still asks you to save it. Neon never closes itself or the terminal it runs in.

**It is safe with odd names.** Neon never runs a command written by the model. Each skill
takes checked arguments (an app name, a folder, a number from 0 to 100) and builds the
command itself: programs are started with a list of arguments, never through a shell, and
PowerShell only runs Neon's own scripts, which receive your words as plain text. A name full
of quotes, `;`, `&`, `|` or `$()` is just a name that matches no app. Only `http` and `https`
addresses are opened, and folders only on this computer, never on the network.

**Limits.** PC control only works on Windows; anywhere else every PC skill says so and does
nothing. Brightness works on built-in laptop screens; for a separate monitor Neon says it
can't, and the monitor's own buttons do it. "Volume up" and "volume down" press the volume
keys (about 2% a press, 10% by default); "set volume to 40" sets the exact level. PC control
needs no extra packages.

How "close notepad" flows:

```mermaid
sequenceDiagram
    participant U as You
    participant A as Agent
    participant R as Router
    participant S as close_app skill
    participant W as Windows
    U->>A: close notepad
    A->>R: is this a plain command?
    R-->>A: close_app(name="notepad")
    A->>S: run it (no model needed)
    S->>W: which apps have a window open? (Neon's own script)
    W-->>S: Notepad, 1 window
    S->>U: Close Notepad?
    U-->>S: yes
    S->>W: close it, as clicking its X would
    W-->>S: closed
    S-->>A: Closed Notepad.
    A-->>U: Closed Notepad.
```

## Answers from the internet

Neon can look things up on the internet for free, with no account and no key:

| Say or type                                          | What Neon does                                       |
| ---------------------------------------------------- | ---------------------------------------------------- |
| `weather in Mumbai`, `what's the weather tomorrow in Pune` | Says the weather now and today, or tomorrow's forecast |
| `will it rain tomorrow in Pune`, `Pune weather`      | The same, with the chance of rain                    |
| `what's the weather` (no city)                       | Uses `NEON_CITY` from `.env`, or asks which city     |
| `search the web for python 3.14 release date`        | Searches DuckDuckGo and answers from the top results |
| `look up IPL score online`                           | The same                                             |
| `who won the match yesterday?`                       | The model decides to search by itself, then answers  |

- **Weather** comes from [Open-Meteo](https://open-meteo.com) (temperatures in °C). These
  phrases run at once, without the model. Put your city in `.env` (`NEON_CITY=Mumbai`) so
  "what's the weather" works without naming it.
- **Web search** uses the free `ddgs` package (DuckDuckGo). Neon gets the top 5 results (title,
  a short snippet and the address) and the model answers from them and names the website. If the
  model is not available, Neon shows the results themselves.
- `search google for ...` and `play ... on youtube` still open your browser, as before.
- **Limits:** both need the internet. Without it Neon says so in one plain sentence (for
  example "I couldn't search the web just now ... Check that the computer is connected to the
  internet"), and never makes up an answer.

## Real answers: distances, facts and conversions

Small models that run on your own computer often make up facts such as distances,
populations and dates. So for questions like these Neon asks a free service (no account or
key) or works the answer out on the computer, and says where the answer came from:

| Say or type                                                  | What Neon does                                         |
| ------------------------------------------------------------ | ------------------------------------------------------ |
| `distance between Mumbai and Pune`, `how far is Pune from Mumbai` | Straight-line distance, plus road distance and driving time |
| `how long does it take to drive from Mumbai to Pune`          | The same                                               |
| `how many miles between New York and Boston`, `... in miles` | The same, in miles                                     |
| `how far is Pune from here`                                  | Uses `NEON_CITY` from `.env` for "here"                |
| `capital of France`, `population of India`                   | The exact figure (with its year) from Wikipedia's facts |
| `who is Narendra Modi`, `wikipedia black holes`              | A short summary from Wikipedia                         |
| `convert 5 km to miles`, `100 fahrenheit in celsius`         | Converts units, fully offline                          |
| `how many grams in a pound`, `20 gb in mb`, `60 mph to km/h` | The same                                               |
| `100 usd to inr`, `convert 50 euros to rupees`, `usd to inr` | Converts money with today's exchange rate and its date |
| `what is the tallest building in the world?`                 | The model looks it up (Wikipedia or the web), then answers |

- These phrases run at once, without the model. Questions in other words go to the model, which
  is told to call the same tools for numbers, distances, dates, people, places, prices, news and
  sports, and to answer from its own knowledge only for explanations, how-tos, writing, maths
  and chat ("explain photosynthesis", "write a birthday message").
- **Distances**: places are found with Open-Meteo. When a name fits several places, Neon uses
  the one with the most people and names its region and country ("Paris (Île-de-France,
  France)"), so you can see which one it used; add the country to pick another ("Paris,
  Texas"). Road distance and driving time come from the free OSRM route server (OpenStreetMap
  data) and don't include traffic or stops. If that server doesn't answer, Neon gives the
  straight-line distance and says so.
- **Wikipedia**: English Wikipedia summaries; capitals and populations come from Wikidata
  (Wikipedia's own table of facts), with the year of the count. "Who is the president of ..."
  and other things that change go to the model, which searches the web.
- **Units**: KB, MB and GB are counted in 1,000s; Neon also gives the Windows figure (in
  1,024s). "Gallon", "pint" and "cup" mean US measures ("UK gallon" for the British one), and
  "ton" means a metric tonne.
- **Money**: rates come from the European Central Bank (through Frankfurter), or from
  open.er-api.com for currencies the ECB doesn't publish. They are daily reference rates, not
  the rate your bank will give you.
- **Limits:** distances, Wikipedia and money need the internet. Without it Neon says so in one
  plain sentence and doesn't make up an answer. If the model can't check something, it says so
  and marks any guess as a guess.

## Reminders, timers and alarms

Reminders work fully offline and are saved in `data/reminders.json`, so they survive a restart.

| Say or type                                            | What Neon does                                      |
| ------------------------------------------------------ | --------------------------------------------------- |
| `remind me in 20 minutes to drink water`               | Reminds you at that time                            |
| `remind me at 6pm to call mom`, `remind me to call mom at 6pm` | The same, at a time of day                  |
| `remind me tomorrow at 9am to pay the rent`            | Any day up to a year ahead                          |
| `set a timer for 5 minutes`, `set a 10 minute timer`   | A countdown timer                                   |
| `set an alarm for 7am`, `wake me up at 6:30`           | An alarm                                            |
| `list my reminders`, `what reminders do I have`        | Lists everything still to come                      |
| `cancel the water reminder`, `cancel the timer`        | Cancels that one                                    |
| `cancel all reminders`                                 | Asks "Cancel all 3 reminders?" first, then cancels  |

Number words work too ("in twenty minutes", "at six thirty pm"). When a reminder goes off, the
window shows it in the chat, plays a short sound and reads it aloud; the terminal prints it (and
says it in voice mode).

**Reminders only go off while Neon is open.** Keep Neon running (and the computer awake) for
them to ring. One that came due while Neon was closed goes off the next time you start Neon,
saying that it is late ("Sorry, this one is late (it was due at 6:00 PM). Reminder: call mom.").

## Update on Windows

Open PowerShell normally (Start menu, type `PowerShell`, press Enter), **not** as
administrator. Then run these lines one at a time:

```powershell
cd $HOME\NEON
```

```powershell
git pull
```

```powershell
.venv\Scripts\python.exe -m pip install -e ".[voice]"
```

Everything is prebuilt for Windows. If you don't have `qwen3:4b` yet, download it:

```powershell
ollama pull qwen3:4b
```

Your `.env` may still say `NEON_MODEL=llama3.2` (the old default). To switch it to
`qwen3:4b`, run this once in the NEON folder (or open `notepad .env` and change that line by
hand):

```powershell
(Get-Content .env) -replace '^NEON_MODEL=.*', 'NEON_MODEL=qwen3:4b' | Set-Content .env
```

```powershell
.venv\Scripts\python.exe cli.py --voice-check
```

Near the end, the check should say `PASS  Language model: qwen3:4b is downloaded and Ollama
is running`. If your computer has 16 GB of memory or more, the next line suggests `qwen3:8b`
(optional; see step 2 of [Setup](#2-install-ollama-and-download-a-model)). Then open Neon:

```powershell
.venv\Scripts\python.exe cli.py --gui
```

## Configuration

Settings come from `.env` (copy `.env.example`). Real environment variables override
`.env`, and command-line options override both. `.env` is listed in `.gitignore`, so your
settings never get committed.

| Variable         | Default                  | Meaning                                                    |
| ---------------- | ------------------------ | ---------------------------------------------------------- |
| `NEON_PROVIDER`  | `ollama`                 | `ollama` for a real model, `mock` for the offline stand-in |
| `NEON_MODEL`     | `qwen3:4b`               | Ollama model name (must be pulled first; no "-cloud" models); `qwen3:8b` with 16 GB of memory |
| `OLLAMA_HOST`    | `http://127.0.0.1:11434` | Where Ollama listens                                       |
| `OLLAMA_TIMEOUT` | `120`                    | Seconds to wait for an answer (the first can be slow)      |
| `NEON_DATA_DIR`  | `data`                   | Notes and history; relative to the `.env` file's folder    |
| `NEON_MAX_STEPS` | `6`                      | Max model calls per message (guards against tool loops)    |
| `NEON_CITY`      | (blank)                  | Your city for "what's the weather" and "how far is X from here"; blank means Neon asks |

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
Web search, the weather, distances, Wikipedia and exchange rates are tested with fake
DuckDuckGo, Open-Meteo, OSRM, Wikipedia and rate services, and every test runs as if the internet
were down unless it gives its own fake answers. The tip for a bigger model is tested with a
pretend memory size. Reminders are
tested with a fake clock, so no test waits for one to go off.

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

PC control is tested on a pretend Windows PC (`neon/pc/mock.py`) that records every command
and launches nothing, so the tests check the exact commands built, including for names full
of quotes, `;`, `&`, `|` and `$()`, on any computer. They also cover the command phrases (and
that everything else still goes to the model), and the yes/no questions in the terminal, the
window and voice mode. On Windows, `tests/test_windows_smoke.py` also checks the real PC
without changing anything: it finds Notepad and File Explorer without opening them, and runs
Neon's PowerShell scripts in modes that only look. GitHub Actions runs everything on Windows
and Linux, with Python 3.11 and 3.14, on every push.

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
- **"The model qwen3:4b isn't downloaded yet"**: run `ollama pull qwen3:4b`. Until then Neon
  uses `llama3.2` if you have it.
- **The model ignores skills or calls the wrong one**: small models vary; make sure you use
  `qwen3:4b` (the default).
- **"I couldn't search the web just now" / "I couldn't get the weather"**: the computer is not
  connected to the internet, or the site is busy. Check the connection and try again in a minute.
- **"Which city should I check?"**: name the city ("weather in Mumbai"), or put
  `NEON_CITY=Mumbai` in `.env`.
- **"I couldn't reach the map service" / "I couldn't reach Wikipedia" / "I couldn't reach the
  exchange rate service"**: the computer is not connected to the internet, or that service is busy.
  Check the connection and try again in a minute. Unit conversions work without the internet.
- **The distance is for the wrong place**: Neon names the place it used. Add the state or
  country, for example `distance between Paris, France and London`.
- **"Which place do you mean by here?"**: name the place, or put `NEON_CITY=Mumbai` in `.env`.
- **Answers could be smarter**: with 16 GB of memory or more, try `qwen3:8b` (see step 2 of
  [Setup](#2-install-ollama-and-download-a-model)).
- **A reminder didn't go off**: reminders only go off while Neon is open. If Neon was closed, it
  goes off (marked late) the next time you start Neon.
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

PC control:

- **"PC control only works on Windows"**: Neon is not running on Windows, so it can't
  control the PC. Everything else works as usual.
- **"I couldn't find an app called ..."**: use the name shown in the Start menu. Neon lists
  the closest names it found; try one of those.
- **"Windows can't change the brightness of this screen"**: brightness works on built-in
  laptop screens. For a separate monitor, use the buttons on the monitor.
- **"Asked ... to close. It's still open"**: the app is asking whether to save your work.
  Answer it in the app.
- **A command went to the model instead**: say it plainly, for example `open spotify` or
  `set volume to 40`. Requests in other words go to the model, which uses the same skills.

## Your data

Notes live in `data/notes.json`, reminders in `data/reminders.json` and the conversation
history in `data/history.json` (all ignored by git). Web searches and weather requests go to
DuckDuckGo and Open-Meteo; distance questions to Open-Meteo and OSRM; facts to Wikipedia and
Wikidata; exchange rates to Frankfurter or open.er-api.com. Only the words of that question are
sent; nothing else leaves your computer. `data/neon.log` records problems in full (tracebacks, the microphone in
use and its sound levels) so you can send it in; it never holds recordings, and it is kept
under about 2 MB. Downloaded speech models are kept in `data/models`; delete that
folder to free the space. Recordings are never saved: audio stays in memory only until it
has been turned into text. Screenshots are saved in `Pictures\Screenshots` (or in
`data\screenshots` if that folder can't be used). If a file is ever damaged, Neon moves it aside as
`<name>.corrupt-<timestamp>` and starts fresh instead of failing.

## Roadmap

A wake word, a global hotkey for the window, more PC control (switching windows, typing
text), and reminders that repeat (every day, every week).
