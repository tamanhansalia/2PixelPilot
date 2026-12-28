import AppKit
import PixelPilotClient
import Testing
@testable import PixelPilotApp

/// Contrast (WCAG 2.1) of the colours as macOS draws them, in light and dark,
/// on the window and on a grouped row.
private struct RGB { var r: Double, g: Double, b: Double, a: Double }

private func rgb(_ c: NSColor, _ look: NSAppearance.Name) -> RGB {
    var out = RGB(r: 0, g: 0, b: 0, a: 0)
    NSAppearance(named: look)!.performAsCurrentDrawingAppearance {
        let s = c.usingColorSpace(.sRGB)!
        out = RGB(r: s.redComponent, g: s.greenComponent, b: s.blueComponent, a: s.alphaComponent)
    }
    return out
}

private func over(_ top: RGB, _ under: RGB) -> RGB {
    func mix(_ t: Double, _ u: Double) -> Double { t * top.a + u * (1 - top.a) }
    return RGB(r: mix(top.r, under.r), g: mix(top.g, under.g), b: mix(top.b, under.b), a: 1)
}

private func luminance(_ c: RGB) -> Double {
    func ch(_ v: Double) -> Double { v <= 0.03928 ? v / 12.92 : pow((v + 0.055) / 1.055, 2.4) }
    return 0.2126 * ch(c.r) + 0.7152 * ch(c.g) + 0.0722 * ch(c.b)
}

private func contrast(_ text: NSColor, on under: [NSColor], _ look: NSAppearance.Name) -> Double {
    let back = under.dropFirst().reduce(rgb(under[0], look)) { over(rgb($1, look), $0) }
    let a = luminance(over(rgb(text, look), back)), b = luminance(back)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)
}

@Test func theContrastMeasureIsRight() {
    #expect(abs(contrast(.black, on: [.white], .aqua) - 21) < 0.01)
}

@Test func statusTextMeetsAAContrastInLightAndDark() {
    let texts: [(String, NSColor)] = [("text", .labelColor), ("waiting", Theme.Palette.holdTextNS),
                                      ("done", Theme.Palette.landedTextNS), ("error", Theme.Palette.cutawayNS)]
    for look in [NSAppearance.Name.aqua, .darkAqua] {
        for (name, color) in texts {
            let page = contrast(color, on: [.windowBackgroundColor], look)
            let row = contrast(color, on: [.windowBackgroundColor, .quaternarySystemFill], look)
            #expect(page >= 4.5, "\(name) on the window, \(look.rawValue): \(page)")
            #expect(row >= 4.5, "\(name) on a row, \(look.rawValue): \(row)")
        }
    }
}

/// The companion's name tag: its words on its own colour, in every state.
@Test func nameTagTextMeetsAAContrast() {
    for state in BuddyState.allCases {
        let look = Theme.Tag.look(state)
        let c = contrast(look.textNS, on: [look.fillNS], .aqua)
        #expect(c >= 4.5, "\(state): \(c)")
    }
}

/// The trail, the click ring and the small logo have nothing behind them, so
/// their one green shows on a white and on a dark window (3:1 for graphics).
@Test func theCompanionsGreenShowsOnLightAndDark() {
    let white = contrast(Theme.Palette.canopyNS, on: [.white], .aqua)
    let dark = contrast(Theme.Palette.canopyNS, on: [NSColor(srgbRed: 0.12, green: 0.12, blue: 0.13, alpha: 1)], .darkAqua)
    #expect(white >= 3 && dark >= 3, "\(white) on white, \(dark) on dark")
}

/// The menu bar icon's pointer is dark on a light menu bar and light on a dark
/// one, also with the orange dot, when macOS does not tint it.
@Test func menuBarIconShowsOnALightAndADarkMenuBar() throws {
    #expect(StatusIcon.image(running: false).isTemplate)
    for (look, light) in [(NSAppearance.Name.aqua, false), (.darkAqua, true)] {
        let image = StatusIcon.image(running: true)
        #expect(!image.isTemplate)
        let rep = try #require(NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 36, pixelsHigh: 36, bitsPerSample: 8, samplesPerPixel: 4,
                                                hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0))
        rep.size = image.size
        NSAppearance(named: look)!.performAsCurrentDrawingAppearance {
            NSGraphicsContext.saveGraphicsState()
            NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
            image.draw(in: NSRect(origin: .zero, size: image.size))
            NSGraphicsContext.restoreGraphicsState()
        }
        let pointer = try #require(rep.colorAt(x: 9, y: 9)), dot = try #require(rep.colorAt(x: 27, y: 27))
        #expect(pointer.alphaComponent > 0.7)
        #expect((pointer.brightnessComponent > 0.5) == light, "\(look.rawValue)")
        #expect(dot.redComponent > 0.9 && dot.blueComponent < 0.4)
    }
}
