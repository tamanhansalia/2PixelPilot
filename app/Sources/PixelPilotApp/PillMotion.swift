import AppKit
import PixelPilotClient
import PixelPilotCore
import SwiftUI

// How the command pill comes and goes. It opens from the Dock: the mark flies
// out of the Dock icon and lands where the pill has it, and the pill unfolds
// around it. Close is the way back. With Reduce Motion nothing flies: the pill
// is there, or gone.

/// How much of the pill shows. Everything, unless its controller is opening
/// or closing it.
final class PillStage: ObservableObject {
    /// The full pill; else only the circle round the mark.
    @Published var unfolded = true
    /// The glass itself.
    @Published var surface = true
    /// The mark in the pill, hidden while the flying one stands in for it.
    @Published var mark = true
    /// The field and the buttons.
    @Published var content = true
    /// What is under the row: there at once, never sliding out over the row.
    @Published var cards = true

    func set(unfolded: Bool, surface: Bool, mark: Bool, content: Bool) {
        (self.unfolded, self.surface, self.mark, self.content, self.cards) = (unfolded, surface, mark, content, content)
    }
}

/// Seconds from the click.
enum PillTiming {
    static let flight = 0.5, unfold = 0.4, content = 0.5
    /// Closing: the mark turns round while the pill folds, then flies.
    static let turn = 0.16, fold = 0.18, back = 0.42
}

/// The way from the Dock icon to the mark's place in the pill: one curve that
/// lands in the direction the mark points at rest (up and to the left), so it
/// needs no turn at the end. Points have y growing downwards.
struct PillPath: Equatable {
    var start, control, end: CGPoint

    init(from start: CGPoint, to end: CGPoint) {
        self.start = start
        self.end = end
        // The last stretch comes in along the mark's own diagonal.
        let k = 0.42 * hypot(end.x - start.x, end.y - start.y)
        control = CGPoint(x: end.x + k, y: end.y + k)
    }

    struct Sample: Equatable {
        var point: CGPoint
        /// Turn of the mark (radians, clockwise); 0 is how it rests in the pill.
        var angle: Double
    }

    private func point(_ e: Double) -> CGPoint {
        let a = (1 - e) * (1 - e), b = 2 * (1 - e) * e, c = e * e
        return CGPoint(x: a * start.x + b * control.x + c * end.x, y: a * start.y + b * control.y + c * end.y)
    }

    /// The mark's tip points up-left at rest: -135 degrees.
    private func angle(_ e: Double) -> Double {
        let dx = (1 - e) * (control.x - start.x) + e * (end.x - control.x)
        let dy = (1 - e) * (control.y - start.y) + e * (end.y - control.y)
        return atan2(dy, dx) + 0.75 * .pi
    }

    /// `count` + 1 places, the same distance apart along the way, with the
    /// mark pointing where it flies.
    func samples(_ count: Int = 48) -> [Sample] {
        let fine = 400
        var length = [0.0], last = start
        for i in 1...fine {
            let p = point(Double(i) / Double(fine))
            length.append(length[i - 1] + hypot(p.x - last.x, p.y - last.y))
            last = p
        }
        var out: [Sample] = [], j = 0
        for i in 0...count {
            let want = length[fine] * Double(i) / Double(count)
            while j < fine, length[j] < want { j += 1 }
            let e = Double(j) / Double(fine)
            var a = angle(e)
            if let before = out.last?.angle {  // the short way round, never a full turn
                while a - before > .pi { a -= 2 * .pi }
                while a - before < -.pi { a += 2 * .pi }
            }
            out.append(Sample(point: point(e), angle: a))
        }
        // It rests exactly as the pill draws it.
        let turns = ((out[count].angle / (2 * .pi)).rounded()) * 2 * .pi
        return out.map { Sample(point: $0.point, angle: $0.angle - turns) }
    }
}

