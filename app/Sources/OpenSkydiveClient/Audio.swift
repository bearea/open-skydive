import AudioToolbox
import AVFoundation
import Combine
import Foundation

/// Converts any PCM buffer to 24 kHz mono 16-bit little-endian samples.
public final class PCMConverter {
    public static let outputFormat = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 24_000, channels: 1, interleaved: true)!
    let converter: AVAudioConverter

    public init?(from input: AVAudioFormat) {
        guard let c = AVAudioConverter(from: input, to: Self.outputFormat) else { return nil }
        converter = c
    }

    public func convert(_ buffer: AVAudioPCMBuffer) -> [Int16] {
        let ratio = Self.outputFormat.sampleRate / buffer.format.sampleRate
        let capacity = AVAudioFrameCount(Double(buffer.frameLength) * ratio + 32)
        guard let out = AVAudioPCMBuffer(pcmFormat: Self.outputFormat, frameCapacity: capacity) else { return [] }
        var fed = false
        var err: NSError?
        converter.convert(to: out, error: &err) { _, status in
            if fed {
                status.pointee = .noDataNow
                return nil
            }
            fed = true
            status.pointee = .haveData
            return buffer
        }
        guard err == nil, let p = out.int16ChannelData else { return [] }
        return Array(UnsafeBufferPointer(start: p[0], count: Int(out.frameLength)))
    }
}

/// Collects samples and emits fixed-size chunks (default 40 ms at 24 kHz).
public struct PCMChunker {
    public let samplesPerChunk: Int
    var pending: [Int16] = []

    public init(chunkMs: Int = 40, sampleRate: Int = 24_000) {
        precondition((20...40).contains(chunkMs), "chunks are 20-40 ms")
        samplesPerChunk = sampleRate * chunkMs / 1000
    }

    /// Little-endian PCM16 chunks ready to send.
    public mutating func push(_ samples: [Int16]) -> [Data] {
        pending += samples
        var out: [Data] = []
        while pending.count >= samplesPerChunk {
            let chunk = pending.prefix(samplesPerChunk)
            pending.removeFirst(samplesPerChunk)
            out.append(Self.littleEndian(Array(chunk)))
        }
        return out
    }

    public mutating func flush() -> Data? {
        guard !pending.isEmpty else { return nil }
        defer { pending.removeAll() }
        return Self.littleEndian(pending)
    }

    public static func littleEndian(_ s: [Int16]) -> Data {
        var d = Data(capacity: s.count * 2)
        for v in s {
            let u = UInt16(bitPattern: v)
            d.append(UInt8(u & 0xFF))
            d.append(UInt8(u >> 8))
        }
        return d
    }
}

/// RMS level in 0...1 (dBFS -50...0 mapped linearly), drives the listening rings.
public enum AudioLevel {
    public static func rms(_ s: [Int16]) -> Double {
        guard !s.isEmpty else { return 0 }
        var sum = 0.0
        for v in s { let f = Double(v) / 32768; sum += f * f }
        return (sum / Double(s.count)).squareRoot()
    }

    public static func level(_ s: [Int16]) -> Double {
        let r = rms(s)
        guard r > 0 else { return 0 }
        let db = 20 * log10(r)
        return min(1, max(0, (db + 50) / 50))
    }
}

/// Request access without opening an audio stream.
@MainActor
public final class MicrophonePermission: ObservableObject {
    @Published public private(set) var status: AVAuthorizationStatus
    @Published public private(set) var requesting = false
    private let readStatus: () -> AVAuthorizationStatus
    private let request: () async -> Bool

    public convenience init() {
        self.init(readStatus: { MicStreamer.permission },
                  request: { await AVCaptureDevice.requestAccess(for: .audio) })
    }

    init(readStatus: @escaping () -> AVAuthorizationStatus, request: @escaping () async -> Bool) {
        self.readStatus = readStatus
        self.request = request
        status = readStatus()
    }

