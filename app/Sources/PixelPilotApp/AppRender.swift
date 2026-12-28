import AppKit
import ObjectiveC
import PixelPilotClient
import PixelPilotCore
import SwiftUI

/// `PixelPilotApp --render-app DIR`: the Settings pages, the popover and the
/// history window to PNG, light and dark, with the sample tasks from `--shot`.
/// Each view is drawn into a window kept off every screen and read back from
/// its layers, so nothing needs screen capture. Settings live in a
/// throwaway suite and a throwaway Keychain service: nothing of the user's is read.
@MainActor
enum AppRender {
    static func run(to dir: String) -> Bool {
        KeychainStore.service = "io.github.tamanhansalia.pixelpilot.app-render"
        Shots.isolateSettings()
        defer { AppState.store.removePersistentDomain(forName: Shots.suite) }
        let app = NSApplication.shared
        app.setActivationPolicy(.prohibited)
        let out = URL(fileURLWithPath: dir)
        try? FileManager.default.createDirectory(at: out, withIntermediateDirectories: true)
        drawAsFront()
        let state = Shots.sample()
        state.keyIsSaved = { ["OPENROUTER_API_KEY", "OPENAI_API_KEY"].contains($0) }  // two saved keys, the rest not
        // Settings in its own window, as the app opens it: each page, then
        // the pages that open from a row.
        var settings: [(String, SettingsView)] = SettingsView.Pane.allCases.map { pane in
            ("settings-\(String(describing: pane))", SettingsView(state: state, pane: pane))
        }
        settings.append(("settings-memory", SettingsView(state: state, pane: .privacy, path: [.memory])))
        settings.append(("settings-notes", SettingsView(state: state, pane: .privacy, path: [.appNotes])))
        settings.append(("settings-search", SettingsView(state: state, query: "mic")))
        var ok = true
        for (name, view) in settings {
            for dark in [false, true] {
                ok = write(settingsSnapshot(view, dark: dark), name: name, dark: dark, to: out) && ok
            }
        }
        // Voice with Gemini Live picked under Speak replies.
        let spoken = (state.voiceOn, state.replyVoice, state.liveMode.enabled, state.keyIsSaved)
        state.keyIsSaved = { ["OPENROUTER_API_KEY", "GEMINI_API_KEY"].contains($0) }
        (state.voiceOn, state.replyVoice) = (true, .live(LiveProviders.appDefault))
        for dark in [false, true] {
            ok = write(settingsSnapshot(SettingsView(state: state, pane: .voice), dark: dark, scrolled: 980), name: "settings-voice-live", dark: dark, to: out) && ok
        }
        (state.voiceOn, state.replyVoice) = (spoken.0, spoken.1)
        state.setLiveModeEnabled(spoken.2)
        state.keyIsSaved = spoken.3
        // The sheet behind Models > Advanced…
        var shots: [(String, () -> AnyView)] = [("settings-advanced", { AnyView(SettingsView(state: state).advanced) })]
        shots.append(("popover", {
            AnyView(PopoverView(state: state)
                .background(P.surface)
                .clipShape(RoundedRectangle(cornerRadius: Theme.Radius.popover))
                .overlay(RoundedRectangle(cornerRadius: Theme.Radius.popover).stroke(P.hairline, lineWidth: 0.5)))
        }))
        shots.append(("popover-last-answer", {
            state.lastAnswer = "The meeting is at 3 pm."
            return AnyView(PopoverView(state: state).background(P.surface))
        }))
        shots.append(("history", { AnyView(HistoryView(state: state)) }))
        // The command bar, last: its states change the sample. At rest, with a
        // request typed, a task running, an answer, and a failure.
        let tasks = state.tasks
        state.keyIsSaved = { _ in true }  // a working model: no offer under the bar
        func bar(_ set: @escaping () -> Void) -> () -> AnyView {
            {
                (state.tasks, state.draft, state.answer, state.answerIsProblem, state.memoryNotice) = ([], "", nil, false, nil)
                state.lastAnswer = nil
                set()
                return AnyView(PopoverView(state: state, compact: true).background(P.surfaceSunken))
            }
        }
        shots.append(("bar", bar {}))
        shots.append(("bar-typed", bar { state.draft = "Search for Jev" }))
        shots.append(("bar-task", bar { state.tasks = tasks }))
        shots.append(("bar-answer", bar { state.answer = "One result: Jev Lindqvist, in Directory." }))
        shots.append(("bar-problem", bar {
            state.answer = "Task stopped: Confirmation timed out. Try again, or pick a faster model."
            state.answerIsProblem = true
        }))
        shots.append(("bar-last-answer", bar {  // at rest, with a real model
            (state.provider, state.model, state.label) = ("OpenAI", "gpt-6-luna", .idle)
            state.lastAnswer = "The meeting is at 3 pm."
        }))
        for (name, make) in shots {
            for dark in [false, true] {
                let titled = !name.hasPrefix("popover") && !name.hasPrefix("bar")
                ok = write(snapshot(make(), dark: dark, titled: titled), name: name, dark: dark, to: out) && ok
            }
        }
        return ok
    }

