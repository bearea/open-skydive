# Local Skydive for Apple Silicon

This build uses the native OpenSkydive app, session, Brain, safety checks and executor.
The purple floating panel sends text and audio through the same client session as the menu.
Option-Space toggles the microphone. A pause ends an utterance. Only final text starts a task.

## Build

Use Swift 6 and two Python 3.12 environments with the same interpreter.
The installer copies those environments into the app. Use dedicated environments without credentials.

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e '.[local-stt]'
uv venv --python 3.12 .vision
uv pip install --python .vision/bin/python mlx-vlm==0.8.6 fastapi uvicorn
scripts/install-local-live
open '/Applications/Local Skydive.app'
```

Quit the previous Local Skydive before installing. Set STAGE_ONLY=1 for a build without replacing the installed app.
The stage path is recorded in .scratch/native-stage.

## Local models

Place the complete MLX model directory Qwen2.5-VL-7B-Instruct-4bit and
the native Whisper Small directory whisper-small-quantized under
`~/Library/Application Support/OpenSkydive/models/`. Weights are not included.
Select Fully local and keep qwen2.5vl:7b in setup. In this bundle that specific
selection uses the existing MLX weights through the native rapid-mlx provider.
Other local model names use the native Ollama provider.
Choose On this Mac for transcription. Leave cloud Live mode off.

The MLX child binds to loopback with a per-launch token. Brain starts through the
native disclosure flow. Approve screen recording, microphone and accessibility
in macOS as needed. Test in Dry run before enabling computer actions.
