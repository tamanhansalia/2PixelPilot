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
