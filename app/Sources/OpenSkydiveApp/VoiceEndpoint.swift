import Foundation

/// One 40 ms observation per 24 kHz PCM chunk. A pause ends an utterance,
/// not the user's continuous microphone session.
struct VoiceEndpoint {
    enum Event { case idle, begin, append, finish }
    private var floor = 0.001
    private var peak = 0.0
    private var onset = 0
    private var frames = 0
    private var tail = [Double]()
    private var quiet = 0
    private var transient = false
    var speaking: Bool { frames > 0 }

    // Look for repeated pitch periods in the speech band. A sustained low
    // rumble, broadband hiss or one keyboard impulse shouldn't hold the mic.
    mutating func feedPCM(_ chunk: Data) -> Event {
        var signal = [Double]()
        signal.reserveCapacity(chunk.count / 6)
        var low = 0.0, low2 = 0.0, energy = 0.0, crossings = 0
        chunk.withUnsafeBytes { bytes in
            let pcm = bytes.bindMemory(to: Int16.self)
            for i in stride(from: 0, to: pcm.count - 2, by: 3) {
                let sample = (Double(pcm[i]) + Double(pcm[i+1]) + Double(pcm[i+2])) / 98304
                low += 0.14 * (sample - low)
                low2 += 0.14 * (sample - low - low2)
                let x = sample - low - low2
                if let previous = signal.last, (x > 0) != (previous > 0) { crossings += 1 }
                signal.append(x)
                energy += x * x
            }
        }
        let rms = sqrt(energy / Double(max(1, signal.count)))
        var voiced = false
        if rms >= 0.0007, signal.count > 200, crossings >= 10 {
            for lag in stride(from: 18, through: 105, by: 2) {
                var dot = 0.0, power = 0.0
                for i in lag..<signal.count {
                    let a = signal[i], b = signal[i-lag]
                    dot += a * b
                    power += a * a + b * b
                }
                if 2 * dot > 0.34 * power { voiced = true; break }
            }
        }
        return feed(rms, voiced: voiced)
    }

    mutating func feed(_ rms: Double, voiced: Bool = true) -> Event {
        if !speaking {
            if !voiced || rms < max(0.0008, floor * 1.65) {
                // Limit contamination by a single loud click.
                floor += (min(rms, max(0.003, floor * 3)) - floor) * 0.18
                onset = 0
                return .idle
            }
            onset += 1
            guard onset >= 2 else { return .idle }
            frames = 1
            peak = rms
            return .begin
        }

        frames += 1
        peak = max(rms, peak * 0.99)
        tail.append(rms)
        if tail.count > 30 { tail.removeFirst() }
        let threshold = max(0.0007, floor * 1.3, min(0.025, peak * 0.30))
        if !voiced || rms < threshold {
            quiet += 1
            transient = false
        } else if quiet > 0 && !transient {
            transient = true
        } else {
            quiet = 0
            transient = false
        }
        let steady = tail.count == 30 && tail.max()! < tail.min()! * 1.35
        guard (quiet >= 10 && !transient) || steady || frames >= 250 else { return .append }
        let baseline = quiet >= 10 || steady ? tail.suffix(10).sorted()[4] : floor
        self = VoiceEndpoint()
        floor = baseline
        return .finish
    }
}
