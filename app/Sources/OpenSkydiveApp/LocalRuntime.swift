import Foundation

enum LocalRuntime {
    static let model = "Qwen3-0.6B"
    static let provider = "local-commands:qwen3-0.6b"

    @MainActor static func prepare(_ state: AppState) {
        guard let root = Bundle.main.resourceURL?.appendingPathComponent("Runtime"),
              FileManager.default.fileExists(atPath: root.path) else { return }
        state.brain.baseEnvironment = [
            "HOME": NSHomeDirectory(), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
            "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
            "HF_HUB_DISABLE_TELEMETRY": "1", "PYTHONDONTWRITEBYTECODE": "1",
            "OPENSKYDIVE_LOCAL_COMMANDS": "1",
        ]
    }
}
