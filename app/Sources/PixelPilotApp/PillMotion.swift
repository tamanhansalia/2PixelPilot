import AppKit
import PixelPilotClient
import PixelPilotCore
import SwiftUI

// How the command pill comes and goes. Opened from the Dock, the glass pill
// itself rises smoothly from the Dock icon to the top centre — starting as a
// compact capsule around the two-pointer mark, widening symmetrically into the
// full bar as it settles, and fading its controls in cleanly once there is room.
// Close reverses back into the Dock. Opened from the menu bar or shortcut, it
// blooms cleanly in place. With Reduce Motion nothing moves: it is there, or gone.

/// Live presentation state of the command pill during open and close motion.
/// At rest everything is full width, full scale, and visible.
final class PillStage: ObservableObject {
    /// Current rendered width of the glass pill (compact capsule -> full `barWidth`).
    @Published var width: CGFloat = PopoverView.barWidth
    /// Uniform scale of the pill around its centre.
    @Published var scale: CGFloat = 1
    /// Opacity of the input field and action buttons inside the pill.
    @Published var content: Double = 1
    /// Cards below the main row (notices, answers): revealed smoothly once landed.
    @Published var cards = true

    /// Horizontal shift that keeps `PilotMark` centred inside the compact capsule
    /// and glides it cleanly to its resting leading seat as the pill widens.
    var markShift: CGFloat {
        Self.markShift(for: width)
    }

    static func markShift(for width: CGFloat, compact: CGFloat = PillTrajectory.compactWidth,
                          full: CGFloat = PopoverView.barWidth,
                          restCenter: CGFloat = PopoverView.barMarkCenter.x) -> CGFloat {
        let span = max(1, full - compact)
        let expand = min(max((width - compact) / span, 0), 1)
        return (compact / 2 - restCenter) * (1 - expand)
    }

    func apply(_ pose: PillPose, cards: Bool) {
        width = pose.width
        scale = pose.scale
        content = pose.content
        self.cards = cards
    }

    func setRest() {
        width = PopoverView.barWidth
        scale = 1
        content = 1
        cards = true
    }
}

/// Durations in seconds for each command-pill transition.
enum PillTiming {
    static let dockOpen = 0.46
    static let dockClose = 0.30
    static let barOpen = 0.26
    static let barClose = 0.18
}

/// Snapshot of the pill's geometry and visibility at one instant.
/// `center` is the visual centre of the top pill row in AppKit screen points.
struct PillPose: Equatable {
    var center: CGPoint
    var width: CGFloat
    var scale: CGFloat
    var alpha: CGFloat
    var content: Double
}

/// Pure-math trajectory for the command pill: opening from or closing to the
/// Dock, or blooming/dismissing in place at the top centre.
struct PillTrajectory: Equatable {
    enum Kind: Equatable { case dockOpen, dockClose, barOpen, barClose }

    /// Compact capsule width as the pill lifts off the Dock (`84 * 0.74 ≈ 62 pt`,
    /// matching a macOS Dock icon width while preserving comfortable capsule height).
    static let compactWidth: CGFloat = 84
    static let dockStartScale: CGFloat = 0.74
    static let dockEndScale: CGFloat = 0.70
    static let barCompactWidth: CGFloat = 200
    static let barStartScale: CGFloat = 0.92
    static let barLift: CGFloat = 10

    var kind: Kind
    var start: PillPose
    var end: PillPose
    var duration: Double

    /// Rising out of the Dock icon up to the top-centre bar.
    static func dockOpen(from icon: CGPoint, to rest: CGPoint, barWidth: CGFloat = PopoverView.barWidth) -> PillTrajectory {
        let launch = liftedStart(from: icon, toward: rest, by: 18)
        return PillTrajectory(
            kind: .dockOpen,
            start: PillPose(center: launch, width: compactWidth, scale: dockStartScale, alpha: 0, content: 0),
            end: PillPose(center: rest, width: barWidth, scale: 1, alpha: 1, content: 1),
            duration: PillTiming.dockOpen
        )
    }

    /// Gliding back down into the Dock icon from wherever the pill currently is
    /// (resting or interrupted mid-rise).
    static func dockClose(from current: PillPose, to icon: CGPoint) -> PillTrajectory {
        let target = liftedStart(from: icon, toward: current.center, by: 14)
        return PillTrajectory(
            kind: .dockClose,
            start: current,
            end: PillPose(center: target, width: compactWidth, scale: dockEndScale, alpha: 0, content: 0),
            duration: PillTiming.dockClose
        )
    }

