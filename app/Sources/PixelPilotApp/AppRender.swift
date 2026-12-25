import AppKit
import PixelPilotClient
import PixelPilotCore
import SwiftUI

/// `PixelPilotApp --render-app DIR`: the Settings pages, the popover and the
/// history window to PNG, light and dark, with the sample tasks from `--shot`.
/// Each view is drawn into a window kept off every screen and read back with
/// `cacheDisplay`, so nothing needs screen capture. Settings live in a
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
        let state = Shots.sample()
        var shots: [(String, () -> AnyView)] = SettingsView.Pane.allCases.map { pane in
            ("settings-\(pane.rawValue.lowercased())", { AnyView(SettingsView(state: state, pane: pane)) })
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
                let appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
                app.appearance = appearance
                let host = NSHostingView(rootView: make())
                let size = host.fittingSize
                let w = NSWindow(contentRect: NSRect(x: -20000, y: -20000, width: size.width, height: size.height),
                                 styleMask: [.borderless], backing: .buffered, defer: false)
                w.appearance = appearance
                w.backgroundColor = dark ? NSColor(hex: 0x262624) : NSColor(hex: 0xFAF9F5)
                w.contentView = host
                w.orderFrontRegardless()
                // Let SwiftUI lay out, load lists and run its first updates.
                RunLoop.main.run(until: Date().addingTimeInterval(0.6))
                host.layoutSubtreeIfNeeded()
                let file = out.appendingPathComponent("\(name)-\(dark ? "dark" : "light").png")
                guard let rep = host.bitmapImageRepForCachingDisplay(in: host.bounds) else { ok = false; continue }
                host.cacheDisplay(in: host.bounds, to: rep)
                if let png = rep.representation(using: .png, properties: [:]), (try? png.write(to: file)) != nil {
                    print("wrote \(file.path)")
                } else {
                    print("failed \(file.path)")
                    ok = false
                }
                w.orderOut(nil)
            }
        }
        return ok
    }
}
