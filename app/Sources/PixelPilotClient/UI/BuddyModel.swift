import AppKit
import Combine
import PixelPilotCore
import QuartzCore
import SwiftUI

/// State of the companion and everything around it (label pill, bubble,
/// confirmation pill, ink). Positions are Quartz global points. Advanced at
/// 60 Hz by `OverlayController`; views read `pose` and the published fields,
/// and are drawn again only when what they show moves (`redraws`).
public final class BuddyModel: ObservableObject {
    public struct Pose: Equatable {
        public var tip: CGPoint = .zero
        public var tilt: Double = 0
        public var scale: Double = 1
        public var breath: Double = 0  // 0...1
        public var trail: [TrailDot] = []
        public var shake: CGFloat = 0
        /// Where it comes back to, beside the user's pointer, while it is away.
        public var home: CGPoint?
        public var time: Double = 0
    }

    public struct TrailDot: Equatable, Identifiable {
        public var id: Int
        public var point: CGPoint
        public var size: CGFloat
        public var alpha: Double
    }

    public struct Bubble: Equatable {
        public enum Style: Equatable { case transcript, say }
        public var text: String
        public var style: Style
        public var start: Double
        var approvalNotice = false
        /// Characters visible at `time` (type-on 22 ms per char, capped 0.9 s).
        public func visible(at time: Double) -> Int {
            guard style == .say else { return text.count }
            let per = min(0.022, 0.9 / Double(max(1, text.count)))
            return min(text.count, max(0, Int((time - start) / per)))
        }
        public func expired(at time: Double) -> Bool {
            guard style == .say else { return false }
            let typed = min(0.9, 0.022 * Double(text.count))
            let words = Double(text.split(separator: " ").count)
            return time > start + typed + 3 + 0.04 * words + Theme.Duration.slow
        }
        public func opacity(at time: Double) -> Double {
            guard style == .say else { return 1 }
            let typed = min(0.9, 0.022 * Double(text.count))
            let words = Double(text.split(separator: " ").count)
            let fadeStart = start + typed + 3 + 0.04 * words
            return time < fadeStart ? 1 : max(0, 1 - (time - fadeStart) / Theme.Duration.slow)
        }
    }

    public struct Confirm: Equatable {
        public var id: String
        public var summary: String
        public var total: Double
        public var start: Double
        public var pausedFor: Double = 0
        public var hoverStart: Double?
        /// Hands-free is on: the card says a spoken yes or no answers too.
        public var voice = false
        /// The brain offered it (`auto_s`): when the time runs out the step
        /// goes ahead, instead of being skipped.
        public var auto = false
        public func remaining(at time: Double) -> Double {
            let paused = pausedFor + (hoverStart.map { time - $0 } ?? 0)
            return max(0, total - (time - start - paused))
        }
        /// The step it asks about, in the card's words ("Press Return").
        public var step: String { ConfirmPill.parts(summary).step }
    }

    /// A drawing on the overlay. Shapes: circle, rect (inspect), highlight,
    /// arrow (from `rect.origin` to `end`), label (a bubble next to `rect`),
    /// text. Fades out over its last `fade` seconds.
    public struct Ink: Identifiable, Equatable {
        public var id = UUID()
        public var shape: String
        public var rect: CGRect  // global points
        public var color: Color
        public var until: Double
        public var text: String?
        /// Arrow head, global points.
        public var end: CGPoint?
        /// Draw only inside these rects (the target app's windows, global
        /// points); nil draws anywhere.
        public var clip: [CGRect]?
        public var fade: Double = 0.8

        public func opacity(at t: Double) -> Double {
            guard fade > 0 else { return t < until ? 1 : 0 }
            return max(0, min(1, (until - t) / fade))
        }
    }

    /// How long Guide ink and points stay up (seconds), fading at the end.
    public static let guideInkSeconds = 6.0

