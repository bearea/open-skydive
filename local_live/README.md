# Local Skydive for Apple Silicon

This build uses the native OpenSkydive app, session, Brain, safety checks and executor.
The purple floating panel sends text and audio through the same client session as the menu.
Control-Space toggles the microphone. A pause ends an utterance. Only final text starts a task.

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
the MLX Qwen3-ASR-0.6B-8bit directory qwen3-asr-0.6b-8bit under
`~/Library/Application Support/OpenSkydive/models/`. Weights are not included.
Select Fully local and keep qwen2.5vl:7b in setup. In this bundle that specific
selection uses the existing MLX weights through the native rapid-mlx provider.
Other local model names use the native Ollama provider.
Choose On this Mac for transcription. Select Qwen3-ASR 0.6B and Chinese in Voice.
The local Brain loads the speech model directly. To install the pinned speech weights
when no local copy exists, run `.venv/bin/python -m openskydive.cli speech-model install qwen3-asr:0.6b`.
Leave cloud Live mode off.

The MLX child binds to loopback with a per-launch token. Brain starts through the
native disclosure flow. Approve screen recording, microphone and accessibility
in macOS as needed. Test in Dry run before enabling computer actions.

## 本机签名与系统授权

使用 `bash scripts/install-local-live` 安装和升级。安装脚本通过
`app/scripts/local-identity.sh` 复用同一份本机签名，避免每次临时签名改变应用身份。
从临时签名迁移时，macOS 可能要求重新授予录屏、辅助功能和麦克风权限。

升级时请保留 `~/Library/Keychains/openskydive-signing.keychain-db` 和
`~/Library/Application Support/OpenSkydive/signing-keychain.pass`。两者仅供本机使用，请勿上传。
