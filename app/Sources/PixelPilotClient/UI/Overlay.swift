import AppKit
import Combine
import SwiftUI

/// Transparent panel covering one screen at screen-saver level. Click-through
/// everywhere except over a pill (stop, cancel, now): `OverlayController`
/// turns mouse events on only while the pointer is over one. Never activates
/// 2PixelPilot. `sharingType = .none` keeps it out of ScreenCaptureKit unless the
/// user lets the model see 2PixelPilot.
final class OverlayPanel: NSPanel {
    let displayID: CGDirectDisplayID

    init(screen: NSScreen, displayID: CGDirectDisplayID) {
        self.displayID = displayID
        super.init(contentRect: screen.frame, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        level = .screenSaver
        isOpaque = false
        backgroundColor = .clear
        hasShadow = false
        ignoresMouseEvents = true
        isReleasedWhenClosed = false
        hidesOnDeactivate = false
        becomesKeyOnlyIfNeeded = true
        collectionBehavior = [.canJoinAllSpaces, .stationary, .fullScreenAuxiliary, .ignoresCycle]
        sharingType = .none
        setFrame(screen.frame, display: false)
    }
    /// Drive mode lets clicks through this window only while it ignores mouse events.
    override var ignoresMouseEvents: Bool {
        didSet { OwnWindows.set(windowNumber, ignoresMouseEvents: ignoresMouseEvents) }
    }
    override var canBecomeKey: Bool { true }  // Esc on the confirmation pill
    override var canBecomeMain: Bool { false }

    /// Input 2PixelPilot posted itself never reaches the pill: the agent cannot
    /// answer its own question.
    override func sendEvent(_ event: NSEvent) {
        if Self.dropsInjected(event.type, event.cgEvent) { return }
        super.sendEvent(event)
    }

    static let inputTypes: Set<NSEvent.EventType> = [
        .keyDown, .keyUp, .flagsChanged, .leftMouseDown, .leftMouseUp, .rightMouseDown, .rightMouseUp,
        .otherMouseDown, .otherMouseUp,
    ]

    static func dropsInjected(_ type: NSEvent.EventType, _ event: CGEvent?) -> Bool {
        inputTypes.contains(type) && InjectedInput.isOurs(event)
    }
}

/// Everything drawn on one screen: ink, trail, ripple, home, buddy, bubble, tag.
struct OverlayRootView: View {
    @ObservedObject var model: BuddyModel
    /// Quartz origin of this screen (global points, top-left).
    let origin: CGPoint
    let size: CGSize

    func local(_ p: CGPoint) -> CGPoint { CGPoint(x: p.x - origin.x, y: p.y - origin.y) }
    /// Room for the tallest thing under the companion (the question card).
    static let pillBox: CGFloat = 240

