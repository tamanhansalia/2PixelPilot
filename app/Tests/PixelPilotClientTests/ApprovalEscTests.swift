import Foundation
import Testing
@testable import PixelPilotClient
@testable import PixelPilotCore

/// The card says "Esc stops it". Its window never has the keyboard while
/// another app is in front, so the key is heard by the input tap, and one Esc
/// has to be a no: before, the step went ahead when the countdown ended.
@Suite struct ApprovalEscTests {
    final class Sent { var replies: [JSONValue] = [] }

    /// A session as the app starts it, with a tap that hears only what the
    /// test feeds it, and no brain. The overlay is never shown.
    @MainActor static func session(_ mode: InputMode = .drive) -> (ClientSession, UserInputTap, Sent) {
        var cfg = SessionConfig()
        cfg.brainURL = URL(string: "ws://127.0.0.1:9/v1/session")!  // nothing listens here
        cfg.mode = mode
        cfg.driveConsent = true
        cfg.captureEnabled = false
        cfg.confirmCountdown = 20
        let s = ClientSession(config: cfg, overlay: OverlayController())
        s.makeTap = { InputTapStartTests.tap($0, enabled: true) }
        s.start()
        s.connection.onClose = nil  // the refused connection must not answer the card
        let sent = Sent()
        s.connection.sentTap = { if $0.type == EventType.confirmReply { sent.replies.append($0.data) } }
        s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": "Waiting for you"]))
        return (s, s.tap!, sent)
    }

    @MainActor static func ask(_ s: ClientSession, auto: Bool) {
        var data: [String: JSONValue] = ["confirm_id": "q", "summary": "Click button \"Delete\"", "countdown_s": 60]
        if auto { data["auto_s"] = 5 }
        s.handle(Envelope(type: EventType.confirmRequest, ts: 0, data: .object(data)))
    }

    /// The tap reports to the main queue: let it.
    @MainActor static func press(_ tap: UserInputTap, _ inputs: ObservedInput...) async {
        inputs.forEach { tap.handle($0) }
        await withCheckedContinuation { c in DispatchQueue.main.async { c.resume() } }
    }

    static func esc(_ t: Double, ours: Bool = false) -> ObservedInput {
        ObservedInput(kind: .keyDown, keyCode: Keys.escapeKeyCode, userData: ours ? PixelPilot.eventTag : 0, time: t)
    }

    @MainActor @Test func oneEscIsANo() async throws {
        for auto in [true, false] {
            let (s, tap, sent) = Self.session()
            defer { s.close() }
            Self.ask(s, auto: auto)
            #expect(s.overlay?.model.confirm?.auto == auto)
            await Self.press(tap, Self.esc(1, ours: true))  // the agent's own Esc answers nothing
            #expect(s.overlay?.model.confirm != nil && sent.replies.isEmpty)
            await Self.press(tap, Self.esc(2))
            #expect(s.overlay?.model.confirm == nil)
            #expect(sent.replies.count == 1 && sent.replies.first?["approved"]?.bool == false)
            // The countdown is over with it: nothing goes ahead later.
            s.overlay?.model.advance(pointer: .zero, now: BuddyModel.now + 30)
            #expect(sent.replies.count == 1 && !s.stopped)
        }
    }

    /// Typing, or a click somewhere else, while the card counts down: it waits for a yes.
    @MainActor @Test func theUsersOwnInputTurnsTheCountdownIntoAQuestion() async throws {
        for input in [ObservedInput(kind: .keyDown, keyCode: 0, time: 1), ObservedInput(kind: .mouseDown, time: 1, x: 900, y: 700)] {
            let (s, tap, sent) = Self.session()
            defer { s.close() }
            let m = try #require(s.overlay?.model)
            var now = 100.0
            m.clock = { now }
            Self.ask(s, auto: true)
            m.pillRect = CGRect(x: 100, y: 100, width: 340, height: 170)
            // Moving the mouse, a click on the card, and what the agent posts change nothing.
            await Self.press(tap, ObservedInput(kind: .mouseMove, time: 0.5, x: 5, y: 5), ObservedInput(kind: .mouseDown, time: 0.5, x: 200, y: 200),
                             ObservedInput(kind: .keyDown, keyCode: 0, userData: PixelPilot.eventTag, time: 0.5))
            #expect(m.confirm?.auto == true)
            now += 2  // two seconds into the original five-second countdown
            await Self.press(tap, input)
            #expect(m.confirm?.auto == false && m.confirm?.total == 20)
            #expect(m.confirm?.remaining(at: now) == 20)
            now += 19
            m.advance(pointer: .zero, now: now)
            #expect(m.confirm?.remaining(at: now) == 1 && sent.replies.isEmpty)
            now += 1
            m.advance(pointer: .zero, now: now)
            #expect(m.confirm == nil && sent.replies.first?["timed_out"]?.bool == true)
            #expect(sent.replies.count == 1 && sent.replies.first?["approved"]?.bool == false)
        }
    }

    /// In Background the user goes on working in their own app: that is no sign.
    @MainActor @Test func typingInBackgroundLeavesTheCountdownAlone() async {
        let (s, tap, _) = Self.session(.background)
        defer { s.close() }
        Self.ask(s, auto: true)
        await Self.press(tap, ObservedInput(kind: .keyDown, keyCode: 0, time: 1))
        #expect(s.overlay?.model.confirm?.auto == true)
        await Self.press(tap, Self.esc(2))
        #expect(s.overlay?.model.confirm == nil)
    }

    /// Held for an answer, the card still takes the yes at once: it has been up long enough.
    @MainActor @Test func aHeldCardTakesAYesRightAway() {
        let m = BuddyModel()
        var t = 100.0
        var answers: [Bool] = []
        m.clock = { t }
        m.injectedReason = { nil }
        m.onConfirm = { answers.append($1) }
        m.requestConfirm(id: "q", summary: "Click Delete", countdown: 5, auto: true)
        t = 103
        m.waitForAnswer(20)
        #expect(m.confirm?.remaining(at: 103) == 20)
        t = 103.1
        m.answerConfirm(true, source: .click)
        #expect(answers == [true])
        m.waitForAnswer(20)  // no card: nothing to hold
        #expect(m.confirm == nil)
    }
}