    @Published public var state: BuddyState = .idle
    @Published public var labelText: String = ""
    /// Not published by itself: `advance` says when a new one is worth drawing.
    public private(set) var pose = Pose()
    @Published public var bubble: Bubble?
    @Published public var confirm: Confirm?
    @Published public var micLevel: Double = 0
    @Published public var ink: [Ink] = []
    @Published public var visible = true
    /// Visibility is a preference. Only draw the pointer while it has a job,
    /// including a Guide point that outlasts the task that placed it.
    public var showsPointer: Bool {
        guard visible else { return false }
        switch state {
        case .listening, .thinking, .working, .waiting: return true
        case .idle, .done: return holdUntil != nil
        case .paused, .error: return false
        }
    }
    /// Is any of it on screen now?
    var showsAnything: Bool { showsPointer || showsPill || bubble != nil || !ink.isEmpty }
    /// Something is on screen, on its way, or due at a moment of its own.
    var needsSteps: Bool {
        showsAnything || drawn != nil || flight != nil || lead != nil || !landing.isEmpty || stateReset != nil
    }
    // Hiding the companion must never hide a pending decision.
    var showsPill: Bool { (visible && showsTag) || confirm != nil }
    var displayedBubble: Bubble? {
        guard let bubble, bubble.approvalNotice || (visible && (bubble.style == .say || showsPointer)) else { return nil }
        return bubble
    }
    /// The name tag, or the question in its place: nothing while it rests.
    var showsTag: Bool { confirm != nil || (state != .idle && !labelText.isEmpty) }
    @Published public private(set) var burstStart: Double?
    @Published public private(set) var ripple: (point: CGPoint, time: Double)? {
        didSet {}
    }

    /// Off: the companion never trails the pointer. It waits at `home`, flies
    /// out to act or point, and comes back.
    public var followPointer = true
    /// Where the tip waits when it does not follow the pointer (global
    /// points). `OverlayController` keeps it above the Dock; nil stays put.
    public var home: CGPoint?
    /// Global frame of the visible pill (for click routing), set by the view.
    public var pillRect: CGRect?
    public var onStop: (() -> Void)?
    public var onConfirm: ((String, Bool) -> Void)?
    public var onConfirmExpired: ((String) -> Void)?
    /// Nobody answered a confirmation that goes ahead by itself (`Confirm.auto`).
    public var onConfirmAuto: ((String) -> Void)?

    var flight: Flight?
    var landing: [(Double, () -> Void)] = []
    var velocity = CGPoint.zero
    var lastAdvance: Double = 0
    var lastStateChange: Double = 0
    var errorStart: Double?
    var stateReset: Double?
    var rawLevel: Double = 0
    /// The pose the views drew last, and nil once there is nothing to draw.
    var drawn: Pose?
    /// A companion at rest only breathes, and the bars of its tag swell: less
    /// than a pixel in this time.
    static let restDraw = 1.0 / 16

    public init() {
        let p = Displays.pointer
        pose.tip = CGPoint(x: p.x + Theme.Buddy.restOffset.width, y: p.y + Theme.Buddy.restOffset.height)
    }

    /// Bottom centre of `area` (global points): the widest confirmation pill
    /// and a full bubble both fit on screen there, which a corner cannot do.
    static func homeTip(in area: CGRect) -> CGPoint {
        CGPoint(x: area.midX - Theme.Buddy.tipToCenter.width,
                y: area.maxY - Theme.Buddy.homeInset - Theme.Buddy.tipToCenter.height)
    }

    /// Where the companion waits now: beside the pointer only when it follows it.
    func restTip(pointer: CGPoint) -> CGPoint {
        guard !followPointer else {
            return CGPoint(x: pointer.x + Theme.Buddy.restOffset.width, y: pointer.y + Theme.Buddy.restOffset.height)
        }
        return home ?? pose.tip
    }

    public static var now: Double { CACurrentMediaTime() }

    /// One still moment for OverlayScenes; the time stands at 100.3.
    func sample(tip: CGPoint, pointer: CGPoint, state s: BuddyState, text: String, ask: Bool, bubble b: Bubble?) {
        (state, labelText, bubble, micLevel) = (s, text, b, 0.6)
        if ask { confirm = Confirm(id: "sample", summary: "click 512 300 (button \"Share\")", total: 20, start: 94) }
        (pose.tip, pose.time) = (tip, 100.3)
        if s == .working || s == .waiting {
            pose.home = CGPoint(x: pointer.x + Theme.Buddy.restOffset.width, y: pointer.y + Theme.Buddy.restOffset.height)
        }
    }

