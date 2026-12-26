import AppKit
import Testing
@testable import OpenSkydiveApp

// Opt in on a Mac with a desktop. This test briefly takes keyboard focus.
@Test(.enabled(if: ProcessInfo.processInfo.environment["TEST_MENU_PANEL"] == "1"))
@MainActor func commandPanelReturnsToVisibleFrame() throws {
    _ = NSApplication.shared
    let delegate = AppDelegate()
    delegate.showCommandPanel()
    let panel = try #require(delegate.commandPanel)
    defer { panel.orderOut(nil) }
    let screen = try #require(panel.screen)
    let area = screen.visibleFrame
    print("visible", area, "panel", panel.frame)
    #expect(panel.isVisible)
    #expect(area.contains(panel.frame))
    #expect(panel.frame.size == NSSize(width: min(460, area.width - 20), height: min(580, area.height - 20)))
    panel.orderOut(nil)
    panel.setFrameOrigin(NSPoint(x: area.minX, y: area.maxY - 50))
    delegate.openCommandBox()
    #expect(panel.isVisible)
    #expect(area.contains(panel.frame))
}
