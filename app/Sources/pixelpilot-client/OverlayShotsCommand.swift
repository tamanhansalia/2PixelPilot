import AppKit
import PixelPilotClient
import SwiftUI

/// `pixelpilot-client overlay-shots --out DIR`
///
/// The name tag, the bubbles and the question card on one sheet, and where the
/// overlay places them on another, light and dark, rendered offscreen with ImageRenderer: nothing on the real screen is
/// read. Run with PIXELPILOT_SOLID=1 (ImageRenderer cannot draw materials).
enum OverlayShotsCommand {
    static func run(_ args: Args) {
        guard let out = args.options["out"] else { fail("overlay-shots needs --out DIR") }
        _ = NSApplication.shared
        MainActor.assumeIsolated {
            for (name, scheme) in [("light", ColorScheme.light), ("dark", ColorScheme.dark)] {
                NSApp.appearance = NSAppearance(named: scheme == .dark ? .darkAqua : .aqua)
                for (sheet, view) in [("overlay", AnyView(OverlayGallery())), ("scenes", AnyView(OverlayScenes()))] {
                    let r = ImageRenderer(content: view.environment(\.colorScheme, scheme))
                    r.scale = 2
                    guard let img = r.cgImage else { fail("overlay-shots: could not render \(sheet) \(name)") }
                    let url = URL(fileURLWithPath: out).appendingPathComponent("\(sheet)-\(name).png")
                    do { try DrawShots.writePNG(img, to: url) } catch { fail("overlay-shots: \(error)") }
                    print(url.path)
                }
            }
        }
    }
}
