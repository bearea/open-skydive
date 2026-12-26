import Foundation
import OpenSkydiveClient
import OpenSkydiveCore
import Testing
@testable import OpenSkydiveApp

@MainActor
private func localState() -> AppState {
    let state = onboardingState()
    state.provider = "Local"
    state.brainURL = "ws://127.0.0.1:1/v1/session"
    state.quietSessions = true
    state.consent = Disclosure.Consent(accepted: Set(state.shownRecipients))
    return state
}

@MainActor @Test func switchingModeReplacesSessionWithoutReplayingPreview() throws {
    let state = localState()
    state.autoStartBrain = false
    state.mode = .dryRun
    #expect(state.status == .off)
    let old = ClientSession(config: SessionConfig())
    state.session = old
    state.status = .connected
    state.pendingText = ["preview only"]
    state.mode = .background
    let next = try #require(state.session)
    defer { next.close() }
    #expect(next !== old)
    #expect(next.config.mode == .background)
    #expect(state.status == .connecting)
    #expect(state.pendingText.isEmpty)
    state.mode = .background
    #expect(state.session === next)
}

@MainActor @Test func voiceWhileConnectingCanBeCancelledWithoutOpeningMic() {
    let state = localState()
    state.status = .connecting
    state.toggleVoice()
    #expect(state.waitingForVoice && !state.listening)
    state.toggleVoice()
    #expect(!state.waitingForVoice)
    state.toggleVoice()
    state.stop()
    #expect(!state.waitingForVoice)
    state.toggleVoice()
    state.connectionFailed("closed")
    #expect(!state.waitingForVoice && !state.listening)
    #expect(state.retryCount == 1)
    state.autoStartBrain = false
}

@MainActor @Test func noAutomaticRetryForRemoteDisabledOrMissingPermission() {
    let state = localState()
    state.connectionFailed("Drive requires Input Monitoring")
    #expect(state.retryCount == 0)
    state.autoStartBrain = false
    state.connectionFailed("closed")
    #expect(state.retryCount == 0)
    state.brainURL = "wss://example.invalid/v1/session"
    state.autoStartBrain = true
    state.connectionFailed("closed")
    #expect(state.retryCount == 0)
}

// Opt in with the path of the project's Python interpreter. No model requests,
// microphone, input tap or screen capture are needed for the handshake.
@Test(.enabled(if: ProcessInfo.processInfo.environment["SKYDIVE_TEST_PYTHON"] != nil))
@MainActor func localBrainReconnectsOnModeChangeAndProcessExit() async throws {
    let state = localState()
    state.brain.install = .init(python: ProcessInfo.processInfo.environment["SKYDIVE_TEST_PYTHON"])
    state.brain.logURL = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    state.brainURL = "ws://127.0.0.1:\(Int.random(in: 49152...65000))/v1/session"
    state.brainKeys = { _ in [:] }
    state.model = "qwen2.5vl:7b"
    state.autoStartBrain = false
    state.consent = Disclosure.Consent(accepted: Set(state.shownRecipients))
    state.voiceLocal = true
    state.consent = Disclosure.Consent(accepted: Set(state.shownRecipients))
    state.mode = .dryRun
    defer {
        state.autoStartBrain = false
        state.session?.close()
        state.brain.stop()
        try? FileManager.default.removeItem(at: state.brain.logURL)
    }
    func waitForConnection(after previous: String?) async throws {
        for _ in 0..<200 {
            if state.status == .connected && state.brainSession != previous { break }
            try await Task.sleep(nanoseconds: 50_000_000)
        }
        try #require(state.status == .connected)
        #expect(state.brainSession != previous)
        #expect(state.session?.config.mode == state.mode)
        #expect(!state.listening)
    }
    state.connect()
    try await waitForConnection(after: nil)
    for mode: InputMode in [.background, .dryRun] {
        let previous = state.brainSession
        state.mode = mode
        try await waitForConnection(after: previous)
    }
    let previous = state.brainSession
    let process = try #require(state.brain.process)
    process.terminate()
    try await waitForConnection(after: previous)
    #expect(state.brain.process !== process)
}

@MainActor @Test func bundledLocalBrainAlwaysUsesTextCommands() {
    let state = localState()
    state.brain.baseEnvironment = ["OPENSKYDIVE_LOCAL_COMMANDS": "1"]
    state.model = "qwen2.5vl:7b"
    state.autoStartBrain = false
    state.consent = Disclosure.Consent(accepted: Set(state.shownRecipients))
    #expect(state.providerSpec == "local-commands:qwen3-0.6b")
    state.connect()
    defer { state.session?.close() }
    #expect(state.session?.config.commandsOnly == true)
    #expect(state.session?.config.captureEnabled == false)
    #expect(state.session?.config.blankFrames == true)
}

@MainActor @Test func doubaoSpeechChoiceIsExplicitAndReversible() {
    let state = localState()
    state.setSpeechModel(BrainLaunch.Voice.doubao)
    #expect(state.brainArguments.contains("doubao:ime"))
    #expect(state.shownRecipients.contains("豆包语音"))
    #expect(!state.voiceStaysLocal)
    state.setSpeechModel(LocalSpeechModel.defaultID)
    #expect(!state.shownRecipients.contains("豆包语音"))
    #expect(state.brainArguments.contains(LocalSpeechModel.defaultID))
}

@MainActor @Test func nativeDoubaoIsSeparateFromReverseAndOfflineSpeech() {
    let state = localState()
    for id in [BrainLaunch.Voice.nativeDoubao, BrainLaunch.Voice.doubao,
               LocalSpeechModel.defaultID, BrainLaunch.Voice.nativeDoubao] {
        state.setSpeechModel(id)
        #expect(state.usesNativeDoubao == (id == BrainLaunch.Voice.nativeDoubao))
        #expect(state.usesDoubao == (id != LocalSpeechModel.defaultID))
        #expect(state.brainArguments.contains(id))
        #expect(state.shownRecipients.contains("豆包语音") == state.usesDoubao)
    }
}