    var body: some View {
        let pose = model.pose
        let tip = local(pose.tip)
        let onThisScreen = CGRect(origin: .zero, size: size).insetBy(dx: -60, dy: -60).contains(tip)
        let tagSize = model.confirm == nil ? LabelPill.size(state: model.state, text: model.labelText) : ConfirmPill.size
        let place = TagPlace.of(tip: tip, size: tagSize, screen: size)
        ZStack(alignment: .topLeading) {
            Color.clear
            if !model.ink.isEmpty { InkLayer(inks: model.ink, origin: origin, time: pose.time) }
            if model.showsPointer && !pose.trail.isEmpty && !Theme.Motion.reduce {
                Canvas { ctx, _ in
                    for d in pose.trail {
                        let p = local(d.point)
                        ctx.fill(Path(ellipseIn: CGRect(x: p.x - d.size / 2, y: p.y - d.size / 2, width: d.size, height: d.size)),
                                 with: .color(Theme.Palette.canopy.opacity(d.alpha)))
                    }
                }
                .allowsHitTesting(false)
            }
            if model.showsPointer, let r = model.ripple {
                let k = max(0, (pose.time - r.time) / 0.6)
                Circle().stroke(Theme.Palette.canopy, lineWidth: 2)
                    .frame(width: 26, height: 26)
                    .scaleEffect(0.4 + 1.2 * k)
                    .opacity(max(0, 0.7 * (1 - k)))
                    .position(local(r.point))
                    .allowsHitTesting(false)
            }
            if let home = pose.home, model.showsPointer {
                // Its own place, dashed, while it is away; gone when it is back.
                let away = hypot(home.x - pose.tip.x, home.y - pose.tip.y)
                HomeMark()
                    .opacity(min(1, max(0, (away - 40) / 40)))
                    .position(x: local(home).x - 3 + 14, y: local(home).y - 3 + 14)
                    .allowsHitTesting(false)
            }
            if model.showsPointer && onThisScreen {
                BuddyView(state: model.state, micLevel: model.micLevel, time: pose.time, breath: pose.breath,
                          burst: model.burstStart.map { pose.time - $0 })
                    .scaleEffect(pose.scale, anchor: UnitPoint(x: Theme.Buddy.center.x / 28, y: Theme.Buddy.center.y / 28))
                    .rotationEffect(.degrees(pose.tilt), anchor: UnitPoint(x: Theme.Buddy.center.x / 28, y: Theme.Buddy.center.y / 28))
                    .position(x: tip.x - 3 + 14 + pose.shake, y: tip.y - 3 + 14)
                    .allowsHitTesting(false)
            }
            if onThisScreen, let b = model.displayedBubble {
                let at = Self.bubblePlace(tip: tip, tag: model.showsTag ? place.rect(tagSize) : nil, asking: model.confirm != nil,
                                          leading: place.leading, screen: size)
                let w: CGFloat = 306, h: CGFloat = 190
                SpeechBubble(bubble: b, time: pose.time, tailOnLeft: at.leading)
                    .frame(width: w, height: h, alignment: at.corner)
                    .position(x: at.point.x + (at.leading ? w / 2 : -w / 2), y: at.point.y + (at.top ? h / 2 : -h / 2))
                    .allowsHitTesting(false)
            }
            if model.showsPill && onThisScreen {
                // The tag or the question, held by its corner next to the pointer.
                PillContent(model: model, time: pose.time, corner: place.corner)
                    .onGeometryChange(for: CGRect.self) { g in
                        g.frame(in: .named("overlay")).offsetBy(dx: origin.x, dy: origin.y)
                    } action: { rect in
                        model.pillRect = rect
                    }
                    .onDisappear {
                        if let rect = model.pillRect, CGRect(origin: origin, size: size).contains(CGPoint(x: rect.midX, y: rect.midY)) {
                            model.pillRect = nil
                        }
                    }
                    .frame(width: 600, height: Self.pillBox, alignment: place.corner)
                    .position(x: place.point.x + pose.shake + (place.leading ? 300 : -300),
                              y: place.point.y + (place.top ? Self.pillBox / 2 : -Self.pillBox / 2))
            }
        }
        .coordinateSpace(name: "overlay")
        .frame(width: size.width, height: size.height)
        .accessibilityHidden(model.confirm == nil)
    }

    /// The bubble goes under the name tag, in line with it, and above the
    /// pointer where the screen ends or the question has that place.
    static func bubblePlace(tip: CGPoint, tag: CGRect?, asking: Bool, leading: Bool, screen: CGSize) -> TagPlace {
        let tagBelow = tag.map { $0.minY > tip.y } ?? false
        let start = tagBelow && !asking ? (tag?.maxY ?? 0) + 6 : tip.y + 26
        let above = (asking && tagBelow) || start + 150 > screen.height
        let y = above ? min(tip.y - 26, tagBelow ? .infinity : (tag?.minY ?? .infinity) - 6) : start
        // In line with the tag, but always whole on the screen.
        let x = leading ? min(tag?.minX ?? tip.x + 17, screen.width - 314) : max(tag?.maxX ?? tip.x + 3, 314)
        return TagPlace(corner: above ? (leading ? .bottomLeading : .bottomTrailing) : (leading ? .topLeading : .topTrailing),
                        point: CGPoint(x: x, y: y))
    }
}

/// The companion's place beside the user's pointer while it is away: a dashed outline.
struct HomeMark: View {
    var body: some View {
        ZStack {
            PilotShape().stroke(Theme.Palette.steel.opacity(0.6), lineWidth: 2.8)
            PilotShape().stroke(Theme.Palette.canopy, style: StrokeStyle(lineWidth: 1.3, dash: [3, 2.4]))
        }
        .frame(width: 28, height: 28)
        .accessibilityHidden(true)
    }
}

/// All ink on one screen, drawn in one canvas. Shapes are clipped to their
/// `clip` rects (the target app's windows); labels are not, so a label next
/// to a window edge stays readable.
struct InkLayer: View {
    let inks: [BuddyModel.Ink]
    let origin: CGPoint
    let time: Double

