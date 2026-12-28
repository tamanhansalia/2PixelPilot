import AppKit
import CoreGraphics
import Foundation
@testable import PixelPilotClient
@testable import PixelPilotCore
import Testing
@testable import PixelPilotApp

private final class PillMic: MicrophoneStreaming {
    var onChunk: ((Data) -> Void)?
    var onLevel: ((Double) -> Void)?
    var deviceID: UInt32?
    private(set) var starts = 0
    private(set) var stops = 0
    func start() throws { starts += 1 }
    func stop() { stops += 1 }
}

/// A click on the Dock icon starts Hands-free with the pill, and closing the
/// pill stops it. No window is put on screen and nothing takes the keyboard.
@MainActor
@Suite(.serialized) struct FlyingPillTests {
    fileprivate let mic = PillMic()
    let state: AppState
    let bar: CommandBarController
    final class Seen { var keyboard: [Bool] = []; var gaveBack = 0 }
    let seen = Seen()

    init() {
        _ = NSApplication.shared
        KeychainStore.service = "io.github.tamanhansalia.pixelpilot.flying-pill-tests"
        let suite = "io.github.tamanhansalia.pixelpilot.app.flying-pill-tests"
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
        let seen = seen
        bar = CommandBarController(state: s, openSettings: {}, openHistory: {}, giveBack: { seen.gaveBack += 1 })
        bar.moves = { false }
        bar.order = { _, takingKeyboard in seen.keyboard.append(takingKeyboard) }
        connect()
    }

