import Foundation
import Testing
@testable import OpenSkydiveClient
import OpenSkydiveCore

@Suite struct AppLaunchTests {
    @Test func failedAppOpenRetriesSameTargetOnlyOnce() {
        for mode in [InputMode.background, .drive] {
            for finalError in [nil, "open_failed", "open_timeout"] as [String?] {
                let e = Executor(mode: mode)
                let target = OpenTarget.app(path: "/not-installed/Fixture.app")
                e.resolveOpen = { _ in target }
                e.visibleForegroundPID = { _ in 1234 }
                var calls = 0
                e.performOpen = { app, activate in
                    #expect(app == target)
                    #expect(activate)
                    calls += 1
                    return calls == 1 ? "open_failed" : finalError
                }
                let start = Date()
                let result = e.execute(.open(target: "Fixture"), mapping: nil)
                #expect(calls == 2)
                #expect(Date().timeIntervalSince(start) >= 0.195)
                #expect(result.ok == (finalError == nil))
                #expect(result.error == finalError)
                #expect(e.lastPID == (mode == .background && finalError == nil ? 1234 : nil))
            }
        }
    }

    @Test func foregroundRequestDoesNotSucceedOnLaunchAcknowledgementAlone() {
        let e = Executor(mode: .background)
        e.resolveOpen = { _ in .app(path: "/not-installed/Fixture.app") }
        e.performOpen = { _, _ in nil }
        let result = e.execute(.open(target: "Fixture"), mapping: nil)
        #expect(!result.ok && result.error == "open_unconfirmed")
        #expect(e.lastPID == nil)
    }

    @Test func stoppedCommandsDoNotLaunchAgain() {
        let e = Executor(mode: .background)
        var calls = 0
        e.performOpen = { _, _ in calls += 1; return "open_failed" }
        e.commandIsCurrent = { false }
        let failure = e.openWithRetry(.app(path: "/not-installed/Fixture.app"), false)
        #expect(calls == 1 && failure == "interrupted")
    }

    @Test func classifyWorkspaceErrors() {
        let dropped = NSError(domain: NSCocoaErrorDomain, code: CocoaError.Code.xpcConnectionInterrupted.rawValue)
        let denied = NSError(domain: NSCocoaErrorDomain, code: NSUserCancelledError)
        let wrapped = NSError(domain: NSOSStatusErrorDomain, code: -1, userInfo: [NSUnderlyingErrorKey: denied])
        #expect(Executor.appLaunchFailure(dropped) == "open_failed")
        #expect(Executor.appLaunchFailure(wrapped) == "open_denied")
        #expect(Executor.appLaunchFailure(NSError(domain: NSPOSIXErrorDomain, code: Int(ENOENT))) == "open_not_found")
    }

    @Test func noRetryForSuccessTimeoutRefusalOrNonAppOpen() {
        let e = Executor(mode: .background)
        e.visibleForegroundPID = { _ in 1234 }
        e.chromePath = { "/Applications/Chrome.app" }
        let app = OpenTarget.app(path: "/not-installed/Fixture.app")
        for (target, error) in [(app, nil), (app, "open_timeout"), (app, "open_denied"),
                                (.folder(path: "/tmp"), "open_failed")] as [(OpenTarget, String?)] {
            var calls = 0
            e.resolveOpen = { _ in target }
            e.performOpen = { _, _ in calls += 1; return error }
            let result = e.execute(.open(target: "Fixture"), mapping: nil)
            #expect(calls == 1)
            #expect(result.error == error)
        }
        var urls = 0
        e.performOpen = { _, _ in urls += 1; return "open_failed" }
        let result = e.execute(.open(target: "https://example.org/"), mapping: nil, navigate: true)
        #expect(!result.ok && urls == 1)
    }
}