    var body: some View {
        Canvas { ctx, size in
            for ink in inks {
                var c = ctx
                c.opacity = ink.opacity(at: time)
                let r = ink.rect.offsetBy(dx: -origin.x, dy: -origin.y)
                if let clip = ink.clip, ink.shape != "label" {
                    var p = Path()
                    for w in clip { p.addRect(w.offsetBy(dx: -origin.x, dy: -origin.y)) }
                    c.clip(to: p)
                }
                switch ink.shape {
                case "circle":
                    c.stroke(Path(ellipseIn: r), with: .color(ink.color), lineWidth: 3)
                case "highlight":
                    let p = Path(roundedRect: r.insetBy(dx: -3, dy: -3), cornerRadius: 6)
                    c.fill(p, with: .color(ink.color.opacity(0.14)))
                    c.stroke(p, with: .color(ink.color), lineWidth: 2.5)
                case "arrow":
                    guard let e = ink.end else { continue }
                    Self.arrow(&c, from: r.origin, to: CGPoint(x: e.x - origin.x, y: e.y - origin.y), color: ink.color)
                case "label":
                    Self.label(&c, ink.text ?? "", near: r, size: size, color: ink.color)
                case "text":
                    c.draw(c.resolve(Text(ink.text ?? "").font(Theme.Typography.headline).foregroundColor(ink.color)),
                           at: CGPoint(x: r.midX, y: r.midY))
                default:  // rect (inspect)
                    c.stroke(Path(roundedRect: r, cornerRadius: 6), with: .color(ink.color),
                             style: StrokeStyle(lineWidth: 2, dash: [6, 4]))
                }
            }
        }
        .allowsHitTesting(false)
    }

    static func arrow(_ c: inout GraphicsContext, from a: CGPoint, to b: CGPoint, color: Color) {
        let angle = atan2(b.y - a.y, b.x - a.x), head: CGFloat = 14
        var line = Path()
        line.move(to: a)
        line.addLine(to: CGPoint(x: b.x - cos(angle) * head * 0.6, y: b.y - sin(angle) * head * 0.6))
        c.stroke(line, with: .color(color), style: StrokeStyle(lineWidth: 3, lineCap: .round))
        var tip = Path()
        tip.move(to: b)
        tip.addLine(to: CGPoint(x: b.x - cos(angle - .pi / 7) * head, y: b.y - sin(angle - .pi / 7) * head))
        tip.addLine(to: CGPoint(x: b.x - cos(angle + .pi / 7) * head, y: b.y - sin(angle + .pi / 7) * head))
        tip.closeSubpath()
        c.fill(tip, with: .color(color))
    }

    /// A bubble below the target (above it near the bottom edge), kept on screen.
    static func label(_ c: inout GraphicsContext, _ text: String, near r: CGRect, size: CGSize, color: Color) {
        guard !text.isEmpty else { return }
        let t = c.resolve(Text(text).font(Theme.Typography.headline).foregroundColor(.white))
        let m = t.measure(in: CGSize(width: 280, height: 60))
        let w = m.width + 20, h = m.height + 10
        let below = r.maxY + 10 + h < size.height
        let x = min(max(8, r.midX - w / 2), size.width - w - 8)
        let y = below ? r.maxY + 10 : r.minY - 10 - h
        let box = CGRect(x: x, y: y, width: w, height: h)
        c.fill(Path(roundedRect: box, cornerRadius: h / 2), with: .color(color))
        c.draw(t, in: box.insetBy(dx: 10, dy: 5))
    }
}

/// The question when a confirm is pending, else the name tag.
struct PillContent: View {
    @ObservedObject var model: BuddyModel
    let time: Double
    let corner: Alignment
    var body: some View {
        Group {
            if let c = model.confirm {
                ConfirmPill(summary: c.summary, remaining: c.remaining(at: time), total: c.total, hovering: c.hoverStart != nil,
                            voice: c.voice, auto: c.auto, corner: corner,
                            onApprove: { model.answerConfirm(true, source: $0, id: c.id) },
                            onCancel: { model.answerConfirm(false, id: c.id) })
                    .onHover { model.hoverConfirm($0, id: c.id) }
            } else if model.showsTag {
                LabelPill(state: model.state, text: model.labelText, time: time, level: model.micLevel, corner: corner,
                          onStop: { model.onStop?() })
            }
        }
        .animation(Theme.Motion.snappy, value: model.state)
    }
}

/// Owns the overlay windows and steps the model at 60 Hz, or a few times a
/// second while nothing is on screen (`rests`).
public final class OverlayController {
    public let model: BuddyModel
    /// The drawing layer: shapes, ink and the answer card (DrawOverlay.swift).
    public let drawing = DrawOverlayController()
    /// Every frame (60 Hz), with the pointer in Quartz global points: the
    /// command pill follows the same rule for clicks as the pills drawn here.
    public var onStep: ((CGPoint) -> Void)?
    /// The command pill is up: it must know every frame where the pointer is.
    public var needsEveryStep = false { didSet { if needsEveryStep { wake() } } }
    var panels: [OverlayPanel] = []
    var timer: Timer?
    static let frame = 1.0 / 60
    /// Enough to keep the hidden tip beside the pointer, where it is seen next.
    static let restFrame = 1.0 / 12
    /// Seconds between two steps now.
    private(set) var pace = 0.0
    private var waking: AnyCancellable?
    var observer: NSObjectProtocol?