/// Where this app's icon sits in the Dock.
enum DockIcon {
    /// The icon's centre on screen (AppKit points), or the best guess: the
    /// pointer when it is on the Dock (the click that opened the pill), else
    /// the middle of the Dock's edge of `screen`.
    static func center(on screen: NSScreen, pointer: CGPoint? = nil) -> CGPoint {
        if let f = frame(), screen.frame.insetBy(dx: -80, dy: -80).contains(CGPoint(x: f.midX, y: f.midY)) {
            // A hidden Dock keeps its icons just past the edge.
            return CGPoint(x: min(max(f.midX, screen.frame.minX), screen.frame.maxX),
                           y: min(max(f.midY, screen.frame.minY), screen.frame.maxY))
        }
        return guess(frame: screen.frame, visible: screen.visibleFrame, pointer: pointer)
    }

    static func guess(frame f: CGRect, visible v: CGRect, pointer: CGPoint?) -> CGPoint {
        let left = v.minX - f.minX, right = f.maxX - v.maxX, bottom = v.minY - f.minY
        if left > max(right, bottom), left > 0 {
            if let p = pointer, f.contains(p), p.x < v.minX { return p }
            return CGPoint(x: f.minX + left / 2, y: f.midY)
        }
        if right > bottom, right > 0 {
            if let p = pointer, f.contains(p), p.x > v.maxX { return p }
            return CGPoint(x: f.maxX - right / 2, y: f.midY)
        }
        // The usual place; hidden, it slides up from the same edge.
        if let p = pointer, f.contains(p), p.y < max(v.minY, f.minY + 4) { return p }
        return CGPoint(x: f.midX, y: f.minY + bottom / 2)
    }

    /// The icon's frame (AppKit points), read from the Dock through
    /// Accessibility; nil without that permission.
    static func frame() -> CGRect? {
        guard AXIsProcessTrusted(),
              let dock = NSRunningApplication.runningApplications(withBundleIdentifier: "com.apple.dock").first else { return nil }
        let app = AXNode.application(pid: dock.processIdentifier)
        AXUIElementSetMessagingTimeout(app.element, 0.2)
        let items = app.children.first { $0.role == kAXListRole }?.children ?? []
        let mine = Bundle.main.bundleURL.standardizedFileURL.path
        let item = items.first { ($0.attr(kAXURLAttribute) as? URL)?.standardizedFileURL.path == mine }
        guard let f = item?.frame, let main = NSScreen.screens.first else { return nil }
        return CGRect(x: f.minX, y: main.frame.maxY - f.maxY, width: f.width, height: f.height)
    }
}

/// The flying mark: a window over the pill's screen that takes no clicks and
/// draws only the mark. Core Animation moves it, so it stays smooth while the
/// app connects and opens the microphone.
final class PillFlight {
    private let window: NSPanel
    /// Its y grows downwards, as the mark's outline has it. A layer of its own:
    /// AppKit sets the direction of a view's layer itself.
    private let canvas = CALayer()
    private let mark = CAShapeLayer()
    private let bounds: CGRect

