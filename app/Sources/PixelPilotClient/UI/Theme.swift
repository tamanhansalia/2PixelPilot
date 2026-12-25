import AppKit
import SwiftUI

/// 2PixelPilot design tokens. Every colour, font,
/// radius, spring and timing used by the overlay and the app comes from here.
public enum Theme {
    /// Light/dark colour from two hex values (alpha optional).
    static func dynamic(_ light: UInt32, _ dark: UInt32, la: CGFloat = 1, da: CGFloat = 1) -> Color {
        Color(nsColor: NSColor(name: nil) { app in
            let isDark = app.bestMatch(from: [.darkAqua, .vibrantDark, .accessibilityHighContrastDarkAqua]) != nil
            return isDark ? NSColor(hex: dark, alpha: da) : NSColor(hex: light, alpha: la)
        })
    }

    /// Warm paper neutrals, near-black ink and one clay accent. Light is
    /// ivory, dark is charcoal; every text colour passes WCAG AA (4.5:1) on
    /// both surfaces (OnboardingAccessibilityTests checks the exact values).
    public enum Palette {
        /// The one accent: the companion, focus, selection, small marks. Not for text.
        public static let canopy = dynamic(0xD97757, 0xD97757)
        public static let canopyHi = dynamic(0xE08B6F, 0xE39A80)
        public static let canopyDeep = dynamic(0xC0603F, 0xC96A48)
        public static let canopySoft = dynamic(0xD97757, 0xD97757, la: 0.12, da: 0.18)
        /// Filled buttons (white text, 4.95:1) and accent text on paper.
        public static let action = dynamic(0xB5532F, 0xB5532F)
        public static let accentText = dynamic(0x9C4829, 0xE59A7C)
        public static let sky = dynamic(0x5F7E9F, 0x8FA9C6)
        public static let hold = dynamic(0xC99A3C, 0xE0B060)
        public static let holdDeep = dynamic(0xA87A22, 0xC8962E)
        /// Waiting and warning text (6.1:1 on paper, 7.6:1 on charcoal); `hold` is for marks only.
        public static let holdText = dynamic(0x7A5A12, 0xE0B060)
        public static let cutaway = dynamic(0xB9443E, 0xF08A80)
        public static let landed = dynamic(0x4F8A4F, 0x8FC28A)
        /// Done and ready text (5.7:1 on paper); `landed` is for marks only.
        public static let landedText = dynamic(0x3B6E3F, 0x8FC28A)
        public static let ink = dynamic(0x1F1E1D, 0xFAF9F5)
        public static let ink2 = dynamic(0x5E5D59, 0xC2C0B6)
        public static let ink3 = dynamic(0x6A6963, 0xA3A198)
        public static let hairline = dynamic(0x1F1E1D, 0xFFFFFF, la: 0.10, da: 0.10)
        public static let hairlineStrong = dynamic(0x1F1E1D, 0xFFFFFF, la: 0.18, da: 0.18)
        public static let surface = dynamic(0xFAF9F5, 0x262624)
        public static let surfaceSunken = dynamic(0xF0EEE6, 0x1F1E1D)
        public static let materialTint = dynamic(0xFAF9F5, 0x262624, la: 0.80, da: 0.82)
        public static let stratos = Color(nsColor: NSColor(hex: 0x1F1E1D))
    }

    /// Flat fills: one colour per state, no glow and no sky.
    public enum Gradient {
        public static func color(for s: BuddyState) -> Color {
            switch s {
            case .waiting, .paused: return Palette.hold
            case .error: return Palette.cutaway
            default: return Palette.canopy
            }
        }
        public static func colors(for s: BuddyState) -> [Color] { [color(for: s), color(for: s)] }
        public static func body(for s: BuddyState) -> LinearGradient {
            LinearGradient(colors: colors(for: s), startPoint: .topLeading, endPoint: .bottomTrailing)
        }
        /// The practice stage's backdrop: plain paper.
        public static let altitude = LinearGradient(colors: [Palette.surfaceSunken, Palette.surfaceSunken],
                                                    startPoint: .top, endPoint: .bottom)
    }

    public enum Typography {
        /// Headings are set in the system serif (New York); everything else in SF.
        public static let display = Font.system(size: 28, weight: .medium, design: .serif)
        public static let title = Font.system(size: 17, weight: .semibold, design: .serif)
        public static let headline = Font.system(size: 13, weight: .semibold)
        public static let body = Font.system(size: 13)
        public static let bubble = Font.system(size: 13.5, weight: .medium)
        public static let label = Font.system(size: 12, weight: .semibold)
        public static let callout = Font.system(size: 12)
        public static let caption = Font.system(size: 11, weight: .medium)
        public static let mono = Font.system(size: 11, design: .monospaced)
        public static let monoStrong = Font.system(size: 11, weight: .semibold, design: .monospaced)
    }

    public enum Radius {
        public static let bubble: CGFloat = 14, popover: CGFloat = 14, window: CGFloat = 12, card: CGFloat = 10
        public static let field: CGFloat = 8, button: CGFloat = 7, segment: CGFloat = 7, keycap: CGFloat = 8
    }

