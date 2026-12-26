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