    init(on screen: NSScreen) {
        bounds = screen.frame
        window = NSPanel(contentRect: bounds, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        window.isOpaque = false
        window.backgroundColor = .clear
        window.hasShadow = false
        window.ignoresMouseEvents = true
        window.isReleasedWhenClosed = false
        window.hidesOnDeactivate = false
        window.level = .statusBar  // over the Dock: the mark comes out of its icon
        window.collectionBehavior = [.canJoinAllSpaces, .stationary, .fullScreenAuxiliary, .ignoresCycle]
        window.setAccessibilityElement(false)
        let view = NSView(frame: CGRect(origin: .zero, size: bounds.size))
        view.wantsLayer = true
        canvas.frame = view.bounds
        canvas.isGeometryFlipped = true
        view.layer?.addSublayer(canvas)
        window.contentView = view
        mark.bounds = CGRect(x: 0, y: 0, width: 16, height: 16)
        mark.path = PilotShape().path(in: mark.bounds).cgPath
        mark.fillColor = NSColor(P.canopy).cgColor
        mark.contentsScale = screen.backingScaleFactor
        canvas.addSublayer(mark)
    }

    var windowNumber: Int { window.windowNumber }

    /// A screen point (AppKit) in this window, y growing downwards.
    private func local(_ p: CGPoint) -> CGPoint { CGPoint(x: p.x - bounds.minX, y: bounds.maxY - p.y) }

    /// Out of the Dock icon and up to the pill.
    func arrive(from icon: CGPoint, to place: CGPoint) {
        show()
        let way = PillPath(from: local(icon), to: local(place)).samples()
        fly(way, duration: PillTiming.flight, delay: 0, timing: CAMediaTimingFunction(controlPoints: 0.35, 0, 0.2, 1))
        fade(from: 0, to: 1, at: 0, duration: 0.05)
    }

    /// Turns round, back down the same way, and the Dock icon catches it.
    func leave(from place: CGPoint, to icon: CGPoint) {
        show()
        let out = PillPath(from: local(icon), to: local(place)).samples()
        // The same way in reverse, the tip in front again: half a turn.
        let way = out.reversed().map { PillPath.Sample(point: $0.point, angle: $0.angle + .pi) }
        let turn = CABasicAnimation(keyPath: "transform.rotation.z")
        turn.fromValue = 0
        turn.toValue = Double.pi
        turn.duration = PillTiming.turn
        turn.timingFunction = CAMediaTimingFunction(name: .easeInEaseOut)
        turn.fillMode = .forwards
        turn.isRemovedOnCompletion = false
        mark.position = way[0].point
        mark.add(turn, forKey: "turn")
        fly(way, duration: PillTiming.back, delay: PillTiming.turn,
            timing: CAMediaTimingFunction(controlPoints: 0.5, 0, 0.75, 0.6))
        fade(from: 1, to: 0, at: PillTiming.turn + PillTiming.back - 0.04, duration: 0.06)
        catchRing(at: local(icon), delay: PillTiming.turn + PillTiming.back - 0.02)
    }

    /// When `leave` is over, the ring included.
    static let leaveDuration = PillTiming.turn + PillTiming.back + 0.3

    func end() {
        window.orderOut(nil)  // not close(): the app hands the keyboard back when a window closes
        OwnWindows.set(window.windowNumber, ignoresMouseEvents: false)  // the number may go to another window of ours
    }

    private func show() {
        window.orderFrontRegardless()
        OwnWindows.set(window.windowNumber, ignoresMouseEvents: true)
    }

    private func fly(_ way: [PillPath.Sample], duration: Double, delay: Double, timing: CAMediaTimingFunction) {
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        defer { CATransaction.commit() }
        let position = CAKeyframeAnimation(keyPath: "position")
        position.values = way.map { NSValue(point: $0.point) }
        let angle = CAKeyframeAnimation(keyPath: "transform.rotation.z")
        angle.values = way.map(\.angle)
        let both = CAAnimationGroup()
        both.animations = [position, angle]
        both.duration = duration
        both.timingFunction = timing
        both.beginTime = delay > 0 ? CACurrentMediaTime() + delay : 0
        both.fillMode = .forwards
        both.isRemovedOnCompletion = false
        if delay == 0 { mark.position = way[0].point }
        mark.add(both, forKey: "fly")
    }

    private func fade(from: Float, to: Float, at delay: Double, duration: Double) {
        let f = CABasicAnimation(keyPath: "opacity")
        f.fromValue = from
        f.toValue = to
        f.duration = duration
        f.beginTime = delay > 0 ? CACurrentMediaTime() + delay : 0
        f.fillMode = .forwards
        f.isRemovedOnCompletion = false
        mark.add(f, forKey: "fade")
    }

    /// A soft ring round the Dock icon: the mark is back in it.
    private func catchRing(at p: CGPoint, delay: Double) {
        let ring = CAShapeLayer()
        ring.bounds = CGRect(x: 0, y: 0, width: 52, height: 52)
        ring.position = p
        ring.path = CGPath(ellipseIn: ring.bounds.insetBy(dx: 1, dy: 1), transform: nil)
        ring.fillColor = nil
        ring.strokeColor = mark.fillColor
        ring.lineWidth = 2
        ring.opacity = 0
        canvas.addSublayer(ring)
        let grow = CABasicAnimation(keyPath: "transform.scale")
        grow.fromValue = 0.35
        grow.toValue = 1
        let fade = CABasicAnimation(keyPath: "opacity")
        fade.fromValue = 0.7
        fade.toValue = 0
        let both = CAAnimationGroup()
        both.animations = [grow, fade]
        both.duration = 0.28
        both.timingFunction = CAMediaTimingFunction(name: .easeOut)
        both.beginTime = CACurrentMediaTime() + delay
        ring.add(both, forKey: "catch")
    }
}
