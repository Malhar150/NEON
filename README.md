# NEON

NEON is a Jarvis-style personal assistant that runs on your own computer, powered by a
local language model through [Ollama](https://ollama.com).

This is the **text-only core**: you chat with Neon in the terminal, and for each message
the model either replies directly or calls a *skill* (a tool) and then answers using the
result. Voice, a GUI and OS automation come in later versions.

Built-in skills:

| Skill          | What it does                                                         |
| -------------- | -------------------------------------------------------------------- |
| `get_datetime` | Current local date, time, weekday and timezone                       |
| `calculator`   | Safe arithmetic (parsed with `ast`, never `eval()`)                  |
| `add_note`     | Saves a note to `data/notes.json`                                    |
| `list_notes`   | Lists your saved notes                                               |
| `web_search`   | Stub for now: replies that web search is not connected yet           |

## How it works

```mermaid
flowchart LR
    user([You]) -- "types a message" --> cli["cli.py<br/>terminal chat"]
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
  so it can correct itself; they never crash Neon.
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
- **`cli.py`**: the terminal chat.

```text
NEON/
├── cli.py                 terminal chat
├── neon/
│   ├── config.py          .env loading
│   ├── storage.py         atomic JSON files
│   ├── core/              agent loop, system prompt, wiring
│   ├── llm/               provider interface, Ollama, mock, lenient JSON parsing
│   ├── memory/            conversation history
│   └── skills/            registry + built-in skills
├── tests/                 pytest suite (no Ollama or network needed)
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
| `NEON_PROVIDER`  | `ollama`                 | `ollama` for a real model, `mock` for the offline stand-in |
| `NEON_MODEL`     | `llama3.2`               | Ollama model name (must be pulled first)                   |
| `OLLAMA_HOST`    | `http://127.0.0.1:11434` | Where Ollama listens                                       |
| `OLLAMA_TIMEOUT` | `120`                    | Seconds to wait for an answer (the first can be slow)      |
| `NEON_DATA_DIR`  | `data`                   | Notes and history; relative to the `.env` file's folder    |
| `NEON_MAX_STEPS` | `6`                      | Max model calls per message (guards against tool loops)    |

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
- **Something looks wrong**: run `python cli.py --debug` for detailed logs.

## Your data

Notes live in `data/notes.json` and the conversation history in `data/history.json`
(both ignored by git). If a file is ever damaged, Neon moves it aside as
`<name>.corrupt-<timestamp>` and starts fresh instead of failing.

## Roadmap

Voice input and output, a GUI, OS automation, and a real web-search provider.