    static func write(_ png: Data?, name: String, dark: Bool, to dir: URL) -> Bool {
        let file = dir.appendingPathComponent("\(name)-\(dark ? "dark" : "light").png")
        let done = png.map { (try? $0.write(to: file)) != nil } ?? false
        print("\(done ? "wrote" : "failed") \(file.path)")
        return done
    }

    /// A Settings page in the window the app itself opens (`AppWindows.settings`),
    /// kept off every screen. PIXELPILOT_RENDER_HEIGHT makes it taller, to
    /// see a whole page at once.
    static func settingsSnapshot(_ view: SettingsView, dark: Bool, scrolled: CGFloat = 0) -> Data? {
        let appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        NSApplication.shared.appearance = appearance
        let w = AppWindows.settings(view)
        object_setClass(w, FrontWindow.self)  // draws as the front window; adds no storage
        if let tall = ProcessInfo.processInfo.environment["PIXELPILOT_RENDER_HEIGHT"].flatMap({ Double($0) }) {
            w.setContentSize(NSSize(width: SettingsView.width, height: CGFloat(tall)))
        }
        w.setFrameOrigin(NSPoint(x: -20000, y: -20000))
        w.appearance = appearance
        w.isReleasedWhenClosed = false
        w.orderFrontRegardless()
        defer { w.orderOut(nil) }
        RunLoop.main.run(until: Date().addingTimeInterval(0.6))
        w.contentView?.layoutSubtreeIfNeeded()
        if scrolled > 0, let page = scrollViews(in: w.contentView).max(by: { ($0.documentView?.frame.height ?? 0) < ($1.documentView?.frame.height ?? 0) }) {
            page.contentView.scroll(to: NSPoint(x: 0, y: scrolled))
            page.reflectScrolledClipView(page.contentView)
            RunLoop.main.run(until: Date().addingTimeInterval(0.4))
        }
        return windowPNG(w)
    }

    private static func scrollViews(in v: NSView?) -> [NSScrollView] {
        guard let v else { return [] }
        return ((v as? NSScrollView).map { [$0] } ?? []) + v.subviews.flatMap { scrollViews(in: $0) }
    }

    /// Pictures show the app as it looks in front: the accent-filled buttons
    /// draw grey in an inactive app. Renders only, never the running app.
    static func drawAsFront() {
        for name in ["isActive", "_isActiveApp"] {
            if let real = class_getInstanceMethod(NSApplication.self, NSSelectorFromString(name)),
               let front = class_getInstanceMethod(FrontApp.self, #selector(getter: FrontApp.isActive)) {
                method_setImplementation(real, method_getImplementation(front))
            }
        }
    }

    /// One view at its own size in a window off every screen, as PNG at 2x.
    static func snapshot(_ view: some View, dark: Bool, size: CGSize? = nil, titled: Bool = true) -> Data? {
        let appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        NSApplication.shared.appearance = appearance
        let host = NSHostingView(rootView: view)
        let fit = size ?? host.fittingSize
        let w = FrontWindow(contentRect: NSRect(x: -20000, y: -20000, width: fit.width, height: fit.height),
                            styleMask: titled ? [.titled, .closable, .miniaturizable, .fullSizeContentView] : [.borderless],
                            backing: .buffered, defer: false)
        if titled {
            // As the app's own windows: buttons on the content, no title text.
            w.titlebarAppearsTransparent = true
            w.titleVisibility = .hidden
            AppWindows.addToolbar(w)
            w.setContentSize(fit)
        }
        w.appearance = appearance
        w.backgroundColor = .windowBackgroundColor
        w.contentView = host
        w.orderFrontRegardless()
        defer { w.orderOut(nil) }
        // Let SwiftUI lay out, load lists and run its first updates.
        RunLoop.main.run(until: Date().addingTimeInterval(0.6))
        host.layoutSubtreeIfNeeded()
        return windowPNG(w) ?? png(of: host)
    }

