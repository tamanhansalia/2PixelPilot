import AppKit
import CoreGraphics
import Foundation
import Testing

@testable import PixelPilotClient
import PixelPilotCore

/// The confirmation pill never says yes on its own: Now has no Return shortcut,
/// ignores the first 0.5 s, ignores input 2PixelPilot posted (tagged, or while
/// the executor acts), and every approval is logged with its source. No
/// event is posted: CGEvents are built only to read their fields.
@Suite struct ConfirmPillTests {
    @Test func hiddenCompanionStillShowsAnApproval() throws {
        let m = BuddyModel()
        m.visible = false
        #expect(!m.showsPill)
        m.requestConfirm(id: "decision", summary: "Press Return", countdown: 20)
        #expect(m.showsPill && !m.visible)
        m.answerConfirm(false)
        #expect(!m.showsPill)
        let data = Data(#"{"confirm_id":"c","summary":"Review","countdown_s":60,"voice_allowed":false}"#.utf8)
        #expect(try JSONDecoder().decode(ConfirmRequest.self, from: data).voice_allowed == false)
    }

    final class Box: @unchecked Sendable {
        var t = 100.0
        var injected: String?
        var answers: [(String, Bool)] = []
        var log: [String] = []
    }

    func model() -> (BuddyModel, Box) {
        let m = BuddyModel()
        let b = Box()
        m.clock = { b.t }
        m.injectedReason = { b.injected }
        m.onConfirm = { id, ok in b.answers.append((id, ok)) }
        m.onLog = { b.log.append($0) }
        m.requestConfirm(id: "c1", summary: "Press Send", countdown: 10)
        return (m, b)
    }

    @Test func nowIgnoresTheFirstHalfSecond() {
        let (m, b) = model()
        b.t = 100.4
        m.answerConfirm(true, source: .click)
        #expect(m.confirm != nil && b.answers.isEmpty)  // still waiting for the user
        #expect(b.log == ["confirmation c1: approval by click ignored: it came less than 0.5 s after the pill appeared"])
        b.t = 100.6
        m.answerConfirm(true, source: .click)
        #expect(m.confirm == nil && b.answers.count == 1 && b.answers[0] == ("c1", true))
    }

    @Test func approvalCannotBeatTheExpiryTickAfterTheDeadline() {
        let (m, b) = model()
        var expired: [String] = []
        m.onConfirmExpired = { expired.append($0) }
        b.t = 110.01
        // A busy main queue can deliver the button before the next timer.
        m.answerConfirm(true, source: .accessibility)
        m.advance(pointer: .zero, now: 111)
        #expect(expired == ["c1"])
        #expect(m.confirm == nil && b.answers.isEmpty && b.log.isEmpty)
    }

    @Test func onlyTheCurrentCardCanBeAnsweredOrPaused() {
        let (m, b) = model()
        b.t += 2
        m.requestConfirm(id: "c1", summary: "Press Send", countdown: 10)
        #expect(m.confirm?.remaining(at: b.t) == 8)
        m.requestConfirm(id: "c2", summary: "Click Delete", countdown: 10)
        b.t += 1
        m.hoverConfirm(true, id: "c1")
        m.answerConfirm(true, source: .click, id: "c1")
        #expect(m.confirm?.id == "c2" && m.confirm?.hoverStart == nil)
        #expect(b.answers.count == 1 && b.answers[0] == ("c1", false))
        m.answerConfirm(false, id: "c2")
        #expect(b.answers.count == 2 && b.answers[1] == ("c2", false))
    }

    @Test func handsFreeCanReopenTheSameQuestionOnlyAfterTheCountdownEnds() {
        let m = BuddyModel()
        let b = Box()
        m.clock = { b.t }
        var automatic: [String] = [], expired: [String] = []
        m.onConfirmAuto = { automatic.append($0) }
        m.onConfirmExpired = { expired.append($0) }
        func ask(auto: Bool) {
            m.requestConfirm(id: "q", summary: "Click Delete", countdown: auto ? 5 : 20, voice: true, auto: auto)
        }
        ask(auto: true)
        b.t = 103
        ask(auto: true)
        #expect(m.confirm?.remaining(at: b.t) == 2)  // an active card cannot be extended
        for t in [105.0, 110.0] {
            b.t = t
            m.advance(pointer: .zero, now: t)
            #expect(m.confirm == nil)  // cleared before the server can send session.ask_again
            ask(auto: t == 105)  // first unclear sound retries once, second waits for a person
        }
        #expect(m.confirm?.auto == false && m.confirm?.remaining(at: b.t) == 20)
        b.t = 115
        ask(auto: true)  // a stale retry cannot make that new card automatic
        m.advance(pointer: .zero, now: b.t)
        #expect(m.confirm?.auto == false && m.confirm?.remaining(at: b.t) == 15)
        m.advance(pointer: .zero, now: 130)
        #expect(automatic == ["q", "q"] && expired == ["q"])
    }

    @Test func hiddenCompanionStillExplainsWhyAnApprovalExpired() {
        let m = BuddyModel()
        m.visible = false
        m.say("Ordinary answer")
        #expect(m.displayedBubble == nil)
        m.approvalExpired()
        #expect(m.displayedBubble?.text.contains("didn't run") == true)
        m.requestConfirm(id: "next", summary: "Click Delete", countdown: 10)
        #expect(m.displayedBubble == nil && m.showsPill)
    }

    @Test func inputPixelPilotPostedNeverApproves() {
        for reason in ["the event was posted by 2PixelPilot", "2PixelPilot was posting input"] {
            let (m, b) = model()
            b.t = 105
            b.injected = reason
            for source in [BuddyModel.ConfirmSource.click, .key, .accessibility, .program] {
                m.answerConfirm(true, source: source)
            }
            #expect(m.confirm != nil && b.answers.isEmpty)
            #expect(b.log.count == 4 && b.log.allSatisfy { $0.hasSuffix("ignored: \(reason)") })
            // A "no" always counts, whatever sent it.
            m.answerConfirm(false, source: .key)
            #expect(m.confirm == nil && b.answers.count == 1 && b.answers[0] == ("c1", false))
        }
    }

    @Test func everyApprovalIsLoggedWithItsSource() {
        for (source, words) in [(BuddyModel.ConfirmSource.click, "click"), (.key, "key"),
                                (.accessibility, "accessibility action")] {
            let (m, b) = model()
            b.t = 101
            m.answerConfirm(true, source: source)
            #expect(b.log == ["confirmation c1 approved (\(words))"])
            #expect(b.answers.count == 1 && b.answers[0].1)
        }
        // A cancel is not an approval: nothing to log.
        let (m, b) = model()
        m.answerConfirm(false)
        #expect(b.log.isEmpty)
    }

    /// Return still on its way from the agent's typed line must not press Now:
    /// the pill has Esc for Cancel and no default action. (Read from the
    /// source: SwiftUI does not expose a view's shortcuts.)
    @Test func nowHasNoReturnShortcut() throws {
        let file = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().appendingPathComponent("Sources/PixelPilotClient/UI/BuddyViews.swift")
        let source = try String(contentsOf: file, encoding: .utf8)
        let start = try #require(source.range(of: "public struct ConfirmPill: View {"))
        let end = try #require(source.range(of: "struct PillTextButton", range: start.upperBound..<source.endIndex))
        let pill = String(source[start.lowerBound..<end.lowerBound])
        #expect(!pill.contains(".defaultAction"))
        #expect(pill.contains(".keyboardShortcut(.cancelAction)"))
    }

    /// The card says the step in plain words and why it asks, not the raw line.
    @Test func theCardNamesTheStepAndWhyItAsks() {
        var p = ConfirmPill.parts("press return (the focused element is unknown)")
        #expect(p.step == "Press Return")
        #expect(p.why == "It cannot see which field or button this lands on.")
        p = ConfirmPill.parts("press cmd+shift+t")
        #expect(p.step == "Press Cmd+Shift+T" && p.why == nil)
        p = ConfirmPill.parts("click 512 300 (button \"Send\")")
        #expect(p.step == "Click button \"Send\"" && p.why == nil)
        p = ConfirmPill.parts("click 512 300")
        #expect(p.step == "Click where the pointer is" && p.why == nil)
        p = ConfirmPill.parts("Send the email")
        #expect(p.step == "Send the email" && p.why == nil)
        p = ConfirmPill.parts("type [typed 12 chars] (risk 0.80 >= 0.5)")
        #expect(p.step == "Type [typed 12 chars]" && p.why == "Risk 0.80 >= 0.5")
    }

    /// Hands-free: the question waits long enough for a spoken answer, and says so.
    @Test func aQuestionInHandsFreeSaysItTakesASpokenAnswer() {
        let m = BuddyModel()
        m.requestConfirm(id: "c1", summary: "Press Return", countdown: 20, voice: true)
        #expect(m.confirm?.voice == true && m.confirm?.total == 20)
        m.requestConfirm(id: "c2", summary: "Press Return", countdown: 3)
        #expect(m.confirm?.voice == false)
        #expect(ClientSession.handsFreeConfirmWait >= 15)
    }

    // MARK: 2PixelPilot's own input

    @Test func theExecutorMarksTheTimeItActs() {
        let tracker = InjectedInput()
        var t = 50.0
        tracker.clock = { t }
        #expect(!tracker.posting)
        tracker.begin()
        #expect(tracker.posting)
        tracker.begin()
        tracker.end()
        #expect(tracker.posting)  // the outer one still runs
        tracker.end()
        t += InjectedInput.grace / 2
        #expect(tracker.posting)  // events still in flight
        t += InjectedInput.grace
        #expect(!tracker.posting)
    }

    @Test func anExecutedLineCountsAsPosting() {
        let tracker = InjectedInput()
        var t = 50.0
        tracker.clock = { t }
        let e = Executor(mode: .drive, poster: RecordingPoster())
        e.injected = tracker
        _ = e.execute(.press(keys: ["return"]), mapping: nil)
        #expect(tracker.posting)
        t += 1
        #expect(!tracker.posting)
    }

    @Test func ourTagIsRecognised() throws {
        let tagged = try #require(CGEvent(keyboardEventSource: nil, virtualKey: 36, keyDown: true))
        tagged.setIntegerValueField(.eventSourceUserData, value: PixelPilot.eventTag)
        let plain = try #require(CGEvent(keyboardEventSource: nil, virtualKey: 36, keyDown: true))
        #expect(InjectedInput.isOurs(tagged))
        #expect(!InjectedInput.isOurs(plain))
        #expect(!InjectedInput.isOurs(nil))
    }

    @Test func theOverlayDropsKeysAndClicksPixelPilotPosted() throws {
        let key = try #require(CGEvent(keyboardEventSource: nil, virtualKey: 36, keyDown: true))
        let click = try #require(CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown,
                                         mouseCursorPosition: CGPoint(x: 10, y: 10), mouseButton: .left))
        for (type, event) in [(NSEvent.EventType.keyDown, key), (.leftMouseDown, click)] {
            #expect(!OverlayPanel.dropsInjected(type, event), "a user's \(type) goes through")
            event.setIntegerValueField(.eventSourceUserData, value: PixelPilot.eventTag)
            #expect(OverlayPanel.dropsInjected(type, event), "2PixelPilot's own \(type) is dropped")
        }
        for type in [NSEvent.EventType.keyUp, .leftMouseUp, .rightMouseDown, .otherMouseUp, .flagsChanged] {
            #expect(OverlayPanel.dropsInjected(type, key))
        }
    }
}

