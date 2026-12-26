/// Wire arguments for the default output only. The sign distinguishes a
/// relative change in percentage points from a fixed value.
public enum OutputLevel: Equatable, Sendable {
    case read, mute(Bool), set(Int), change(Int)

    public init?(_ argument: String) {
        switch argument {
        case "get": self = .read
        case "mute": self = .mute(true)
        case "unmute": self = .mute(false)
        default:
            guard let value = Int(argument), (-100...100).contains(value) else { return nil }
            if argument.hasPrefix("+") || argument.hasPrefix("-") {
                guard value != 0, argument == (value > 0 ? "+" : "") + String(value) else { return nil }
                self = .change(value)
            } else {
                guard argument == String(value) else { return nil }
                self = .set(value)
            }
        }
    }
}
