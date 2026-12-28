import Combine
import CoreGraphics
import Foundation
import Testing
@testable import PixelPilotClient
@testable import PixelPilotCore

/// A drag leaves the real pointer at its far end. The companion goes the same
/// way and stops there, on the pointer, instead of staying where the drag
/// began. Offline: dry-run posts nothing, and the overlay is never shown.
@Suite(.serialized) struct DragFollowTests {
    static let display = DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1512, heightPt: 982, scale: 1)

    func waitUntil(_ timeout: Double = 3, _ cond: () -> Bool) async {
        let end = Date().addingTimeInterval(timeout)
        while !cond() && Date() < end { try? await Task.sleep(nanoseconds: 5_000_000) }
    }

    /// A session in the middle of a task (the companion stays where it acts).
    @MainActor func session() -> (ClientSession, BuddyModel, Mapping) {
        var cfg = SessionConfig()
        cfg.mode = .dryRun
        cfg.captureEnabled = false
        let overlay = OverlayController()
        let s = ClientSession(config: cfg, overlay: overlay)
        let m = Mapping(shotW: 1512, shotH: 982, display: Self.display)
        s.frames[1] = m
        s.latest = m
        overlay.model.set(state: .working)
        overlay.model.advance(pointer: .zero)
        return (s, overlay.model, m)
    }

    /// Run `lines` as one batch, as the brain sends them, and wait for every result.
    @MainActor func run(_ s: ClientSession, _ lines: [String]) async {
        var done = 0
        s.events.commandDone = { _, _ in done += 1 }
        s.queue = lines.enumerated().map { WireCommand(cmdID: "c\($0.offset)", line: $0.element, frameSeq: 1, mode: "dry-run") }
        s.pump()
        await waitUntil { done == lines.count }
        #expect(done == lines.count)
    }

    /// The frame step at 60 Hz for `seconds`: every place the tip was, in order.
    @MainActor func steps(_ m: BuddyModel, seconds: Double = 4, pointer: CGPoint) -> [CGPoint] {
        let t0 = BuddyModel.now
        return (0...Int(seconds * 60)).map { i in
            m.advance(pointer: pointer, now: t0 + Double(i) / 60)
            return m.pose.tip
        }
    }

    /// Put the companion at rest on `p` (the last place it acted).
    @MainActor func park(_ m: BuddyModel, at p: CGPoint) {
        m.fly(to: p)
        #expect(Self.gap(steps(m, seconds: 2, pointer: p).last ?? .zero, p) < 0.5)
    }

    static func point(_ m: Mapping, _ x: Int, _ y: Int) -> CGPoint {
        let g = m.toGlobal(Double(x), Double(y))
        return CGPoint(x: g.x, y: g.y)
    }

    static func gap(_ a: CGPoint, _ b: CGPoint) -> Double { hypot(a.x - b.x, a.y - b.y) }

    /// How far `p` is from the line through `way`, and how far along it (points).
    static func onWay(_ p: CGPoint, _ way: [CGPoint]) -> (off: Double, along: Double) {
        var best = (off: Double.infinity, along: 0.0), walked = 0.0
        for (a, b) in zip(way, way.dropFirst()) {
            let d = gap(a, b)
            let k = d == 0 ? 0 : min(1, max(0, ((p.x - a.x) * (b.x - a.x) + (p.y - a.y) * (b.y - a.y)) / (d * d)))
            let off = gap(p, CGPoint(x: a.x + (b.x - a.x) * k, y: a.y + (b.y - a.y) * k))
            if off < best.off - 1e-9 { best = (off, walked + d * k) }
            walked += d
        }
        return best
    }

    /// Counts click ripples (a ripple can be set and cleared in one frame step).
    final class Ripples {
        var points: [CGPoint] = []
        var watch: AnyCancellable?
        init(_ m: BuddyModel) { watch = m.$ripple.sink { [weak self] r in if let r { self?.points.append(r.point) } } }
    }

    @MainActor @Test func afterADragTheCompanionRestsOnThePointer() async throws {
        let (s, m, map) = session()
        let from = Self.point(map, 900, 500), to = Self.point(map, 1100, 620)
        await run(s, ["drag 900 500 1100 620"])
        // The drag itself did not wait for the companion: its result is back
        // while the companion is still on its way.
        #expect(m.flight != nil || Theme.Motion.reduce)
        // The real pointer is where the drag let go.
        let tips = steps(m, pointer: to)
        let rest = try #require(tips.last)
        print("drag follow: the drag is \(Int(Self.gap(from, to))) pt long; the companion rests \(Int(Self.gap(rest, to).rounded())) pt from the pointer")
        #expect(Self.gap(rest, to) < 0.5, "the companion rests \(Self.gap(rest, to)) pt from the pointer")
        #expect(m.flight == nil)
        #expect(s.executor.postedCount == 0)  // dry-run
    }

    @MainActor @Test func theCompanionGoesTheWayThePointerWasDragged() async throws {
        guard !Theme.Motion.reduce else { return }
        let (s, m, map) = session()
        park(m, at: CGPoint(x: 600, y: 400))
        let ripples = Ripples(m)
        let from = Self.point(map, 900, 500), to = Self.point(map, 1100, 620)
        await run(s, ["drag 900 500 1100 620"])
        let tips = steps(m, pointer: to)
        // It lands where the button went down, with the click ring there.
        let landed = try #require(tips.firstIndex { Self.gap($0, from) < 0.5 }, "it never reached where the drag began")
        #expect(ripples.points == [from])
        // From there on it stays on the line of the drag and never turns back.
        var along = 0.0
        for p in tips[landed...] {
            let w = Self.onWay(p, [from, to])
            #expect(w.off < 0.5, "\(w.off) pt off the line of the drag")
            #expect(w.along >= along - 1e-6)
            along = w.along
        }
        // No jump: at 60 Hz one step is a few points at most.
        let jumps = zip(tips[landed...], tips[landed...].dropFirst()).map { Self.gap($0, $1) }
        #expect((jumps.max() ?? 0) < 40, "a jump of \(jumps.max() ?? 0) pt in one frame")
        // It is there before the next line of a task would come (they come 1 s or more apart).
        let arrived = try #require(tips.firstIndex { Self.gap($0, to) < 0.5 })
        print("drag follow: on the pointer \(Int(Double(arrived) / 60 * 1000)) ms after the drag line (a flight of \(Int(Double(landed) / 60 * 1000)) ms first)")
        #expect(Double(arrived) / 60 < 1.0 / Theme.Buddy.speed.factor)
    }

    /// The gate took its time and the companion already waits where the drag
    /// begins: it sets off with the pointer, with no flight first.
    @MainActor @Test func fromWhereItAlreadyWaitsItSetsOffAtOnce() async throws {
        guard !Theme.Motion.reduce else { return }
        let (s, m, map) = session()
        let from = Self.point(map, 900, 500), to = Self.point(map, 1100, 620)
        m.preview(to: from)
        #expect(Self.gap(try #require(steps(m, seconds: 2, pointer: from).last), from) < 0.5)
        let ripples = Ripples(m)
        await run(s, ["drag 900 500 1100 620"])
        #expect(m.flight == nil && !m.previewing)
        #expect(ripples.points == [from])
        let tips = steps(m, pointer: to)
        #expect((tips.map { Self.onWay($0, [from, to]).off }.max() ?? 0) < 0.5)
        let arrived = try #require(tips.firstIndex { Self.gap($0, to) < 0.5 })
        print("drag follow: from where it waits, on the pointer \(Int(Double(arrived) / 60 * 1000)) ms after the drag line")
        #expect(Double(arrived) / 60 < 0.45 / Theme.Buddy.speed.factor)
    }

    /// The gate's preview is still flying to where the drag begins: the line
    /// does not start that flight over, and it lands as the press.
    @MainActor @Test func aPreviewOnItsWayIsNotStartedOver() async throws {
        guard !Theme.Motion.reduce else { return }
        let (s, m, map) = session()
        park(m, at: CGPoint(x: 200, y: 200))
        let from = Self.point(map, 900, 500), to = Self.point(map, 1100, 620)
        s.handle(Envelope(type: EventType.safetyStarted, ts: 0,
                          data: ["cmd_id": "c0", "target": ["x": 900, "y": 500, "display": 1], "frame_seq": 1]))
        let preview = try #require(m.flight)
        #expect(preview.end == from && m.previewing)
        let ripples = Ripples(m)
        await run(s, ["drag 900 500 1100 620"])
        #expect(m.flight == preview && !m.previewing)
        let tips = steps(m, pointer: to)
        #expect(ripples.points == [from])
        #expect(Self.gap(try #require(tips.last), to) < 0.5)
    }

    /// The user's own case: a glass drawn with the button held and `move` lines.
    @MainActor @Test func movesWithTheButtonDownAreFollowedCornerByCorner() async throws {
        guard !Theme.Motion.reduce else { return }
        let (s, m, map) = session()
        park(m, at: CGPoint(x: 600, y: 400))
        let xy = [(860, 350), (875, 510), (885, 525), (965, 525), (975, 510), (990, 350)]
        let way = xy.map { Self.point(map, $0.0, $0.1) }
        await run(s, ["move 860 350", "hold mouse left"] + xy.dropFirst().map { "move \($0.0) \($0.1)" } + ["release mouse"])
        let tips = steps(m, pointer: way[way.count - 1])
        let landed = try #require(tips.firstIndex { Self.gap($0, way[0]) < 0.5 }, "it never reached where the button went down")
        var along = 0.0, worst = 0.0
        for p in tips[landed...] {
            let w = Self.onWay(p, way)
            worst = max(worst, w.off)
            #expect(w.along >= along - 1e-6)
            along = w.along
        }
        print("drag follow: with the button down the companion strays \(Int(worst.rounded())) pt from the pointer's way")
        #expect(worst < 0.5, "\(worst) pt off the way the pointer went")
        // Down one side, along the bottom, up the other: it passes each corner.
        for corner in way {
            let nearest = tips[landed...].map { Self.gap($0, corner) }.min() ?? .infinity
            #expect(nearest < 12, "it passed \(nearest) pt from a corner")
        }
        #expect(Self.gap(try #require(tips.last), way[way.count - 1]) < 0.5)
    }

    /// A `move` with the button down in a later turn: the companion is on the
    /// pointer already, and goes straight with it.
    @MainActor @Test func aLaterMoveWithTheButtonDownGoesStraight() async throws {
        guard !Theme.Motion.reduce else { return }
        let (s, m, map) = session()
        let a = Self.point(map, 400, 300), b = Self.point(map, 700, 460)
        await run(s, ["move 400 300", "hold mouse left"])
        #expect(Self.gap(try #require(steps(m, pointer: a).last), a) < 0.5)
        await run(s, ["move 700 460"])
        let tips = steps(m, pointer: b)
        let worst = tips.map { Self.onWay($0, [a, b]).off }.max() ?? 0
        #expect(worst < 0.5, "\(worst) pt off the straight line the pointer took")
        #expect(Self.gap(try #require(tips.last), b) < 0.5)
        await run(s, ["release mouse"])
    }

    /// The next action takes over: the companion leaves the drag and lands on the click.
    @MainActor @Test func aClickAfterADragLandsOnTheClick() async throws {
        let (s, m, map) = session()
        let ripples = Ripples(m)
        let click = Self.point(map, 300, 300)
        await run(s, ["drag 900 500 1100 620", "click 300 300"])
        let rest = try #require(steps(m, pointer: click).last)
        #expect(Self.gap(rest, click) < 0.5)
        if !Theme.Motion.reduce { #expect(ripples.points.last == click) }
    }

    /// A plain `move` (nothing held) flies in its arc as before.
    @MainActor @Test func aPlainMoveStillFlies() async throws {
        guard !Theme.Motion.reduce else { return }
        let (s, m, map) = session()
        let from = CGPoint(x: 100, y: 100), to = Self.point(map, 900, 500)
        m.fly(to: from)
        #expect(Self.gap(try #require(steps(m, seconds: 2, pointer: from).last), from) < 0.5)
        await run(s, ["move 900 500"])
        #expect(m.flight?.end == to)
        let tips = steps(m, pointer: to)
        // An arc, not a straight line.
        #expect((tips.map { Self.onWay($0, [from, to]).off }.max() ?? 0) > 20)
        #expect(Self.gap(try #require(tips.last), to) < 0.5)
    }
}
