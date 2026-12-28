import Foundation
import Testing
@testable import PixelPilotClient
@testable import PixelPilotCore

@Suite struct PlanningTakeoverTests {
    @MainActor @Test func stopPendingPlanningBeforeTheFirstCommand() {
        var cfg = SessionConfig()
        cfg.mode = .drive
        cfg.driveConsent = true
        cfg.captureEnabled = false
        let session = ClientSession(config: cfg)
        session.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": "Thinking"]))
        #expect(session.inFlight == nil && session.queue.isEmpty)
        session.userInput(.interrupt)
        #expect(session.connection.sentEvents == 1)
        session.userInput(.interrupt)
        #expect(session.connection.sentEvents == 1)
        session.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": "Paused"]))
        session.handle(Envelope(type: EventType.labelUpdated, ts: 1, data: ["label": "Thinking"]))
        session.userInput(.interrupt)
        #expect(session.connection.sentEvents == 2)
    }

    @MainActor @Test func takeoverUsesTheExistingInputThresholdAndStopsLateCommands() {
        var config = SessionConfig()
        config.mode = .dryRun
        let s = ClientSession(config: config)
        let tap = UserInputTap(clock: s.clock)
        tap.agentBusy = { s.acceptsTakeover }
        tap.onDecision = { d, _ in s.userInput(d) }
        s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": "Thinking"]))
        #expect(s.acceptsTakeover)
        #expect(tap.handle(ObservedInput(kind: .keyDown, userData: PixelPilot.eventTag, time: 0)) == .ignore)
        for i in 0..<8 {
            tap.handle(ObservedInput(kind: .mouseMove, time: 0.01 * Double(i), x: 12 * Double(i), y: 0))
        }
        #expect(!s.acceptsTakeover && s.connection.sentEvents == 1)
        s.handle(Envelope(type: EventType.labelUpdated, ts: 1, data: ["label": "Working"]))
        s.handle(Envelope(type: EventType.commands, ts: 1,
                          data: ["cmds": [["cmd_id": "late", "line": "click 10 10", "mode": "dry-run"]]]))
        #expect(!s.acceptsTakeover && !s.busy && s.queue.isEmpty && s.connection.sentEvents == 1)
        s.handle(Envelope(type: EventType.labelUpdated, ts: 2, data: ["label": "Paused"]))
        #expect(!s.acceptsTakeover)
        s.handle(Envelope(type: EventType.labelUpdated, ts: 3, data: ["label": "Working"]))
        #expect(s.acceptsTakeover)
    }

    /// The time from an approval question to its command, reported once, and
    /// only for the command the question was about.
    @MainActor @Test func theApprovalWaitIsMeasuredForItsOwnCommand() {
        var config = SessionConfig()
        config.mode = .dryRun
        config.autoConfirm = true
        let s = ClientSession(config: config)
        var waited: [(String, Double)] = []
        s.events.confirmWaited = { waited.append(($0, $1)) }
        func command(_ id: String) {
            s.handle(Envelope(type: EventType.commands, ts: 1, data: ["cmds": [["cmd_id": .string(id), "line": "wait 1", "mode": "dry-run"]]]))
        }
        func ask(_ id: String) {
            s.handle(Envelope(type: EventType.confirmRequest, ts: 0,
                              data: ["confirm_id": .string("q-" + id), "cmd_id": .string(id), "summary": "Press Send", "countdown_s": 60]))
        }
        command("c_1")
        #expect(waited.isEmpty)
        ask("c_2")
        usleep(60_000)
        command("c_2")
        #expect(waited.count == 1 && waited.first?.0 == "c_2")
        #expect((50...5000).contains(waited.first?.1 ?? 0))
        command("c_2")  // delivered again
        ask("c_3")  // declined: its command never comes
        command("c_4")
        ask("c_5")
        command("c_5")
        #expect(waited.map(\.0) == ["c_2", "c_5"])
    }

    @MainActor @Test func typingDuringGuideBackgroundOrConfirmationDoesNotCancelTheTask() {
        for mode in InputMode.allCases {
            var config = SessionConfig()
            config.mode = mode
            let s = ClientSession(config: config)
            #expect(!s.acceptsTakeover)
            s.handle(Envelope(type: EventType.labelUpdated, ts: 0, data: ["label": "Thinking"]))
            #expect(s.acceptsTakeover == (mode == .dryRun || mode == .drive))
            s.handle(Envelope(type: EventType.labelUpdated, ts: 1, data: ["label": "Waiting for you"]))
            #expect(!s.acceptsTakeover)
            s.handle(Envelope(type: EventType.labelUpdated, ts: 2, data: ["label": "Listening"]))
            #expect(!s.acceptsTakeover)
        }
    }
}
