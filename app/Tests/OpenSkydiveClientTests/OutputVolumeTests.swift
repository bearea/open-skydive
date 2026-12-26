import Testing
@testable import OpenSkydiveClient
import OpenSkydiveCore

@Suite struct OutputVolumeTests {
    final class Fake: VolumeDevice {
        var level: Int? = 25
        var muted: Bool? = false
        var writable = true
        func write(level: Int) -> Bool { if writable { self.level = level }; return writable }
        func write(muted: Bool) -> Bool { if writable { self.muted = muted }; return writable }
    }

    @Test func volumeSequenceChangesOnlyTheFakeDevice() {
        let output = Fake()
        let executor = Executor(mode: .background)
        executor.outputDevice = { output }
        for (arg, expected) in [("+6", "31%"), ("-6", "25%"), ("30", "30%"), ("mute", "30% · 已静音"),
                                ("-5", "25% · 已静音"), ("unmute", "25%"), ("+100", "100%"), ("-100", "0%"), ("get", "0%")] {
            let command = CommandParser.parse("app \"volume \(arg)\"")?.command
            #expect(command == .app(action: "volume", target: arg))
            guard let command else { return }
            let result = executor.execute(command, mapping: nil)
            #expect(result.ok)
            #expect(result.observed["outputLevel"] == "系统音量 \(expected)")
        }
        #expect(executor.postedCount == 0)
        output.writable = false
        #expect(executor.controlVolume("30").error == "volume_unavailable")
        output.level = nil
        #expect(!executor.controlVolume("+6").ok)
    }

    @Test func noDeviceOpenedForSimulationOrInvalidInputs() {
        let executor = Executor(mode: .dryRun)
        executor.outputDevice = { Issue.record("unexpected device access"); return nil }
        #expect(executor.controlVolume("30").via == "dry-run")
        executor.mode = .guide
        #expect(!executor.controlVolume("30").ok)
        executor.mode = .background
        for arg in ["101", "-101", "+0", "01", "mute now", "30.4", ""] {
            #expect(CommandParser.parse("app \"volume \(arg)\"")?.command == nil)
            #expect(!executor.controlVolume(arg).ok)
        }
        executor.targetApp = "Safari"
        #expect(!executor.controlVolume("mute").ok)
    }

    @Test func readOnlySystemOutput() {
        guard let output = DefaultOutput() else { return }
        if let value = output.level { #expect((0...100).contains(value)) }
    }
}