@Test func anExpiredQuestionOnlyReportsTimeoutAndNeverApproves() throws {
    let m = BuddyModel()
    m.clock = { 10 }
    var replies = [ConfirmReply]()
    m.onConfirm = { id, ok in replies.append(ConfirmReply(confirmID: id, approved: ok)) }
    m.onConfirmExpired = { id in replies.append(ConfirmReply(confirmID: id, approved: false, timedOut: true)) }
    m.requestConfirm(id: "q", summary: "Continue?", countdown: 8)
    m.advance(pointer: .zero, now: 19)
    m.advance(pointer: .zero, now: 20)
    #expect(m.confirm == nil)
    #expect(replies.count == 1)
    let reply = try #require(replies.first)
    #expect(!reply.approved && reply.timed_out == true)
    #expect(!ConfirmReply(confirmID: "q", approved: true, timedOut: true).approved)
    #expect(ConfirmReply(confirmID: "q", approved: false).timed_out == nil)
}

/// `auto_s`: the user chose that a step which can be taken back goes ahead
/// when nobody answers. The brain offers it per question; the card counts
/// down to "continues", a no still stops it, and the reply says what it was.
@Test func aQuestionThatGoesAheadSaysSoAndNeverPosesAsTheUsersYes() throws {
    let m = BuddyModel()
    m.clock = { 10 }
    var replies = [ConfirmReply]()
    var log = [String]()
    m.onConfirm = { id, ok in replies.append(ConfirmReply(confirmID: id, approved: ok)) }
    m.onConfirmExpired = { id in replies.append(ConfirmReply(confirmID: id, approved: false, timedOut: true)) }
    m.onConfirmAuto = { id in replies.append(ConfirmReply(confirmID: id, approved: true, auto: true)) }
    m.onLog = { log.append($0) }
    // Posted input and a stale event of our own do not hold it up: it is not an approval by input.
    m.injectedReason = { "2PixelPilot was posting input" }
    m.requestConfirm(id: "q", summary: "Click button \"Delete\"", countdown: 5, auto: true)
    #expect(m.confirm?.auto == true)
    m.advance(pointer: .zero, now: 14.9)
    #expect(m.confirm != nil && replies.isEmpty)  // not before its time
    m.advance(pointer: .zero, now: 15.1)
    m.advance(pointer: .zero, now: 16)
    #expect(m.confirm == nil)
    #expect(replies.map(\.approved) == [true] && replies[0].auto == true && replies[0].timed_out == nil)
    #expect(log == ["confirmation q went ahead after 5 s without an answer"])

    // A no in time stops it, as on any card.
    replies = []
    m.requestConfirm(id: "q2", summary: "Click button \"Delete\"", countdown: 5, auto: true)
    m.answerConfirm(false)
    m.advance(pointer: .zero, now: 30)
    #expect(replies.map(\.approved) == [false] && replies[0].auto == nil)

    // Hovering holds it, as it holds the usual countdown.
    let start = BuddyModel.now
    m.clock = { start }
    m.requestConfirm(id: "q3", summary: "Click button \"Delete\"", countdown: 5, auto: true)
    m.hoverConfirm(true)
    #expect((m.confirm?.remaining(at: BuddyModel.now + 60) ?? 0) > 4)
    m.answerConfirm(false)

    // Without the offer nothing changes: the time running out is a no.
    let plain = BuddyModel()
    plain.clock = { 10 }
    var expired = [String]()
    var approved = [String]()
    plain.onConfirmExpired = { expired.append($0) }
    plain.onConfirmAuto = { approved.append($0) }
    plain.requestConfirm(id: "p", summary: "Press Send", countdown: 5)
    plain.advance(pointer: .zero, now: 16)
    #expect(expired == ["p"] && approved.isEmpty)

    // With nobody to tell (no session wired), it is skipped and never run.
    let alone = BuddyModel()
    alone.clock = { 10 }
    var answers = [Bool]()
    alone.onConfirm = { _, ok in answers.append(ok) }
    alone.requestConfirm(id: "a", summary: "Click", countdown: 5, auto: true)
    alone.advance(pointer: .zero, now: 16)
    #expect(answers == [false])
}

