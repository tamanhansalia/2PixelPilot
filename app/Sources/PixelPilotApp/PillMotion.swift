import AppKit
import os
import PixelPilotClient
import PixelPilotCore
import SwiftUI

// How the command pill comes and goes. Opened from the Dock, the glass pill
// itself rises directly out of this app's Dock icon and sweeps smoothly to the
// top centre — starting as a compact capsule around the two-pointer mark,
// widening symmetrically into the full bar as it settles, and fading its
// controls in cleanly once there is room. Close sweeps it back into the same
// Dock icon. Opened from the menu bar or shortcut, it blooms cleanly in place.
// With Reduce Motion nothing moves: it is there, or gone.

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
    static let dockOpen = 0.52
    static let dockClose = 0.38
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

/// Pure-math trajectory for the command pill: rising directly out of this app's
/// Dock icon to the top centre (and sweeping back into it on close), or
/// blooming/dismissing in place when opened from the menu bar or shortcut.
struct PillTrajectory: Equatable {
    enum Kind: Equatable { case dockOpen, dockClose, barOpen, barClose }

    /// Compact capsule width at the Dock icon (`64 * 0.72 ≈ 46 pt`, closely
    /// matching a macOS Dock icon tile while keeping comfortable pill height).
    static let compactWidth: CGFloat = 64
    static let dockStartScale: CGFloat = 0.72
    static let dockEndScale: CGFloat = 0.72
    static let barCompactWidth: CGFloat = 200
    static let barStartScale: CGFloat = 0.92
    static let barLift: CGFloat = 10

    var kind: Kind
    var start: PillPose
    var end: PillPose
    var duration: Double

    /// Rising directly out of the Dock icon up to the top-centre bar.
    static func dockOpen(from icon: CGPoint, to rest: CGPoint, barWidth: CGFloat = PopoverView.barWidth) -> PillTrajectory {
        let launch = liftedStart(from: icon, toward: rest, by: 10)
        return PillTrajectory(
            kind: .dockOpen,
            start: PillPose(center: launch, width: compactWidth, scale: dockStartScale, alpha: 0, content: 0),
            end: PillPose(center: rest, width: barWidth, scale: 1, alpha: 1, content: 1),
            duration: PillTiming.dockOpen
        )
    }