    // MARK: - Commands from the session

    public func setLabel(_ label: String, detail: String? = nil) {
        let s = BuddyState(label: label)
        // The brain already resolved the question locally (e.g. a spoken yes).
        // Sending a second "no" here also sent the preview back to the pointer.
        // A blocked or withdrawn line still cancels it via safety.finished.
        if label == "Working" { confirm = nil }
        set(state: s, text: s == .working ? String((detail ?? label).prefix(28)) : (s == .idle ? "" : label))
    }

    public func set(state s: BuddyState, text: String? = nil) {
        let changed = s != state
        state = s
        labelText = text ?? s.word
        if changed {
            lastStateChange = Self.now
            Announcer.shared.announce("2PixelPilot is \(labelText.isEmpty ? "idle" : labelText)")
        }
        errorStart = s == .error ? Self.now : nil
        if s == .done { burstStart = Self.now }
        if s == .paused || s == .error { holdUntil = nil }
        if s == .idle || s == .paused || s == .done || s == .error {
            if bubble?.style == .transcript { bubble = nil }
        }
        stateReset = (s == .error || s == .done || s == .paused) ? Self.now + 4 : nil
        if s != .waiting, let c = confirm {
            // Never drop a pending confirmation silently: the brain is blocked
            // on the reply. Leaving the waiting state answers no.
            confirm = nil
            cancelPreview()  // the previewed line will not run
            onConfirm?(c.id, false)
        }
    }

    /// An explicit stop also ends any Guide point. Ordinary task completion
    /// leaves it in place long enough for the user to follow it.
    public func endActivity() {
        holdUntil = nil
        set(state: .idle)
    }

    /// A few plain words on the pill: 40 characters at most, never cut mid-word.
    public func showError(_ text: String) { set(state: .error, text: CompanionNotice.fit(text)) }

    public func say(_ text: String) { bubble = Bubble(text: text, style: .say, start: Self.now) }
    func approvalExpired() {
        let text = "Approval expired. That step didn't run. Ask again and choose Allow to continue."
        bubble = Bubble(text: text, style: .say, start: Self.now, approvalNotice: true)
        Announcer.shared.announce(text, high: true)
    }
    public func transcript(_ text: String) { bubble = Bubble(text: text, style: .transcript, start: Self.now) }

    /// Who answered the confirmation pill; logged with every approval.
    public enum ConfirmSource: String, Sendable {
        case click, key
        case accessibility = "accessibility action"
        case program  // 2PixelPilot itself: a time-out, a state change, a demo
    }

    /// No approval counts in the first `approveSettle` seconds of a pill: an
    /// input already on its way (a Return from the agent's typed line, a
    /// click near where the pill appears) cannot press it.
    public static let approveSettle = 0.5
    var clock: () -> Double = { BuddyModel.now }
    /// Why the input being handled now cannot be the user's (it was posted
    /// by 2PixelPilot, or the executor is acting), or nil.
    var injectedReason: () -> String? = { BuddyModel.liveInjectedReason() }
    /// Local log lines (approvals and ignored approvals, with their source).
    public var onLog: ((String) -> Void)?

    static func liveInjectedReason() -> String? {
        if let e = (NSApp as NSApplication?)?.currentEvent, InjectedInput.isOurs(e.cgEvent) {
            return "the event was posted by 2PixelPilot"
        }
        return InjectedInput.shared.posting ? "2PixelPilot was posting input" : nil
    }

    /// Why this approval does not count, or nil.
    static func approvalRefusal(sinceShown: Double, injected: String?) -> String? {
        if sinceShown < approveSettle { return "it came less than \(approveSettle) s after the pill appeared" }
        return injected
    }