    /// Opened from the menu bar or shortcut: rises gently and widens symmetrically in place.
    static func barOpen(at rest: CGPoint, barWidth: CGFloat = PopoverView.barWidth) -> PillTrajectory {
        let launch = CGPoint(x: rest.x, y: rest.y - barLift)
        return PillTrajectory(
            kind: .barOpen,
            start: PillPose(center: launch, width: barCompactWidth, scale: barStartScale, alpha: 0, content: 0),
            end: PillPose(center: rest, width: barWidth, scale: 1, alpha: 1, content: 1),
            duration: PillTiming.barOpen
        )
    }

    /// Dismissed after an in-place open: softens, contracts slightly, and settles down.
    static func barClose(from current: PillPose) -> PillTrajectory {
        let endCenter = CGPoint(x: current.center.x, y: current.center.y - 8)
        return PillTrajectory(
            kind: .barClose,
            start: current,
            end: PillPose(center: endCenter, width: barCompactWidth, scale: barStartScale, alpha: 0, content: 0),
            duration: PillTiming.barClose
        )
    }

    /// Moves `icon` slightly inward toward `target` so the emerging pill clears
    /// the screen edge instead of starting half-clipped behind it.
    static func liftedStart(from icon: CGPoint, toward target: CGPoint, by offset: CGFloat) -> CGPoint {
        let dx = target.x - icon.x, dy = target.y - icon.y
        let d = hypot(dx, dy)
        guard d > 1 else { return icon }
        let step = min(offset, d * 0.25)
        return CGPoint(x: icon.x + dx / d * step, y: icon.y + dy / d * step)
    }

    func finished(at elapsed: Double) -> Bool { elapsed >= duration }

    func pose(at elapsed: Double) -> PillPose {
        let u = Self.clamp(elapsed / max(duration, 0.001))
        if u <= 0 { return start }
        if u >= 1 { return end }

        switch kind {
        case .dockOpen:
            // Critically-damped spring rise: energetic lift off the Dock as a
            // compact glass capsule, blooming symmetrically into the full bar as
            // it reaches the upper screen, with zero overshoot into the menu bar.
            // Horizontal glides slightly faster so off-centre Dock icons curve
            // cleanly inward and finish straight up into the bar slot.
            let py = Self.critSpring(u, omega: 7.6)
            let px = Self.critSpring(u, omega: 8.6)
            let wu = Self.clamp((u - 0.14) / 0.62)
            let pw = Self.critSpring(wu, omega: 8.4)
            let ps = Self.easeOutCubic(Self.clamp(u / 0.72))
            let pa = Self.smoothstep(0.0, 0.18, u)
            let pc = Self.smoothstep(0.52, 0.86, u)
            return PillPose(
                center: CGPoint(x: Self.lerp(start.center.x, end.center.x, px),
                                y: Self.lerp(start.center.y, end.center.y, py)),
                width: Self.lerp(start.width, end.width, pw),
                scale: Self.lerp(start.scale, end.scale, ps),
                alpha: Self.lerp(start.alpha, end.alpha, pa),
                content: Self.lerp(start.content, end.content, pc)
            )

        case .dockClose:
            // Controls clear right as the bar folds back into the compact capsule,
            // then the capsule glides briskly down and dissolves into the Dock icon.
            let py = Self.easeInOutCubic(Self.clamp((u - 0.08) / 0.92))
            let px = Self.easeInCubic(Self.clamp((u - 0.12) / 0.88))
            let pw = Self.easeInOutCubic(Self.clamp(u / 0.62))
            let ps = Self.easeInOutCubic(u)
            let pa = Self.smoothstep(0.55, 1.0, u)
            let pc = Self.smoothstep(0.0, 0.28, u)
            return PillPose(
                center: CGPoint(x: Self.lerp(start.center.x, end.center.x, px),
                                y: Self.lerp(start.center.y, end.center.y, py)),
                width: Self.lerp(start.width, end.width, pw),
                scale: Self.lerp(start.scale, end.scale, ps),
                alpha: Self.lerp(start.alpha, end.alpha, pa),
                content: Self.lerp(start.content, end.content, pc)
            )

        case .barOpen:
            let p = Self.critSpring(u, omega: 8.5)
            let pa = Self.smoothstep(0.0, 0.35, u)
            let pc = Self.smoothstep(0.25, 0.82, u)
            return PillPose(
                center: CGPoint(x: Self.lerp(start.center.x, end.center.x, p),
                                y: Self.lerp(start.center.y, end.center.y, p)),
                width: Self.lerp(start.width, end.width, p),
                scale: Self.lerp(start.scale, end.scale, p),
                alpha: Self.lerp(start.alpha, end.alpha, pa),
                content: Self.lerp(start.content, end.content, pc)
            )

        case .barClose:
            let p = Self.easeInOutCubic(u)
            let pa = Self.smoothstep(0.15, 1.0, u)
            let pc = Self.smoothstep(0.0, 0.40, u)
            return PillPose(
                center: CGPoint(x: Self.lerp(start.center.x, end.center.x, p),
                                y: Self.lerp(start.center.y, end.center.y, p)),
                width: Self.lerp(start.width, end.width, p),
                scale: Self.lerp(start.scale, end.scale, p),
                alpha: Self.lerp(start.alpha, end.alpha, pa),
                content: Self.lerp(start.content, end.content, pc)
            )
        }
    }

