import Darwin
import Foundation
import OpenSkydiveClient

final class LocalRuntime {
  static let model =
    NSHomeDirectory()
    + "/Library/Application Support/OpenSkydive/models/Qwen2.5-VL-7B-Instruct-4bit"
  private var process: Process?
  private var owner: Pipe?
  private let port = Int.random(in: 49152...65000)
  private let token = UUID().uuidString

  // Keep the Brain's endpoint stable across unload/reload cycles.
  func prepare(_ state: AppState) {
    let root = Bundle.main.resourceURL!.appendingPathComponent("Runtime")
    var env = [
      "HOME": NSHomeDirectory(), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HF_HUB_OFFLINE": "1",
      "TRANSFORMERS_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1", "PYTHONDONTWRITEBYTECODE": "1",
    ]
    guard FileManager.default.fileExists(atPath: root.path) else { return }
    state.brain.baseEnvironment = env
    state.brain.baseEnvironment["OPENSKYDIVE_RAPID_MLX_BASE_URL"] = "http://127.0.0.1:\(port)/v1"
    state.brain.baseEnvironment["OPENAI_COMPATIBLE_API_KEY"] = token
    guard state.vlEnabled, process?.isRunning != true else { return }
    let process = Process()
    let owner = Pipe()
    env["MLX_VLM_SERVER_API_KEY"] = token
    process.environment = env
    process.executableURL = root.appendingPathComponent(".vision/bin/python")
    process.arguments = [
      "-IBu", root.appendingPathComponent("local_live/native_mlx.py").path, "--host", "127.0.0.1",
      "--port", String(port), "--model", Self.model,
    ]
    process.standardInput = owner
    process.standardOutput = FileHandle.nullDevice
    process.standardError = FileHandle.nullDevice
    do {
      try process.run()
      self.process = process
      self.owner = owner
    } catch { purple.notice = "本地 MLX 未启动" }
  }
  /// Reap only our own MLX child before the same port can be reused.
  /// Closing stdin wakes native_mlx.py even during a request. A process
  /// still importing Python modules may not yet have installed that watcher.
  static func stopChild(_ child: Process) {
    guard child.isRunning else { return }
    child.terminate()
    let deadline = DispatchTime.now() + .milliseconds(250)
    while child.isRunning && DispatchTime.now() < deadline { usleep(5_000) }
    if child.isRunning { _ = Darwin.kill(child.processIdentifier, SIGKILL) }
    child.waitUntilExit()
  }

  func stop() {
    try? owner?.fileHandleForWriting.close()
    if let process { Self.stopChild(process) }
    owner = nil
    process = nil
  }
}
