import CoreGraphics
import Foundation
import Testing
@testable import PixelPilotClient
@testable import PixelPilotCore

/// Written answers on screen: what holds one open, and how one comes back.
/// Offline: no shown windows; the clock is the test's own.
@MainActor @Suite struct AnswerCardClientTests {
    /// A store on a clock of its own: nobody speaks, no VoiceOver, unless set.
    final class Rig {
        let store = DrawingStore()
        var t = 1000.0
        var aloud = false, voiceOver = false
        var pointer = CGPoint(x: 5, y: 5)
        var over: String?
        init() {
            store.isReadingAloud = { [unowned self] in aloud }
            store.isVoiceOverOn = { [unowned self] in voiceOver }
        }

        @discardableResult
        func show(_ text: String = "Hi", request: String? = nil, keep: Bool = false) throws -> String {
            let it = DrawItem(spec: DrawSpec(shape: .answer, text: text, keep: keep), place: DrawPlacement(rect: .zero, anchor: .zero),
                              start: t, request: request)
            try store.add(it)
            store.tick(t)  // `add` read the real clock
            return it.id
        }

        /// The overlay's loop, ten frames a second.
        func run(_ seconds: Double) {
            for _ in 0..<Int((seconds * 10).rounded()) {
                t += 0.1
                store.tick(t)
                store.track(pointer: pointer, over: over, at: t)
            }
        }
    }

    @Test func itClosesAloneAndTheWordsAreKept() throws {
        let r = Rig()
        var events = 0
        var heard: [String] = []
        r.store.onEvent = { _ in events += 1 }
        r.store.onAnswer = { heard.append($0) }
        try r.show("The meeting is at 3.")
        r.run(8)
        #expect(r.store.items.count == 1)
        r.run(2)
        #expect(r.store.items.isEmpty && events == 0)  // nobody dismissed it: the brain hears nothing
        #expect(r.store.lastAnswer == "The meeting is at 3." && heard == ["The meeting is at 3."])
    }

    @Test func thePointerOnTheCardHoldsIt() throws {
        let r = Rig()
        let id = try r.show()
        r.run(6)
        (r.pointer, r.over) = (CGPoint(x: 900, y: 80), id)
        r.run(60)
        #expect(r.store.items.count == 1)
        (r.pointer, r.over) = (CGPoint(x: 5, y: 5), nil)
        r.run(2.5)
        #expect(r.store.items.count == 1)  // what was left of its time, never less than a moment
        r.run(2)
        #expect(r.store.items.isEmpty)
    }

    @Test func aPointerThatLayThereBeforeTheCardCameDoesNot() throws {
        let r = Rig()
        r.pointer = CGPoint(x: 900, y: 80)
        r.run(1)
        r.over = try r.show()
        r.run(10)
        #expect(r.store.items.isEmpty)
        // It moves on the next card: now it counts.
        r.over = try r.show()
        r.run(1)
        r.pointer.x += 3
        r.run(30)
        #expect(r.store.items.count == 1)
    }

    @Test func itWaitsForTheVoiceButNotForever() throws {
        let r = Rig()
        r.aloud = true
        try r.show()
        r.run(40)
        #expect(r.store.items.count == 1)
        r.aloud = false
        r.run(2)
        #expect(r.store.items.count == 1)
        r.run(12)
        #expect(r.store.items.isEmpty)
        // A voice that never says it ended.
        r.aloud = true
        try r.show()
        r.run(AnswerTime.longestAloud + 12)
        #expect(r.store.items.isEmpty)
    }

    @Test func voiceOverKeepsItOpen() throws {
        let r = Rig()
        r.voiceOver = true
        try r.show()
        r.run(300)
        #expect(r.store.items.count == 1)
    }

    @Test func thePinKeepsItAndEscClearsIt() throws {
        let r = Rig()
        let id = try r.show()
        r.store.setPinned(id: id, true, at: r.t)
        r.run(120)
        r.store.clear(byUser: false)  // the model's own clear
        #expect(r.store.items.map(\.id) == [id])
        r.store.clear(byUser: true)
        #expect(r.store.items.isEmpty)
    }

