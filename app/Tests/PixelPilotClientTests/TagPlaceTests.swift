import AppKit
import SwiftUI
import Testing
@testable import PixelPilotClient

/// The name tag and the question hang in the pointer's notch and turn to the
/// other side near an edge. Wherever the pointer is, they stay on the screen,
/// never cover the tip (where the click lands) and never cover the user's own
/// pointer while the companion rests beside it: a tag takes clicks.
@Suite struct TagPlaceTests {
    let screen = CGSize(width: 1512, height: 982)
    let sizes = [LabelPill.size(state: .working, text: "Working"),
                 LabelPill.size(state: .working, text: String(repeating: "W", count: 28)),
                 LabelPill.size(state: .error, text: String(repeating: "W", count: 40)), ConfirmPill.size]

    /// Every tip on the screen, 7 points apart, and the last points of each edge.
    func tips(_ s: CGSize) -> [CGPoint] {
        let xs = Array(stride(from: CGFloat(0), to: s.width, by: 7)) + [s.width - 1]
        let ys = Array(stride(from: CGFloat(0), to: s.height, by: 7)) + [s.height - 1]
        return xs.flatMap { x in ys.map { CGPoint(x: x, y: $0) } }
    }

    @Test func aTagSitsInTheNotchWhereThereIsRoom() {
        let p = TagPlace.of(tip: CGPoint(x: 400, y: 300), size: CGSize(width: 120, height: 26), screen: screen)
        #expect(p.corner == .topLeading)
        #expect(p.rect(CGSize(width: 120, height: 26)) == CGRect(x: 417, y: 317.5, width: 120, height: 26))
    }

    @Test func aTagNeverCoversTheTipAndStaysOnTheScreen() {
        for screen in [screen, CGSize(width: 1024, height: 640)] {
            var off = 0, covers = 0
            for size in sizes {
                for tip in tips(screen) {
                    let r = TagPlace.of(tip: tip, size: size, screen: screen).rect(size)
                    if r.insetBy(dx: -2, dy: -2).contains(tip) { covers += 1 }  // the 2 points of slack OverlayController adds
                    if !CGRect(origin: .zero, size: screen).contains(r) { off += 1 }
                }
            }
            #expect(covers == 0)
            #expect(off == 0)
        }
    }

    @Test func aTagNeverCoversTheUsersPointerWhileItRests() {
        let rest = Theme.Buddy.restOffset
        var covers = 0
        for size in sizes {
            for tip in tips(screen) {
                let r = TagPlace.of(tip: tip, size: size, screen: screen).rect(size).insetBy(dx: -2, dy: -2)
                if r.contains(CGPoint(x: tip.x - rest.width, y: tip.y - rest.height)) { covers += 1 }
            }
        }
        #expect(covers == 0)
    }

    @MainActor @Test func theSizeUsedToPlaceATagIsItsRealSize() {
        for (state, text) in [(BuddyState.listening, "Listening"), (.working, "Clicking Share"), (.done, "Done"), (.error, "Can't find Search")] {
            let real = NSHostingView(rootView: LabelPill(state: state, text: text, onStop: {})).fittingSize
            let said = LabelPill.size(state: state, text: text)
            #expect(abs(real.width - said.width) <= 2, "\(text): \(real.width) is not \(said.width)")
            #expect(abs(real.height - said.height) <= 1)
        }
        let card = NSHostingView(rootView: ConfirmPill(
            summary: "click 512 300 (button \"A rather long name for a button that takes two whole lines of the card\")",
            remaining: 9, total: 20, onApprove: { _ in }, onCancel: {})).fittingSize
        #expect(card.width == ConfirmPill.size.width)
        #expect(card.height <= ConfirmPill.size.height)
    }

    @Test func theBubbleKeepsClearOfTheTagAndTheQuestion() {
        let bubble = CGSize(width: 306, height: 150)
        var off = 0, clash = 0
        for asking in [false, true] {
            let size = asking ? ConfirmPill.size : sizes[0]
            for tip in tips(screen) {
                let place = TagPlace.of(tip: tip, size: size, screen: screen)
                let at = OverlayRootView.bubblePlace(tip: tip, tag: place.rect(size), asking: asking, leading: place.leading, screen: screen)
                let r = at.rect(bubble)
                if r.minX < 0 || r.maxX > screen.width { off += 1 }
                if r.intersects(place.rect(size)) { clash += 1 }
            }
        }
        #expect(off == 0)
        #expect(clash == 0)
    }

    @Test func itsPlaceIsMarkedOnlyWhileItIsAway() {
        let m = BuddyModel()
        let mouse = CGPoint(x: 100, y: 100)
        m.advance(pointer: mouse, now: 1)
        #expect(m.pose.home == nil)
        m.state = .working
        m.advance(pointer: mouse, now: 1.1)
        #expect(m.pose.home == CGPoint(x: 124, y: 120))
        m.followPointer = false  // it never comes back by itself: no place to mark
        m.advance(pointer: mouse, now: 1.2)
        #expect(m.pose.home == nil)
    }
}
