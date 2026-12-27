import Foundation
import Testing
@testable import OpenSkydiveClient
import OpenSkydiveCore

@Suite struct ChromeNavigationTests {
    @Test func matchOnlyTheRequestedDestination() throws {
        func matches(_ expected: String, _ actual: String) throws -> Bool {
            let want = try #require(URL(string: expected))
            let got = try #require(URL(string: actual))
            return Executor.matchesPage(got, requested: want)
        }
        let home = "https://example.org"
        let page = home + "/admin/#/projects"
        #expect(try matches(home, home + "/"))
        #expect(try matches("http://example.org", "https://www.example.org:443/"))
        #expect(try matches(page, home + "/admin?from=bookmark#/projects/"))
        #expect(try matches(page, home + "/admin/#/projects?filter=all"))
        #expect(try matches(home + "/文档", home + "/%E6%96%87%E6%A1%A3/"))
        for other in [home, home + "/login", home + "/admin/#/login",
                      home + "/admin/#/projects/42", home + "/Admin/#/projects",
                      "https://example.org.evil.test/admin/#/projects",
                      "https://example.org:8090/admin/#/projects",
                      "http://example.org/admin/#/projects", "chrome-error://chromewebdata/"] {
            #expect(try !matches(page, other))
        }
        #expect(try !matches(home + "/a/b", home + "/a%2Fb"))
    }

    @Test func foregroundAloneCannotConfirmNavigation() {
        let e = Executor(mode: .background)
        e.chromePath = { "/not-installed/Chrome.app" }
        e.visibleForegroundPID = { _ in 2345 }
        e.chromePageTimeout = 0.1
        var launches = 0
        e.performOpen = { _, activate in
            #expect(activate)
            launches += 1
            return nil
        }
        e.chromePageLoaded = { _, _ in false }
        let result = e.execute(.open(target: "https://example.org/page"), mapping: nil, navigate: true)
        #expect(!result.ok && result.error == "chrome_page_unconfirmed")
        #expect(e.lastPID == nil && launches == 1)
    }

    @Test func waitForForegroundAndLoadedPageWithoutReopening() {
        let e = Executor(mode: .background)
        let url = "https://example.org/page"
        e.chromePath = { "/not-installed/Chrome.app" }
        var foregroundChecks = 0
        e.visibleForegroundPID = { _ in
            foregroundChecks += 1
            return foregroundChecks == 1 ? nil : 1234
        }
        var launches = 0
        e.performOpen = { _, _ in launches += 1; return nil }
        var pageChecks = 0
        e.chromePageLoaded = { pid, requested in
            #expect(pid == 1234 && requested.absoluteString == url)
            pageChecks += 1
            return pageChecks > 1
        }
        let result = e.execute(.open(target: url), mapping: nil, navigate: true)
        #expect(result.ok && result.observed == ["open": "homepage"])
        #expect(e.lastPID == 1234 && launches == 1)
        #expect(foregroundChecks == 3 && pageChecks == 2)
    }
}