@Test func theOfferIsReadFromTheRequestAndSaidOnTheCard() throws {
    let offered = try JSONDecoder().decode(
        ConfirmRequest.self, from: Data(#"{"confirm_id":"c","summary":"Review","countdown_s":60,"auto_s":5}"#.utf8))
    #expect(offered.auto_s == 5)
    let plain = try JSONDecoder().decode(ConfirmRequest.self, from: Data(#"{"confirm_id":"c","summary":"Review","countdown_s":60}"#.utf8))
    #expect(plain.auto_s == nil)
    #expect(ClientSession.autoSeconds(5) == 5 && ClientSession.autoSeconds(0.2) == 1 && ClientSession.autoSeconds(500) == 60)
    for none in [nil, 0, -3, Double.nan, Double.infinity] as [Double?] { #expect(ClientSession.autoSeconds(none) == nil) }
    // The reply says it was the default, only on a yes.
    let sent = try JSONSerialization.jsonObject(with: JSONEncoder().encode(ConfirmReply(confirmID: "c", approved: true, auto: true))) as? [String: Any]
    #expect(sent?["auto"] as? Bool == true && sent?["approved"] as? Bool == true)
    #expect(ConfirmReply(confirmID: "c", approved: false, auto: true).auto == nil)
    #expect(ConfirmReply(confirmID: "c", approved: true).auto == nil)
    let own = try JSONSerialization.jsonObject(with: JSONEncoder().encode(ConfirmReply(confirmID: "c", approved: true))) as? [String: Any]
    #expect(own?["auto"] == nil)
    // The card: what happens when nobody answers, and how to stop it.
    let going = ConfirmPill.words(auto: true, voice: false, hovering: false, secs: 5)
    #expect(going.title == "Going ahead with this step" && going.time == "Continues in 5 s" && going.hint == "Esc stops it" && going.allow == "Allow now")
    #expect(ConfirmPill.words(auto: true, voice: true, hovering: true, secs: 5).time == "Paused")
    #expect(ConfirmPill.words(auto: true, voice: true, hovering: false, secs: 5).hint == "Say “yes” or “no”")
    let asking = ConfirmPill.words(auto: false, voice: false, hovering: false, secs: 20)
    #expect(asking.title == "Allow this step?" && asking.time == "Skips in 20 s" && asking.hint == "Esc cancels" && asking.allow == "Allow")
    #expect(BuddyModel.confirmAnnouncement(summary: "Click Delete", seconds: 5, auto: true).contains("in 5 seconds. Choose Don’t allow to stop it."))
    #expect(BuddyModel.confirmAnnouncement(summary: "Click Delete", seconds: 20, auto: false).contains("or the step is canceled"))
}