    public func requestConfirm(id: String, summary: String, countdown: Double, voice: Bool = false, auto: Bool = false) {
        if let previous = confirm {
            guard previous.id != id else { return }  // redelivery cannot restart the timer
            answerConfirm(false)
        }
        if bubble?.approvalNotice == true { bubble = nil }
        confirm = Confirm(id: id, summary: summary, total: max(1, countdown), start: clock(), voice: voice, auto: auto)
        set(state: .waiting, text: "Waiting for you")
        Announcer.shared.announce(Self.confirmAnnouncement(summary: summary, seconds: Int(countdown), auto: auto), high: true)
    }

    /// What VoiceOver hears: what is asked, and what happens with no answer.
    static func confirmAnnouncement(summary: String, seconds: Int, auto: Bool) -> String {
        auto
            ? "2PixelPilot will \(summary.lowercased()) in \(seconds) seconds. Choose Don’t allow to stop it."
            : "2PixelPilot asks to \(summary.lowercased()). Choose Allow within \(seconds) seconds or the step is canceled."
    }

    /// A "no" always counts. A "yes" counts only from the user: never in the
    /// first `approveSettle` seconds, never from input 2PixelPilot posted.
    public func answerConfirm(_ approved: Bool, source: ConfirmSource = .program, id: String? = nil) {
        guard let c = confirm, id == nil || c.id == id else { return }
        if approved {
            let now = clock()
            guard c.remaining(at: now) > 0 else { expire(c); return }
            if let why = Self.approvalRefusal(sinceShown: now - c.start, injected: injectedReason()) {
                onLog?("confirmation \(c.id): approval by \(source.rawValue) ignored: \(why)")
                return
            }
            onLog?("confirmation \(c.id) approved (\(source.rawValue))")
        }
        confirm = nil
        if !approved { cancelPreview() }  // declined or timed out: the previewed line will not run
        onConfirm?(c.id, approved)
        set(state: approved ? .working : .idle)
    }

    private func expire(_ c: Confirm) {
        guard let onConfirmExpired else { answerConfirm(false); return }
        confirm = nil
        cancelPreview()
        set(state: .idle)
        onConfirmExpired(c.id)
    }

    /// A step that was about to go ahead by itself waits `seconds` for a yes,
    /// from now, and is skipped without one. The card stays the same one, so
    /// `start`, which a yes is measured from, does not move.
    func waitForAnswer(_ seconds: Double) {
        guard var c = confirm, c.auto else { return }
        let t = clock()
        c.auto = false
        c.total = max(1, seconds)
        c.pausedFor = t - c.start
        if c.hoverStart != nil { c.hoverStart = t }
        confirm = c
        onLog?("confirmation \(c.id) waits for an answer: the user typed or clicked")
    }

    public func hoverConfirm(_ inside: Bool, id: String? = nil) {
        guard var c = confirm, id == nil || c.id == id else { return }
        let t = clock()
        if inside, c.hoverStart == nil { c.hoverStart = t }
        if !inside, let h = c.hoverStart { c.pausedFor += t - h; c.hoverStart = nil }
        confirm = c
    }

    public func setMicLevel(_ level: Double) { rawLevel = min(1, max(0, level)) }

    public func draw(_ i: Ink) {
        ink.append(i)
        if ink.count > 24 { ink.removeFirst(ink.count - 24) }
    }

    /// `clear`, and Esc: every drawing goes at once.
    public func clearInk() {
        if !ink.isEmpty { ink.removeAll() }
        holdUntil = nil
        if lead?.ink == true { lead = nil }
    }

    /// While set and in the future, the companion stays where it landed
    /// instead of going back to where it waits (a Guide point).
    public private(set) var holdUntil: Double?

    /// Guide: fly to a target and stay there for `hold` seconds. The user's
    /// real pointer never moves: only the overlay does.
    public func point(to target: CGPoint, hold: Double = BuddyModel.guideInkSeconds) {
        fly(to: target)
        holdUntil = Self.now + hold + (flight?.duration ?? 0)
    }

    /// The current flight (or where it parked) is a gate preview: nothing was
    /// clicked, so it lands with no ripple and `cancelPreview` takes it back.
    public private(set) var previewing = false
    /// Whether the current flight ends with a click ripple.
    var flightRipples = true

    /// The gate is deciding a line that acts at `target`: fly there now, as
    /// feedback only. No ripple on landing; the line itself, if it comes,
    /// flies again with the normal `fly(to:)`.
    public func preview(to target: CGPoint) {
        fly(to: target)
        flightRipples = false
        previewing = true
    }

