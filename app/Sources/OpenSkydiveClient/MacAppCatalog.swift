import Foundation
import OpenSkydiveCore

/// A snapshot for one local session. Paths stay in the executor. The Brain only
/// gets unambiguous spoken names and the corresponding open-command argument.
struct MacAppCatalog {
    struct Entry {
        let url: URL
        let names: [String]
    }

    private var targets: [String: String] = [:]
    private(set) var names: [String: String] = [:]
    private(set) var ambiguous = Set<String>()

    static func key(_ text: String) -> String {
        text.precomposedStringWithCompatibilityMapping.lowercased().filter { !$0.isWhitespace }
    }

    init(_ entries: [Entry]) {
        // An application's actual filename wins over another bundle's display
        // name (e.g. WeChat MCP also advertises itself as WeChat).
        var commands: [String: String] = [:]
        var sources: [String: Set<String>] = [:]
        var choices: [String: [Int: Set<String>]] = [:]
        for entry in entries {
            let path = entry.url.path
            let base = entry.url.deletingPathExtension().lastPathComponent
            guard !base.isEmpty, base.count <= 190, !base.contains(where: { $0.isNewline }) else { continue }
            let target = OpenTarget.folders[base.lowercased()] == nil ? base : base + ".app"
            var spoken = Self.aliases[base] ?? []
            // Only alias the window-owning host when embedded Codex was detected.
            if base == "ChatGPT", entry.names.contains("ChatGPT Codex") {
                spoken += ["Codex", "GPT"]
            }
            let chinese = spoken.filter { $0.unicodeScalars.contains(where: { $0.properties.isIdeographic }) }
            sources[path] = Set([base] + entry.names + chinese)
            for (priority, aliases) in [[base, base + ".app"], spoken, entry.names].enumerated() {
                for alias in aliases {
                    let k = Self.key(alias)
                    guard !k.isEmpty, k.count <= 200, !k.contains("/") else { continue }
                    choices[k, default: [:]][priority, default: []].insert(path)
                }
            }
            commands[path] = target
        }
        // Local spoken default. Preserve Music.app and the native Music folder.
        if let qq = choices["qqmusic"]?[0], qq.count == 1 {
            choices["音乐", default: [:]][1] = qq
        } else if let apple = choices["music"]?[0] {
            choices["音乐", default: [:]][1] = apple
        }
        for (key, groups) in choices {
            guard let priority = groups.keys.min(), let paths = groups[priority] else { continue }
            guard paths.count == 1, let path = paths.first else { ambiguous.insert(key); continue }
            names[key] = commands[path]
            targets[key] = path
        }

        // Derive only from names this bundle actually won. An auxiliary app
        // advertising the same name must not shadow the owner's initials.
        var inferred: [String: Set<String>] = [:]
        for (path, labels) in sources {
            for label in labels where targets[Self.key(label)] == path {
                for key in AppShortNames.candidates(for: label, system: path.hasPrefix("/System/"))
                    where choices[key] == nil {
                    inferred[key, default: []].insert(path)
                }
            }
        }
        for (key, paths) in inferred {
            guard paths.count == 1, let path = paths.first else { ambiguous.insert(key); continue }
            names[key] = commands[path]
            targets[key] = path
        }
    }

    func resolve(_ name: String, fallback: (String) -> OpenTarget?) -> OpenTarget? {
        // Keep native folder and absolute path commands intact.
        let k = Self.key(name)
        if OpenTarget.folders[name.lowercased()] != nil || name.contains("/") { return fallback(name) }
        if ambiguous.contains(k) { return nil }
        if let path = targets[k] { return .app(path: path) }
        return fallback(name)
    }

    // iOS apps on Apple silicon have a stable outer bundle and a relocated
    // executable. Never register the inner filename as a spoken alias.
    static func wrappedBundle(_ url: URL) -> URL? {
        let link = url.appendingPathComponent("WrappedBundle")
        guard let relative = try? FileManager.default.destinationOfSymbolicLink(atPath: link.path),
              relative.hasPrefix("Wrapper/"), relative.hasSuffix(".app"),
              relative.split(separator: "/").count == 2 else { return nil }
        return url.appendingPathComponent(relative)
    }

    // App metadata spans legacy .strings files and newer macOS .loctable
    // dictionaries. Cache only localized names, never the list of installed apps.
    private static let localizedCache = NSCache<NSString, NSArray>()

