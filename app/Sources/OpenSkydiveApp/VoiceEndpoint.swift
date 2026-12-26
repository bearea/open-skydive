/// One observation per 40 ms PCM chunk. Keep the noise estimate between
/// utterances, but discard it when the user closes or changes the mic.
struct VoiceEndpoint {
    enum Event { case idle, begin, append, finish }
    private var floor = 0.002
    private var peak = 0.0
    private var onset = 0
    private var frames = 0
    private var tail = [Double]()
    var speaking: Bool { frames > 0 }

    mutating func feed(_ rms: Double) -> Event {
        if !speaking {
            if rms < max(0.0025, floor * 2.1) {
                floor += (rms - floor) * 0.12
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
        peak = max(rms, peak * 0.988)
        tail.append(rms)
        if tail.count > 36 { tail.removeFirst() }
        // Permit one transient during a pause. Limit the effect of loud plosives.
        let threshold = max(0.0019, floor * 1.55, min(0.025, peak * 0.32))
        let recent = tail.suffix(14).sorted()
        let paused = recent.count == 14 && recent[12] < threshold && rms < threshold
        // A steady fan already running at mic start can exceed the initial floor.
        let steady = tail.count == 36 && rms < 0.025 && tail.max()! < tail.min()! * 1.35
        guard paused || steady || frames >= 600 else { return .append }
        let baseline = paused || steady ? recent[6] : floor
        self = VoiceEndpoint()
        floor = baseline
        return .finish
    }
}
