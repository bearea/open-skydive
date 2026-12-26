import AppKit
import OpenSkydiveClient
import OpenSkydiveCore

final class FloatingPanel: NSPanel {
  override var canBecomeKey: Bool { true }
  override var canBecomeMain: Bool { false }
  override func cancelOperation(_ sender: Any?) { purple.dismissInput() }
}
// AppKit's performDrag can return before the window reaches its destination.
class DragHandle: NSView {
  override var mouseDownCanMoveWindow: Bool { false }
  override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
  override func mouseDown(with event: NSEvent) { purple.beginDrag() }
  override func mouseDragged(with event: NSEvent) { purple.moveDrag() }
  override func mouseUp(with event: NSEvent) { purple.endDrag() }
}
final class DragGlass: NSVisualEffectView {
  override var mouseDownCanMoveWindow: Bool { false }
  override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
  override func mouseDown(with event: NSEvent) { purple.beginDrag() }
  override func mouseDragged(with event: NSEvent) { purple.moveDrag() }
  override func mouseUp(with event: NSEvent) { purple.endDrag() }
}
final class Blossom: DragHandle {
  var level: CGFloat = 0.45
  var pulse: CGFloat = 0
  override func draw(_ dirtyRect: NSRect) {
    let p = NSBezierPath()
    let phase = 1.48 + 0.72 * sin(pulse * 0.65)
    let l = level
    let n = 180
    let cx = bounds.midX
    let cy = bounds.midY
    for i in 0...n {
      let a = CGFloat(i) * 2 * CGFloat.pi / CGFloat(n)
      let wave = cos(6 * a + phase)
      let angle = acos(wave * 0.988) / 6
      let petal = 17.9 * cos(angle) + sqrt(14.5 * 14.5 - pow(17.9 * sin(angle), 2))
      let r = (petal + 0.33 * sin(3 * a + phase)) * (0.98 + 0.043 * l + 0.012 * sin(pulse * 2))
      let q = CGPoint(x: cx + r * cos(a), y: cy + r * sin(a))
      if i == 0 { p.move(to: q) } else { p.line(to: q) }
    }
    p.close()
    func rgb(_ r: CGFloat, _ g: CGFloat, _ b: CGFloat, _ a: CGFloat = 1) -> NSColor {
      NSColor(srgbRed: r, green: g, blue: b, alpha: a)
    }
    NSGraphicsContext.saveGraphicsState()
    p.addClip()
    let tint = 0.62 + 0.38 * l
    NSGradient(colors: [rgb(0.82, 0.73, 1), rgb(0.63, 0.46, 1), rgb(0.38, 0.18, 0.91)])!.draw(
      in: p.bounds, angle: -81)
    rgb(0.72, 0.64, 0.94, 1 - tint).setFill()
    p.fill()
    NSGradient(colors: [rgb(0.59, 0.31, 1, 0), rgb(0.87, 0.80, 1, 0.10), rgb(0.96, 0.93, 1, 0.69)])!
      .draw(
        fromCenter: CGPoint(x: cx + 1, y: cy - 3), radius: 11, toCenter: CGPoint(x: cx, y: cy),
        radius: 32, options: [.drawsAfterEndingLocation])
    NSGraphicsContext.restoreGraphicsState()
    rgb(0.97, 0.95, 1, 0.56).setStroke()
    p.lineWidth = 0.9
    p.stroke()
    let arrow = NSBezierPath()
    arrow.move(to: CGPoint(x: cx - 9, y: cy + 4))
    func line(_ x: CGFloat, _ y: CGFloat) { arrow.line(to: CGPoint(x: cx + x, y: cy + y)) }
    func arc(_ x: CGFloat, _ y: CGFloat, _ a: CGFloat, _ b: CGFloat, _ c: CGFloat, _ d: CGFloat) {
      arrow.curve(
        to: CGPoint(x: cx + x, y: cy + y), controlPoint1: CGPoint(x: cx + a, y: cy + b),
        controlPoint2: CGPoint(x: cx + c, y: cy + d))
    }
    arc(-4, 9, -10, 8, -8, 10)
    line(8, 5)
    arc(8, -3, 13, 4, 13, -2)
    line(4, -4)
    line(2, -9)
    arc(-6, -8, 1, -13, -5, -12)
    arrow.close()
    rgb(0.15, 0.045, 0.37, 0.96).setFill()
    arrow.fill()
  }
}
final class PurpleAssistant: NSObject, NSTextFieldDelegate {
  let panel = FloatingPanel(
    contentRect: NSRect(x: 0, y: 0, width: 296, height: 46),
    styleMask: [.nonactivatingPanel, .borderless], backing: .buffered, defer: false)
  let body = NSView(), glass = DragGlass(), flower = Blossom()
  let field = NSTextField(), label = NSTextField(labelWithString: "")
  let record = NSButton(), halt = NSButton()
  var anchor = CGPoint.zero
  var hidden = false, editing = false, meter: CGFloat = 0
  var words = ""
  let subtitle = NSTextField(labelWithString: "")
  var clock: Timer?
  override init() {
    super.init()
    panel.isOpaque = false
    panel.backgroundColor = .clear
    panel.hasShadow = true
    panel.level = .floating
    panel.isFloatingPanel = true
    panel.hidesOnDeactivate = false
    panel.isMovableByWindowBackground = false
    panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle]
    body.wantsLayer = true
    panel.contentView = body
    panel.isReleasedWhenClosed = false
    do {
      let view = glass
      view.material = .hudWindow
      view.blendingMode = .behindWindow
      view.state = .active
      view.wantsLayer = true
      view.layer?.masksToBounds = true
      view.layer?.borderWidth = 0.8
      body.addSubview(view)
    }
    body.addSubview(flower)
    field.isBezeled = false
    field.drawsBackground = false
    field.focusRingType = .none
    field.font = .systemFont(ofSize: 15, weight: .medium)
    field.placeholderString = "Local Skydive"
    field.usesSingleLineMode = true
    field.cell?.isScrollable = true
    field.target = self
    field.action = #selector(submit)
    field.delegate = self
    field.setAccessibilityLabel("输入电脑操作指令")
    label.font = .systemFont(ofSize: 13, weight: .medium)
    label.lineBreakMode = .byTruncatingTail
    label.maximumNumberOfLines = 1
    label.isSelectable = false
    body.addSubview(field)
    body.addSubview(label)
    subtitle.font = .systemFont(ofSize: 11.5, weight: .medium)
    subtitle.lineBreakMode = .byTruncatingTail
    subtitle.maximumNumberOfLines = 1
    body.addSubview(subtitle)
    for line in [label, subtitle] {
      line.addGestureRecognizer(NSClickGestureRecognizer(target: self, action: #selector(editAfterResult)))
    }
    for (b, s, tag, tip) in [
      (record, "mic", 1, "开始语音操控"), (halt, "stop.circle.fill", 2, "停止监听或取消当前操作"),
    ] {
      b.isBordered = false
      b.title = ""
      b.imagePosition = .imageOnly
      b.image = NSImage(systemSymbolName: s, accessibilityDescription: tip)
      b.symbolConfiguration = NSImage.SymbolConfiguration(
        pointSize: tag == 1 ? 16 : 23, weight: .regular)
      b.target = self
      b.action = #selector(button(_:))
      b.tag = tag
      b.toolTip = tip
      b.setAccessibilityLabel(tip)
      body.addSubview(b)
    }
    flower.toolTip = "拖动调整位置"
    glass.toolTip = "拖动调整位置"
    panel.sharingType = .none
    reset()
    if let saved = UserDefaults.standard.string(forKey: "anchor") {
      let pt = NSPointFromString(saved)
      if NSScreen.screens.contains(where: { $0.visibleFrame.contains(pt) }) { anchor = pt }
    }
    NotificationCenter.default.addObserver(
      forName: NSApplication.didChangeScreenParametersNotification, object: nil, queue: .main
    ) { _ in
      if !NSScreen.screens.contains(where: { $0.visibleFrame.contains(self.anchor) }) {
        self.reset()
      }
      self.update()
    }
  }
  func reset() {
    if let f = NSScreen.screens.first?.visibleFrame { anchor = CGPoint(x: f.midX, y: f.maxY - 36) }
  }
  var dragOffset: CGPoint?
  func beginDrag(_ mouse: CGPoint = NSEvent.mouseLocation) {
    dragOffset = CGPoint(x: panel.frame.midX - mouse.x, y: panel.frame.maxY - mouse.y)
  }
  func moveDrag(_ mouse: CGPoint = NSEvent.mouseLocation) {
    guard let d = dragOffset else { return }
    anchor = CGPoint(x: mouse.x + d.x, y: mouse.y + d.y)
    panel.setFrameOrigin(
      CGPoint(x: anchor.x - panel.frame.width / 2, y: anchor.y - panel.frame.height))
  }
  func endDrag() {
    guard dragOffset != nil else { return }
    dragOffset = nil
    remember()
    update()
  }
  func remember() {
    anchor = CGPoint(x: panel.frame.midX, y: panel.frame.maxY)
    UserDefaults.standard.set(NSStringFromPoint(anchor), forKey: "anchor")
  }
  func dismissInput() {
    editing = false
    panel.makeFirstResponder(nil)
    panel.resignKey()
    update()
  }
  func control(_ control: NSControl, textView: NSTextView, doCommandBy selector: Selector) -> Bool {
    if selector == #selector(NSResponder.cancelOperation(_:)) {
      dismissInput()
      return true
    }
    return false
  }
  @objc private func editAfterResult() {
    guard clearResult != nil, !AppState.shared.listening else { return }
    resetProgress()
    notice = ""
    focus()
  }
  func focus() {
    hidden = false
    editing = true
    update()
    panel.makeKeyAndOrderFront(nil)
    panel.makeFirstResponder(field)
  }
  @objc func submit() {
    let t = field.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !t.isEmpty else { return }
    field.stringValue = ""
    editing = false
    panel.makeFirstResponder(nil)
    panel.resignKey()
    resetProgress()
    notice = ""
    words = t
    stage = AppState.shared.status == .connected ? "Brain · 正在解析指令" : "正在连接 Brain"
    AppState.shared.ask(t)
    update()
  }
  @objc func button(_ b: NSButton) {
    let app = AppState.shared
    // Keep the native text client focused until the IME commits the final result.
    if !app.usesNativeDoubao || !app.listening { dismissInput() }
    if b.tag == 2 && !app.listening && !app.live { app.stop() } else { app.toggleVoice() }
  }
  var notice = ""
  var stage = ""
  private var models: [String] = []
  private var progressID: String?
  private var clearResult: DispatchWorkItem?

