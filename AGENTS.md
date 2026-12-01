## Python & Environment
- This project is managed by `uv`.
- ALWAYS run Python scripts and tools via `uv run` (e.g. `uv run python main.py`, `uv run pytest`). NEVER call raw `python` or `python3` directly.
- ALWAYS use `uv add <package>` to install dependencies. NEVER use `pip install`.