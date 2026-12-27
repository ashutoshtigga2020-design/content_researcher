---
trigger: glob
globs: "backend/**/*.py, colab_worker/**/*.py"
description: "FastAPI, Pydantic v2, async MongoDB, ffmpeg, and copyright-safety coding standards."
---

# Backend & Worker Coding Rules

1. **Async Everything:** Use `httpx.AsyncClient` and async MongoDB drivers inside FastAPI routes and connectors. Never block the event loop with synchronous `requests` or long `subprocess.run` calls—use `asyncio.create_subprocess_exec` for `ffmpeg`/`yt-dlp`.
2. **Strict Typing & Pydantic v2:** Use `model_validate`, `model_dump`, `BaseSettings`, and explicit `Literal` enums. Never use deprecated Pydantic v1 APIs (`.dict()`, `.parse_obj()`).
3. **No Circular Imports:** Strict dependency flow: `api/v1` -> `services` -> `connectors` / `core` -> `models`.
4. **Defensive External Parsing:** Wikimedia `extmetadata`, Internet Archive metadata, and YouTube responses frequently have missing optional keys. Guard every nested lookup with safe helpers and log structured warnings instead of crashing a batch.
5. **Deterministic Testing:** Never hit live paid/quota-limited APIs in default `pytest` runs. Mock external HTTP calls with `respx` and isolate live tests behind `@pytest.mark.live`.
6. **Clean Formatting:** All backend code must pass `ruff check app tests` with zero warnings.
