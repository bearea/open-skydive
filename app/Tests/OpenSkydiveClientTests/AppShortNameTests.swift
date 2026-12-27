import Foundation
import Testing
@testable import OpenSkydiveClient
import OpenSkydiveCore

@Suite struct AppShortNameTests {
    func entry(_ name: String, _ localized: String...) -> MacAppCatalog.Entry {
        .init(url: URL(fileURLWithPath: "/Applications/\(name).app"), names: localized)
    }

    @Test func shortNamesUseWordBoundariesAndInitials() {
        let apps = MacAppCatalog([entry("Clash Verge"), entry("DSH NEXT"), entry("CC Switch"),
                                  entry("Visual Studio Code"), entry("PixPin"), entry("QQMusic")])
        for (key, target) in [("clash", "Clash Verge"), ("dsh", "DSH NEXT"), ("cc", "CC Switch"),
                              ("vscode", "Visual Studio Code"), ("vsc", "Visual Studio Code"),
                              ("pp", "PixPin"), ("qm", "QQMusic")] {
            #expect(apps.names[key] == target)
            #expect(apps.resolve(key.uppercased(), fallback: { _ in nil }) == .app(path: "/Applications/\(target).app"))
        }
        #expect(apps.names["code"] == nil)
        #expect(apps.names["c"] == nil)
        #expect(apps.names["music"] == nil)
    }

    @Test func reservedInitialsDoNotReplaceRealProductNames() {
        let apps = MacAppCatalog([entry("DingTalk", "钉钉"), entry("Yunshu", "云枢"),
                                  entry("WorkBuddy"), entry("QQMusic", "QQ音乐")])
        for alias in ["dd", "ys", "wb", "qq"] {
            #expect(apps.names[alias] == nil)
            #expect(apps.resolve(alias.uppercased(), fallback: { _ in nil }) == nil)
        }
        #expect(apps.names["钉钉"] == "DingTalk")
        #expect(apps.names["云枢"] == "Yunshu")
        #expect(apps.names["workbuddy"] == "WorkBuddy")
        #expect(apps.names["qq音乐"] == "QQMusic")
        #expect(apps.names["qqmusic"] == "QQMusic")
        #expect(apps.names["音乐"] == "QQMusic")
    }

    @Test func productNamesAndInitialsWorkWithoutTheVendor() {
        let apps = MacAppCatalog([entry("Microsoft Outlook"), entry("Adobe Creative Cloud")])
        #expect(apps.names["outlook"] == "Microsoft Outlook")
        #expect(apps.names["creativecloud"] == "Adobe Creative Cloud")
        #expect(apps.names["cc"] == "Adobe Creative Cloud")
        #expect(apps.names["adobe"] == nil)
    }

    @Test func localizedNamesCanSupplyShortNames() {
        let apps = MacAppCatalog([entry("StarApp", "星舟专业版"), entry("WeChat", "微信"),
                                  entry("Next", "Sky Dock"), entry("csrcbstation", "燕讯")])
        #expect(apps.names["星舟"] == "StarApp")
        #expect(apps.names["wx"] == "WeChat")
        #expect(apps.names["sky"] == "Next")
        #expect(apps.names["yx"] == "csrcbstation")
    }

    @Test func sharedInitialsAndGenericSystemTermsAreNotTargets() {
        let apps = MacAppCatalog([entry("Games"), entry("csrcbstation", "燕讯"), entry("WeChat"),
                                  entry("WeChat MCP", "微信"), entry("Google Chrome"),
                                  .init(url: URL(fileURLWithPath: "/System/Applications/Time Machine.app"), names: [])])
        #expect(apps.names["yx"] == nil && apps.ambiguous.contains("yx"))
        #expect(apps.names["wx"] == "WeChat")
        #expect(apps.names["time"] == nil)
        #expect(apps.names["google"] == nil)
    }

    @Test func installConflictAndRemovalRecomputeShortNames() {
        let one = entry("Orchid Studio"), two = entry("Orchid Notes")
        #expect(MacAppCatalog([one]).names["orchid"] == "Orchid Studio")
        let both = MacAppCatalog([one, two])
        #expect(both.names["orchid"] == nil && both.ambiguous.contains("orchid"))
        #expect(both.resolve("orchid", fallback: { _ in .app(path: "/wrong") }) == nil)
        #expect(both.names["orchidnotes"] == "Orchid Notes")
        #expect(MacAppCatalog([one, two, entry("Orchid")]).names["orchid"] == "Orchid")
        #expect(MacAppCatalog([one, entry("Petals", "Orchid")]).names["orchid"] == "Petals")
        #expect(MacAppCatalog([two]).names["orchid"] == "Orchid Notes")
        #expect(MacAppCatalog([]).names["orchid"] == nil)
    }

    @Test func exactAndCuratedNamesBeatInferredOnes() {
        let apps = MacAppCatalog([entry("Google Chrome"), entry("Chrome Tools"), entry("QQMusic"),
                                  entry("QQ"), entry("WeChat"), entry("WeChat MCP", "WeChat")])
        #expect(apps.names["chrome"] == "Google Chrome")
        #expect(apps.names["qq"] == "QQ")
        #expect(apps.names["wechat"] == "WeChat")
    }
}
