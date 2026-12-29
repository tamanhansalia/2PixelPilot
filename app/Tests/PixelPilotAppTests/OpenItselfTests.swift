import AppKit
import Foundation
import Testing
@testable import PixelPilotApp
@testable import PixelPilotClient
@testable import PixelPilotCore

/// "Open 2PixelPilot": macOS hands a running app its own `open` as a click on
/// its Dock icon, and the second one closes the pill, stops the task and turns
/// listening off. The app shows its Settings instead. Nothing is opened here.
@MainActor @Suite struct OpenItselfTests {
    static let own = "/Applications/OpenItselfFixture.app"
    final class Calls { var opened: [(OpenTarget, Bool)] = [], shown: [Bool] = [] }

    /// A session wired as the app wires it, never started; `own` is this app.
    func session(_ mode: InputMode) -> (Executor, AppState, ClientSession, Calls) {
        let calls = Calls()
        var cfg = SessionConfig()
        cfg.mode = mode
        cfg.captureEnabled = false
        let state = onboardingState()
        let s = ClientSession(config: cfg)
        state.session = s
        state.wire(s)
        state.showSettings = { calls.shown.append($0) }
        let e = s.executor
        e.resolveOpen = { .app(path: $0 == "2PixelPilot" ? Self.own : "/Applications/Other.app") }
        e.performOpen = { target, front in
            calls.opened.append((target, front))
            return nil
        }
        e.isThisApp = { $0 == Self.own }
        e.runningPID = { $0 == Self.own ? e.ownPID : 4242 }
        e.frontmostPID = { 5151 }
        return (e, state, s, calls)
    }

    func settle(_ done: () -> Bool) async {
        for _ in 0..<200 where !done() { try? await Task.sleep(for: .milliseconds(5)) }
    }

    @Test func openingItselfShowsSettingsAndIsNoDockClick() async {
        for mode in [InputMode.drive, .background] {
            let (e, state, s, calls) = session(mode)
            let out = e.execute(.open(target: "2PixelPilot"), mapping: nil)
            await settle { !calls.shown.isEmpty }
            #expect(out.ok && out.observed["open"] == "app" && calls.opened.isEmpty, "\(mode)")
            // Drive brings it forward; Background leaves the keyboard where it is.
            #expect(calls.shown == [mode == .drive], "\(mode)")
            #expect(state.session === s)
            // Any other app opens as before.
            #expect(e.execute(.open(target: "Other"), mapping: nil).ok && calls.opened.count == 1)
        }
        // A dry run only says what it would open.
        let (e, _, _, calls) = session(.dryRun)
        #expect(e.execute(.open(target: "2PixelPilot"), mapping: nil).ok)
        try? await Task.sleep(for: .milliseconds(20))
        #expect(calls.shown.isEmpty && calls.opened.isEmpty)
    }

    /// The keys after it go nowhere: not into the app used before, not into
    /// the one in front, not into 2PixelPilot's own windows.
    @Test func keysAfterOpeningItselfAreRefused() {
        let (e, _, _, _) = session(.background)
        #expect(e.execute(.open(target: "Other"), mapping: nil).ok && e.keysTarget() == .app(4242))
        #expect(e.execute(.open(target: "2PixelPilot"), mapping: nil).ok)
        #expect(e.keysTarget() == .none && e.targetPID(at: nil) == nil)
        #expect(e.execute(.open(target: "Other"), mapping: nil).ok && e.keysTarget() == .app(4242))
    }

    /// The running copy counts, by its path; another app does not.
    @Test func knowsItself() {
        let e = Executor(mode: .dryRun)
        #expect(e.isThisApp(Bundle.main.bundleURL.path))
        #expect(!e.isThisApp("/System/Applications/Calculator.app"))
    }

    /// Settings holds the switch for confirmations: a key the agent posted
    /// does nothing in it, the user's own key does.
    @Test func theAgentCannotWorkSettings() throws {
        final class Keys: NSView {
            var downs = 0
            override var acceptsFirstResponder: Bool { true }
            override func keyDown(with event: NSEvent) { downs += 1 }
        }
        let w = AppWindows.make("settings", state: onboardingState())
        let view = Keys(frame: NSRect(x: 0, y: 0, width: 200, height: 200))
        w.contentView = view
        #expect(w.makeFirstResponder(view))
        let space = try #require(CGEvent(keyboardEventSource: nil, virtualKey: 49, keyDown: true))
        w.sendEvent(try #require(NSEvent(cgEvent: space)))
        #expect(view.downs == 1)
        space.setIntegerValueField(.eventSourceUserData, value: PixelPilot.eventTag)
        w.sendEvent(try #require(NSEvent(cgEvent: space)))
        #expect(view.downs == 1)
    }
}