  func resetProgress() {
    clearResult?.cancel()
    clearResult = nil
    progressID = nil
    models = []
    stage = ""
    words = ""
  }

  func observe(_ task: TaskUpdated, run: String, resultStatus: String?) {
    guard task.startedByUser else { return }
    if let progress = task.progress {
      if progressID != run {
        resetProgress()
        progressID = run
        notice = ""
      }
      words = task.title
      for model in ["BGE", "Qwen3-0.6B"] where progress.contains(model) && !models.contains(model) {
        models.append(model)
      }
      stage = progress == "Brain · 正在解析指令" ? "Brain 识别中" : progress
    } else if run == progressID && ["done", "stopped"].contains(task.state) {
      stage = task.state == "done" ? (resultStatus ?? (["已完成", "Brain"] + models).joined(separator: " · ")) : "已停止"
      clearResult?.cancel()
      let item = DispatchWorkItem { [weak self] in
        guard let self, self.progressID == run else { return }
        self.resetProgress()
        self.notice = ""
        self.update()
      }
      clearResult = item
      DispatchQueue.main.asyncAfter(deadline: .now() + 4, execute: item)
    } else {
      return
    }
    update()
  }
  func pauseFinished(run: String, status: String?) {
    guard progressID == run, clearResult != nil, let status else { return }
    stage = status
    update()
  }