    public func refresh() {
        let current = readStatus()
        if current != status { status = current }
    }

    public func resolve(openSettings: () -> Void) async {
        guard !requesting else { return }
        refresh()
        guard status == .notDetermined else {
            openSettings()
            return
        }
        requesting = true
        defer { requesting = false }
        _ = await request()
        refresh()
    }
}

/// Native samples, never converted for transmission. The endpoint detector
/// reads a separate low-rate envelope and never modifies the input.
public struct MicrophoneChunk {
    public let data: Data
    public let rate: Int
    public let width: Int
    public let native: Bool

    public init(standard data: Data) {
        self.data = data; rate = 24000; width = 2; native = false
    }

    init(data: Data, rate: Int, width: Int) {
        self.data = data; self.rate = rate; self.width = width; native = true
    }

    var packet: Data {
        Data([UInt8(rate >> 8), UInt8(rate & 255), UInt8(width)]) + data
    }

    public var duration: Double { Double(data.count) / Double(rate * width) }

    public func forEachSample(_ body: (Double) -> Void) {
        data.withUnsafeBytes { bytes in
            if width == 4 {
                for sample in bytes.bindMemory(to: Float.self) { body(Double(sample)) }
            } else {
                for sample in bytes.bindMemory(to: Int16.self) { body(Double(sample) / 32768) }
            }
        }
    }
}

/// Microphone -> 40 ms chunks. Starting it opens the mic (and may
/// prompt for permission); nothing starts it until the user holds the talk key.
public final class MicStreamer: NSObject, AVCaptureAudioDataOutputSampleBufferDelegate {
    private let samples = DispatchQueue(label: "LocalSkydive.mic.samples")
    private var capture: AVCaptureSession?
    private var output: AVCaptureAudioDataOutput?
    private var received = false
    var converter: PCMConverter?
    var chunker = PCMChunker()
    public var onChunk: ((Data) -> Void)?
    public var onNativeChunk: ((MicrophoneChunk?) -> Void)?
    private var nativePending = Data()
    private var nativeRate = 0, nativeWidth = 0
    private var invalidNative = false
    public var onLevel: ((Double) -> Void)?
    public private(set) var running = false
    /// The input attached to the running session, including any default-device fallback.
    public private(set) var activeInputName: String?
    /// Core Audio device to open; nil = the system default input.
    public var deviceID: UInt32?

    public override init() { super.init() }

    public static var permission: AVAuthorizationStatus { AVCaptureDevice.authorizationStatus(for: .audio) }

    public func start() throws {
        guard !running else { return }
        // Capture only the input device. AVAudioEngine also negotiates the
        // default output, which can disappear as Bluetooth changes profiles.
        let selected = deviceID.flatMap { CoreAudioInputs.string($0, kAudioDevicePropertyDeviceUID) }
        guard let device = selected.flatMap({ AVCaptureDevice(uniqueID: $0) }) ?? AVCaptureDevice.default(for: .audio)
        else { throw MicError.noDevice }
        let input = try AVCaptureDeviceInput(device: device)
        let capture = AVCaptureSession()
        let output = AVCaptureAudioDataOutput()
        guard capture.canAddInput(input) else { throw MicError.unavailable }
        capture.addInput(input)
        guard capture.canAddOutput(output) else { throw MicError.unavailable }
        capture.addOutput(output)
        converter = nil
        chunker = PCMChunker()
        nativePending.removeAll()
        nativeRate = 0
        invalidNative = false
        received = false
        output.setSampleBufferDelegate(self, queue: samples)
        capture.startRunning()
        guard capture.isRunning else {
            output.setSampleBufferDelegate(nil, queue: nil)
            throw MicError.unavailable
        }
        self.output = output
        self.capture = capture
        activeInputName = input.device.localizedName
        running = true
    }

    private enum MicError: Error { case noDevice, unavailable }