    /// Sweeping back down into the Dock icon from wherever the pill currently is
    /// (resting or interrupted mid-rise).
    static func dockClose(from current: PillPose, to icon: CGPoint) -> PillTrajectory {
        let target = liftedStart(from: icon, toward: current.center, by: 8)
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

    /// Moves `icon` slightly inward toward `target` so the emerging pill sits
    /// cleanly on the icon without starting half-clipped behind the screen edge.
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
            // Lifts straight out of the Dock icon while already opaque, then
            // sweeps smoothly along a clean arc into the top-centre bar slot.
            // Leading on the primary axis keeps takeoff visibly anchored to the icon.
            let verticalPrimary = abs(end.center.y - start.center.y) >= abs(end.center.x - start.center.x)
            let lead = Self.cubicBezier(u, 0.24, 0.08, 0.18, 1.0)
            let follow = Self.cubicBezier(Self.clamp((u - 0.06) / 0.90), 0.30, 0.0, 0.22, 1.0)
            let px = verticalPrimary ? follow : lead
            let py = verticalPrimary ? lead : follow
            let pw = Self.cubicBezier(Self.clamp((u - 0.16) / 0.56), 0.20, 0.0, 0.16, 1.0)
            let ps = Self.easeOutCubic(Self.clamp(u / 0.75))
            let pa = Self.smoothstep(0.0, 0.10, u)
            let pc = Self.smoothstep(0.58, 0.88, u)
            return PillPose(
                center: CGPoint(x: Self.lerp(start.center.x, end.center.x, px),
                                y: Self.lerp(start.center.y, end.center.y, py)),
                width: Self.lerp(start.width, end.width, pw),
                scale: Self.lerp(start.scale, end.scale, ps),
                alpha: Self.lerp(start.alpha, end.alpha, pa),
                content: Self.lerp(start.content, end.content, pc)
            )

        case .dockClose:
            // Controls clear while the bar folds into the compact capsule, then
            // it sweeps across and tucks straight back into the Dock icon.
            let verticalPrimary = abs(end.center.y - start.center.y) >= abs(end.center.x - start.center.x)
            let primary = Self.cubicBezier(Self.clamp((u - 0.08) / 0.92), 0.42, 0.0, 0.28, 1.0)
            let secondary = Self.cubicBezier(Self.clamp((u - 0.08) / 0.82), 0.35, 0.0, 0.25, 1.0)
            let px = verticalPrimary ? secondary : primary
            let py = verticalPrimary ? primary : secondary
            let pw = Self.easeInOutCubic(Self.clamp(u / 0.58))
            let ps = Self.easeInOutCubic(u)
            let pa = Self.smoothstep(0.76, 1.0, u)
            let pc = Self.smoothstep(0.0, 0.24, u)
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

    private static func easeInOutCubic(_ t: Double) -> Double {
        t < 0.5 ? 4 * t * t * t : 1 - pow(-2 * t + 2, 3) / 2
    }

    /// Standard CSS / CoreAnimation cubic-bezier easing curve `(p1x, p1y, p2x, p2y)`.
    private static func cubicBezier(_ t: Double, _ p1x: Double, _ p1y: Double, _ p2x: Double, _ p2y: Double) -> Double {
        var lo = 0.0, hi = 1.0
        for _ in 0..<18 {
            let m = 0.5 * (lo + hi)
            let inv = 1 - m
            let x = 3 * inv * inv * m * p1x + 3 * inv * m * m * p2x + m * m * m
            if x < t { lo = m } else { hi = m }
        }
        let m = 0.5 * (lo + hi), inv = 1 - m
        return 3 * inv * inv * m * p1y + 3 * inv * m * m * p2y + m * m * m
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
///
/// Uses capped per-frame `dt` accumulation so an initial Metal/Liquid Glass
/// first-commit stall never skips the takeoff frames out of the Dock icon.
final class PillAnimator: NSObject {
    private let trajectory: PillTrajectory
    private let onFrame: (PillPose) -> Void
    private let onComplete: () -> Void
    private var displayLink: CADisplayLink?
    private var fallbackTimer: Timer?
    private var lastTick: CFTimeInterval?
    private var elapsed: Double = 0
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
        if let prev = lastTick {
            let dt = min(max(now - prev, 1.0 / 240.0), 1.0 / 30.0)
            elapsed += dt
        } else {
            // First VSync tick: advance a single tiny beat so the pill starts visibly at the icon.
            elapsed = 0.012
        }
        lastTick = now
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
    /// Cached last-found Dock tile frame on screen (AppKit points), so closing
    /// or rapid clicks keep the icon's exact position even while the Dock animates.
    private static var lastFrame: CGRect?

    /// The icon's centre on screen (AppKit points): live Dock tile via
    /// Accessibility first, then cached tile, then the pointer near the Dock
    /// edge, else the middle of the Dock's edge of `screen`.
    static func center(on screen: NSScreen, pointer: CGPoint? = nil) -> CGPoint {
        if let f = frame() {
            lastFrame = f
            if screen.frame.insetBy(dx: -80, dy: -80).contains(CGPoint(x: f.midX, y: f.midY)) {
                return clamp(CGPoint(x: f.midX, y: f.midY), to: screen.frame)
            }
        }
        if let f = lastFrame, screen.frame.insetBy(dx: -80, dy: -80).contains(CGPoint(x: f.midX, y: f.midY)) {
            return clamp(CGPoint(x: f.midX, y: f.midY), to: screen.frame)
        }
        return guess(frame: screen.frame, visible: screen.visibleFrame, pointer: pointer)
    }

    private static func clamp(_ p: CGPoint, to f: CGRect) -> CGPoint {
        CGPoint(x: min(max(p.x, f.minX), f.maxX), y: min(max(p.y, f.minY), f.maxY))
    }

    static func guess(frame f: CGRect, visible v: CGRect, pointer: CGPoint?) -> CGPoint {
        let left = v.minX - f.minX, right = f.maxX - v.maxX, bottom = v.minY - f.minY
        if left > max(right, bottom), left > 0 {
            if let p = pointer, f.contains(p) {
                if p.x < v.minX { return p }
                if p.x < v.minX + 56 { return CGPoint(x: f.minX + left / 2, y: p.y) }
            }
            return CGPoint(x: f.minX + left / 2, y: f.midY)
        }
        if right > bottom, right > 0 {
            if let p = pointer, f.contains(p) {
                if p.x > v.maxX { return p }
                if p.x > v.maxX - 56 { return CGPoint(x: f.maxX - right / 2, y: p.y) }
            }
            return CGPoint(x: f.maxX - right / 2, y: f.midY)
        }
        // Bottom Dock (visible or auto-hidden). Allow a generous margin above
        // `v.minY` for magnified icons, auto-hidden Dock reveal, or slight upward
        // pointer motion between the click and the reopen Apple Event.
        if let p = pointer, f.contains(p) {
            if p.y < max(v.minY, f.minY + 4) { return p }
            let band = max(bottom, 64) + 56
            if p.y < f.minY + band {
                return CGPoint(x: p.x, y: bottom > 0 ? f.minY + bottom / 2 : f.minY + 24)
            }
        }
        return CGPoint(x: f.midX, y: f.minY + bottom / 2)
    }

    static let log = Logger(subsystem: "io.github.tamanhansalia.pixelpilot", category: "dock")

    /// The icon's frame (AppKit points), read from the Dock through
    /// Accessibility; nil without that permission.
    static func frame() -> CGRect? {
        guard AXIsProcessTrusted(),
              let dock = NSRunningApplication.runningApplications(withBundleIdentifier: "com.apple.dock").first else { return nil }
        let app = AXNode.application(pid: dock.processIdentifier)
        AXUIElementSetMessagingTimeout(app.element, 0.4)
        let listItems = app.children.filter { $0.role == kAXListRole }.flatMap(\.children)
        let mine = normalizedPath(Bundle.main.bundleURL)
        let names = appCandidateNames()

        func match(in candidates: [AXNode]) -> AXNode? {
            candidates.first { urlPath(of: $0) == mine }
                ?? candidates.first {
                    ($0.subrole == "AXApplicationDockItem" || $0.role == "AXDockItem")
                        && (names.contains($0.title) || names.contains($0.label))
                }
        }

        var item = match(in: listItems)
        if item == nil {
            // Fallback for nested Dock hierarchies: walk a bounded tree for AXDockItems.
            var found: [AXNode] = []
            var stack = app.children
            var seen = 0
            while let n = stack.popLast(), seen < 300 {
                seen += 1
                if n.role == "AXDockItem" {
                    found.append(n)
                } else {
                    stack.append(contentsOf: n.children)
                }
            }
            item = match(in: found)
        }
        guard let item, let f = item.frame, f.width >= 4, f.height >= 4, let main = NSScreen.screens.first else {
            log.debug("DockIcon.frame: miss mine=\(mine, privacy: .public)")
            return nil
        }
        let appKit = CGRect(x: f.minX, y: main.frame.maxY - f.maxY, width: f.width, height: f.height)
        log.debug("DockIcon.frame: hit title=\(item.title, privacy: .public) rect=\(NSStringFromRect(appKit), privacy: .public)")
        return appKit
    }

    private static func normalizedPath(_ url: URL) -> String {
        url.resolvingSymlinksInPath().standardizedFileURL.path
    }

    private static func urlPath(of node: AXNode) -> String? {
        guard let raw = node.attr(kAXURLAttribute) else { return nil }
        if let u = raw as? URL { return normalizedPath(u) }
        if let s = raw as? String, let u = URL(string: s) { return normalizedPath(u) }
        return nil
    }

    private static func appCandidateNames() -> Set<String> {
        let info = Bundle.main.infoDictionary
        let raw: [String?] = [
            AppIdentity.current.name,
            info?["CFBundleDisplayName"] as? String,
            info?["CFBundleName"] as? String,
            NSRunningApplication.current.localizedName,
            Bundle.main.bundleURL.deletingPathExtension().lastPathComponent,
        ]
        return Set(raw.compactMap { $0 }.filter { !$0.isEmpty })
    }
}
