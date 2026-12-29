import Combine
import CoreGraphics
import Foundation
import Testing
@testable import PixelPilotClient
@testable import PixelPilotCore

/// The companion was drawn 60 times a second all day, over the whole of every
/// screen and mostly with nothing on it. It is drawn when something moves, and
/// steps a few times a second while nothing is on screen. No window here.
@MainActor @Suite(.serialized) struct OverlayRestTests {
    /// How often the views are told to draw during `seconds` of 60 Hz steps.
    final class Draws {
        private(set) var count = 0
        private var sub: AnyCancellable?
        var t = BuddyModel.now
        init(_ m: BuddyModel) { sub = m.objectWillChange.sink { [weak self] _ in self?.count += 1 } }
        func during(_ seconds: Double, _ m: BuddyModel, pointer: (Double) -> CGPoint) -> Int {
            count = 0
            for i in 0..<Int(seconds * 60) {
                t += 1.0 / 60
                m.advance(pointer: pointer(Double(i)), now: t)
            }
            return count
        }
    }
    static let still = CGPoint(x: 400, y: 300)
    static func moving(_ i: Double) -> CGPoint { CGPoint(x: 400 + 4 * i, y: 300 + 2 * i) }

    @Test func nothingIsDrawnWhileNothingIsShown() {
        let m = BuddyModel(), d = Draws(m)
        #expect(d.during(2, m) { _ in Self.still } == 0)
        #expect(d.during(2, m, pointer: Self.moving) == 0)
        // It is beside the pointer all the same, where it is seen next.
        let p = Self.moving(119), rest = Theme.Buddy.restOffset
        #expect(m.pose.tip == CGPoint(x: p.x + rest.width, y: p.y + rest.height))
        // Hidden in Settings: nothing to draw while it listens either.
        m.visible = false
        m.set(state: .listening)
        #expect(d.during(1, m, pointer: Self.moving) == 0)
    }

    @Test func aRestingCompanionIsDrawnLessAndAMovingOneEveryStep() {
        let m = BuddyModel(), d = Draws(m)
        _ = d.during(1, m) { _ in Self.still }
        m.set(state: .listening)
        _ = d.during(3, m) { _ in Self.still }  // settled
        // The bars and the breath go on, in steps of less than a pixel.
        let calm = d.during(2, m) { _ in Self.still }
        #expect((20...34).contains(calm), "\(calm) draws in 2 s")
        #expect(d.during(1, m, pointer: Self.moving) >= 58)
        // What has a movement of its own keeps every step.
        for s in [BuddyState.thinking, .working] {
            m.set(state: s)
            #expect(d.during(1, m) { _ in Self.still } == 60, "\(s)")
        }
        m.requestConfirm(id: "c", summary: "Send", countdown: 20)
        #expect(d.during(1, m) { _ in Self.still } == 60)
    }

    /// A Guide point holds the companion on screen; `clear` ends the hold
    /// without publishing anything, and the step after it takes it away.
    @Test func whatWasShownIsTakenAway() {
        let m = BuddyModel(), d = Draws(m)
        m.point(to: CGPoint(x: 700, y: 500), hold: 60)
        _ = d.during(3, m) { _ in Self.still }
        #expect(m.showsPointer)
        m.clearInk()
        #expect(!m.showsPointer)
        #expect(d.during(1.0 / 60, m) { _ in Self.still } == 1)
        #expect(d.during(1, m) { _ in Self.still } == 0)
    }

    @Test func theStepsRestWhenNothingIsOnScreenAndWakeAtOnce() async {
        let o = OverlayController()
        var steps = 0
        o.onStep = { _ in steps += 1 }
        // The main thread stays free: other tests run on it meanwhile.
        func rested() async -> Bool {
            for _ in 0..<500 where o.pace != OverlayController.restFrame { try? await Task.sleep(for: .milliseconds(10)) }
            return o.pace == OverlayController.restFrame
        }
        func stepped(_ n: Int) async {
            steps = 0
            for _ in 0..<500 where steps < n { try? await Task.sleep(for: .milliseconds(10)) }
        }
        o.start()
        defer { o.hide() }
        #expect(await rested())
        steps = 0
        let from = BuddyModel.now
        await stepped(6)
        #expect(BuddyModel.now - from > 0.35)  // 0.1 s at every frame
        // Each beginning goes back to every frame by itself, before any step.
        func wakes(_ what: String, _ begin: () -> Void, end: () -> Void) async {
            begin()
            #expect(o.pace == OverlayController.frame, "\(what)")
            await stepped(4)
            #expect(steps >= 4 && o.pace == OverlayController.frame, "\(what) goes on")
            end()
            #expect(await rested(), "after \(what)")
        }
        await wakes("a request", { o.model.set(state: .listening) }, end: { o.model.set(state: .idle, text: "") })
        await wakes("the command pill", { o.needsEveryStep = true }, end: { o.needsEveryStep = false })
        await wakes("a bubble", { o.model.say("hello") }, end: { o.model.bubble = nil })
        await wakes("a drawing", {
            try? o.drawing.store.add(DrawItem(spec: DrawSpec(shape: .box), place: DrawPlacement(rect: CGRect(x: 10, y: 10, width: 50, height: 20)),
                                              start: BuddyModel.now))
        }, end: { o.drawing.store.clear(byUser: true) })
        // A flight nobody sees still lands, and its action runs.
        o.model.visible = false
        #expect(await rested())
        var landed = false
        o.model.fly(to: CGPoint(x: 900, y: 500)) { landed = true }
        #expect(o.pace == OverlayController.frame)
        #expect(await rested())
        #expect(landed)
    }
}