    /// The previewed line will not run (blocked, declined, timed out, stopped,
    /// or dropped by the brain): end the flight and go back to where it waits,
    /// instead of staying parked on a target nothing acts on. No ripple.
    public func cancelPreview(pointer: CGPoint = Displays.pointer) {
        guard previewing else { return }
        previewing = false
        holdUntil = nil
        let rest = restTip(pointer: pointer)
        var p = pose
        p.trail = []
        p.tilt = 0
        p.scale = 1
        if Theme.Motion.reduce {
            p.tip = rest
            flight = nil
        } else {
            flight = Flight.plan(from: p.tip, to: rest, at: Self.now)
        }
        pose = p
        flightRipples = false
    }

    /// Fly the tip to a global point; `then` runs 50 ms after landing (the click).
    public func fly(to target: CGPoint, then: (() -> Void)? = nil) {
        let t = Self.now
        lead = nil  // a pen or a drag it was following would pull it back when this flight lands
        holdUntil = nil
        previewing = false
        flightRipples = true
        objectWillChange.send()  // the overlay may be resting: its steps make the flight, and `then`
        if Theme.Motion.reduce {
            pose.tip = target
            flight = nil
            if let then { landing.append((t + 0.15, then)) }
            return
        }
        flight = Flight.plan(from: pose.tip, to: target, at: t)
        if let then, let f = flight { landing.append((f.startTime + f.duration + 0.05, then)) }
    }

    /// Ink: fly to the start of `points`, then move along them for `duration`
    /// seconds, like a hand holding the pen. Returns when the ink starts
    /// (seconds from now). Reduce Motion: no flight, no trace, 0.
    @discardableResult
    public func trace(_ points: [CGPoint], duration: Double) -> Double {
        guard let first = points.first, !Theme.Motion.reduce else { return 0 }
        fly(to: first)
        let t = Self.now
        let begin = (flight.map { $0.startTime + $0.duration } ?? t) + 0.05
        lead = Lead(points: points, start: begin, duration: duration, ink: true)
        holdUntil = begin + duration + 1.5
        return begin - t
    }

    /// A way the tip is led along at a steady pace, once it has landed on the
    /// first point: the pen's ink, or a drag the pointer made.
    struct Lead: Equatable {
        var points: [CGPoint]
        /// When it sets off.
        var start: Double
        var duration: Double
        /// The pen's (`clear` takes it away); else the pointer's own drag.
        var ink = false

        func finished(at t: Double) -> Bool { t >= start + duration }
        func point(at t: Double) -> CGPoint? {
            finished(at: t) ? points.last : Polyline.point(points, at: (t - start) / max(duration, 0.01))
        }
        /// What is left of it at `t`: where the tip is, then every corner still ahead.
        func rest(at t: Double) -> [CGPoint] { Polyline.rest(points, from: (t - start) / max(duration, 0.01)) }
    }

    var lead: Lead?

    /// The pause where the button went down, before the companion sets off along the drag.
    static let pressDwell = 0.05

    /// A `drag` line: the pointer pressed at `from`, went to `to` and stays
    /// there. The companion flies to `from` as for a click, then goes along
    /// the drag and stops on `to`: on the pointer, not where the drag began.
    /// Reduce Motion: it jumps to `to`.
    public func drag(from: CGPoint, to: CGPoint) {
        if Theme.Motion.reduce { fly(to: to); return }
        let t = Self.now
        var lands = t
        if flight == nil, lead == nil, hypot(pose.tip.x - from.x, pose.tip.y - from.y) < 1 {
            // Already there (the gate's preview landed, or the last stroke ended here).
            holdUntil = nil
            previewing = false
            clickRipple(at: from)
        } else if let f = flight, f.end == from, !f.finished(at: t) {
            // Already on its way there (the gate's preview): that flight lands as the press.
            lead = nil
            holdUntil = nil
            previewing = false
            flightRipples = true
            lands = f.startTime + f.duration
        } else {
            fly(to: from)
            if let f = flight { lands = f.startTime + f.duration }
        }
        lead = Lead(points: [from, to], start: lands + Self.pressDwell,
                    duration: Theme.Buddy.dragDuration(hypot(to.x - from.x, to.y - from.y)))
    }

