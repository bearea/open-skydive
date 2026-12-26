import AppKit
import ApplicationServices
import OpenSkydiveCore

extension Executor {
    static let yanxunID = "dd.work.exclusive4csrcbankgzpt"
    static let appShortcut = ["quit": "q", "close": "w", "minimize": "m", "hide": "h"]

    // Some apps keep the AX window alive when their last window is closed.
    // Check only window metadata, and bind the original ID before Cmd-W.
    static func visibleAppWindows(_ pid: pid_t) -> [CGWindowID: CGRect]? {
        guard let rows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements],
                                                     kCGNullWindowID) as? [[String: Any]] else { return nil }
        var result: [CGWindowID: CGRect] = [:]
        for row in rows {
            guard row[kCGWindowOwnerPID as String] as? pid_t == pid,
                  row[kCGWindowLayer as String] as? Int == 0,
                  let id = row[kCGWindowNumber as String] as? CGWindowID,
                  let bounds = row[kCGWindowBounds as String] as? NSDictionary,
                  let frame = CGRect(dictionaryRepresentation: bounds as CFDictionary) else { continue }
            result[id] = frame
        }
        return result
    }

    static let trackLabels = [
        "next_track": ["下一首", "下一曲", "Next Track", "Next Song"],
        "previous_track": ["上一首", "上一曲", "Previous Track", "Previous Song"]
    ]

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

    // Yanxun closes its workspace on Cmd-W. Apply this even to old plans.
    static func windowAction(_ requested: String, name: String, identifier: String? = nil) -> String {
        if identifier == yanxunID || name.lowercased() == "csrcbstation", ["close", "minimize"].contains(requested) {
            return "hide"
        }
        return requested
    }

    /// Resolve only installed bundles. Never send a shortcut to whichever app
    /// happens to have focus, and never bypass the app's save confirmation.
    func controlApp(_ requested: String, name: String) -> ExecOutcome {
        if requested == "close_tab" { return closeChromeTab(name) }
        func failure(_ reason: String) -> ExecOutcome { ExecOutcome(ok: false, error: reason, via: "none") }
        guard mode != .guide else { return failure(Self.guideRefusal) }
        let apps = MacAppCatalog.installed()
        guard apps.names.values.contains(name),
              case .app(let path) = apps.resolve(name, fallback: { _ in nil }) else { return failure("unknown_app") }
        guard isTargetApp(path) else { return failure("off_target_app") }
        if mode == .dryRun { return ExecOutcome(ok: true, via: "dry-run") }
        let url = URL(fileURLWithPath: path).resolvingSymlinksInPath()
        let wrapped = MacAppCatalog.wrappedBundle(url)
        let identifier = wrapped == nil ? nil : Bundle(url: url)?.bundleIdentifier
        let action = Self.windowAction(requested, name: name, identifier: identifier)
        func runningInstances() -> [NSRunningApplication] {
            let instances = identifier.map { NSRunningApplication.runningApplications(withBundleIdentifier: $0) }
                ?? NSWorkspace.shared.runningApplications
            return instances.filter {
                guard !$0.isTerminated, let running = $0.bundleURL else { return false }
                if running.resolvingSymlinksInPath() == url { return true }
                guard let wrapped, let identifier, $0.bundleIdentifier == identifier else { return false }
                return running.lastPathComponent == wrapped.lastPathComponent &&
                    running.deletingLastPathComponent().lastPathComponent == "Wrapper"
            }
        }
        var matches = runningInstances()
        if matches.isEmpty, action == "play", name == "QQMusic" {
            if let error = performOpen(.app(path: path), mode == .drive) { return failure(error) }
            matches = runningInstances()
            for _ in 0..<20 {
                if let instance = matches.first, instance.isFinishedLaunching,
                   AXNode.application(pid: instance.processIdentifier).node(kAXMenuBarAttribute) != nil { break }
                Thread.sleep(forTimeInterval: 0.1)
                matches = runningInstances()
            }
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
            let checkClose = action == "close" && name == "360Teams"
            let checkWindow = action == "minimize" || checkClose
            let window = checkWindow ? (root.node(kAXMainWindowAttribute)
                ?? root.node(kAXFocusedWindowAttribute)
                ?? root.allWindows.first(where: { $0.subrole == kAXStandardWindowSubrole })) : nil
            if checkWindow && window == nil { return failure("no_app_window") }
            if let window, action == "minimize" {
                if window.attr(kAXMinimizedAttribute) as? Bool == true {
                    return ExecOutcome(ok: true, via: "noop")
                }
                // Background processes can ignore Cmd-M. Address the window itself.
                if window.set(kAXMinimizedAttribute, kCFBooleanTrue) {
                    for _ in 0..<16 {
                        if window.attr(kAXMinimizedAttribute) as? Bool == true {
                            return ExecOutcome(ok: true, via: "window-ax")
                        }
                        Thread.sleep(forTimeInterval: 0.04)
                    }
                    return failure("minimize_unconfirmed")
                }
            }
            let originals = checkClose ? Self.visibleAppWindows(app.processIdentifier)?.filter {
                $0.value.integral == window?.frame?.integral
            } : nil
            let windowID = originals?.count == 1 ? originals?.first?.key : nil
            var keys = HeldState()
            do {
                let events = try EventPlanner.plan(.press(keys: ["cmd", key]), mapping: nil, held: &keys)
                try postAll(events, to: .process(app.processIdentifier))
                if action == "hide", wrapped != nil {
                    // Some relocated iOS apps ignore process-directed Cmd-H.
                    for attempt in 0..<20 {
                        if NSRunningApplication(processIdentifier: app.processIdentifier)?.isHidden == true {
                            return ExecOutcome(ok: true, via: attempt > 4 ? "workspace" : "pid-events", planned: events)
                        }
                        if attempt == 4 { _ = app.hide() }
                        Thread.sleep(forTimeInterval: 0.04)
                    }
                    return failure("hide_unconfirmed")
                }
                if let window {
                    var pressedClose = false
                    for attempt in 0..<20 {
                        Thread.sleep(forTimeInterval: 0.04)
                        if checkClose {
                            let visible = Self.visibleAppWindows(app.processIdentifier)
                            let gone = windowID.map { visible?.keys.contains($0) == false } ?? false
                            if gone || app.isHidden || app.isTerminated || window.role.isEmpty {
                                return ExecOutcome(ok: true, via: pressedClose ? "window-close" : "pid-events", planned: events)
                            }
                            if attempt == 9, let windowID, let frame = visible?[windowID],
                               frame.integral == window.frame?.integral,
                               let main = root.node(kAXMainWindowAttribute), CFEqual(main.element, window.element),
                               !window.children.contains(where: { $0.role == "AXSheet" }),
                               let close = window.node(kAXCloseButtonAttribute), close.enabled {
                                pressedClose = close.perform(kAXPressAction)
                            }
                        } else if window.attr(kAXMinimizedAttribute) as? Bool == true {
                            return ExecOutcome(ok: true, via: "pid-events", planned: events)
                        }
                    }
                    return failure(checkClose ? "close_unconfirmed" : "minimize_unconfirmed")
                }
                return ExecOutcome(ok: true, via: "pid-events", planned: events)
            } catch { return failure("app_action_refused") }
        case "pause", "play", "next_track", "previous_track":
            // Prefer the player's explicit menu item to a play/pause toggle.
            if let menuBar = root.node(kAXMenuBarAttribute),
               let playback = menuBar.children.first(where: { Self.isPlaybackBar($0.title) }),
               let menu = playback.children.first(where: { $0.role == kAXMenuRole }) {
                if let labels = Self.trackLabels[action] {
                    let matches = menu.children.filter { $0.role == kAXMenuItemRole && labels.contains($0.title) }
                    guard matches.count == 1, let item = matches.first, item.enabled,
                          item.perform(kAXPressAction) else { return failure("track_unavailable") }
                    return ExecOutcome(ok: true, via: "playback-menu")
                }
                let items = menu.children.filter { $0.role == kAXMenuItemRole && Self.playingState($0.title) != nil }
                if items.count == 1, let item = items.first, item.enabled {
                    if Self.playingState(item.title) == (action == "play") { return ExecOutcome(ok: true, via: "noop") }
                    if item.perform(kAXPressAction) {
                        // A closed player window can still be playing. Confirm the
                        // menu switched to Play; never toggle again on timeout.
                        if action == "pause" {
                            for _ in 0..<24 {
                                Thread.sleep(forTimeInterval: 0.05)
                                // QQMusic may rebuild the entire menu on a state change.
                                let current = root.node(kAXMenuBarAttribute)?.children
                                    .first(where: { Self.isPlaybackBar($0.title) })?.children
                                    .first(where: { $0.role == kAXMenuRole })
                                let states = current?.children.filter { $0.role == kAXMenuItemRole }
                                    .compactMap { Self.playingState($0.title) }
                                if states == [false] { return ExecOutcome(ok: true, via: "playback-menu") }
                            }
                            return failure("playback_state_unknown")
                        }
                        return ExecOutcome(ok: true, via: "playback-menu")
                    }
                }
            }
            let bars = root.allWindows.flatMap { $0.children }.filter {
                Self.isPlaybackBar($0.title) || Self.isPlaybackBar($0.label)
            }
            guard bars.count == 1 else { return failure("playback_bar_unavailable") }
            let buttons = bars[0].children.filter { $0.role == kAXButtonRole }
            if let labels = Self.trackLabels[action] {
                let matches = buttons.filter { labels.contains($0.title) || labels.contains($0.label) }
                guard matches.count == 1, let button = matches.first, button.enabled,
                      button.perform(kAXPressAction) else { return failure("track_unavailable") }
                return ExecOutcome(ok: true, via: "playback-button")
            }
            let states = buttons.compactMap { button -> (AXNode, Bool)? in
                let labels = [button.title, button.label, button.value ?? "", button.string(kAXHelpAttribute) ?? ""]
                let values = Set(labels.compactMap(Self.playingState))
                guard values.count == 1, let playing = values.first else { return nil }
                return (button, playing)
            }
            guard states.count == 1 else {
                return failure("playback_state_unknown")
            }
            if states[0].1 == (action == "play") { return ExecOutcome(ok: true, via: "noop") }
            ok = states[0].0.perform(kAXPressAction)
            if ok && action == "pause" {
                let button = states[0].0
                for _ in 0..<16 {
                    let labels = [button.title, button.label, button.value ?? "", button.string(kAXHelpAttribute) ?? ""]
                    if Set(labels.compactMap(Self.playingState)) == [false] {
                        return ExecOutcome(ok: true, via: "playback-button")
                    }
                    Thread.sleep(forTimeInterval: 0.04)
                }
                return failure("playback_state_unknown")
            }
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
