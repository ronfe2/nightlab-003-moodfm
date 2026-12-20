# Third-Party Notices

MoodFM v0.1.0 does **not** bundle any third-party model weights, source trees, or audio. You install/run the following components yourself under their own licenses:

## ACE Music (ACE-Step) V1 Flash v0.3.2
- Used for local music generation and audio rendering (MLX 4-bit weights: LM, drafter, DiT, audio decoder; ~10 GB total).
- Source: official ACE Music repository, version v0.3.2, commit `9ceb015` (https://github.com/ace-step/ACE-Step).
- Model weights and source code are **not** included in this repository. Please follow the upstream repository and model cards for their licenses and usage terms.

## Optional local LLM (only for the experimental `directed_creation` path)
- Any OpenAI-compatible local server (e.g. llama.cpp serving Qwen4-35B-A3B) or local Ollama fallback can be used for planning in the experimental pathway.
- Nothing from these models/runtimes is bundled; default natural continuation (`inspiration_only`) and auto radio fill do **not** call any LLM.

## Python dependencies
- `numpy`, `scipy`, `soundfile`, `transformers`, and the MLX runtime (`mlx`, etc.) are installed separately via `pip`/upstream instructions; each is governed by its own license (BSD/MIT/Apache-2.0 style; check each package).

## Frontend
- `p3/frontend/app.js` and the built `p3/frontend/index.html` are the project's own controller and UI code. The visual warm-dark layout was inspired by a prototype generated for this project during development; the raw prototype HTML is not included in this repository.

## Project license
- MIT (see `LICENSE`). Third-party components remain under their respective licenses.