    @Test func unpinningAnAnswerTheModelKeptFreesItsPlaceThere() throws {
        let r = Rig()
        var events: [DrawEvent] = []
        r.store.onEvent = { events.append($0) }
        let id = try r.show(keep: true)
        r.store.setPinned(id: id, false, at: r.t)
        #expect(events == [DrawEvent(kind: .dismissed, byUser: true)])
        r.run(10)
        #expect(r.store.items.isEmpty)
    }

    @Test func turningDrawingOffClosesAPinnedAnswerToo() throws {
        let r = Rig()
        r.store.setPinned(id: try r.show(), true, at: r.t)
        r.store.setPaused(true)
        #expect(r.store.items.isEmpty)
    }

    @Test func theLastAnswerComesBackWithItsFullTime() throws {
        let r = Rig()
        r.store.showLastAnswer(at: .zero, now: r.t)
        #expect(r.store.items.isEmpty)  // none yet
        try r.show("First.", request: "1")
        try r.show("Second.", request: "1")
        #expect(r.store.lastAnswer == "First.\n\nSecond.")  // one request, two cards
        try r.show("Other.", request: "2")
        #expect(r.store.lastAnswer == "Other.")
        r.run(12)
        #expect(r.store.items.isEmpty)
        r.store.showLastAnswer(at: .zero, now: r.t)
        r.store.showLastAnswer(at: .zero, now: r.t)  // twice: still one card
        #expect(r.store.items.map(\.spec.text) == ["Other."])
        r.run(8)
        #expect(r.store.items.count == 1)
        r.store.setPinned(id: r.store.items[0].id, true, at: r.t)
        r.store.showLastAnswer(at: .zero, now: r.t)  // pinned already: not a second one
        #expect(r.store.items.count == 1)
    }

    @Test func cardsAreLaidOutUnderEachOtherByTheirRealHeight() throws {
        let screen = CGRect(x: 0, y: 0, width: 1280, height: 800)
        func item(_ text: String) -> DrawItem {
            DrawItem(spec: DrawSpec(shape: .answer, text: text), place: DrawPlacement(rect: .zero, anchor: .zero), start: 0)
        }
        let a = item("One"), b = item("Two")
        let alone = DrawMetrics.cardRects([a], bounds: screen, pointer: .zero)[a.id]
        #expect(alone == DrawMetrics.cardRect(for: a, bounds: screen, pointer: .zero))  // one card: where it always was
        let frames = [a.id: CGRect(x: 884, y: 40, width: 380, height: 77)]
        let rects = DrawMetrics.cardRects([a, b], bounds: screen, pointer: .zero, frames: frames)
        #expect(rects[b.id]?.minY == 40 + 77 + 10 && rects[b.id]?.minX == rects[a.id]?.minX)
    }

    /// The whole way from the brain's line: the answers of one task show
    /// together, the next task's takes their place.
    @Test func aSessionTellsAnswersOfOneTaskFromTheNext() async throws {
        var cfg = SessionConfig()
        cfg.mode = .guide
        cfg.inputTap = false
        let s = ClientSession(config: cfg, overlay: OverlayController())
        let store = try #require(s.overlay?.drawing.store)
        var done = 0
        s.events.commandDone = { _, out in if out.ok { done += 1 } }
        func answer(_ text: String, task: String) async {
            s.taskID = task
            s.queue.append(WireCommand(cmdID: UUID().uuidString, line: "answer \"\(text)\"", mode: "guide"))
            s.pump()
            let (want, end) = (done + 1, Date().addingTimeInterval(3))
            while done < want, Date() < end { try? await Task.sleep(nanoseconds: 10_000_000) }
        }
        await answer("one", task: "1")
        await answer("two", task: "1")
        #expect(store.items.map(\.spec.text) == ["one", "two"])
        await answer("three", task: "2")
        #expect(store.items.map(\.spec.text) == ["three"] && done == 3)
    }
}