    /// A session that never connects anywhere.
    private func connect() {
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

    private var pill: PopoverView { PopoverView(state: state, compact: true) }

    @Test func aDockClickStartsHandsFreeAndCloseStopsIt() throws {
        bar.openFromDock()
        #expect(bar.panel != nil)
        #expect(state.handsFree && state.live)
        #expect(pill.barPrompt == "Starting…" && mic.starts == 0)  // not before the local brain said yes
        try brainSays(on: true)
        #expect(mic.starts == 1 && pill.barPrompt == "Listening…")
        #expect(seen.keyboard == [false])  // what is said is for the user's app
        bar.close()
        #expect(!state.live && !state.handsFree && mic.stops == 1)
        #expect(bar.panel == nil)
        // The brain's late yes opens nothing.
        try brainSays(on: true)
        #expect(mic.starts == 1)
    }

    @Test func aSecondDockClickKeepsListening() throws {
        bar.openFromDock()
        try brainSays(on: true)
        let panel = bar.panel
        bar.openFromDock()
        #expect(bar.panel === panel && state.live && mic.starts == 1 && mic.stops == 0)
        // Ended by voice ("stop"): the pill stays, and the next click listens again.
        try brainSays(on: false)
        #expect(!state.live && bar.panel === panel)
        bar.openFromDock()
        #expect(state.live && bar.panel === panel)
    }

    @Test func escapeStopsHandsFreeToo() throws {
        bar.openFromDock()
        try brainSays(on: true)
        bar.panel?.cancelOperation(nil)
        #expect(!state.live && mic.stops == 1 && bar.panel == nil)
    }

    /// Cloud Live sends the voice away: opening the app never starts it, or asks for it.
    @Test func aDockClickNeverStartsCloudLive() {
        state.provider = "OpenAI"
        state.model = "gpt-6-luna"
        #expect(!state.offersHandsFree)
        bar.openFromDock()
        #expect(bar.panel != nil && !state.live && !state.wantsLive && mic.starts == 0)
        #expect(seen.keyboard == [true])  // there to type in, as before
    }

    @Test func openedToTypeItDoesNotListen() {
        bar.show()
        #expect(bar.panel != nil && !state.live && mic.starts == 0)
        #expect(seen.keyboard == [true])
        bar.close()
        #expect(bar.panel == nil)
    }

    @Test func thePillSaysWhyHandsFreeDidNotStart() {
        state.readPermissions = { .init(screenRecording: true, accessibility: true, microphone: .denied) }
        bar.openFromDock()
        #expect(bar.panel != nil && !state.live && state.liveError != nil)
        #expect(pill.barHasCards)
        // The round button still gives push to talk then, not the same failure again.
        #expect(pill.barAction == .talk)
    }

    @Test func thePillStaysWhileATaskRunsAndHandsTheKeyboardBackOnce() async throws {
        bar.openFromDock()
        try brainSays(on: true)
        // The Dock click hands the keyboard back twice (startHandsFree).
        for _ in 0..<500 where seen.gaveBack < 2 { try await Task.sleep(for: .milliseconds(10)) }
        #expect(seen.gaveBack == 2)
        for label in [BuddyState.thinking, .working, .working] {
            state.label = label
            try await Task.sleep(for: .milliseconds(20))
            #expect(bar.panel != nil && state.live)
            #expect(pill.barWorking && pill.barAction == .stopTask)
        }
        #expect(seen.gaveBack == 3)
        bar.close()  // the task it did by voice stops with it
        #expect(!state.live && !state.handsFree && bar.panel == nil)
        #expect(state.session?.stopped == true)
    }

    @Test func theRoundButtonDoesWhatItShows() throws {
        #expect(pill.barAction == .talk)
        state.draft = "  "
        #expect(pill.barAction == .talk)
        state.draft = "Open Safari"
        #expect(pill.barAction == .send)
        state.draft = ""
        pill.perform(.talk)  // Hands-free, where it is offered
        #expect(state.handsFree && pill.barAction == .stopListening)
        try brainSays(on: true)
        pill.perform(.stopListening)
        #expect(!state.live && mic.stops == 1 && pill.barAction == .talk)
    }

    /// While it listens another app is in front: Close and the round button
    /// work on the first click, and do not bring 2PixelPilot forward.
    @Test func itsButtonsWorkOnTheFirstClickFromAnotherApp() async throws {
        bar.order = { p, _ in  // really on screen, but out of sight
            p.alphaValue = 0
            p.setFrameOrigin(NSPoint(x: -20_000, y: -20_000))
            p.orderFrontRegardless()
        }
        bar.openFromDock()
        try brainSays(on: true)
        let panel = try #require(bar.panel)
        func click(fromRight x: CGFloat) async throws {
            panel.contentView?.layoutSubtreeIfNeeded()
            let m = PopoverView.barMargin
            let at = NSPoint(x: panel.frame.width - m.trailing - x, y: panel.frame.height - m.top - PopoverView.barRow / 2)
            for type in [NSEvent.EventType.leftMouseDown, .leftMouseUp] {
                let e = try #require(NSEvent.mouseEvent(with: type, location: at, modifierFlags: [], timestamp: ProcessInfo.processInfo.systemUptime,
                                                        windowNumber: panel.windowNumber, context: nil, eventNumber: 0, clickCount: 1, pressure: 1))
                panel.sendEvent(e)
                try await Task.sleep(for: .milliseconds(30))
            }
        }
        #expect(!NSApp.isActive && !panel.isKeyWindow)
        try await click(fromRight: 6 + 24 + 6 + 24 + 6 + 13)  // the round button: stop listening
        for _ in 0..<200 where state.live { try await Task.sleep(for: .milliseconds(10)) }
        #expect(!state.live && bar.panel === panel)
        try await click(fromRight: 6 + 12)  // Close
        for _ in 0..<200 where bar.panel != nil { try await Task.sleep(for: .milliseconds(10)) }
        #expect(bar.panel == nil)
        #expect(!NSApp.isActive)
    }

    @Test func aRestartOfItsOwnDoesNotListen() {
        #expect(LaunchReason.isRelaunch(["/Applications/2PixelPilot.app/Contents/MacOS/2PixelPilot", LaunchReason.relaunched]))
        #expect(!LaunchReason.isRelaunch(["/Applications/2PixelPilot.app/Contents/MacOS/2PixelPilot"]))
    }

    @Test func thePillTakesTheMouseOnlyUnderTheUsersPointer() {
        let pill = CGRect(x: 600, y: 41, width: 300, height: 38)
        let on = CommandBarController.clicks(on: pill, pointer: CGPoint(x: 700, y: 60), yields: false)
        #expect(!on.ignores && on.takes == [pill])
        let off = CommandBarController.clicks(on: pill, pointer: CGPoint(x: 700, y: 300), yields: false)
        #expect(off.ignores && off.takes == [pill])
        // A click of 2PixelPilot's own is on its way: it goes through, wherever the pointer is.
        let clicking = CommandBarController.clicks(on: pill, pointer: CGPoint(x: 700, y: 60), yields: true)
        #expect(clicking.ignores && clicking.takes.isEmpty)
        // Its click left the pointer there: not the user's, until they move it.
        let left = CommandBarController.parked(nil, pointer: CGPoint(x: 700, y: 60), clicking: true)
        #expect(CommandBarController.parked(left, pointer: CGPoint(x: 701, y: 60), clicking: false) == left)
        #expect(CommandBarController.parked(left, pointer: CGPoint(x: 706, y: 62), clicking: false) == nil)
        #expect(CommandBarController.clicks(on: pill, pointer: nil, yields: false).ignores)
    }

    /// Live with its own switch (Settings > Voice > Live Mode) beside Hands-free.
    @Test func aDockClickStartsHandsFreeNotLiveAndCloseEndsEither() {
        state.setLiveModeEnabled(true)
        defer { state.setLiveModeEnabled(false) }
        bar.openFromDock()
        #expect(state.handsFree && !state.liveModeActive)
        bar.close()
        // Live waits for the user's word on its company: closing the pill takes that back.
        bar.show()
        state.setLiveMode(true)
        #expect(state.wantsLive && state.liveModeActive)
        bar.close()
        #expect(!state.wantsLive && !state.liveModeActive && !state.live && mic.starts == 0)
    }

    @Test func closeEndsPushToTalkToo() {
        bar.show()
        state.liveError = "Hands-free could not start."
        pill.perform(.talk)
        #expect(state.listening && !state.live && mic.starts == 1)
        bar.close()
        #expect(!state.listening && mic.stops == 1 && bar.panel == nil)
    }

    @Test func whatItPostsItselfNeverWorksThePill() throws {
        let event = try #require(CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown, mouseCursorPosition: .zero, mouseButton: .left))
        #expect(!InjectedInput.isOurInput(try #require(NSEvent(cgEvent: event))))
        event.setIntegerValueField(.eventSourceUserData, value: PixelPilot.eventTag)
        #expect(InjectedInput.isOurInput(try #require(NSEvent(cgEvent: event))))
    }
}

