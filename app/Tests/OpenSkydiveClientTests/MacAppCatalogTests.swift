import Foundation
import Testing
@testable import OpenSkydiveClient
import OpenSkydiveCore

@Test func appCatalogPrefersExactNamesAndRefusesAmbiguousOnes() {
    func entry(_ name: String, _ display: String) -> MacAppCatalog.Entry {
        .init(url: URL(fileURLWithPath: "/Applications/\(name).app"), names: [display])
    }
    let apps = MacAppCatalog([entry("WeChat", "微信"), entry("WeChat MCP", "WeChat"),
                              entry("Music", "音乐"), entry("One", "Shared"), entry("Two", "Shared")])
    #expect(apps.names["wechat"] == "WeChat")
    #expect(apps.names["微信"] == "WeChat")
    #expect(apps.names["wechatmcp"] == "WeChat MCP")
    #expect(apps.names["音乐"] == "Music.app")
    #expect(apps.resolve("音乐", fallback: { _ in nil }) == .app(path: "/Applications/Music.app"))
    #expect(apps.resolve("Music", fallback: { _ in .folder(path: "/Music") }) == .folder(path: "/Music"))
    #expect(apps.names["shared"] == nil)
    #expect(apps.resolve("Shared", fallback: { _ in .app(path: "/wrong") }) == nil)
    #expect(apps.names["钉钉"] == nil)
}

@Test func clashAliasFollowsInstalledBundleAndRespectsExactNames() {
    let verge = MacAppCatalog.Entry(url: URL(fileURLWithPath: "/Applications/Clash Verge.app"), names: [])
    let catalog = MacAppCatalog([verge])
    #expect(catalog.names["clash"] == "Clash Verge")
    #expect(catalog.names["clashverge"] == "Clash Verge")
    #expect(catalog.resolve(" CLASH ", fallback: { _ in nil }) == .app(path: verge.url.path))
    #expect(MacAppCatalog([]).names["clash"] == nil)
    let exact = MacAppCatalog.Entry(url: URL(fileURLWithPath: "/Applications/Clash.app"), names: [])
    #expect(MacAppCatalog([verge, exact]).names["clash"] == "Clash")
}

@Test func embeddedCodexAliasesResolveToTheHostUnlessAnExactAppExists() {
    let host = URL(fileURLWithPath: "/Applications/ChatGPT.app")
    let embedded = MacAppCatalog.Entry(url: host, names: ["ChatGPT Codex"])
    let catalog = MacAppCatalog([embedded])
    let plain = MacAppCatalog([.init(url: host, names: ["ChatGPT"])])
    for alias in ["codex", "gpt"] {
        #expect(catalog.names[alias] == "ChatGPT")
        #expect(plain.names[alias] == nil)
    }
    for name in ["Codex", "G P T", "chatgptcodex", "ChatGPT"] {
        #expect(catalog.resolve(name, fallback: { _ in nil }) == .app(path: host.path))
    }
    let separate = MacAppCatalog([embedded, .init(url: URL(fileURLWithPath: "/Applications/Codex.app"), names: [])])
    #expect(separate.names["codex"] == "Codex")
    #expect(separate.names["gpt"] == "ChatGPT")
}

@Test(.enabled(if: ProcessInfo.processInfo.environment["TEST_LOCAL_CATALOG"] == "1"))
func verifyInstalledAppCatalog() throws {
    let apps = MacAppCatalog.installed()
    let targets = Set(apps.names.values)
    print("Installed targets", targets.count, "names", apps.names.count, "ambiguous", apps.ambiguous.count)
    for name in targets {
        guard case let .app(path) = apps.resolve(name, fallback: { _ in nil }) else {
            Issue.record("Unresolved app: \(name)")
            continue
        }
        #expect(Bundle(path: path)?.executableURL != nil)
    }
    if let path = ProcessInfo.processInfo.environment["TEST_CATALOG_OUTPUT"] {
        try JSONEncoder().encode(apps.names).write(to: URL(fileURLWithPath: path))
    }
}

@Test func musicDefaultsToQQMusicWhenInstalled() {
    let catalog = MacAppCatalog([
        .init(url: URL(fileURLWithPath: "/Applications/QQMusic.app"), names: ["QQ音乐"]),
        .init(url: URL(fileURLWithPath: "/System/Applications/Music.app"), names: ["音乐"])
    ])
    for alias in ["音乐", "音乐软件", "音乐播放器", "音乐应用", "听歌软件"] {
        #expect(catalog.names[alias] == "QQMusic")
        #expect(catalog.resolve(alias, fallback: { _ in nil }) == .app(path: "/Applications/QQMusic.app"))
    }
    #expect(catalog.names["苹果音乐"] == "Music.app")
    #expect(catalog.names["applemusic"] == "Music.app")
}

@Test func wrappedApplicationUsesLocalizedNameWithoutShadowingDesktopApp() throws {
    let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: root) }
    let outer = root.appendingPathComponent("Work.app")
    let inner = outer.appendingPathComponent("Wrapper/Chat.app")
    let locale = inner.appendingPathComponent("zh-Hans.lproj")
    try FileManager.default.createDirectory(at: locale, withIntermediateDirectories: true)
    try FileManager.default.createSymbolicLink(atPath: outer.appendingPathComponent("WrappedBundle").path,
                                              withDestinationPath: "Wrapper/Chat.app")
    try #""CFBundleDisplayName" = "工作通";"#.write(to: locale.appendingPathComponent("InfoPlist.strings"),
                                                    atomically: true, encoding: .utf8)
    let wrapped = try #require(MacAppCatalog.wrappedBundle(outer))
    let desktop = root.appendingPathComponent("Chat.app")
    let catalog = MacAppCatalog([.init(url: outer, names: MacAppCatalog.localizedNames(in: wrapped)),
                                 .init(url: desktop, names: ["聊天"])])
    #expect(catalog.names["工作通"] == "Work")
    #expect(catalog.names["chat"] == "Chat")
    #expect(MacAppCatalog.wrappedBundle(desktop) == nil)
}

@Test func chineseCatalogReadsTraditionalAndSimplifiedResources() throws {
    let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: root) }
    let locale = root.appendingPathComponent("zh_CN.lproj")
    try FileManager.default.createDirectory(at: locale, withIntermediateDirectories: true)
    try #""CFBundleName" = "测试程序";"#.write(to: locale.appendingPathComponent("InfoPlist.strings"),
                                         atomically: true, encoding: .utf8)
    let table = ["zh-Hant": ["CFBundleDisplayName": "測試程式", "Unrelated": "忽略"],
                 "ja": ["CFBundleName": "無関係"]]
    try PropertyListSerialization.data(fromPropertyList: table, format: .binary, options: 0)
        .write(to: root.appendingPathComponent("InfoPlist.loctable"))
    #expect(Set(MacAppCatalog.localizedNames(in: root)) == ["测试程序", "測試程式"])
}

@Test func yanxunUsesHideExceptForExplicitQuit() {
    for action in ["close", "hide", "minimize"] {
        #expect(Executor.appShortcut[Executor.windowAction(action, name: "csrcbstation")] == "h")
        #expect(Executor.windowAction(action, name: "DingTalk") == action)
    }
    #expect(Executor.appShortcut[Executor.windowAction("quit", name: "csrcbstation")] == "q")
    #expect(Executor.windowAction("restore", name: "csrcbstation") == "restore")
}
