import CoreGraphics
import Foundation
import Testing
@testable import PixelPilotClient

/// With "Follow my cursor when idle" off the companion does not trail the
/// pointer: it waits in one place, flies out to act, and comes back.
@MainActor @Suite struct CompanionHomeTests {
    /// `seconds` of 60 Hz frames while the pointer keeps moving.
    func run(_ m: BuddyModel, from t0: Double, seconds: Double) -> Double {
        var t = t0
        for i in 0..<Int(seconds * 60) {
            t += 1.0 / 60
            m.advance(pointer: CGPoint(x: 40 + 5 * Double(i), y: 30 + 3 * Double(i)), now: t)
        }
        return t
    }

    func near(_ a: CGPoint, _ b: CGPoint) -> Bool { abs(a.x - b.x) < 1 && abs(a.y - b.y) < 1 }

    @Test func aMovingPointerNeverMovesIt() {
        let m = BuddyModel()
        m.followPointer = false
        let home = CGPoint(x: 700, y: 800)
        m.home = home
        var t = run(m, from: BuddyModel.now, seconds: 3)
        #expect(near(m.pose.tip, home))
        for s in [BuddyState.listening, .thinking, .paused, .idle] {
            m.set(state: s)
            t = run(m, from: t, seconds: 1)
            #expect(near(m.pose.tip, home), "\(s)")
        }
    }

    @Test func itFliesToATargetAndComesBack() {
        let m = BuddyModel()
        m.followPointer = false
        let home = CGPoint(x: 700, y: 800), target = CGPoint(x: 200, y: 150)
        m.home = home
        m.set(state: .working)
        m.fly(to: target)
        var t = run(m, from: BuddyModel.now, seconds: 3)
        #expect(near(m.pose.tip, target), "it stays on the target while working")
        m.set(state: .idle)
        t = run(m, from: t, seconds: 3)
        #expect(near(m.pose.tip, home))
    }

    @Test func aPreviewThatWillNotRunReturnsHome() {
        let m = BuddyModel()
        m.followPointer = false
        let home = CGPoint(x: 700, y: 800)
        m.home = home
        m.preview(to: CGPoint(x: 200, y: 150))
        m.cancelPreview(pointer: .zero)
        _ = run(m, from: BuddyModel.now, seconds: 3)
        #expect(near(m.pose.tip, home))
    }

    @Test func followingIsStillThereWhenTurnedOn() {
        let m = BuddyModel()
        m.followPointer = true
        var t = BuddyModel.now
        for _ in 0..<240 {
            t += 1.0 / 60
            m.advance(pointer: CGPoint(x: 300, y: 200), now: t)
        }
        let rest = Theme.Buddy.restOffset
        #expect(near(m.pose.tip, CGPoint(x: 300 + rest.width, y: 200 + rest.height)))
    }

    /// The name tag, a question with its buttons and a bubble all fit on the
    /// screen where it waits, above a Dock of any usual size or none.
    @Test func theQuestionAndTheBubbleFitAtHome() {
        for screen in [CGSize(width: 1280, height: 831), CGSize(width: 1920, height: 1080)] {
            for dock in [CGFloat(0), 60, 100] {
                let whole = CGRect(origin: .zero, size: screen)
                let area = CGRect(x: 0, y: 25, width: screen.width, height: screen.height - 25 - dock)
                let tip = BuddyModel.homeTip(in: area)
                #expect(area.contains(tip))
                let bubble = CGSize(width: 306, height: 150)
                for (size, asking) in [(LabelPill.size(state: .working, text: "Working"), false), (ConfirmPill.size, true)] {
                    let place = TagPlace.of(tip: tip, size: size, screen: screen)
                    #expect(whole.contains(place.rect(size)))
                    let said = OverlayRootView.bubblePlace(tip: tip, tag: place.rect(size), asking: asking,
                                                           leading: place.leading, screen: screen).rect(bubble)
                    #expect(whole.contains(said))
                    #expect(!said.intersects(place.rect(size)))
                }
            }
        }
    }
}