    /// A `move` with the button down: the pointer goes straight on to `point`.
    /// The companion goes the same way, after whatever is left of the way it
    /// is on, so a shape drawn corner by corner is followed corner by corner.
    /// Reduce Motion: it jumps to `point`.
    public func drag(to point: CGPoint) {
        // With the pen it is not on the pointer: an ordinary flight.
        if Theme.Motion.reduce || lead?.ink == true { fly(to: point); return }
        let t = Self.now
        holdUntil = nil
        previewing = false
        var way = [pose.tip], start = t
        if let f = flight {
            // Still flying to where the button went down.
            way = lead?.points ?? [f.end]
            start = f.startTime + f.duration + Self.pressDwell
        } else if let l = lead {
            way = l.rest(at: t)
            start = max(t, l.start)
        }
        way.append(point)
        lead = Lead(points: way, start: start, duration: Theme.Buddy.dragDuration(Polyline.length(way)))
    }

    /// Async variant for the executor: returns once the Drop has landed.
    public func flyAndLand(to target: CGPoint) async {
        await withCheckedContinuation { (c: CheckedContinuation<Void, Never>) in
            DispatchQueue.main.async { self.fly(to: target) { c.resume() } }
        }
    }

    public func clickRipple(at p: CGPoint) { ripple = (p, Self.now) }

    // MARK: - Frame step

    public func advance(pointer: CGPoint, now t: Double = BuddyModel.now) {
        let dt = lastAdvance == 0 ? 1.0 / 60 : min(0.05, t - lastAdvance)
        lastAdvance = t
        var p = pose
        p.time = t
        // mic level: 40 ms attack, 180 ms release
        let tau = rawLevel > micLevel ? 0.04 : 0.18
        let lv = micLevel + (rawLevel - micLevel) * (1 - exp(-dt / tau))
        if abs(lv - micLevel) > 0.002 { micLevel = lv }

        if let l = lead, t >= l.start, flight.map({ $0.finished(at: t) }) ?? true {
            // The landing fell between two frames: a drag's press still gets its ring.
            if let f = flight, !l.ink, flightRipples { clickRipple(at: f.end) }
            flight = nil  // landed on the first point
            p.tip = l.point(at: t) ?? p.tip
            p.trail = []
            p.tilt = 0
            p.scale = 1
            if l.finished(at: t) { lead = nil }
        } else if let f = flight {
            let pz = f.pose(at: t)
            p.tip = pz.point
            p.tilt = pz.tilt
            p.scale = pz.scale
            p.trail = f.trail(at: t).enumerated().map { TrailDot(id: $0.offset, point: $0.element.0, size: $0.element.1, alpha: $0.element.2) }
            if f.finished(at: t) {
                flight = nil
                p.trail = []
                p.tilt = 0
                p.scale = 1
                if flightRipples { clickRipple(at: f.end) }
            }
        } else if !followPointer, Theme.Motion.reduce, state != .working, state != .waiting, !(holdUntil.map { t < $0 } ?? false) {
            velocity = .zero
            p.tip = restTip(pointer: pointer)
            p.trail = []
        } else if state != .working && state != .waiting && !(holdUntil.map { t < $0 } ?? false) {
            // Critically-damped-ish spring toward where it waits.
            let target = restTip(pointer: pointer)
            if showsAnything {
                let k = 120.0, damp = 2 * sqrt(k) * 0.72
                let ax = k * (target.x - p.tip.x) - damp * velocity.x
                let ay = k * (target.y - p.tip.y) - damp * velocity.y
                velocity = CGPoint(x: velocity.x + ax * dt, y: velocity.y + ay * dt)
                p.tip = CGPoint(x: p.tip.x + velocity.x * dt, y: p.tip.y + velocity.y * dt)
            } else {
                // Nobody sees the way there, and the steps are few: be there.
                velocity = .zero
                p.tip = target
            }
            p.trail = []
        }
        // Away on a task: its place beside the pointer stays marked.
        let away = flight != nil || lead != nil || state == .working || state == .waiting || (holdUntil.map { t < $0 } ?? false)
        p.home = followPointer && away
            ? CGPoint(x: pointer.x + Theme.Buddy.restOffset.width, y: pointer.y + Theme.Buddy.restOffset.height) : nil
        // landing callbacks
        if !landing.isEmpty {
            let due = landing.filter { $0.0 <= t }
            landing.removeAll { $0.0 <= t }
            due.forEach { $0.1() }
        }
        // idle breathing 2 s after the last state change
        if !Theme.Motion.reduce, flight == nil, t - lastStateChange > 2 {
            p.breath = (1 - cos(2 * .pi * (t - lastStateChange - 2) / Theme.Buddy.breathPeriod)) / 2
        } else {
            p.breath = 0
        }
        // error shake: 3 cycles, 6 pt, 0.4 s
        if let e = errorStart, t - e < 0.4, !Theme.Motion.reduce {
            p.shake = 6 * sin((t - e) / 0.4 * 3 * 2 * .pi) * (1 - (t - e) / 0.4)
        } else {
            p.shake = 0
        }
        if let r = stateReset, t > r { stateReset = nil; set(state: .idle, text: "") }
        if let b = bubble, b.expired(at: t) { bubble = nil }
        if let c = confirm, c.remaining(at: t) <= 0, c.auto {
            // The user chose that such a step goes ahead when nobody answers.
            // Not an approval by input, so the rules for those do not apply:
            // it is said as what it is (`ConfirmReply.auto`), and the brain
            // counts it only for a question that offered it.
            confirm = nil
            onLog?("confirmation \(c.id) went ahead after \(Int(c.total)) s without an answer")
            if let onConfirmAuto {
                onConfirmAuto(c.id)
                set(state: .working)
            } else {
                // Nothing to say it to: the step is skipped, as without the offer.
                cancelPreview()
                onConfirm?(c.id, false)
                set(state: .idle)
            }
        } else if let c = confirm, c.remaining(at: t) <= 0 {
            expire(c)
        }
        if ink.contains(where: { $0.until < t }) { ink.removeAll { $0.until < t } }
        if let h = holdUntil, t >= h { holdUntil = nil; velocity = .zero }
        if let r = ripple, t - r.time > 0.6 { ripple = nil }
        if let b = burstStart, t - b > 0.7 { burstStart = nil }
        if redraws(p) { objectWillChange.send() }
        pose = p
    }

