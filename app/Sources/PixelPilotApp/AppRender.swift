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
        var shots: [(String, () -> AnyView)] = SettingsView.Pane.allCases.map { pane in
            ("settings-\(String(describing: pane))", { AnyView(SettingsView(state: state, pane: pane)) })
        }
        shots.append(("popover", {
            AnyView(PopoverView(state: state)
                .background(P.surface)
                .clipShape(RoundedRectangle(cornerRadius: Theme.Radius.popover))
                .overlay(RoundedRectangle(cornerRadius: Theme.Radius.popover).stroke(P.hairline, lineWidth: 0.5)))
        }))
        shots.append(("history", { AnyView(HistoryView(state: state)) }))
        var ok = true
        for (name, make) in shots {
            for dark in [false, true] {
                let file = out.appendingPathComponent("\(name)-\(dark ? "dark" : "light").png")
                if let png = snapshot(make(), dark: dark, titled: name != "popover"), (try? png.write(to: file)) != nil {
                    print("wrote \(file.path)")
                } else {
                    print("failed \(file.path)")
                    ok = false
                }
            }
        }
        return ok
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
        w.backgroundColor = dark ? NSColor(hex: 0x262624) : NSColor(hex: 0xFAF9F5)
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
