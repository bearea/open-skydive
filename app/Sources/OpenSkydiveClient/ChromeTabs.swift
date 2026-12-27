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

    // Compare only locally. Never send observed URLs, titles or login parameters
    // back to the Brain. A different path or hash route is a different page.
    static func matchesPage(_ actual: URL, requested: URL) -> Bool {
        guard let want = URLComponents(url: requested, resolvingAgainstBaseURL: false),
              let got = URLComponents(url: actual, resolvingAgainstBaseURL: false),
              let host = want.host?.lowercased(), !host.isEmpty,
              let observed = got.host?.lowercased(), got.user == nil, got.password == nil,
              let scheme = want.scheme?.lowercased(), ["http", "https"].contains(scheme),
              let loaded = got.scheme?.lowercased(),
              scheme == loaded || (scheme == "http" && loaded == "https"),
              host == observed || observed == "www." + host || host == "www." + observed else { return false }
        func port(_ c: URLComponents) -> Int? {
            c.port == (c.scheme?.lowercased() == "https" ? 443 : 80) ? nil : c.port
        }
        func route(_ raw: String) -> [String] {
            var parts = raw.split(separator: "/", omittingEmptySubsequences: false)
            if parts.last == "" { parts.removeLast() }
            return parts.map { String($0).removingPercentEncoding ?? String($0) }
        }
        let path = want.percentEncodedPath.isEmpty ? "/" : want.percentEncodedPath
        let current = got.percentEncodedPath.isEmpty ? "/" : got.percentEncodedPath
        guard port(want) == port(got), route(path) == route(current) else { return false }
        let fragment = got.percentEncodedFragment?.components(separatedBy: "?").first ?? ""
        return route(want.percentEncodedFragment ?? "") == route(fragment)
    }

    static func isChromePageLoaded(pid: pid_t, requested: URL) -> Bool {
        let root = AXNode.application(pid: pid)
        guard let main = root.node(kAXMainWindowAttribute),
              main.attr(kAXMinimizedAttribute) as? Bool != true,
              let document = main.string(kAXDocumentAttribute), let url = URL(string: document),
              matchesPage(url, requested: requested) else { return false }
        // AXDocument can change before navigation commits. Require a loaded
        // top-level web area too. Stop at the page boundary, never scan content.
        var budget = 120
        func loaded(_ node: AXNode, depth: Int) -> Bool {
            guard depth < 18, budget > 0 else { return false }
            budget -= 1
            switch node.role {
            case "AXWebArea":
                guard node.attr("AXLoaded") as? Bool == true,
                      let active = node.attr("AXURL") as? URL else { return false }
                return matchesPage(active, requested: requested)
            case "AXWindow", "AXGroup", "AXScrollArea", "AXSplitGroup":
                return node.children.contains { loaded($0, depth: depth + 1) }
            default: return false
            }
        }
        return loaded(main, depth: 0) && main.string(kAXDocumentAttribute) == document
    }

    func openChromePage(_ url: URL, path: String) -> ExecOutcome {
        let bundle = URL(fileURLWithPath: path).resolvingSymlinksInPath()
        func instances() -> [NSRunningApplication] {
            NSRunningApplication.runningApplications(withBundleIdentifier: "com.google.Chrome").filter {
                !$0.isTerminated && $0.bundleURL?.resolvingSymlinksInPath() == bundle
            }
        }
        recentChromeTab = nil
        let apps = instances()
        guard apps.count <= 1 else { return ExecOutcome(ok: false, error: "ambiguous_instance", via: "none") }
        let root = apps.first.map { AXNode.application(pid: $0.processIdentifier) }
        // Chrome can put a new tab in its minimized main window and leave it
        // in the Dock, even when the URL request asks for activation.
        if let app = apps.first, let root {
            if app.isHidden { _ = app.unhide() }
            let main = root.node(kAXMainWindowAttribute) ?? root.node(kAXFocusedWindowAttribute)
            let window = main ?? (Self.hasVisibleWindow(app.processIdentifier) ? nil : root.windows.first)
            if let window, window.attr(kAXMinimizedAttribute) as? Bool == true {
                guard window.set(kAXMinimizedAttribute, kCFBooleanFalse) else {
                    return ExecOutcome(ok: false, error: "window_unsupported", via: "none")
                }
                _ = window.perform(kAXRaiseAction)
            }
        }
        let before = mode == .background ? root.map(chromeTabs) ?? [] : []
        guard commandIsCurrent() else { return ExecOutcome(ok: false, error: "interrupted", via: "none") }
        let start = clock.now()
        // Submit the URL once. A slow or redirected page must not create duplicate tabs.
        if let error = performOpen(.homepage(url: url, browserPath: path), true) {
            return ExecOutcome(ok: false, error: error, via: "none")
        }
        let result = confirmForeground(since: start, page: url, instances: instances)
        if result.ok, let root, !before.isEmpty { rememberNewChromeTab(root, before: before) }
        return result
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
            if added.count == 1 && added[0].selected { recentChromeTab = (added[0].node, clock.now()) }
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
