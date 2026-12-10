# Vite Triage Agent

An AI agent that reads a bug report and points to **the files where the fix
belongs**. It was tested on 1,375 real bugs from [Vite](https://github.com/vitejs/vite),
a popular open-source project, by checking its answers against the files the
real fix actually changed.

![The run browser: one bug, the files the agent looked at, and why](docs/images/runs.png)

## The result

On 154 bugs it had never seen before:

| | First guess is right | Cost per bug |
|---|---|---|
| Search alone | 27% | free |
| AI picks from the search results | 48% | $0.0017 |
| **AI agent that also opens and reads the code** | **55%** | **$0.0021** |

Letting the agent read the code, not just the search results, made it right
more often, for about a fifth of a cent per bug.

## What it looks like

**The agent's fix next to the real one.** For some bugs the agent also writes
a fix, and the project's own tests check it.

![The agent's patch beside the real fix](docs/images/diff.png)

**The scoreboard.** Every result, kept up to date from stored runs.

![The eval dashboard](docs/images/eval.png)

## How it works

```mermaid
flowchart LR
  A["📥 A bug report"] --> B["🔎 Search the code<br/>for related files"]
  B --> C["🤖 The agent reads<br/>the most likely files"]
  C --> D["📍 Its answer:<br/>where the fix goes, and why"]
  D --> E["✅ Checked against<br/>the real fix"]
  H["📚 1,375 past bugs<br/>and their real fixes"] --> E

  classDef mint fill:#c8f7dc,stroke:#5fbf8a,color:#1f2937
  classDef lavender fill:#e3d7ff,stroke:#9b84e0,color:#1f2937
  classDef peach fill:#ffe0c7,stroke:#e8a06a,color:#1f2937
  classDef sky fill:#cfe8ff,stroke:#6aa8e0,color:#1f2937
  class A,H sky
  class B mint
  class C lavender
  class D,E peach
```

1. **Collect real examples.** Every past Vite bug that was fixed tells you
   where its fix went. That gave 1,375 examples to test against, with the most
   recent ones kept aside until the very end.
2. **Search the code.** The code is split into small pieces and indexed, so
   the bug report can be matched with the files most likely related to it.
3. **Let the agent investigate.** An AI agent built on Claude reads the
   report and the top matches, opens files and searches the code, then answers.
   Limits on time, steps and cost stop any run that goes on too long.
4. **Measure everything.** Each change was kept only if it made the answers
   more accurate, with the numbers to show it.

## Built with

Python, FastAPI, PostgreSQL with pgvector, Claude, Ollama, Docker, React and
TypeScript. 570+ automated tests.

## Run it

You need Python 3.12, Node, Docker and [Ollama](https://ollama.com). After the
one-time setup in [the full guide](docs/how-it-was-built.md#run-it):

```bash
.venv/bin/python scripts/dev.py      # then open http://localhost:5173
```

## Learn more

- [How it was built](docs/how-it-was-built.md): every step, command and test
- [Architecture](ARCHITECTURE.md): how the pieces fit, and why
- [Measurements](MEASUREMENTS.md): every number, with its caveats
- [Failure taxonomy](docs/failure-taxonomy.md): where the agent goes wrong
