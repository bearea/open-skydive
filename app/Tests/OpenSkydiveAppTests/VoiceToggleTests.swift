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
