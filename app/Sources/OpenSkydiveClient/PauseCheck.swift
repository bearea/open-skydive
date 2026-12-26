import ApplicationServices
import Foundation
import os

/// The AX press has returned. Only sample state from here on, never press again.
/// The serial executor owns the per-player map; this task runs off that queue.
public final class PauseCheck: Sendable {
    public enum Result: String, Codable, Sendable { case pending, confirmed, unknown, superseded }
    public let result: Task<(Result, Double), Never>
    private let active: OSAllocatedUnfairLock<Bool>
    var pending: Bool { active.withLock { $0 } }

    init(delays: [Duration] = [.milliseconds(350), .milliseconds(950)], isPaused: @escaping @Sendable () -> Bool) {
        let active = OSAllocatedUnfairLock(initialState: true)
        self.active = active
        let start = ProcessInfo.processInfo.systemUptime
        result = Task.detached(priority: .utility) {
            defer { active.withLock { $0 = false } }
            func elapsed() -> Double { ProcessInfo.processInfo.systemUptime - start }
            // One early read, one after the menu has had time to settle (~1.3 s).
            for delay in delays {
                do { try await Task.sleep(for: delay) }
                catch { break }
                guard !Task.isCancelled else { break }
                if isPaused(), !Task.isCancelled { return (.confirmed, elapsed() * 1000) }
            }
            return (Task.isCancelled ? .superseded : .unknown, elapsed() * 1000)
        }
    }
}

extension Executor {
    func checkingPause(pid: pid_t, via: String) -> ExecOutcome {
        let check = PauseCheck {
            // Re-resolve nodes: players can replace their menus and buttons.
            let root = AXNode.application(pid: pid)
            AXUIElementSetMessagingTimeout(root.element, 0.15)
            if via == "playback-menu" {
                let menu = root.node(kAXMenuBarAttribute)?.children
                    .first(where: { Executor.isPlaybackBar($0.title) })?.children
                    .first(where: { $0.role == kAXMenuRole })
                return menu?.children.filter { $0.role == kAXMenuItemRole }
                    .compactMap { Executor.playingState($0.title) } == [false]
            }
            let bars = root.allWindows.flatMap { $0.children }.filter {
                Executor.isPlaybackBar($0.title) || Executor.isPlaybackBar($0.label)
            }
            return bars.count == 1 && Executor.playbackButtons(in: bars[0]).map { $0.1 } == [false]
        }
        pauseChecks[pid] = check
        return check.outcome(via: via)
    }

    static func playbackButtons(in bar: AXNode) -> [(AXNode, Bool)] {
        bar.children.filter { $0.role == kAXButtonRole }.compactMap { button in
            let labels = [button.title, button.label, button.value ?? "", button.string(kAXHelpAttribute) ?? ""]
            let values = Set(labels.compactMap(playingState))
            guard values.count == 1, let playing = values.first else { return nil }
            return (button, playing)
        }
    }
}

extension PauseCheck {
    func outcome(via: String) -> ExecOutcome {
        var out = ExecOutcome(ok: true, via: via, observed: ["pause": "pending"])
        out.pauseCheck = self
        return out
    }
}