    // MARK: - Curves

    private static func clamp(_ x: Double) -> Double { min(max(x, 0), 1) }

    private static func lerp(_ a: CGFloat, _ b: CGFloat, _ t: Double) -> CGFloat {
        a + (b - a) * CGFloat(t)
    }

    private static func lerp(_ a: Double, _ b: Double, _ t: Double) -> Double {
        a + (b - a) * t
    }

    private static func smoothstep(_ edge0: Double, _ edge1: Double, _ x: Double) -> Double {
        let t = clamp((x - edge0) / max(edge1 - edge0, 0.0001))
        return t * t * (3 - 2 * t)
    }

    private static func easeOutCubic(_ t: Double) -> Double {
        let inv = 1 - t
        return 1 - inv * inv * inv
    }

    private static func easeInCubic(_ t: Double) -> Double { t * t * t }

    private static func easeInOutCubic(_ t: Double) -> Double {
        t < 0.5 ? 4 * t * t * t : 1 - pow(-2 * t + 2, 3) / 2
    }

    /// Normalized critically-damped spring: C1-smooth takeoff, brisk middle,
    /// silky deceleration with zero overshoot.
    private static func critSpring(_ u: Double, omega: Double) -> Double {
        let raw: (Double) -> Double = { t in 1 - (1 + omega * t) * exp(-omega * t) }
        return raw(u) / raw(1)
    }
}

/// Drives a `PillTrajectory` synchronized to the display's refresh rate
/// (120 Hz on ProMotion, 60 Hz otherwise) so the window position, width, scale,
/// and opacity stay locked to one clock with zero handoff or frame drift.
final class PillAnimator: NSObject {
    private let trajectory: PillTrajectory
    private let onFrame: (PillPose) -> Void
    private let onComplete: () -> Void
    private var displayLink: CADisplayLink?
    private var fallbackTimer: Timer?
    private var startTime: CFTimeInterval?
    private var stopped = false

    init(trajectory: PillTrajectory, screen: NSScreen?, onFrame: @escaping (PillPose) -> Void, onComplete: @escaping () -> Void) {
        self.trajectory = trajectory
        self.onFrame = onFrame
        self.onComplete = onComplete
        super.init()
        if let screen {
            let link = screen.displayLink(target: self, selector: #selector(tickLink(_:)))
            link.add(to: .main, forMode: .common)
            displayLink = link
        } else {
            let t = Timer(timeInterval: 1.0 / 120.0, repeats: true) { [weak self] _ in
                self?.step(now: CACurrentMediaTime())
            }
            RunLoop.main.add(t, forMode: .common)
            fallbackTimer = t
        }
    }

    deinit {
        displayLink?.invalidate()
        fallbackTimer?.invalidate()
    }

    func cancel() {
        guard !stopped else { return }
        stopped = true
        displayLink?.invalidate()
        displayLink = nil
        fallbackTimer?.invalidate()
        fallbackTimer = nil
    }

    @objc private func tickLink(_ link: CADisplayLink) {
        step(now: link.targetTimestamp > 0 ? link.targetTimestamp : CACurrentMediaTime())
    }

    private func step(now: CFTimeInterval) {
        guard !stopped else { return }
        let origin = startTime ?? {
            // Start slightly ahead (~1 frame) on the first VSync so the pill moves immediately.
            let t0 = now - 0.008
            startTime = t0
            return t0
        }()
        let elapsed = max(0, now - origin)
        if trajectory.finished(at: elapsed) {
            let done = onComplete
            cancel()
            onFrame(trajectory.end)
            done()
        } else {
            onFrame(trajectory.pose(at: elapsed))
        }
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
