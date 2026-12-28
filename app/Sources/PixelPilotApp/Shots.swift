import AppKit
import PixelPilotClient
import PixelPilotCore
import SwiftUI

/// `PixelPilotApp --shot NAME`: render one window with sample data so the
/// design can be checked against the mock. No brain, no microphone, no prompts.
enum Shots {
    static var keep: [AnyObject] = []
    static let suite = "io.github.tamanhansalia.pixelpilot.app.shots"

    /// Sample settings go to a throwaway suite. They used to go to the user's
    /// own settings: a shot of the dry-run page left the real install on the
    /// Demo model, which plans and never acts.
    static func isolateSettings(store given: UserDefaults? = nil) {
        guard let store = given ?? UserDefaults(suiteName: suite) else { exit(2) }
        if given == nil { store.removePersistentDomain(forName: suite) }
        AppState.store = store
        HistoryStore.enabled = false
    }

    static func run(name: String, argv: [String]) {
        isolateSettings()
        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)
        if let i = argv.firstIndex(of: "--theme"), i + 1 < argv.count {
            app.appearance = NSAppearance(named: argv[i + 1] == "dark" ? .darkAqua : .aqua)
        }
        let state = sample()
        let w: NSWindow
        switch name {
        case "popover", "popover-demo", "popover-live-error":
            if name == "popover-live-error" {  // Live turned itself off: no Gemini key (public #119)
                state.liveError = "Live needs a Gemini API key: add one in Settings > Models (GEMINI_API_KEY), then turn Live on again"
            }
            if name == "popover-demo" {  // the Demo model with a Codex CLI signed in
                state.provider = "Demo"
                state.model = "demo"
                state.status = .off
                state.tasks = []
                state.chatgptSignIn = .chatgpt
                state.keyIsSaved = { _ in false }
            }
            let host = NSHostingView(rootView: PopoverView(state: state)
                .background(P.surface)
                .clipShape(RoundedRectangle(cornerRadius: Theme.Radius.popover))
                .overlay(RoundedRectangle(cornerRadius: Theme.Radius.popover).stroke(P.hairline, lineWidth: 0.5)))
            let size = host.fittingSize
            w = NSWindow(contentRect: NSRect(origin: .zero, size: size), styleMask: [.borderless], backing: .buffered, defer: false)
            w.isOpaque = false
            w.backgroundColor = .clear
            w.contentView = host
        case "bar", "bar-task", "bar-listening", "bar-answer", "bar-notice", "bar-permission", "bar-flight":
            // The real command pill, where the app opens it.
            (state.provider, state.model) = ("OpenAI", "gpt-6-luna")
            state.readPermissions = { .init(screenRecording: name != "bar-permission", accessibility: true, microphone: .allowed) }
            if name != "bar-task" { (state.tasks, state.label, state.memoryNotice) = ([], .idle, nil) }
            if name == "bar-answer" { state.answer = "One result: Jev Lindqvist, in Directory." }
            if name == "bar-notice" { state.liveError = "Microphone unavailable. Check Settings > Voice." }
            if name == "bar-listening" { (state.live, state.liveRan) = (true, true); state.overlay.model.micLevel = 0.7 }
            let bar = CommandBarController(state: state, openSettings: {}, openHistory: {})
            if name == "bar-flight", let i = argv.firstIndex(of: "--frames"), i + 1 < argv.count {
                keep.append(bar)
                flight(bar, to: URL(fileURLWithPath: argv[i + 1]))
                app.run()
            }
            bar.show(takingKeyboard: false)
            guard let panel = bar.panel else { exit(2) }
            keep.append(bar)
            w = panel
        case "settings-models":  // a ChatGPT plan with its model list; no Codex, no Keychain
            state.provider = ChatGPTPlan.providerName
            state.model = "gpt-6.1-terra"
            state.chatgptSignIn = .chatgpt
            let list = #"{"models":[{"id":"gpt-6.1-terra","name":"GPT-6.1-Terra","fast":true},{"id":"gpt-6-luna","name":"GPT-6-Luna","fast":true}]}"#
            ModelLists.shared.tool = { _, _ in .init(executable: "/bin/echo", arguments: [list], environment: [:]) }
            w = AppWindows.settings(SettingsView(state: state, pane: .models))
        case _ where name == "onboarding" || name.hasPrefix("onboarding-"):
            // onboarding (agent), onboarding-share, -permissions, -voice, -practice (old names still work)
            let step = OnboardingRender.step(named: String(name.dropFirst("onboarding".count).drop { $0 == "-" }))
            w = AppWindows.make("onboarding", state: state)
            w.contentViewController = NSHostingController(rootView: OnboardingView(state: state, flow: .walked(to: step)))
            w.titlebarAppearsTransparent = true
            w.titleVisibility = .hidden
        default:
            w = AppWindows.make(name, state: state)
        }
        w.level = .floating
        w.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        if !name.hasPrefix("bar") { w.center() }  // the bar keeps its own place
        w.orderFrontRegardless()
        keep.append(w)
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.8) {
            let mainH = CGDisplayBounds(CGMainDisplayID()).height
            let f = w.frame
            let s = String(format: "%.0f,%.0f,%.0f,%.0f", f.minX, mainH - f.maxY, f.width, f.height)
            // Window id for `screencapture -l` (captures only this window).
            if let i = argv.firstIndex(of: "--frame-file"), i + 1 < argv.count {
                try? String(w.windowNumber).write(toFile: argv[i + 1], atomically: true, encoding: .utf8)
            }
            print("window \(w.windowNumber) \(s)")
            // The window itself as a picture (only this app's own window is read).
            if let i = argv.firstIndex(of: "--png"), i + 1 < argv.count {
                let png = MainActor.assumeIsolated { AppRender.windowPNG(w) }
                try? png?.write(to: URL(fileURLWithPath: argv[i + 1]))
                if let v = w.screen?.visibleFrame { print("visible \(v) frame \(w.frame)") }
            }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 4) { exit(0) }
        app.run()
    }

    /// The pill opening from the Dock and going back, one picture every
    /// 40 ms (`out-0400.png` is 0.4 s after the click). Only this app's own windows are read.
    static func flight(_ bar: CommandBarController, to dir: URL) {
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        func film(_ name: String, _ seconds: Double, then next: @escaping () -> Void) {
            let began = CACurrentMediaTime()
            Timer.scheduledTimer(withTimeInterval: 0.04, repeats: true) { t in
                let ms = Int((CACurrentMediaTime() - began) * 1000)
                let png = MainActor.assumeIsolated { AppRender.ownWindowsPNG() }
                try? png?.write(to: dir.appendingPathComponent(String(format: "%@-%04d.png", name, ms)))
                if Double(ms) > seconds * 1000 { t.invalidate(); next() }
            }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) {
            bar.openFromDock(listen: false)
            film("in", 1.3) {
                bar.close()
                film("out", 1.0) { exit(0) }
            }
        }
    }

    /// Sample tasks shaped like the design mock. Never saved to disk.
    static func sample() -> AppState {
        let s = AppState.shared
        s.keyIsSaved = { _ in true }  // the sample has a working model: no Keychain read, no offer
        s.chatgptSignIn = .missing  // and the Codex CLI is never run for a shot
        s.status = .connected
        s.sampleMemory()  // never the user's own
        s.label = .waiting
        s.mode = .background
        let now = Date()
        func step(_ id: String, _ line: String, _ text: String, _ st: Step.Status, _ c: [Double], waited: Double? = nil) -> Step {
            var x = Step(id: id, line: line, text: text, status: st)
            if c.count == 6 { (x.see, x.send, x.think, x.act, x.app, x.check) = (c[0], c[1], c[2], c[3], c[4], c[5]) }
            x.waitedMs = waited
            return x
        }
        var current = TaskRecord(id: "9", title: "Search for Jev", state: "active", started: now.addingTimeInterval(-6), mode: "background")
        current.steps = [
            step("c1", "say \"search for Jev\"", "Heard \"search for Jev\"", .done, [120, 60, 520, 40, 80, 80]),
            step("c2", "click 712 116", "Clicked the search field", .done, [90, 40, 610, 60, 210, 130]),
            step("c3", "type \"Jev\"", "Typed \"Jev\"", .done, [80, 40, 430, 90, 120, 80]),
            step("c4", "click 852 116", "Press Search", .waiting, []),
            step("c5", "done \"Check the results\"", "Check the results", .todo, []),
        ]
        var t1 = TaskRecord(id: "8", title: "Search for Jev", state: "done", started: now.addingTimeInterval(-600), ended: now.addingTimeInterval(-591.6), mode: "background",
                            notes: ["Typed Jev in Directory and pressed Search after the 3 s confirm. One result, Jev Lindqvist."])
        t1.steps = [
            step("a1", "click 712 116", "Clicked the search field", .done, [90, 40, 610, 120, 180, 100]),
            step("a2", "type \"Jev\"", "Typed into the field", .done, [80, 40, 430, 90, 120, 80]),
            step("a3", "click 852 116", "Pressed Search", .done, [90, 40, 410, 3260, 120, 100], waited: 3000),
            step("a4", "check \"Results for Jev\"", "Confirmed one result", .done, [60, 30, 300, 0, 0, 70]),
        ]
        let t2 = TaskRecord(id: "7", title: "Rename the Q4 deck in Finder", state: "done", started: now.addingTimeInterval(-7200), ended: now.addingTimeInterval(-7186), mode: "background")
        let t3 = TaskRecord(id: "6", title: "Find the Kitehouse invoice in Mail", state: "done", started: now.addingTimeInterval(-14400), ended: now.addingTimeInterval(-14378), mode: "dry-run")
        let t4 = TaskRecord(id: "5", title: "Book Thursday 3 pm with Sam", state: "stopped", started: now.addingTimeInterval(-90000), ended: now.addingTimeInterval(-89991), mode: "background")
        s.tasks = [current, t1, t2, t3, t4]
        return s
    }
}

extension AppState {
    /// A made-up memory for shots: the brain's command is not run, so the
    /// user's own memory is neither read nor shown.
    func sampleMemory() {
        let sample = #"{"ok": true, "error": null, "enabled": true, "instructions": "Keep answers short.", "facts": [{"id": 1, "text": "My boss is Sarah", "source": "said", "at": 0}, {"id": 2, "text": "I use Arc for work", "source": "learned", "at": 0}], "tasks": [{"id": 3, "request": "Find the Kitehouse invoice in Mail", "result": "Found it: 12 June, 240 euros", "end": "done", "at": 0}]}"#
        memories.runner = { _ in Data(sample.utf8) }
        brainMemory = true
        memoryNotice = Memories.Notice(MemoryUpdated(action: "saved", items: [.init(id: 2, text: "I use Arc for work")]))
    }
}

struct VisualEffect: NSViewRepresentable {
    let material: NSVisualEffectView.Material
    func makeNSView(context: Context) -> NSVisualEffectView {
        let v = NSVisualEffectView()
        v.material = material
        v.blendingMode = .behindWindow
        v.state = .active
        return v
    }
    func updateNSView(_ v: NSVisualEffectView, context: Context) {}
}
