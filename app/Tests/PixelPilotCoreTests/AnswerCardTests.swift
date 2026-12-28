import CoreGraphics
import Testing
@testable import PixelPilotCore

/// Written answers: how long they stay, the pin, and which one makes room.
@Suite struct AnswerCardTests {
    func words(_ n: Int) -> String { (0..<n).map { "word\($0)" }.joined(separator: " ") }

    func answer(_ text: String = "Hi there", at t: Double = 0, request: String? = nil, id: String? = nil, keep: Bool = false) -> DrawItem {
        DrawItem(spec: DrawSpec(shape: .answer, text: text, id: id, keep: keep), place: DrawPlacement(rect: .zero, anchor: .zero),
                 start: t, request: request)
    }

    func texts(_ b: DrawBoard) -> [String] { b.items.compactMap(\.spec.text) }

    @Test func aLongerAnswerStaysLonger() {
        #expect(AnswerTime.life("Yes.") == 8)
        #expect(abs(AnswerTime.life(words(29)) - 12.7) < 0.001)
        #expect(AnswerTime.life(words(60)) == 22)
        #expect(AnswerTime.life(words(400)) == 30)
        // No spaces: still counted in words, not as one.
        #expect(AnswerTime.life(String(repeating: "今日は天気がとても良いです。", count: 12)) > 20)
    }

    @Test func itClosesByItselfAfterItsTime() throws {
        var b = DrawBoard()
        try b.add(answer(words(29)))
        b.expire(at: 12.9)
        #expect(b.items.count == 1 && b.items[0].opacity(at: 12.9) == 1)
        b.expire(at: 0.45 + 12.7 + 0.81)
        #expect(b.items.isEmpty)
    }

    @Test func theNextRequestsAnswerTakesItsPlace() throws {
        var b = DrawBoard()
        let first = answer("one", request: "1")
        try b.add(first)
        #expect(try b.add(answer("two", at: 2, request: "2")) == [first.id])
        #expect(texts(b) == ["two"])
        // Without a request to compare, the new one takes the place too.
        try b.add(answer("three", at: 3))
        try b.add(answer("four", at: 4))
        #expect(texts(b) == ["four"])
    }

    @Test func answersOfOneRequestShowTogetherTwoAtMost() throws {
        var b = DrawBoard()
        for t in ["a", "b", "c"] { try b.add(answer(t, request: "7")) }
        #expect(texts(b) == ["b", "c"])
    }

    @Test func moreAnswersThanTheKeptLimitAreNeverRefused() throws {
        for stay in [false, true] {
            var b = DrawBoard()
            b.setAnswersStay(stay, at: 0)
            for i in 0..<DrawLimits.maxKept { try b.add(DrawItem(spec: DrawSpec(shape: .box, id: "k\(i)", keep: true), place: DrawPlacement(rect: .zero, anchor: .zero), start: 0)) }
            for i in 0..<20 { try b.add(answer("\(i)", at: Double(i), request: "\(i)")) }
            #expect(texts(b) == ["19"] && b.kept == DrawLimits.maxKept)
        }
    }

    @Test func aPinnedAnswerStaysThroughTimeTheNextAnswerAndTheModelsClear() throws {
        var b = DrawBoard()
        let pinned = answer("keep me", request: "1", id: "a")
        try b.add(pinned)
        b.setPinned(id: pinned.id, true, at: 1)
        b.expire(at: 1e6)
        try b.add(answer("next", at: 1e6, request: "2"))
        #expect(texts(b) == ["keep me", "next"])
        b.clear(sparingPinned: true)
        #expect(b.erase(name: "a") == nil && b.erase(touching: CGRect(x: -5, y: -5, width: 10, height: 10)).isEmpty)
        #expect(texts(b) == ["keep me"])
        // New words for the same card keep the pin.
        try b.add(answer("newer", at: 1e6, id: "a"))
        #expect(b.items[0].pinned && b.items[0].keep && texts(b) == ["newer"])
        // Unpinned it gets its reading time; the user's own clear always works.
        b.setPinned(id: b.items[0].id, false, at: 2e6)
        #expect(b.items[0].until == 2e6 + 8)
        b.setPinned(id: b.items[0].id, true, at: 2e6)
        #expect(b.clear().count == 1 && b.items.isEmpty)
    }

    @Test func theModelsKeepWorksLikeAPinUntilTheUserUnpinsIt() throws {
        var b = DrawBoard()
        let kept = answer("kept", request: "1", id: "k", keep: true)
        try b.add(kept)
        try b.add(answer("next", request: "2"))
        #expect(texts(b) == ["kept", "next"] && b.items[0].stays)
        b.setPinned(id: kept.id, false, at: 5)
        #expect(!b.items[0].stays && b.items[0].until == 13)
    }

    @Test func itsTimeStandsStillWhileItIsRead() throws {
        var b = DrawBoard()
        let a = answer(at: 0)  // until 8.45
        try b.add(a)
        b.hold(at: 5, for: 5) { $0.id == a.id }
        #expect(abs(b.items[0].until - 13.45) < 0.001)
        // Caught while it fades: back, with a moment left.
        b.hold(at: 14, for: 0.016) { _ in true }
        #expect(b.items[0].until == 17 && b.items[0].opacity(at: 14) == 1)
        // Someone else's hold leaves it alone.
        b.hold(at: 16, for: 1) { _ in false }
        #expect(b.items[0].until == 17)
    }

    @Test func theSettingAppliesToTheAnswerOnScreen() throws {
        var b = DrawBoard()
        try b.add(answer(at: 0))
        b.setAnswersStay(true, at: 1)
        b.expire(at: 1e6)
        #expect(b.items.count == 1)
        b.setAnswersStay(false, at: 1e6)
        #expect(b.items[0].until == 1e6 + 8)
        b.expire(at: 1e6 + 9)
        #expect(b.items.isEmpty)
    }

    @Test func inkDoesNotPushTheAnswerOut() throws {
        var b = DrawBoard()
        try b.add(answer("stay"))
        for i in 0..<60 { try b.add(DrawItem(spec: DrawSpec(shape: .box), place: DrawPlacement(rect: .zero, anchor: .zero), start: Double(i) / 100)) }
        #expect(texts(b) == ["stay"] && b.items.count == DrawLimits.maxOnScreen)
    }

    @Test func answersInTheCornerNeverCoverEachOther() {
        let screen = CGRect(x: 100, y: 50, width: 1280, height: 800)
        let one = CGSize(width: 380, height: 120)
        #expect(OverlayGeometry.stackCards([one], in: screen)
            == [OverlayGeometry.placeCard(size: one, near: nil, pointer: .zero, in: screen)])
        let sizes = [120.0, 300, 416, 200, 90].map { CGSize(width: 380, height: $0) }
        let rects = OverlayGeometry.stackCards(sizes, in: screen)
        #expect(rects[1].minX == rects[0].minX && rects[1].minY == rects[0].maxY + 10)
        #expect(rects[2].maxX == rects[0].minX - 10 && rects[2].minY == rects[0].minY)  // no room under: the next column
        for (i, r) in rects.enumerated() {
            #expect(screen.contains(r), "\(i): \(r)")
            for other in rects[(i + 1)...] { #expect(!r.intersects(other), "\(r) and \(other)") }
        }
    }
}
