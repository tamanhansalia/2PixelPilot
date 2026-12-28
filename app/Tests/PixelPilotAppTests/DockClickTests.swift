import AppKit
import Foundation
@testable import PixelPilotClient
@testable import PixelPilotCore
import Testing
@testable import PixelPilotApp

private final class DockMic: MicrophoneStreaming {
    var onChunk: ((Data) -> Void)?
    var onLevel: ((Double) -> Void)?
    var deviceID: UInt32?
    private(set) var starts = 0
    private(set) var stops = 0
    func start() throws { starts += 1 }
    func stop() { stops += 1 }
}

/// One click on the Dock icon brings the pill up, the next sends it down and
/// stops what it was doing. No window is put on screen; the clock is the test's.
@MainActor
@Suite(.serialized) struct DockClickTests {
    fileprivate let mic = DockMic()
    let state: AppState
    let bar: CommandBarController
    final class World { var now = 100.0; var visible = true; var gaveBack = 0 }
    let world = World()

    init() {
        _ = NSApplication.shared
        KeychainStore.service = "io.github.tamanhansalia.pixelpilot.dock-click-tests"
        let suite = "io.github.tamanhansalia.pixelpilot.app.dock-click-tests"
        let store = UserDefaults(suiteName: suite)!
        store.removePersistentDomain(forName: suite)
        let s = AppState(store: store, mic: mic)
        s.keyIsSaved = { _ in false }
        s.chatgptSignIn = .chatgpt
        s.agentAccounts = [.codex: .signedIn, .claude: .missing, .antigravity: .missing]
        s.speechModel = ""
        s.startAudioWatch = { _ in {} }
        s.readPermissions = { .init(screenRecording: true, accessibility: true, microphone: .allowed) }
        s.recordReadiness = { _ in }
        s.captureMode = .screen
        s.voiceOn = true
        s.provider = ChatGPTPlan.providerName
        s.model = "gpt-6.1-terra"
        s.driveConsent = true
        s.mode = .drive
        s.consent = Disclosure.Consent(accepted: Set(s.recipients(includeLive: false)))
        state = s
        let world = world
        bar = CommandBarController(state: s, openSettings: {}, openHistory: {}, giveBack: { world.gaveBack += 1 })
        bar.moves = { false }
        bar.order = { _, _ in }
        bar.clock = { world.now }
        bar.inView = { _ in world.visible }
        // A session that never connects anywhere.
        var cfg = SessionConfig()
        cfg.mode = .drive
        cfg.driveConsent = true
        cfg.ownerToken = "local-test"
        let session = ClientSession(config: cfg)
        state.session = session
        state.status = .connected
        state.wire(session)
    }

    private func brainSays(on: Bool) throws {
        let data = try JSONSerialization.data(withJSONObject: ["provider": ClientSession.handsFreeProvider, "on": on])
        state.session?.events.liveState(try JSONDecoder().decode(LiveState.self, from: data))
    }

    /// The overlay's frames for a while.
    private func pass(_ seconds: Double) {
        let end = world.now + seconds
        while world.now < end {
            world.now += 1.0 / 60
            bar.yield(to: .zero)
        }
    }

    @Test func oneClickUpTheNextDownAndSoOn() throws {
        for round in 1...3 {
            bar.dockClicked()
            try brainSays(on: true)
            #expect(bar.panel != nil && state.live && mic.starts == round)
            pass(1)
            bar.dockClicked()
            #expect(bar.panel == nil && !state.live && !state.handsFree && mic.stops == round)
            pass(1)
        }
    }

    @Test func theSecondClickStopsTheTaskItDidByVoice() throws {
        bar.dockClicked()
        try brainSays(on: true)
        state.label = .working
        pass(1)
        bar.dockClicked()
        #expect(bar.panel == nil && !state.live)
        #expect(state.session?.stopped == true)
    }

    @Test func aDoubleClickIsOneClick() throws {
        bar.dockClicked()
        try brainSays(on: true)
        pass(0.2)
        bar.dockClicked()
        #expect(bar.panel != nil && state.live && mic.stops == 0)
        pass(1)
        bar.dockClicked()
        pass(0.2)
        bar.dockClicked()
        #expect(bar.panel == nil && !state.live && mic.starts == 1)
    }

    /// Cmd+H, or another desktop: the click brings 2PixelPilot and its pill
    /// forward a moment before it is told about the click.
    @Test func aPillThatWasOutOfSightComesBackInstead() throws {
        bar.dockClicked()
        try brainSays(on: true)
        pass(1)
        world.visible = false
        pass(1)
        world.visible = true
        pass(0.1)
        let panel = bar.panel
        bar.dockClicked()
        #expect(panel != nil && bar.panel === panel && state.live && mic.stops == 0)
        pass(1)
        bar.dockClicked()
        #expect(bar.panel == nil && !state.live)
    }

    /// However it was opened or closed, the click does the other thing.
    @Test func itFollowsTheOtherWaysToOpenAndClose() {
        bar.show()
        pass(1)
        bar.dockClicked()
        #expect(bar.panel == nil && mic.starts == 0)
        pass(1)
        bar.dockClicked()
        pass(1)
        bar.close()
        #expect(bar.panel == nil && bar.dismissed)
        bar.dockClicked()
        #expect(bar.panel != nil && state.live && !bar.dismissed)
    }

    @Test func theKeyboardGoesBackAfterTheSecondClick() async throws {
        bar.show()
        pass(1)
        bar.dockClicked()
        for _ in 0..<300 where world.gaveBack == 0 { try await Task.sleep(for: .milliseconds(10)) }
        #expect(world.gaveBack == 1)
    }
}
