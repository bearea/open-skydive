import AppKit
import Carbon
import CoreAudio
import OpenSkydiveCore

/// A marked string is only a preview. Both release and a committed string are
/// required, in either order. Invalidating a session also discards late inserts.
struct NativeCommit {
    private(set) var released = false
    private var done = false
    private var final = ""

    mutating func commit(_ text: String) -> String? {
        guard !done else { return nil }
        final = text.trimmingCharacters(in: .whitespacesAndNewlines)
        return take()
    }

    mutating func release() -> String? {
        released = true
        return take()
    }

    mutating func cancel() { done = true }

    private mutating func take() -> String? {
        guard !done, released, !final.isEmpty else { return nil }
        done = true
        return final
    }
}

/// One short-lived input client per command. Ordinary Option input never
/// passes through this object. Do not read the pasteboard or other apps.
final class NativeDoubao {
    private final class Receiver: NSTextView {
        var changed: ((String, Bool) -> Void)?
        var interrupted: (() -> Void)?

        override func setMarkedText(_ value: Any, selectedRange: NSRange, replacementRange: NSRange) {
            super.setMarkedText(value, selectedRange: selectedRange, replacementRange: replacementRange)
            changed?(string, false)
        }

        override func insertText(_ value: Any, replacementRange: NSRange) {
            super.insertText(value, replacementRange: replacementRange)
            changed?(string, !hasMarkedText())
        }

        override func keyDown(with event: NSEvent) {
            interrupted?()
        }
    }

    static let bundleID = "com.bytedance.inputmethod.doubaoime"
    static var isSelected: Bool {
        guard let input = TISCopyCurrentKeyboardInputSource()?.takeRetainedValue(),
              let ptr = TISGetInputSourceProperty(input, kTISPropertyInputSourceID) else { return false }
        let id = Unmanaged<CFString>.fromOpaque(ptr).takeUnretainedValue() as String
        return id == bundleID || id.hasPrefix(bundleID + ".")
    }

    private weak var panel: NSPanel?
    private let receiver = Receiver(frame: NSRect(x: 18, y: 12, width: 216, height: 22))
    private var gate = NativeCommit()
    private var timer: Timer?
    private var optionHeld = false
    private var completion: ((String?, String?) -> Void)?
    private var deadline = 0.0

    private var focused: Bool {
        panel?.isKeyWindow == true && panel?.firstResponder === receiver
    }