    static func localizedNames(in resources: URL) -> [String] {
        func chinese(_ locale: String) -> Bool {
            let tag = locale.lowercased().replacingOccurrences(of: "_", with: "-")
            return tag == "zh" || tag.hasPrefix("zh-") || tag.hasSuffix("chinese")
        }
        func values(_ url: URL) -> [String: Any] {
            guard let data = try? Data(contentsOf: url),
                  let dict = try? PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any]
            else { return [:] }
            return dict
        }
        var names = Set<String>()
        func collect(_ dict: [String: Any]) {
            for field in ["CFBundleDisplayName", "CFBundleName"] {
                if let name = dict[field] as? String, name.unicodeScalars.contains(where: { $0.properties.isIdeographic }) {
                    names.insert(name)
                }
            }
        }
        for (locale, entry) in values(resources.appendingPathComponent("InfoPlist.loctable")) where chinese(locale) {
            if let dict = entry as? [String: Any] { collect(dict) }
        }
        let files = (try? FileManager.default.contentsOfDirectory(atPath: resources.path)) ?? []
        for file in files where file.hasSuffix(".lproj") && chinese(String(file.dropLast(6))) {
            collect(values(resources.appendingPathComponent(file + "/InfoPlist.strings")))
        }
        return names.sorted()
    }

    private static func chineseNames(_ bundle: Bundle, in resources: URL) -> [String] {
        let version = bundle.infoDictionary?["CFBundleVersion"] as? String ?? ""
        let modified = try? bundle.bundleURL.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate
        let key = "\(resources.path)|\(version)|\(modified?.timeIntervalSince1970 ?? 0)" as NSString
        if let cached = localizedCache.object(forKey: key) as? [String] { return cached }
        let names = localizedNames(in: resources)
        localizedCache.setObject(names as NSArray, forKey: key)
        return names
    }

    static func installed() -> MacAppCatalog {
        let fm = FileManager.default
        let roots = ["/Applications", "/System/Applications", fm.homeDirectoryForCurrentUser.path + "/Applications",
                     "/System/Library/CoreServices/Applications"]
        // Finder is outside the application roots. Safari is a symlink which
        // Foundation can omit when enumerating the applications directory.
        var urls = [URL(fileURLWithPath: "/System/Library/CoreServices/Finder.app"),
                    URL(fileURLWithPath: "/Applications/Safari.app")]
        for root in roots {
            guard let items = fm.enumerator(at: URL(fileURLWithPath: root), includingPropertiesForKeys: nil,
                                            options: [.skipsHiddenFiles, .skipsPackageDescendants]) else { continue }
            for case let url as URL in items where url.pathExtension.lowercased() == "app" {
                items.skipDescendants()
                urls.append(url)
            }
        }
        return MacAppCatalog(urls.compactMap { url in
            guard let bundle = Bundle(url: url), bundle.executableURL != nil else { return nil }
            var names = [fm.displayName(atPath: url.path)]
            for field in ["CFBundleDisplayName", "CFBundleName"] {
                if let display = bundle.object(forInfoDictionaryKey: field) as? String { names.append(display) }
                if let raw = bundle.infoDictionary?[field] as? String,
                   raw.unicodeScalars.contains(where: { $0.properties.isIdeographic }) { names.append(raw) }
            }
            if let resources = wrappedBundle(url) ?? bundle.resourceURL {
                names += chineseNames(bundle, in: resources)
            }
            // The embedded command-line helper has no window of its own.
            if url.lastPathComponent == "ChatGPT.app",
               fm.fileExists(atPath: url.appendingPathComponent("Contents/Resources/codex-cli/CodexCLI.app").path) {
                names.append("ChatGPT Codex")
            }
            return Entry(url: url, names: names)
        })
    }

    // Add speech aliases only when the corresponding bundle actually exists.
    private static let aliases: [String: [String]] = [
        "Google Chrome": ["浏览器", "谷歌浏览器", "Chrome", "Chrome浏览器"],
        "Safari": ["苹果浏览器", "Safari浏览器"], "Finder": ["访达"],
        "WeChat": ["微信"], "DingTalk": ["钉钉"], "TencentMeeting": ["腾讯会议"],
        "wpsoffice": ["WPS"], "QQMusic": ["QQ音乐", "音乐软件", "音乐播放器", "音乐应用", "音乐App", "听歌软件"], "360Teams": ["360团队", "三六零Teams", "三百六十Teams", "Teams"],
        "Immersive Translate": ["沉浸式翻译"], "拾臻 · Glean": ["Glean", "拾臻"],
        "Telegram": ["电报"], "Yunshu": ["云枢", "云枢安全"], "iTerm": ["iTerm2"],
        "System Settings": ["系统设置", "系统偏好设置"], "Terminal": ["终端"],
        "Notes": ["备忘录"], "Calculator": ["计算器"], "Calendar": ["日历"],
        "Mail": ["邮件"], "Maps": ["地图"], "Music": ["苹果音乐", "Apple Music"], "Home": ["家庭"],
        "Messages": ["信息", "短信"], "Photos": ["照片"], "Preview": ["预览"],
        "Reminders": ["提醒事项"], "Contacts": ["通讯录"], "Clock": ["时钟"],
        "App Store": ["应用商店"], "TextEdit": ["文本编辑"], "Activity Monitor": ["活动监视器"],
        "Disk Utility": ["磁盘工具"], "Keychain Access": ["钥匙串访问"], "Books": ["图书"],
        "Weather": ["天气"], "Stocks": ["股市"], "Podcasts": ["播客"], "Passwords": ["密码"],
        "VoiceMemos": ["语音备忘录"], "Shortcuts": ["快捷指令"], "Dictionary": ["词典"],
        "Stickies": ["便笺"], "FindMy": ["查找"], "Freeform": ["无边记"], "Screenshot": ["截屏"],
        "System Information": ["系统信息"], "Console": ["控制台"], "Time Machine": ["时间机器"],
        "About This Mac": ["关于本机"], "Apps": ["应用程序列表"], "Archive Utility": ["归档实用工具"],
        "Automator": ["自动操作"], "Chess": ["国际象棋"], "Font Book": ["字体册"], "Games": ["游戏"],
        "Image Capture": ["图像捕捉"], "Migration Assistant": ["迁移助理"], "Mission Control": ["调度中心"],
        "News": ["新闻"], "Photo Booth": ["照片亭"], "Print Center": ["打印中心"], "QuickTime Player": ["QuickTime"],
        "Screen Sharing": ["屏幕共享"], "Script Editor": ["脚本编辑器"], "Tips": ["提示"],
        "Wireless Diagnostics": ["无线诊断"], "Feedback Assistant": ["反馈助理"], "Magnifier": ["放大器"],
        "iPhone Mirroring": ["iPhone镜像"], "Phone": ["电话"], "Journal": ["手记"]
    ]
}
