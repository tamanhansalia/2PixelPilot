import Foundation
import Testing
@testable import PixelPilotClient
@testable import PixelPilotCore

/// Public #1182: the command-line client starts Live but never opens the
/// microphone, yet its overlay showed Listening. Offline: brain events are
/// handed to the session directly, no socket, no microphone.
@MainActor @Suite struct HeadlessLiveTests {
    func session(sendsMicrophone: Bool) -> ClientSession {
        var cfg = SessionConfig()
        cfg.sendsMicrophone = sendsMicrophone
        return ClientSession(config: cfg, overlay: OverlayController())
    }

    func liveOn(_ s: ClientSession) {
        s.handle(Envelope(type: EventType.liveState, ts: 0, data: ["on": true, "provider": "fake:x"]))
    }

    func label(_ s: ClientSession, _ l: String) {
        s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": .string(l)]))
    }

    @Test func stoppingBeforeTheFirstReplyDoesNotInitializeAudio() {
        let s = session(sendsMicrophone: true)
        liveOn(s)
        s.speakLive = true
        s.speakLive = false
        s.stopLive()
        s.handle(Envelope(type: EventType.liveState, ts: 0, data: ["on": false]))
        s.userStop()
        #expect(s.livePlayer == nil)
        s.close()
    }

    @Test func aClientWithoutAMicrophoneNeverShowsListening() {
        let s = session(sendsMicrophone: false)
        liveOn(s)
        #expect(s.live != nil)  // Live is on
        #expect(s.overlay?.model.state == .idle)
        label(s, "Listening")
        #expect(s.overlay?.model.state == .idle)
        label(s, "Working")  // every other label is shown as before
        #expect(s.overlay?.model.state == .working)
    }

    @Test func theAppWithItsMicrophoneStillShowsListening() {
        let s = session(sendsMicrophone: true)
        liveOn(s)
        #expect(s.overlay?.model.state == .listening)
        label(s, "Thinking")
        label(s, "Listening")
        #expect(s.overlay?.model.state == .listening)
    }

    @Test func stopHidesThePointerImmediatelyEvenWithLateEvents() {
        let s = session(sendsMicrophone: true)
        let model = s.overlay!.model
        liveOn(s)
        #expect(model.showsPointer)
        s.userStop()
        #expect(!model.showsPointer)
        label(s, "Working")
        liveOn(s)
        s.handle(Envelope(type: EventType.liveActivity, ts: 0, data: ["who": "user", "active": true]))
        #expect(!model.showsPointer)
        s.resumeInput()
        label(s, "Thinking")
        #expect(model.showsPointer)
        s.close()
        #expect(!model.showsPointer)
    }

    @Test func aLateQuestionCannotRestartAnApprovalAfterStop() {
        for overlay in [OverlayController(), nil] {
            var cfg = SessionConfig()
            cfg.autoConfirm = true  // even a headless session must stay stopped
            let s = ClientSession(config: cfg, overlay: overlay)
            var approvals: [Bool] = []
            s.connection.sentTap = { event in
                if event.type == EventType.confirmReply, let ok = event.data["approved"]?.bool { approvals.append(ok) }
            }
            s.userStop()
            s.handle(Envelope(type: EventType.confirmRequest, ts: 1, data: [
                "confirm_id": "late", "summary": "Click Delete", "countdown_s": 10, "auto_s": 3,
            ]))
            #expect(overlay?.model.confirm == nil && s.stopped)
            #expect(!approvals.contains(true))
            s.close()
        }
    }

    @Test func aQuestionOrStoppedRunNeverShowsTheSuccessAnimation() {
        let s = session(sendsMicrophone: false)
        s.handle(Envelope(type: EventType.taskUpdated, ts: 1, data: ["task_id": "1", "state": "done", "outcome": "needs_input"]))
        #expect(s.overlay?.model.burstStart == nil)
        s.userStop()
        s.handle(Envelope(type: EventType.taskUpdated, ts: 2, data: ["task_id": "1", "state": "done"]))
        #expect(s.overlay?.model.state == .paused && s.overlay?.model.burstStart == nil)
        s.resumeInput()
        s.handle(Envelope(type: EventType.taskUpdated, ts: 3, data: ["task_id": "2", "state": "done"]))
        #expect(s.overlay?.model.state == .done && s.overlay?.model.burstStart != nil)
    }

    @Test func lateVoiceActivityWithTheMicClosedDoesNotRestoreThePointer() {
        let s = session(sendsMicrophone: true)
        s.microphoneOpen = { false }
        liveOn(s)
        s.handle(Envelope(type: EventType.liveActivity, ts: 0, data: ["who": "user", "active": true]))
        #expect(s.overlay?.model.showsPointer == false)
    }

    @Test func onlyListeningIsReplaced() {
        #expect(ClientSession.shownLabel("Listening", microphoneOpen: false) == "Idle")
        #expect(ClientSession.shownLabel("Listening", microphoneOpen: true) == "Listening")
        for other in ["Thinking", "Working", "Paused", "Waiting for you", "Idle"] {
            #expect(ClientSession.shownLabel(other, microphoneOpen: false) == other)
            #expect(ClientSession.shownLabel(other, microphoneOpen: true) == other)
        }
        #expect(SessionConfig().sendsMicrophone)  // the app's default
    }

    @Test func speechDuringApprovalKeepsTheCardAndDoesNotSendAnotherAnswer() {
        for provider in ["gemini-live:test", "local-speech:drive"] {
            for mic in [true, false] {
                let s = session(sendsMicrophone: mic)
                let model = s.overlay!.model
                s.handle(Envelope(type: EventType.liveState, ts: 0, data: ["on": true, "provider": .string(provider)]))
                model.preview(to: CGPoint(x: 120, y: 180))
                var question = ConfirmRequest(confirmID: "q", cmdID: "c", summary: "Delete", countdown: 60)
                question.voice_allowed = true
                question.auto_s = 5
                var replies = 0
                model.onConfirm = { _, _ in replies += 1 }
                s.confirm(question)
                s.handle(Envelope(type: EventType.liveActivity, ts: 0, data: ["who": "user", "active": true]))
                #expect(model.confirm?.voice == mic && model.confirm?.total == 5 && model.state == .waiting)
                label(s, "Working")
                #expect(model.confirm == nil && replies == 0 && model.previewing)
                question.voice_allowed = false
                question.auto_s = nil
                s.confirm(question)
                #expect(model.confirm?.voice == false && model.confirm?.auto == false)
            }
        }
    }

    /// Even if the app says its mic is open, a client that streams none
    /// never shows Listening.
    @Test func noMicrophoneWinsOverTheAppsAnswer() {
        let s = session(sendsMicrophone: false)
        s.microphoneOpen = { true }
        liveOn(s)
        label(s, "Listening")
        #expect(s.overlay?.model.state == .idle)
    }
}