@Suite struct PillMotionTests {
    @Test func theMarkFliesFromTheIconAndLandsAsItRests() throws {
        let icon = CGPoint(x: 900, y: 950), place = CGPoint(x: 625, y: 60)
        let way = PillPath(from: icon, to: place).samples()
        #expect(way.first?.point == icon && way.last?.point == place)
        #expect(abs(try #require(way.last).angle) < 0.03)  // no turn once it has landed
        let steps = zip(way, way.dropFirst()).map { hypot($1.point.x - $0.point.x, $1.point.y - $0.point.y) }
        let mean = steps.reduce(0, +) / Double(steps.count)
        #expect(steps.allSatisfy { abs($0 - mean) < mean * 0.15 })  // even speed along the curve
        #expect(zip(way, way.dropFirst()).allSatisfy { abs($1.angle - $0.angle) < 0.35 })  // never spins
    }

    @Test func theDockIsFoundOnAnyEdge() {
        let screen = CGRect(x: 0, y: 0, width: 1512, height: 982)
        let bottom = CGRect(x: 0, y: 64, width: 1512, height: 885)
        #expect(DockIcon.guess(frame: screen, visible: bottom, pointer: nil) == CGPoint(x: 756, y: 32))
        #expect(DockIcon.guess(frame: screen, visible: bottom, pointer: CGPoint(x: 910, y: 30)) == CGPoint(x: 910, y: 30))
        #expect(DockIcon.guess(frame: screen, visible: bottom, pointer: CGPoint(x: 910, y: 500)) == CGPoint(x: 756, y: 32))
        let left = CGRect(x: 70, y: 0, width: 1442, height: 949)
        #expect(DockIcon.guess(frame: screen, visible: left, pointer: nil) == CGPoint(x: 35, y: 491))
        let right = CGRect(x: 0, y: 0, width: 1442, height: 949)
        #expect(DockIcon.guess(frame: screen, visible: right, pointer: CGPoint(x: 1480, y: 300)) == CGPoint(x: 1480, y: 300))
        // Hidden: it comes up from the bottom edge.
        let hidden = CGRect(x: 0, y: 0, width: 1512, height: 949)
        #expect(DockIcon.guess(frame: screen, visible: hidden, pointer: nil) == CGPoint(x: 756, y: 0))
    }
}