    /// The window as the window server composites it, Liquid Glass included
    /// (a layer render leaves glass out). Only this app's own window is read.
    static func windowPNG(_ w: NSWindow) -> Data? {
        typealias Capture = @convention(c) (CGRect, UInt32, UInt32, UInt32) -> Unmanaged<CGImage>?
        guard let sym = dlsym(UnsafeMutableRawPointer(bitPattern: -2), "CGWindowListCreateImage") else { return nil }
        let capture = unsafeBitCast(sym, to: Capture.self)
        // optionIncludingWindow; boundsIgnoreFraming | bestResolution
        guard let image = capture(.null, 1 << 3, UInt32(w.windowNumber), (1 << 0) | (1 << 3))?.takeRetainedValue(),
              image.width > 1 else { return nil }
        return NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:])
    }

    /// All of this app's own windows on the main display, as they lie on it.
    static func ownWindowsPNG() -> Data? {
        typealias Capture = @convention(c) (CGRect, CFArray, UInt32) -> Unmanaged<CGImage>?
        guard let sym = dlsym(UnsafeMutableRawPointer(bitPattern: -2), "CGWindowListCreateImageFromArray") else { return nil }
        let capture = unsafeBitCast(sym, to: Capture.self)
        var ids = NSApp.windows.filter { $0.isVisible && $0.windowNumber > 0 }.sorted { $0.level.rawValue > $1.level.rawValue }
            .map { UnsafeRawPointer(bitPattern: UInt($0.windowNumber)) }
        guard !ids.isEmpty, let list = CFArrayCreate(nil, &ids, ids.count, nil),
              let image = capture(CGDisplayBounds(CGMainDisplayID()), list, 1 << 4)?.takeRetainedValue() else { return nil }
        return NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:])
    }

    /// The view's layers drawn into a 2x bitmap: AppKit draws filled
    /// (accent) buttons into layers that `cacheDisplay` does not read.
    static func png(of view: NSView) -> Data? {
        view.wantsLayer = true
        view.displayIfNeeded()
        guard let layer = view.layer else { return nil }
        let scale: CGFloat = 2
        let w = Int(view.bounds.width * scale), h = Int(view.bounds.height * scale)
        guard let ctx = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0,
                                  space: CGColorSpace(name: CGColorSpace.sRGB)!,
                                  bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return nil }
        ctx.scaleBy(x: scale, y: scale)
        if !view.isFlipped {
            // Layer geometry is bottom-up already for an unflipped view.
        } else {
            ctx.translateBy(x: 0, y: view.bounds.height)
            ctx.scaleBy(x: 1, y: -1)
        }
        layer.render(in: ctx)
        guard let image = ctx.makeImage() else { return nil }
        return NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:])
    }
}

/// A window that draws as the active one (accent-filled buttons) without
/// ever taking focus: renders only.
final class FrontWindow: NSWindow {
    override var isKeyWindow: Bool { true }
    override var isMainWindow: Bool { true }
    // AppKit asks these (not isActive) before drawing a control in its active look.
    @objc(_hasActiveAppearance) func hasActiveAppearance() -> Bool { true }
    @objc(_hasActiveAppearanceIgnoringKeyFocus) func hasActiveAppearanceIgnoringKeyFocus() -> Bool { true }
    @objc(_hasKeyAppearance) func hasKeyAppearance() -> Bool { true }
    @objc(_hasMainAppearance) func hasMainAppearance() -> Bool { true }
    @objc(hasKeyAppearance) func publicKeyAppearance() -> Bool { true }
}

private final class FrontApp: NSObject {
    @objc var isActive: Bool { true }
}
