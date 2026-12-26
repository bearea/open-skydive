import Foundation
import Testing
@testable import OpenSkydiveApp

@Test func heldSpaceTogglesOnlyOnceAndNextPressStops() {
    var key = HotkeyLatch()
    var states = [Bool]()
    var listening = false
    for down in [true, true, true, false, false, true, true, false] {
        if key.accept(down: down) && down { listening.toggle() }
        states.append(listening)
    }
    #expect(states == [true, true, true, true, true, false, false, false])
}

@Test func utteranceEndsAboveOldSilenceThreshold() {
    var gate = VoiceEndpoint()
    for _ in 0..<30 { _ = gate.feed(0.04) }
    let pause = (0..<25).map { _ in gate.feed(0.006) }
    #expect(pause.filter { $0 == .finish }.count == 1)
    #expect(!gate.speaking)
}

@Test func shortPauseDoesNotSplitSpeechAndAnIsolatedClickDoesNotBlockSubmission() {
    var gate = VoiceEndpoint()
    for _ in 0..<20 { _ = gate.feed(0.035) }
    for _ in 0..<9 { #expect(gate.feed(0.001) != .finish) }
    for _ in 0..<12 { #expect(gate.feed(0.03) != .finish) }
    let tail = (0..<23).map { gate.feed($0 == 9 ? 0.03 : 0.003) }
    #expect(tail.filter { $0 == .finish }.count == 1)
}

@Test func quietHeadsetAndContinuousNoise() {
    var gate = VoiceEndpoint()
    for _ in 0..<25 { #expect(gate.feed(0.0006) == .idle) }
    #expect((0..<12).map { _ in gate.feed(0.004) }.contains(.begin))
    #expect((0..<16).map { _ in gate.feed(0.0006) }.contains(.finish))
    gate = VoiceEndpoint()
    let noise = (0..<100).map { _ in gate.feed(0.011) }
    #expect(noise.filter { $0 == .begin }.count <= 1)
    #expect(!gate.speaking)
    #expect((0..<15).map { _ in gate.feed(0.06) }.contains(.begin))
    #expect((0..<18).map { _ in gate.feed(0.011) }.contains(.finish))
}

@Test func endpointSeparatesQuietSpeechFromFanAndBroadbandNoise() {
    var detector = VoiceEndpoint()
    var seed: UInt32 = 1
    func chunk(_ frame: Int, speech: Bool) -> Data {
        var samples = [Int16]()
        for i in 0..<960 {
            seed = 1664525 &* seed &+ 1013904223
            let t = Double(frame * 960 + i) * 2 * Double.pi / 24000
            let noise = 55 * sin(85 * t) + 20 * (Double(seed) / Double(UInt32.max) - 0.5)
            let voice = 105 * sin(195 * t) + 52 * sin(390 * t)
            samples.append(Int16(noise + (speech ? voice : 0)))
        }
        return samples.withUnsafeBytes { Data($0) }
    }
    for i in 0..<50 { #expect(detector.feedPCM(chunk(i, speech: false)) == .idle) }
    let spoken = (50..<70).map { detector.feedPCM(chunk($0, speech: true)) }
    #expect(spoken.filter { $0 == .begin }.count == 1)
    let end = (70..<85).map { detector.feedPCM(chunk($0, speech: false)) }
    #expect(end.firstIndex(of: .finish) == 9)
    #expect(!detector.speaking)
}

@Test func controlAloneSubmitsOnceAfterHold() {
    var g = ControlGesture()
    #expect(g.change(control: true, alone: true, controlKey: true) == .arm)
    #expect(g.elapsed() == .start)
    #expect(g.elapsed() == .none)
    #expect(g.change(control: true, alone: true, controlKey: true) == .none)
    #expect(g.change(control: false, alone: true, controlKey: true) == .submit)
    #expect(g.change(control: false, alone: true, controlKey: true) == .none)
}

@Test func controlChordsAndShortTapsNeverSubmit() {
    var g = ControlGesture()
    #expect(g.change(control: true, alone: true, controlKey: true) == .arm)
    #expect(g.change(control: false, alone: true, controlKey: true) == .none)
    #expect(g.elapsed() == .none)
    for started in [true, false] {
        #expect(g.change(control: true, alone: true, controlKey: true) == .arm)
        if started { #expect(g.elapsed() == .start) }
        #expect(g.interrupt() == (started ? .cancel : .none))
        #expect(g.change(control: false, alone: true, controlKey: true) == .none)
    }
    #expect(g.change(control: true, alone: false, controlKey: true) == .none)
    #expect(g.change(control: true, alone: true, controlKey: false) == .none)
    #expect(g.elapsed() == .none)
    #expect(g.change(control: false, alone: true, controlKey: true) == .none)
}

// Other SwiftUI tests can occupy the main actor before the timer starts.
@MainActor private func waitForRelease(_ delay: ControlReleaseDelay) async throws {
    let deadline = ContinuousClock.now + .seconds(6)
    while delay.isPending, ContinuousClock.now < deadline {
        try await Task.sleep(for: .milliseconds(20))
    }
}

@MainActor @Test func controlReleaseKeeps200MillisecondsOfAudio() async throws {
    let delay = ControlReleaseDelay()
    let start = ProcessInfo.processInfo.systemUptime
    var elapsed = [Double]()
    delay.schedule { elapsed.append(ProcessInfo.processInfo.systemUptime - start) }
    #expect(delay.isPending)
    #expect(elapsed.isEmpty)
    try await waitForRelease(delay)
    #expect(elapsed.count == 1)
    #expect((elapsed.first ?? 0) >= 0.2)
    #expect(!delay.isPending)
}

@MainActor @Test func controlReleaseCancelsStaleSubmission() async throws {
    let delay = ControlReleaseDelay()
    var submissions = [Int]()
    delay.schedule { submissions.append(1) }
    try await Task.sleep(nanoseconds: 50_000_000)
    delay.cancel()
    #expect(!delay.isPending)
    delay.schedule { submissions.append(2) }
    try await waitForRelease(delay)
    #expect(submissions == [2])
}

@Test func recordingSubtitleKeepsMicrophoneVisibleDuringTranscription() {
    let device = "AirPods"
    #expect(PurpleAssistant.recordingSubtitle(device: device, spoken: false, detail: "正在录音") == "麦克风 · AirPods")
    #expect(PurpleAssistant.recordingSubtitle(device: device, spoken: true, detail: "正在收尾录音…") == "AirPods · 正在收尾录音…")
    #expect(PurpleAssistant.recordingSubtitle(device: nil, spoken: true, detail: "正在转写") == "正在转写")
    #expect(PurpleAssistant.recordingSubtitle(device: nil, spoken: false, detail: "已停止") == nil)
}

@Test func nativeCommitWaitsForBothReleaseAndTextAndNeverRepeats() {
    var early = NativeCommit()
    #expect(early.commit("  打开日历。 ") == nil)
    #expect(early.release() == "打开日历。")
    #expect(early.commit("打开日历。") == nil)
    #expect(early.release() == nil)
    var delayed = NativeCommit()
    #expect(delayed.release() == nil)
    #expect(delayed.commit(" \n ") == nil)
    #expect(delayed.commit("打开音乐") == "打开音乐")
    #expect(delayed.commit("打开音乐") == nil)
}

@Test func nativeCancelDiscardsPendingAndLateCommits() {
    var session = NativeCommit()
    #expect(session.commit("打开浏览器") == nil)
    session.cancel()
    #expect(session.release() == nil)
    #expect(session.commit("打开浏览器") == nil)
}

@Test func nativeTimeoutStartsAtReleaseAndRejectsLateTextEvenBetweenTimerTicks() {
    var timely = NativeCommit()
    #expect(!timely.expired(at: 100))
    #expect(timely.release(now: 100) == nil)
    #expect(timely.commit("停止播放", now: 101.49) == "停止播放")
    var late = NativeCommit()
    #expect(late.release(now: 100) == nil)
    #expect(late.release(now: 101) == nil)
    #expect(late.expired(at: 101.5))
    #expect(late.commit("关闭音乐", now: 101.5) == nil)
}

@Test func nativeTimeoutSeparatesMissingAudioFromMissingText() {
    #expect(NativeDoubao.timeoutNotice(mic: false, text: false).contains("未检测到豆包录音"))
    #expect(NativeDoubao.timeoutNotice(mic: true, text: false).contains("未返回文字"))
    #expect(NativeDoubao.timeoutNotice(mic: true, text: true).contains("未提交最终文字"))
}
