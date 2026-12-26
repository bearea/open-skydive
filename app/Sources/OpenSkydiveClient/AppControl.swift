import AppKit
import ApplicationServices
import OpenSkydiveCore

extension Executor {
    static let appShortcut = ["quit": "q", "close": "w", "minimize": "m", "hide": "h"]

    static func isPlaybackBar(_ label: String) -> Bool {
        ["播放控制栏", "播放控制", "Playback Controls", "Player Controls"].contains(label)
    }

    static func playingState(_ button: String) -> Bool? {
        switch button.trimmingCharacters(in: .whitespacesAndNewlines) {
        case "暂停播放", "暂停", "Pause": return true
        case "播放", "开始播放", "继续播放", "恢复播放", "Play", "Resume": return false
        default: return nil
        }
    }

    /// Resolve only installed bundles. Never send a shortcut to whichever app
    /// happens to have focus, and never bypass the app's save confirmation.
    func controlApp(_ action: String, name: String) -> ExecOutcome {
        func failure(_ reason: String) -> ExecOutcome { ExecOutcome(ok: false, error: reason, via: "none") }
        guard mode != .guide else { return failure(Self.guideRefusal) }
        let apps = MacAppCatalog.installed()
        guard apps.names.values.contains(name),
              case .app(let path) = apps.resolve(name, fallback: { _ in nil }) else { return failure("unknown_app") }
        guard isTargetApp(path) else { return failure("off_target_app") }
        if mode == .dryRun { return ExecOutcome(ok: true, via: "dry-run") }
        let url = URL(fileURLWithPath: path).resolvingSymlinksInPath()
        let matches = NSWorkspace.shared.runningApplications.filter {
            $0.bundleURL?.resolvingSymlinksInPath() == url && !$0.isTerminated
        }
        guard matches.count <= 1 else { return failure("ambiguous_instance") }
        guard let app = matches.first else {
            if action == "activate" {
                if let error = performOpen(.app(path: path), true) { return failure(error) }
                return ExecOutcome(ok: true, via: "workspace")
            }
            return failure("app_not_running")
        }
        guard app.processIdentifier != ProcessInfo.processInfo.processIdentifier else { return failure("self_target") }
        let root = AXNode.application(pid: app.processIdentifier)
        let ok: Bool
        switch action {
        case "quit", "close", "minimize", "hide":
            guard held.isEmpty, let key = Self.appShortcut[action] else { return failure("held_input") }
            if action == "hide", app.isHidden { return ExecOutcome(ok: true, via: "noop") }
            var keys = HeldState()
            do {
                let events = try EventPlanner.plan(.press(keys: ["cmd", key]), mapping: nil, held: &keys)
                try postAll(events, to: .process(app.processIdentifier))
                return ExecOutcome(ok: true, via: "pid-events", planned: events)
            } catch { return failure("app_action_refused") }
        case "pause":
            // Prefer the player's explicit menu item to a play/pause toggle.
            if let menuBar = root.node(kAXMenuBarAttribute),
               let playback = menuBar.children.first(where: { Self.isPlaybackBar($0.title) }),
               let menu = playback.children.first(where: { $0.role == kAXMenuRole }) {
                let items = menu.children.filter { $0.role == kAXMenuItemRole && Self.playingState($0.title) != nil }
                if items.count == 1, let item = items.first, item.enabled {
                    if Self.playingState(item.title) == false { return ExecOutcome(ok: true, via: "noop") }
                    if item.perform(kAXPressAction) { return ExecOutcome(ok: true, via: "playback-menu") }
                }
            }
            let bars = root.allWindows.flatMap { $0.children }.filter {
                Self.isPlaybackBar($0.title) || Self.isPlaybackBar($0.label)
            }
            guard bars.count == 1 else { return failure("playback_bar_unavailable") }
            let buttons = bars[0].children.filter { $0.role == kAXButtonRole }
            let states = buttons.compactMap { button -> (AXNode, Bool)? in
                let labels = [button.title, button.label, button.value ?? "", button.string(kAXHelpAttribute) ?? ""]
                let values = Set(labels.compactMap(Self.playingState))
                guard values.count == 1, let playing = values.first else { return nil }
                return (button, playing)
            }
            guard states.count == 1 else {
                return failure("playback_state_unknown")
            }
            if !states[0].1 { return ExecOutcome(ok: true, via: "noop") }
            ok = states[0].0.perform(kAXPressAction)
        case "activate", "restore":
            if app.isHidden { _ = app.unhide() }
            if let win = root.allWindows.first(where: { ($0.attr(kAXMinimizedAttribute) as? Bool) == true }),
               action == "restore" || root.allWindows.allSatisfy({ ($0.attr(kAXMinimizedAttribute) as? Bool) == true }) {
                guard win.set(kAXMinimizedAttribute, kCFBooleanFalse) else { return failure("window_unsupported") }
                _ = win.perform(kAXRaiseAction)
            }
            if !app.isActive, let error = performOpen(.app(path: path), true) { return failure(error) }
            ok = true
        default: return failure("unknown_action")
        }
        return ok ? ExecOutcome(ok: true, via: "app-control") : failure("app_action_refused")
    }
}