    public init(model: BuddyModel = BuddyModel()) {
        self.model = model
    }

    public func show() {
        drawing.show()
        rebuild()
        start()
        if observer == nil {
            observer = NotificationCenter.default.addObserver(
                forName: NSApplication.didChangeScreenParametersNotification, object: nil, queue: .main
            ) { [weak self] _ in
                self?.drawing.rebuild()
                self?.rebuild()
            }
        }
    }

    /// Steps from now on, without the windows (which `show` puts up).
    func start() {
        run(every: Self.frame)
        waking = model.objectWillChange.merge(with: drawing.store.$board.dropFirst().map { _ in () })
            .sink { [weak self] in self?.wake() }
    }

    private func run(every seconds: Double) {
        timer?.invalidate()
        pace = seconds
        let t = Timer(timeInterval: seconds, repeats: true) { [weak self] _ in
            guard let self else { return }
            self.step()
            let next = self.rests ? Self.restFrame : Self.frame
            if next != self.pace, self.timer != nil { self.run(every: next) }
        }
        RunLoop.main.add(t, forMode: .common)
        timer = t
    }

    /// Nothing is on screen, on its way or due: most of the day.
    var rests: Bool { !needsEveryStep && !model.needsSteps && drawing.store.items.isEmpty }

    /// Something begins: every frame again, from the next one.
    func wake() {
        if timer != nil, pace != Self.frame { run(every: Self.frame) }
    }

    public func hide() {
        timer?.invalidate()
        timer = nil
        waking = nil
        panels.forEach { $0.orderOut(nil) }
        OwnWindows.setTakingClicks([])
        drawing.hide()
    }

    /// The pointer can still be over Allow. A confirmed click can arrive
    /// before the next animation frame resets the full-screen panel.
    func yieldAfterApproval() {
        guard model.confirm == nil else { return }
        OwnWindows.yieldPill()
        OwnWindows.setTakingClicks([])
        for panel in panels where !panel.ignoresMouseEvents {
            panel.ignoresMouseEvents = true
        }
    }

    /// Let the model see 2PixelPilot: include the overlay in screen capture.
    public func setVisibleToCapture(_ on: Bool) {
        visibleToCapture = on
        panels.forEach { $0.sharingType = on ? .readOnly : .none }
    }

    /// True when the user lets the model see 2PixelPilot: then anything on the
    /// pill can reach the model through a frame.
    public private(set) var visibleToCapture = false

    /// Window numbers to exclude from capture by id (belt and braces).
    public var windowNumbers: [Int] { panels.map(\.windowNumber) }

    func rebuild() {
        for p in panels {
            p.orderOut(nil)
            OwnWindows.set(p.windowNumber, ignoresMouseEvents: false)  // the number may go to another window of ours
        }
        // The companion waits on the main display, above the Dock.
        if let main = NSScreen.screens.first {
            let v = main.visibleFrame
            model.home = BuddyModel.homeTip(in: CGRect(origin: Displays.toAppKit(CGPoint(x: v.minX, y: v.maxY)), size: v.size))
        }
        panels = NSScreen.screens.map { screen in
            let id = (screen.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber)?.uint32Value ?? CGMainDisplayID()
            let p = OverlayPanel(screen: screen, displayID: id)
            let b = CGDisplayBounds(id)
            let host = NSHostingView(rootView: OverlayRootView(model: model, origin: b.origin, size: b.size))
            p.contentView = host
            p.orderFrontRegardless()
            OwnWindows.set(p.windowNumber, ignoresMouseEvents: p.ignoresMouseEvents)
            return p
        }
    }

    func step() {
        let pointer = Displays.pointer
        model.advance(pointer: pointer)
        drawing.step(pointer: pointer, now: model.pose.time)
        // Clicks pass through except over a pill.
        let yields = model.confirm == nil && OwnWindows.pillYields
        let pill = yields ? nil : model.pillRect?.insetBy(dx: -2, dy: -2)
        // The pill takes clicks once the pointer reaches it, so drive mode
        // treats it as a window on top even while the panel lets clicks through.
        OwnWindows.setTakingClicks(pill.map { [$0] } ?? [])
        let overPill = pill?.contains(pointer) ?? false
        for p in panels where p.ignoresMouseEvents == overPill {
            p.ignoresMouseEvents = !overPill
        }
        onStep?(pointer)
    }
}
