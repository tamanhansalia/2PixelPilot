import Foundation
@testable import PixelPilotClient
@testable import PixelPilotCore
import Testing
@testable import PixelPilotApp

/// Every setting the redesign took away is back: a saved choice is read at
/// launch and kept, not replaced by a default.
@MainActor
@Suite struct RestoredSettingsTests {
    func store() -> UserDefaults {
        let suite = "io.github.tamanhansalia.pixelpilot.app.restored-settings-tests"
        let d = UserDefaults(suiteName: suite)!
        d.removePersistentDomain(forName: suite)
        return d
    }

    @Test func savedChoicesAreReadAtLaunch() {
        let d = store()
        d.set(7, forKey: "countdown")
        d.set(false, forKey: "followCursor")
        d.set(1.0, forKey: "speed")
        d.set(true, forKey: "seePixelPilot")
        d.set(false, forKey: "hidePasswordManagers")
        d.set(false, forKey: "drawingsVisible")
        d.set("fast", forKey: "cursorSpeed")
        d.set(true, forKey: "answersStay")
        d.set(0.9, forKey: "voiceRate")
        let s = AppState(store: d)
        #expect(s.countdown == 7)
        #expect(!s.followCursor)
        #expect(s.speed == 1.0)
        #expect(s.letModelSeePixelPilot)
        #expect(!s.hidePasswordManagers)
        #expect(!s.drawingsVisible)
        #expect(s.cursorSpeed == .fast)
        #expect(s.answersStay && s.overlay.drawing.store.board.answersStay)
        #expect(s.voiceRate == 0.9)
    }

    @Test func revokingVisibilityImmediatelyRetiresTheOldCaptureSession() {
        let state = onboardingState()
        var starts = 0
        state.autoStartBrain = true
        state.brainURL = "ws://127.0.0.1:8765/v1/session"
        state.ensureBrain = { _, _ in starts += 1 }
        state.letModelSeePixelPilot = true
        var config = SessionConfig()
        config.capture.includeOwnWindows = true
        let old = ClientSession(config: config)
        state.session = old
        state.overlay.setVisibleToCapture(true)
        state.letModelSeePixelPilot = true
        #expect(state.session === old && starts == 0)
        state.letModelSeePixelPilot = false
        #expect(!state.overlay.visibleToCapture && old.closed)
        #expect(starts == 1 && state.session !== old)
    }

    @Test func speedAppliesOnConnectionAndChangesWithoutReconnecting() {
        let state = onboardingState()
        #expect(state.actionPace == nil)
        state.speed = 0
        let session = ClientSession(config: SessionConfig())
        state.session = session
        state.wire(session)
        session.events.connected(SessionCreated(session: "speed-test"))
        #expect(session.actionPace == .careful)
        state.speed = 1
        #expect(session.actionPace == .fast)
        state.speed = 0.5
        #expect(session.actionPace == nil && state.session === session && !session.closed)
    }

    @Test func defaultsAreTheSafeOnes() {
        let s = AppState(store: store())
        #expect(s.countdown == 20 && s.hidePasswordManagers && !s.letModelSeePixelPilot && s.drawingsVisible)
        #expect(!s.answersStay)  // written answers close by themselves
    }

    @Test func autoContinueOverridesOnlyTheLocalBrainAndCanBeTurnedOff() {
        let d = store()
        let s = AppState(store: d)
        var changes = 0
        s.applyBrainSettings = { changes += 1 }
        #expect(s.continueAfter == nil && !s.brainArguments.contains("--confirm-auto-s"))
        s.continueAfter = 5
        #expect(Array(s.brainArguments.suffix(2)) == ["--confirm-auto-s", "5"])
        #expect(AppState(store: d).continueAfter == 5)
        s.continueAfter = 0
        #expect(Array(s.brainArguments.suffix(2)) == ["--confirm-auto-s", "0"])
        s.continueAfter = nil
        #expect(!s.brainArguments.contains("--confirm-auto-s") && changes == 3)
        #expect(AppState(store: d).continueAfter == nil)
        #expect(Disclosure.autoApprovalDelay(env: [:], configText: "confirm_auto_s = 5 # default") == 5)
        #expect(Disclosure.autoApprovalDelay(env: ["PIXELPILOT_CONFIRM_AUTO_S": "0"], configText: "confirm_auto_s = 5") == 0)
        #expect(Disclosure.autoApprovalDelay(env: [:], configText: nil) == 0)
        s.continueAfter = 10
        s.autoApprove = false
        #expect(!s.autoApprove && s.approvalDelay == 0)
        s.autoApprove = true
        #expect(s.autoApprove && s.approvalDelay == 10 && AppState(store: d).approvalDelay == 10)
    }

    @Test func livePickedInSettingsWinsOverTheAutomaticChoice() {
        let d = store()
        let s = AppState(store: d)
        s.keyIsSaved = { $0 == "OPENAI_API_KEY" }
        #expect(s.liveSpec == LiveProviders.openAIRealtime)  // nothing picked: the key there is
        s.liveProvider = LiveProviders.appDefault
        #expect(s.liveSpec == LiveProviders.appDefault)  // picked: kept, and Live says which key it needs
    }
}
