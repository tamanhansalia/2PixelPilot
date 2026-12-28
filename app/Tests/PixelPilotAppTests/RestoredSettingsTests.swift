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

    @Test func defaultsAreTheSafeOnes() {
        let s = AppState(store: store())
        #expect(s.countdown == 20 && s.hidePasswordManagers && !s.letModelSeePixelPilot && s.drawingsVisible)
        #expect(!s.answersStay)  // written answers close by themselves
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