    public func stop() {
        guard let capture else { return }
        capture.stopRunning()
        output?.setSampleBufferDelegate(nil, queue: nil)
        samples.sync {} // drain the last conversion before flushing the tail
        self.output = nil
        self.capture = nil
        activeInputName = nil
        running = false
        if !nativePending.isEmpty && !invalidNative {
            onNativeChunk?(MicrophoneChunk(data: nativePending, rate: nativeRate, width: nativeWidth))
            nativePending.removeAll()
        }
        if let tail = chunker.flush() { onChunk?(tail) }
        if !received { NSLog("Local Skydive: microphone stopped without PCM") }
    }

    public func captureOutput(_ output: AVCaptureOutput, didOutput sampleBuffer: CMSampleBuffer,
                              from connection: AVCaptureConnection) {
        guard let buffer = Self.pcm(sampleBuffer) else { return }
        if !received {
            received = true
            NSLog("Local Skydive: microphone delivering PCM at %.0f Hz", buffer.format.sampleRate)
        }
        handle(buffer)
    }

    static func pcm(_ sample: CMSampleBuffer) -> AVAudioPCMBuffer? {
        guard sample.isValid, sample.dataReadiness == .ready, sample.numSamples > 0,
              let description = sample.formatDescription,
              description.mediaSubType == .linearPCM else { return nil }
        let format = AVAudioFormat(cmAudioFormatDescription: description)
        guard let pcm = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(sample.numSamples))
        else { return nil }
        pcm.frameLength = pcm.frameCapacity
        guard CMSampleBufferCopyPCMDataIntoAudioBufferList(sample, at: 0, frameCount: Int32(sample.numSamples),
                                                            into: pcm.mutableAudioBufferList) == noErr else { return nil }
        return pcm
    }

    private func deliverNative(_ buf: AVAudioPCMBuffer, to send: (MicrophoneChunk?) -> Void) {
        guard !invalidNative else { return }
        let rate = Int(buf.format.sampleRate)
        let width = buf.format.commonFormat == .pcmFormatFloat32 ? 4 : 2
        guard [8000,12000,16000,24000,48000].contains(rate), buf.format.channelCount == 1,
              buf.format.commonFormat == .pcmFormatInt16 || buf.format.commonFormat == .pcmFormatFloat32,
              nativeRate == 0 || (nativeRate == rate && nativeWidth == width),
              let ptr = buf.audioBufferList.pointee.mBuffers.mData else {
            invalidNative = true
            send(nil)
            return
        }
        nativeRate = rate
        nativeWidth = width
        nativePending.append(ptr.assumingMemoryBound(to: UInt8.self), count: Int(buf.frameLength) * width)
        let size = rate / 25 * width
        while nativePending.count >= size {
            let chunk = MicrophoneChunk(data: Data(nativePending.prefix(size)), rate: rate, width: width)
            nativePending.removeFirst(size)
            var power = 0.0
            chunk.forEachSample { power += $0 * $0 }
            onLevel?(min(1, max(0, 1 + log10(max(1e-10, power / Double(rate / 25))) / 5)))
            send(chunk)
        }
    }

    /// Public so tests can feed generated buffers without a microphone.
    public func handle(_ buf: AVAudioPCMBuffer) {
        if let send = onNativeChunk { deliverNative(buf, to: send); return }
        if buf.format.commonFormat == .pcmFormatInt16, buf.format.sampleRate == 24000,
           buf.format.channelCount == 1, let channel = buf.int16ChannelData?[0] {
            converter = nil
            deliver(Array(UnsafeBufferPointer(start: channel, count: Int(buf.frameLength))))
            return
        }
        if converter?.converter.inputFormat != buf.format {
            converter = PCMConverter(from: buf.format)
        }
        guard let samples = converter?.convert(buf), !samples.isEmpty else { return }
        deliver(samples)
    }

    private func deliver(_ samples: [Int16]) {
        onLevel?(AudioLevel.level(samples))
        for c in chunker.push(samples) { onChunk?(c) }
    }
}