  static func recordingSubtitle(device: String?, spoken: Bool, detail: String) -> String? {
    guard let device, !device.isEmpty else { return spoken ? detail : nil }
    return spoken ? "\(device) · \(detail)" : "麦克风 · \(device)"
  }

  func update() {
    guard dragOffset == nil else { return }
    let app = AppState.shared
    hidden = !app.showBuddy
    let mic = app.listening || app.live
    let voice = (mic || app.transcribing) && !editing
    let busy = app.label == .thinking || app.label == .working
    let detail: String
    if app.waitingForVoice {
      detail = "正在连接，连接后开始聆听"
    } else if !notice.isEmpty {
      detail = notice
    } else if app.label == .waiting {
      detail = "请查看操作确认"
    } else if !stage.isEmpty {
      detail = stage
    } else if busy {
      detail = app.label == .thinking ? "正在思考" : "正在执行"
    } else if app.transcribing {
      detail = app.usesNativeDoubao ? "豆包转写中" : "正在转写"
    } else if app.usesNativeDoubao && mic && !app.nativeMicrophoneReady {
      detail = "豆包麦克风启动中"
    } else if app.usesNativeDoubao && mic {
      detail = app.controlHeld ? "豆包正在聆听，松开发送" : "豆包正在聆听，点击结束"
    } else if app.controlRelease.isPending {
      detail = "正在收尾录音…"
    } else if app.controlHeld {
      detail = app.heldDuration == 0 ? "正在启动麦克风…" : "正在录音，松开发送"
    } else if mic {
      detail = app.speechActive ? "检测到说话声" : (app.voiceReady ? "可以继续说" : "等待说话")
    } else {
      detail = words.isEmpty ? "按住 Control 说话" : words
    }
    let spoken = !editing && !words.isEmpty && (voice || !stage.isEmpty || busy || !notice.isEmpty)
    label.stringValue = spoken ? words : detail
    label.lineBreakMode = spoken ? .byTruncatingHead : .byTruncatingTail
    label.font = .systemFont(ofSize: 14.5, weight: .medium)
    let device = mic && !editing ? app.mic.activeInputName : nil
    let secondary = Self.recordingSubtitle(device: device, spoken: spoken, detail: detail)
    subtitle.stringValue = secondary ?? ""
    subtitle.toolTip = secondary
    subtitle.lineBreakMode = device == nil ? .byTruncatingTail : .byTruncatingMiddle
    label.toolTip = [label.stringValue, secondary].compactMap { $0 }.joined(separator: " · ")
    let light = NSApp.effectiveAppearance.bestMatch(from: [.aqua, .darkAqua]) == .aqua
    let ink =
      light ? NSColor.black.withAlphaComponent(0.84) : NSColor.white.withAlphaComponent(0.95)
    do {
      let v = glass
      v.appearance = NSAppearance(named: light ? .aqua : .darkAqua)
      v.material = light ? .popover : .hudWindow
      v.layer?.borderColor = NSColor.white.withAlphaComponent(light ? 0.58 : 0.32).cgColor
      v.layer?.backgroundColor =
        NSColor.systemPurple.withAlphaComponent(light ? 0.06 : 0.12).cgColor
    }
    field.textColor = ink
    field.placeholderAttributedString = NSAttributedString(
      string: !editing && !detail.isEmpty && detail != "已停止" ? detail : "Local Skydive",
      attributes: [
        .font: NSFont.systemFont(ofSize: 15, weight: .medium),
        .foregroundColor: ink.withAlphaComponent(0.79),
      ])
    label.textColor = ink
    record.contentTintColor = ink
    halt.contentTintColor = ink
    let w: CGFloat = 292
    let h: CGFloat = 106
    let barHeight: CGFloat = 46
    subtitle.textColor = ink.withAlphaComponent(0.78)
    let screen =
      NSScreen.screens.first(where: { $0.visibleFrame.contains(anchor) }) ?? NSScreen.screens[0]
    let f = screen.visibleFrame
    // Keep controls and hit testing in the original coordinate space.
    let scale: CGFloat = 0.735
    let size = CGSize(width: (w * scale).rounded(), height: (h * scale).rounded())
    let origin = CGPoint(
      x: round(max(f.minX, min(f.maxX - size.width, anchor.x - size.width / 2))),
      y: round(max(f.minY, min(f.maxY - size.height, anchor.y - size.height))))
    let rect = CGRect(origin: origin, size: size)
    if panel.frame != rect {
      panel.setFrame(rect, display: false)
      body.setBoundsSize(CGSize(width: w, height: h))
    }
    let hasStop = voice || busy || app.waitingForVoice || (progressID != nil && clearResult == nil)
    field.isHidden = voice || spoken
    record.isHidden = hasStop
    label.isHidden = !field.isHidden
    subtitle.isHidden = secondary == nil
    halt.isHidden = !hasStop
    glass.frame = CGRect(x: 0, y: barHeight - 46, width: w, height: 46)
    glass.layer?.cornerRadius = 23
    if editing {
      glass.layer?.borderColor =
        NSColor(srgbRed: 0.56, green: 0.37, blue: 0.96, alpha: 1).withAlphaComponent(0.7).cgColor
      glass.layer?.borderWidth = 2
    } else {
      glass.layer?.borderWidth = 0.8
    }
    field.frame = CGRect(x: 18, y: barHeight - 34, width: w - (hasStop ? 102 : 66), height: 22)
    record.frame = CGRect(x: w - (hasStop ? 75 : 43), y: barHeight - 38, width: 32, height: 30)
    let tip = app.usesNativeDoubao ? "按住 Control 说话，松开发送。也可点击开始和结束录音。" : "按住 Control 说话，松开发送。点击麦克风切换连续监听。"
    record.toolTip = tip
    record.setAccessibilityLabel(tip)
    flower.frame = CGRect(x: 112, y: 38, width: 68, height: 68)
    let textWidth: CGFloat = 230
    label.frame = CGRect(x: 18, y: secondary != nil ? 21 : 13, width: textWidth, height: 20)
    subtitle.frame = CGRect(x: 18, y: 5, width: textWidth, height: 16)
    halt.frame = CGRect(x: w - 43, y: 7, width: 32, height: 32)
    if hidden && panel.isVisible { panel.orderOut(nil) }
    if !hidden && !panel.isVisible { panel.orderFrontRegardless() }
    if voice && !hidden && clock == nil {
      clock = Timer.scheduledTimer(withTimeInterval: 1 / 24, repeats: true) { [weak self] _ in
        guard let self = self else { return }
        self.flower.level += (0.45 + 0.55 * self.meter - self.flower.level) * 0.32
        self.meter *= 0.85
        if !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion {
          self.flower.pulse += 0.13 * self.meter
        }
        self.flower.needsDisplay = true
      }
    } else if !voice || hidden {
      clock?.invalidate()
      clock = nil
    }
  }
}
let purple = PurpleAssistant()