    // Avoid starting a new shortcut in the middle of a user's own dictation.
    private static func recording(_ pid: pid_t) -> Bool {
        guard #available(macOS 14.2, *) else { return false }
        var address = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyTranslatePIDToProcessObject,
            mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
        var process: UInt32 = 0, size: UInt32 = 4, p = pid, active: UInt32 = 0
        guard AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &address, 4, &p,
                                         &size, &process) == noErr, process != 0 else { return false }
        address.mSelector = kAudioProcessPropertyIsRunningInput
        return AudioObjectGetPropertyData(process, &address, 0, nil, &size, &active) == noErr && active != 0
    }

    func start(in panel: NSPanel, preview: @escaping (String) -> Void,
               completion: @escaping (String?, String?) -> Void) {
        self.completion = completion
        guard Self.isSelected, let ime = NSRunningApplication.runningApplications(withBundleIdentifier: Self.bundleID).first
        else { finish(nil, "请先切换到豆包输入法"); return }
        guard CGPreflightPostEventAccess() else { finish(nil, "请允许 Local Skydive 使用辅助功能"); return }
        guard !CGEventSource.flagsState(.combinedSessionState).contains(.maskAlternate),
              !Self.recording(ime.processIdentifier) else { finish(nil, "豆包正在使用，请稍后重试"); return }

        self.panel = panel
        receiver.isRichText = false
        receiver.drawsBackground = false
        receiver.textColor = .clear
        receiver.insertionPointColor = .clear
        receiver.font = .systemFont(ofSize: 15)
        receiver.isAutomaticTextReplacementEnabled = false
        receiver.isAutomaticSpellingCorrectionEnabled = false
        panel.contentView?.addSubview(receiver, positioned: .below, relativeTo: nil)
        let host = NSWorkspace.shared.frontmostApplication?.processIdentifier
        panel.makeKeyAndOrderFront(nil)
        panel.makeFirstResponder(receiver)

        receiver.interrupted = { [weak self] in self?.cancel() }
        receiver.changed = { [weak self] text, committed in
            guard let self, self.focused, self.completion != nil, self.optionHeld || self.gate.released else { return }
            preview(text)
            if committed, let result = self.gate.commit(text) { self.submit(result) }
        }
        // Ordering a nonactivating panel can finish on a later AppKit turn.
        // Never send Option until the input client actually owns focus.
        let start = ProcessInfo.processInfo.systemUptime
        deadline = start + 119
        let watch = Timer(timeInterval: 0.04, repeats: true) { [weak self] _ in
            guard let self, self.completion != nil else { return }
            let now = ProcessInfo.processInfo.systemUptime
            if !panel.isVisible || !Self.isSelected {
                self.finish(nil, "输入焦点已切换，已取消")
            } else if !self.optionHeld && !self.gate.released {
                guard now - start < 0.32, NSWorkspace.shared.frontmostApplication?.processIdentifier == host else {
                    self.finish(nil, "无法聚焦语音输入框")
                    return
                }
                guard self.focused else {
                    panel.makeKeyAndOrderFront(nil)
                    panel.makeFirstResponder(self.receiver)
                    return
                }
                guard !Self.recording(ime.processIdentifier),
                      !CGEventSource.flagsState(.combinedSessionState).contains(.maskAlternate) else {
                    self.finish(nil, "豆包正在使用，请稍后重试")
                    return
                }
                self.optionHeld = self.postOption(true)
                if !self.optionHeld { self.finish(nil, "无法启动豆包输入法") }
            } else if !self.focused {
                self.finish(nil, "输入焦点已切换，已取消")
            } else if now >= self.deadline {
                self.finish(nil, self.gate.released ? "没听清，请再说一次" : "录音已超时")
            }
        }
        timer = watch
        RunLoop.main.add(watch, forMode: .common)
    }

    private func postOption(_ down: Bool) -> Bool {
        guard let event = CGEvent(keyboardEventSource: nil, virtualKey: 58, keyDown: down) else { return false }
        event.type = .flagsChanged
        event.flags = down ? [.maskAlternate] : []
        event.setIntegerValueField(.eventSourceUserData, value: OpenSkydive.eventTag)
        event.post(tap: .cghidEventTap)
        return true
    }

    private func releaseOption() {
        if optionHeld { _ = postOption(false); optionHeld = false }
    }

    func release() {
        guard completion != nil, !gate.released else { return }
        guard optionHeld else { finish(nil, "录音太短，请再说一次"); return }
        releaseOption()
        deadline = ProcessInfo.processInfo.systemUptime + 4
        if let text = gate.release() { submit(text) }
    }

    private func submit(_ text: String) {
        // Never dismantle the input client inside an IMK callback.
        DispatchQueue.main.async { [weak self] in
            guard let self, self.focused, Self.isSelected else { return }
            self.finish(text, nil)
        }
    }

    func cancel() { finish(nil, nil) }

    private func finish(_ text: String?, _ notice: String?) {
        guard let completion else { return }
        self.completion = nil
        gate.cancel()
        timer?.invalidate()
        timer = nil
        receiver.changed = nil
        receiver.interrupted = nil
        releaseOption()
        if panel?.firstResponder === receiver {
            panel?.makeFirstResponder(nil)
            panel?.resignKey()
        }
        receiver.removeFromSuperview()
        completion(text, notice)
    }
}
