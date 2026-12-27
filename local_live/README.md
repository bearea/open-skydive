# 在 Mac 上构建 Local Skydive

以下命令都从 `local-skydive` 分支的**仓库根目录**运行。需要 Apple Silicon、macOS 14 或更高版本、Homebrew，以及包含 Swift 6 和 clang 的 Xcode 或 Command Line Tools。

## 1. 准备独立的 Python 环境

```sh
swift --version
brew install uv opus
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e '.[local-intent,local-stt]'
```

安装脚本会把 Python 运行时和 `.venv` 的库复制到应用中。请使用干净的项目环境。如果已有专用的 Python 3.12 虚拟环境，跳过创建步骤，直接更新依赖。即使使用豆包，也要安装 `local-stt`，打包时会检查本机语音运行库。

## 2. 下载指令模型

下面的命令从 Hugging Face 下载已验证过的两个模型版本，每次最多使用 6 个下载工作线程。已有对应版本时可以跳过。两个目录合计约 448 MB。

```sh
models="$HOME/Library/Application Support/OpenSkydive/models"
mkdir -p "$models"

.venv/bin/hf download BAAI/bge-small-zh-v1.5 \
  --revision 7999e1d3359715c523056ef9478215996d62a620 \
  --include model.safetensors --include tokenizer.json \
  --local-dir "$models/bge-small-zh-v1.5" --max-workers 6

.venv/bin/hf download mlx-community/Qwen3-0.6B-4bit \
  --revision 73e3e38d981303bc594367cd910ea6eb48349da8 \
  --include '*.json' --include '*.txt' --include '*.safetensors' \
  --local-dir "$models/Qwen3-0.6B-4bit" --max-workers 6
```

目录名沿用 `OpenSkydive`。权重保存在用户目录中，重新打包不会覆盖它们。此分支的本地指令模式无需安装 Ollama、视觉模型或单独的 Python 视觉环境。

## 3. 安装并启动

升级前先退出旧版 Local Skydive。安装会替换「应用程序」目录中的同一应用。

```sh
bash scripts/install-local-live
open "/Applications/Local Skydive.app"
```

只想验证构建时，用下面的命令代替上面的安装步骤。脚本仍会在本机签名，产物留在临时目录中。

```sh
STAGE_ONLY=1 bash scripts/install-local-live
cat .scratch/native-stage
```

首次构建会创建本机签名身份。保留 `~/Library/Keychains/openskydive-signing.keychain-db` 和 `~/Library/Application Support/OpenSkydive/signing-keychain.pass`，以便升级时复用签名。请勿提交或分享这两个文件。

## 4. 选择语音输入

初始设置选择 **Fully local**，保留 Brain 自动启动。先在 **Dry-run** 下输入「打开计算器」，确认可以生成动作，再切换到 **Background** 实际执行。按系统提示为窗口控制开启辅助功能，为录音授权麦克风。

在 **Settings → Voice → Transcribe voice with** 选择转写方式。

- **原生豆包输入法**（默认）需要另行安装 macOS 豆包输入法，切换到豆包拼音，并保留长按 Option 说话。按住 Control，等悬浮窗显示聆听状态再说话，松开提交。豆包负责在线转写。
- **Qwen3-ASR 0.6B** 适合本机转写。先用下面的命令下载约 1 GB 的语音模型，再在设置中选择该模型和中文。不要打开独立的 Whisper 服务器开关。
- **豆包输入法（本机逆向）** 是实验性在线选项，依赖本机豆包配置。它会向豆包发送语音和热词，可能受输入法版本变化影响。

```sh
.venv/bin/python -m openskydive.cli speech-model install qwen3-asr:0.6b
.venv/bin/python -m openskydive.cli speech-model status
```

## 常见问题

- **按 Control 没反应**　先用文字确认 Brain 已连接，再检查「系统设置 → 隐私与安全性」中的辅助功能和输入监控权限。授权后退出并重新打开应用。
- **找不到网页**　先在 Chrome 中访问该页或添加书签，等约一分钟，再说出页面标题或书签名。索引会移除网址的查询参数，依赖这些参数的页面可能无法精确还原。
- **升级后重复提示权限**　确认启动的是「应用程序」中的版本，并检查上面的本机签名文件是否保留。更换签名后，macOS 可能要求重新授权。
