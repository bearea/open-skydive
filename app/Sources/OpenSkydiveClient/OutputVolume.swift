import AudioToolbox
import CoreAudio
import Foundation
import OpenSkydiveCore

protocol VolumeDevice {
    var level: Int? { get }
    var muted: Bool? { get }
    func write(level: Int) -> Bool
    func write(muted: Bool) -> Bool
}

/// Snapshot the current default output for one command. Never touch an input
/// device or fall back to a different speaker halfway through an adjustment.
struct DefaultOutput: VolumeDevice {
    private let device: AudioDeviceID
    private let volume = kAudioHardwareServiceDeviceProperty_VirtualMainVolume

    init?() {
        var address = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDefaultOutputDevice,
            mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
        var id = AudioDeviceID(0), size = UInt32(MemoryLayout<AudioDeviceID>.size)
        guard AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &address,
                                         0, nil, &size, &id) == noErr, id != kAudioObjectUnknown else { return nil }
        device = id
    }

    private func address(_ selector: AudioObjectPropertySelector) -> AudioObjectPropertyAddress {
        AudioObjectPropertyAddress(mSelector: selector, mScope: kAudioDevicePropertyScopeOutput,
                                   mElement: kAudioObjectPropertyElementMain)
    }

    // Mute is UInt32 and the virtual main level is Float32.
    private func read(_ selector: AudioObjectPropertySelector) -> UInt32? {
        var property = address(selector), size: UInt32 = 4, value: UInt32 = 0
        guard AudioObjectGetPropertyData(device, &property, 0, nil, &size, &value) == noErr, size == 4 else { return nil }
        return value
    }

    private func set(_ selector: AudioObjectPropertySelector, bits: UInt32) -> Bool {
        var property = address(selector), writable = DarwinBoolean(false), value = bits
        guard AudioObjectIsPropertySettable(device, &property, &writable) == noErr, writable.boolValue else { return false }
        return AudioObjectSetPropertyData(device, &property, 0, nil, 4, &value) == noErr
    }

    var level: Int? {
        guard let bits = read(volume) else { return nil }
        let scalar = Float32(bitPattern: bits)
        guard (0...1).contains(scalar) else { return nil }
        return Int((scalar * 100).rounded())
    }
    var muted: Bool? { read(kAudioDevicePropertyMute).map { $0 != 0 } }
    func write(level: Int) -> Bool { set(volume, bits: (Float32(level) / 100).bitPattern) }
    func write(muted: Bool) -> Bool { set(kAudioDevicePropertyMute, bits: muted ? 1 : 0) }
}

extension Executor {
    func controlVolume(_ argument: String) -> ExecOutcome {
        guard targetApp == nil, mode != .guide, let request = OutputLevel(argument) else {
            return ExecOutcome(ok: false, error: "off_target_app", via: "none")
        }
        if mode == .dryRun { return ExecOutcome(ok: true, via: "dry-run") }
        guard let device = outputDevice() else { return ExecOutcome(ok: false, error: "volume_unavailable", via: "none") }
        return Self.adjust(request, device: device)
    }

    static func adjust(_ request: OutputLevel, device: VolumeDevice) -> ExecOutcome {
        let unavailable = ExecOutcome(ok: false, error: "volume_unavailable", via: "none")
        let unconfirmed = ExecOutcome(ok: false, error: "volume_unconfirmed", via: "coreaudio")
        let initialMute = device.muted
        var expectedLevel: Int?
        var expectedMute: Bool?
        switch request {
        case .read: break
        case .mute(let muted):
            guard initialMute != nil else { return unavailable }
            expectedMute = muted
        case .set(let value):
            expectedLevel = value
            if value > 0 && initialMute == true { expectedMute = false }
        case .change(let delta):
            guard let level = device.level else { return unavailable }
            expectedLevel = min(100, max(0, level + delta))
            if delta > 0 && initialMute == true { expectedMute = false }
        }
        if let level = expectedLevel, device.level != level {
            guard device.write(level: level) else { return unavailable }
        }
        if let mute = expectedMute, device.muted != mute {
            guard device.write(muted: mute) else { return unavailable }
        }
        // Read back the actual level, allowing devices that round to integral steps.
        let actual = device.level, mute = device.muted
        if let expectedLevel {
            guard let actual, abs(actual - expectedLevel) <= 1 else { return unconfirmed }
        }
        if let expectedMute, mute != expectedMute { return unconfirmed }
        guard actual != nil || (expectedMute != nil && mute != nil) else { return unavailable }
        let message = actual.map { "系统音量 \($0)%" + (mute == true ? " · 已静音" : "") }
            ?? (mute == true ? "系统已静音" : "已取消静音")
        return ExecOutcome(ok: true, via: "coreaudio", observed: ["outputLevel": message])
    }
}
