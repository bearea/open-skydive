import AppKit
import OpenSkydiveCore

/// A modifier has no Carbon hot-key down/up pair. Observe it without
/// consuming Control shortcuts, mouse clicks or accessibility gestures.
struct ControlGesture {
    enum Phase { case idle, arming, recording, blocked }
    enum Action { case arm, start, submit, cancel, none }
    private(set) var phase = Phase.idle

    mutating func change(control: Bool, alone: Bool, controlKey: Bool) -> Action {
        if !control {
            let submit = phase == .recording && alone && controlKey
            let cancel = phase == .recording
            phase = .idle
            return submit ? .submit : (cancel ? .cancel : .none)
        }
        guard alone && controlKey else { return interrupt() }
        guard phase == .idle else { return .none }
        phase = .arming
        return .arm
    }

    mutating func interrupt() -> Action {
        let cancel = phase == .recording
        if phase != .idle { phase = .blocked }
        return cancel ? .cancel : .none
    }

    mutating func elapsed() -> Action {
        guard phase == .arming else { return .none }
        phase = .recording
        return .start
    }
}

final class ControlTalk {
    private var gesture = ControlGesture()
    private var tap: CFMachPort?
    private var timer: Timer?
    private var missing = 0
    private let resume: () -> Bool
    private let begin: () -> Void
    private let finish: (Bool) -> Void
    var registered: Bool { tap != nil }

    init(resume: @escaping () -> Bool, begin: @escaping () -> Void, finish: @escaping (Bool) -> Void) {
        self.resume = resume
        self.begin = begin
        self.finish = finish
        let events: [CGEventType] = [.flagsChanged, .keyDown, .leftMouseDown, .rightMouseDown,
                                     .otherMouseDown, .scrollWheel, .leftMouseDragged, .rightMouseDragged]
        let mask = events.reduce(CGEventMask(0)) { $0 | (CGEventMask(1) << $1.rawValue) }
        let callback: CGEventTapCallBack = { _, type, event, ref in
            if let ref {
                let monitor = Unmanaged<ControlTalk>.fromOpaque(ref).takeUnretainedValue()
                monitor.observe(type, event)
            }
            return Unmanaged.passUnretained(event)
        }
        guard let port = CGEvent.tapCreate(tap: .cgSessionEventTap, place: .headInsertEventTap,
            options: .listenOnly, eventsOfInterest: mask, callback: callback,
            userInfo: Unmanaged.passUnretained(self).toOpaque()) else { return }
        tap = port
        CFRunLoopAddSource(CFRunLoopGetMain(), CFMachPortCreateRunLoopSource(nil, port, 0), .commonModes)
        CGEvent.tapEnable(tap: port, enable: true)
    }

    private func observe(_ type: CGEventType, _ event: CGEvent) {
        if type == .tapDisabledByTimeout || type == .tapDisabledByUserInput {
            reset()
            if let tap { CGEvent.tapEnable(tap: tap, enable: true) }
            return
        }
        guard event.getIntegerValueField(.eventSourceUserData) != OpenSkydive.eventTag else { return }
        if type == .flagsChanged {
            let code = event.getIntegerValueField(.keyboardEventKeycode)
            let alone = event.flags.intersection([.maskShift, .maskCommand, .maskAlternate, .maskSecondaryFn]).isEmpty
            handle(gesture.change(control: event.flags.contains(.maskControl), alone: alone,
                                  controlKey: code == 59 || code == 62))
        } else if gesture.phase != .idle {
            handle(gesture.interrupt())
        }
    }

    private func handle(_ action: ControlGesture.Action) {
        if gesture.phase != .recording && gesture.phase != .arming { timer?.invalidate() }
        switch action {
        case .arm:
            if resume() { _ = gesture.elapsed() }
            // Let normal shortcuts pass before touching the microphone.
            let started = ProcessInfo.processInfo.systemUptime
            missing = 0
            let check = Timer(timeInterval: 0.10, repeats: true) { [weak self] _ in
                guard let self else { return }
                // Never leave a microphone open after a missed key-up or sleep.
                // A normal key-up may be queued just behind this timer.
                let held = CGEventSource.flagsState(.hidSystemState).contains(.maskControl)
                    || CGEventSource.flagsState(.combinedSessionState).contains(.maskControl)
                self.missing = held ? 0 : self.missing + 1
                guard self.missing < 3, ProcessInfo.processInfo.systemUptime - started < 119 else {
                    self.reset()
                    return
                }
                if self.missing == 0 { self.handle(self.gesture.elapsed()) }
            }
            timer = check
            RunLoop.main.add(check, forMode: .common)
        case .start: begin()
        case .submit: finish(true)
        case .cancel: finish(false)
        case .none: break
        }
    }

    func reset() {
        timer?.invalidate()
        if gesture.phase == .recording { finish(false) }
        gesture = ControlGesture()
    }

    deinit {
        timer?.invalidate()
        if let tap { CFMachPortInvalidate(tap) }
    }
}

/// Keep streaming the same utterance briefly after key-up to retain final syllables.
final class ControlReleaseDelay {
    private var pending: Task<Void, Never>?
    var isPending: Bool { pending != nil }

    func cancel() {
        pending?.cancel()
        pending = nil
    }

    func schedule(_ finish: @escaping () -> Void) {
        cancel()
        pending = Task { @MainActor [weak self] in
            do { try await Task.sleep(nanoseconds: 200_000_000) }
            catch { return }
            guard let self, !Task.isCancelled else { return }
            self.pending = nil
            finish()
        }
    }
}
