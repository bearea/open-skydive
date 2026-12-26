import AppKit
import ApplicationServices
import OpenSkydiveCore

extension Executor {
    static func tabScore(_ title: String, query: String) -> Int {
        func key(_ s: String) -> String {
            s.precomposedStringWithCompatibilityMapping.lowercased().filter { !$0.isWhitespace }
        }
        let name = key(title), needle = key(query)
        guard needle.count >= 2 else { return 0 }
        if name == needle { return 3 }
        if name.hasPrefix(needle) { return 2 }
        return name.contains(needle) ? 1 : 0
    }

    typealias ChromeTab = (node: AXNode, selected: Bool, window: AXNode)

    private func chromeTabs(_ root: AXNode) -> [ChromeTab] {
        var tabs: [ChromeTab] = []
        var budget = 1200
        func scan(_ node: AXNode, _ depth: Int, _ inStrip: Bool, _ front: Bool, _ owner: AXNode) {
            guard depth < 15, budget > 0 else { return }
            budget -= 1
            let role = node.role
            if ["AXWebArea", "AXScrollArea", "AXMenu", "AXTextField", "AXButton"].contains(role) { return }
            let strip = inStrip || role == "AXTabGroup"
            if (strip && role == "AXRadioButton") || role == "AXTab" || (role == "AXRadioButton" && node.subrole == "AXTabButton") {
                tabs.append((node, front && (node.value == "1" || node.string(kAXSelectedAttribute) == "1"), owner))
                return
            }
            for child in node.children { scan(child, depth + 1, strip, front, owner) }
        }
        let main = root.node(kAXMainWindowAttribute)
        for window in root.allWindows {
            scan(window, 0, false, main.map { CFEqual($0.element, window.element) } ?? false, window)
        }
        return budget > 0 ? tabs : []
    }

    func chromeBeforeOpen() -> (AXNode, [ChromeTab])? {
        recentChromeTab = nil
        let apps = NSRunningApplication.runningApplications(withBundleIdentifier: "com.google.Chrome")
        guard apps.count == 1, let app = apps.first else { return nil }
        let root = AXNode.application(pid: app.processIdentifier)
        let tabs = chromeTabs(root)
        return tabs.isEmpty ? nil : (root, tabs)
    }

    // Keep a short-lived AX identity only when our navigation added exactly
    // one tab. A title match is still mandatory at close time.
    func rememberNewChromeTab(_ root: AXNode, before: [ChromeTab]) {
        for attempt in 0..<4 {
            if attempt > 0 { Thread.sleep(forTimeInterval: 0.04) }
            let after = chromeTabs(root)
            if after.count == before.count { continue }
            guard after.count == before.count + 1 else { return }
            let added = after.filter { candidate in
                !before.contains { CFEqual(candidate.node.element, $0.node.element) }
            }
            if added.count == 1 { recentChromeTab = (added[0].node, clock.now()) }
            return
        }
    }

    // Stay inside Chrome's native tab strip. Never press a page control,
    // close a window or send an untargeted shortcut when the title is absent.
    func closeChromeTab(_ query: String) -> ExecOutcome {
        func fail(_ reason: String) -> ExecOutcome { ExecOutcome(ok: false, error: reason, via: "none") }
        guard mode == .background || mode == .dryRun, targetApp == nil, held.isEmpty else {
            return fail("off_target_app")
        }
        if mode == .dryRun { return ExecOutcome(ok: true, via: "dry-run") }
        let apps = NSRunningApplication.runningApplications(withBundleIdentifier: "com.google.Chrome")
        guard apps.count == 1, let app = apps.first else { return fail("app_not_running") }
        let root = AXNode.application(pid: app.processIdentifier)
        let matches = chromeTabs(root).compactMap { entry -> (node: AXNode, score: Int, selected: Bool, window: AXNode)? in
            let score = max(Self.tabScore(entry.node.title, query: query), Self.tabScore(entry.node.label, query: query))
            return score > 0 ? (entry.node, score, entry.selected, entry.window) : nil
        }
        guard let best = matches.map({ $0.score }).max() else { return fail("chrome_tab_not_found") }
        let top = matches.filter { $0.score == best }
        let recent = top.filter { candidate in
            guard let (node, when) = recentChromeTab, clock.now() - when < 120 else { return false }
            return CFEqual(node.element, candidate.node.element)
        }
        let choices = recent.count == 1 ? recent : (top.count == 1 ? top : top.filter { $0.selected })
        guard choices.count == 1, let tab = choices.first?.node else { return fail("chrome_tab_ambiguous") }
        let close = tab.node(kAXCloseButtonAttribute) ?? tab.children.first {
            $0.role == "AXButton" && ($0.title + $0.label).range(of: "关闭|關閉|close", options: [.regularExpression, .caseInsensitive]) != nil
        }
        func matchesTitle() -> Bool {
            max(Self.tabScore(tab.title, query: query), Self.tabScore(tab.label, query: query)) == best
        }
        guard matchesTitle() else { return fail("chrome_tab_not_found") }
        if tab.actions.contains("AXClose") {
            guard tab.perform("AXClose") else { return fail("chrome_tab_close_unavailable") }
        } else if let close, close.pid == app.processIdentifier {
            guard close.perform(kAXPressAction) else { return fail("chrome_tab_close_unavailable") }
        } else {
            // Chrome often hides the close button on narrow tabs. Select the
            // exact AX object, and check its window again before the menu action.
            let owner = choices[0].window
            func selected() -> Bool {
                guard let current = root.node(kAXMainWindowAttribute),
                      CFEqual(current.element, owner.element), matchesTitle() else { return false }
                return tab.value == "1" || tab.string(kAXSelectedAttribute) == "1"
            }
            if !selected() {
                guard tab.perform(kAXPressAction) else { return fail("chrome_tab_close_unavailable") }
                for _ in 0..<12 {
                    if selected() { break }
                    Thread.sleep(forTimeInterval: 0.04)
                }
            }
            guard selected(), let bar = root.node(kAXMenuBarAttribute) else { return fail("chrome_tab_not_selected") }
            let labels = ["Close Tab", "关闭标签页", "关闭标签", "关闭选项卡", "關閉分頁"]
            let items = bar.children.flatMap { $0.children.filter { $0.role == "AXMenu" } }
                .flatMap { $0.children }.filter { labels.contains($0.title) && $0.enabled }
            if let item = items.first {
                guard selected(), item.perform(kAXPressAction) else { return fail("chrome_tab_menu_unavailable") }
            } else {
                // A background Chrome may not populate the File menu. Post
                // only to its PID, with the title, tab and main window bound.
                var keys = HeldState()
                do {
                    let events = try EventPlanner.plan(.press(keys: ["cmd", "w"]), mapping: nil, held: &keys)
                    guard Self.tabScore(owner.title, query: query) > 0, selected() else {
                        return fail("chrome_tab_not_selected")
                    }
                    try postAll(events, to: .process(app.processIdentifier))
                } catch { return fail("chrome_tab_close_unavailable") }
            }
        }
        for _ in 0..<20 {
            if tab.role.isEmpty || tab.parent == nil { return ExecOutcome(ok: true, via: "chrome-tab", postedAt: clock.now()) }
            Thread.sleep(forTimeInterval: 0.05)
        }
        return fail("chrome_tab_not_closed")
    }
}
