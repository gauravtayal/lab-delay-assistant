# Lab Report Delay & Recovery Assistant

Local, CPU-capable prototype using **Python, Ollama (Llama 3.2), ChromaDB, and SQLite**.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# Pull pinned local LLM
ollama pull llama3.2:1b

# Initialize & seed SQLite database
cd data && python3 seed_sqlite.py && cd ..
```

## Run & Test

```bash
pytest
```