    /// Is this step worth drawing? Every one used to be, 60 times a second all
    /// day, over the whole of every screen and mostly with nothing on it. What
    /// is not part of the pose (state, card, bubble, ink) publishes itself.
    private func redraws(_ p: Pose) -> Bool {
        guard showsAnything else {
            defer { drawn = nil }
            return drawn != nil  // once more, to take away what was there
        }
        if let d = drawn, !moves(p, since: d), p.time - d.time < Self.restDraw { return false }
        drawn = p
        return true
    }

    private func moves(_ p: Pose, since d: Pose) -> Bool {
        if flight != nil || lead != nil || ripple != nil || burstStart != nil || confirm != nil || !ink.isEmpty { return true }
        if bubble?.style == .say || state == .thinking || state == .working || state == .waiting { return true }
        var still = d
        still.time = p.time
        still.breath = p.breath
        if hypot(p.tip.x - d.tip.x, p.tip.y - d.tip.y) < 0.1 { still.tip = p.tip }  // the last of the spring
        return p != still
    }
}

/// VoiceOver announcements, throttled to one per 1.5 s (high priority skips the throttle).
public final class Announcer {
    public static let shared = Announcer()
    var last: Double = 0
    public func announce(_ text: String, high: Bool = false) {
        let t = CACurrentMediaTime()
        guard high || t - last > 1.5 else { return }
        last = t
        let priority: NSAccessibilityPriorityLevel = high ? .high : .medium
        NSAccessibility.post(element: NSApp as Any, notification: .announcementRequested,
                             userInfo: [.announcement: text, .priority: priority.rawValue])
    }
}