    public enum Space {
        public static let s4: CGFloat = 4, s6: CGFloat = 6, s8: CGFloat = 8, s12: CGFloat = 12
        public static let s16: CGFloat = 16, s20: CGFloat = 20, s24: CGFloat = 24, s32: CGFloat = 32
        public static let popoverPadding: CGFloat = 14
    }

    public enum Motion {
        public static var reduce: Bool { NSWorkspace.shared.accessibilityDisplayShouldReduceMotion }
        static func spring(_ r: Double, _ d: Double) -> Animation {
            reduce ? .easeOut(duration: 0.2) : .spring(response: r, dampingFraction: d)
        }
        public static var snappy: Animation { spring(0.28, 0.82) }
        public static var buddy: Animation { spring(0.42, 0.72) }
        public static var soft: Animation { spring(0.55, 0.90) }
        public static var pop: Animation { spring(0.32, 0.60) }
    }

    public enum Duration {
        public static let micro = 0.12, fast = 0.18, base = 0.24, slow = 0.40
    }

    public enum Buddy {
        public static let size: CGFloat = 28
        public static let tip = CGPoint(x: 3, y: 3)
        /// Where the mark's body sits in its 28 x 28 box: state glyphs and rings centre here.
        public static let center = CGPoint(x: 12, y: 12)
        public static let tipToCenter = CGSize(width: center.x - tip.x, height: center.y - tip.y)
        public static let restOffset = CGSize(width: 24, height: 20)
        public static let breathPeriod: Double = 3.6
        public static func flightDuration(_ d: CGFloat) -> Double { min(max(Double(d) / 900, 0.55), 1.2) / speed.factor }

        /// How fast the companion glides to a target (Settings > General).
        public enum Speed: String, CaseIterable, Sendable {
            case slow, normal, fast
            public var factor: Double { self == .slow ? 0.65 : self == .fast ? 1.6 : 1 }
        }
        nonisolated(unsafe) public static var speed: Speed = .normal
        public static func arcLift(_ d: CGFloat) -> CGFloat { min(d * 0.22, 110) }
        public static let trailSamples = 12
        public static let trailStep: Double = 0.022
        public static let maxTilt: Double = 40
        public static let pillGap: CGFloat = 22
    }

    public enum Accessibility {
        public static var increaseContrast: Bool { NSWorkspace.shared.accessibilityDisplayShouldIncreaseContrast }
        public static var reduceTransparency: Bool { NSWorkspace.shared.accessibilityDisplayShouldReduceTransparency }
    }
}

/// What the Drop shows. One mapping from protocol labels, in one place.
public enum BuddyState: String, CaseIterable, Sendable {
    case idle, listening, thinking, working, waiting, paused, error, done

    public init(label: String) {
        switch label {
        case "Listening": self = .listening
        case "Thinking": self = .thinking
        case "Working": self = .working
        case "Paused": self = .paused
        case "Waiting for you": self = .waiting
        default: self = .idle
        }
    }

    public var word: String {
        switch self {
        case .idle: return ""
        case .listening: return "Listening"
        case .thinking: return "Thinking"
        case .working: return "Working"
        case .waiting: return "Waiting for you"
        case .paused: return "Paused"
        case .error: return "Error"
        case .done: return "Done"
        }
    }

    public var dot: Color {
        switch self {
        case .waiting, .paused: return Theme.Palette.hold
        case .error: return Theme.Palette.cutaway
        case .done: return Theme.Palette.landed
        default: return Theme.Palette.canopy
        }
    }
}

extension NSColor {
    convenience init(hex: UInt32, alpha: CGFloat = 1) {
        self.init(srgbRed: CGFloat((hex >> 16) & 0xFF) / 255, green: CGFloat((hex >> 8) & 0xFF) / 255,
                  blue: CGFloat(hex & 0xFF) / 255, alpha: alpha)
    }
}

/// Material that honours Reduce Transparency and Increase Contrast.
public struct FloatingSurface<S: Shape>: ViewModifier {
    let shape: S
    let material: Material
    public func body(content: Content) -> some View {
        let solid = Theme.Accessibility.reduceTransparency || Theme.Accessibility.increaseContrast
            || ProcessInfo.processInfo.environment["PIXELPILOT_SOLID"] == "1"
        if #available(macOS 26, *), !solid {
            // Liquid Glass: the system draws the edge, depth and light.
            content.glassEffect(.regular, in: shape)
        } else {
            materialSurface(content, solid: solid)
        }
    }

    func materialSurface(_ content: Content, solid: Bool) -> some View {
        content
            .background {
                if solid {
                    shape.fill(Theme.Palette.surface)
                } else {
                    shape.fill(material).overlay(shape.fill(Theme.Palette.materialTint))
                }
            }
            .overlay(shape.stroke(Theme.Accessibility.increaseContrast ? Theme.Palette.ink.opacity(0.35) : Theme.Palette.hairline,
                                  lineWidth: Theme.Accessibility.increaseContrast ? 1 : 0.5))
            .shadow(color: .black.opacity(0.16), radius: 9, y: 6)
            .shadow(color: .black.opacity(0.10), radius: 1, y: 1)
    }
}

extension View {
    public func floatingSurface<S: Shape>(_ shape: S, material: Material = .ultraThinMaterial) -> some View {
        modifier(FloatingSurface(shape: shape, material: material))
    }
}
