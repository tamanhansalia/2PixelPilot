import AppKit
import SwiftUI

/// 2PixelPilot design tokens. Every colour, font,
/// radius, spring and timing used by the overlay and the app comes from here.
public enum Theme {
    /// Light/dark colour from two hex values.
    static func dynamic(_ light: UInt32, _ dark: UInt32) -> Color { Color(nsColor: dynamicNS(light, dark)) }

    static func dynamicNS(_ light: UInt32, _ dark: UInt32) -> NSColor {
        NSColor(name: nil) { app in
            let isDark = app.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua
            return NSColor(hex: isDark ? dark : light)
        }
    }

    private static func system(_ c: NSColor) -> Color { Color(nsColor: c) }

    /// macOS system colours: they follow the accent colour, light and dark,
    /// and Increase Contrast from System Settings. The greens are only the
    /// companion's own (its pointer, tag and trail, the logo), never a control's.
    public enum Palette {
        /// The companion's marks with nothing behind them: the trail, the click
        /// ring, the small logo. One green that shows on light and on dark (3:1
        /// or more on both; ThemeContrastTests). Not for controls or text.
        public static let canopy = Color(nsColor: canopyNS)
        public static let canopyNS = NSColor(hex: 0x1F874D)
        /// The pointer itself, always inside its pale steel edge.
        public static let cloak = Color(nsColor: NSColor(hex: 0x17613A))
        public static let steel = Color(nsColor: NSColor(hex: 0xF1F5F3))
        /// What the AI draws on the screen (arrows, circles, labels) when it
        /// names no colour. Orange, as the brain's prompt calls its drawings.
        public static let drawing = Color(nsColor: NSColor(hex: 0xD97757))
        /// Filled buttons, switches, selection, focus: the Mac's accent colour.
        /// SwiftUI's own: a menu's arrows come out red when tinted with
        /// `controlAccentColor` through NSColor.
        public static let action = Color.accentColor
        /// Text buttons and links.
        public static let accentText = system(.linkColor)
        /// Waiting, warnings: marks only; `holdText` is for text.
        public static let hold = system(.systemOrange)
        /// Done, ready: marks only; `landedText` is for text.
        public static let landed = system(.systemGreen)
        /// The system's orange, green and red are too light for small text on
        /// a light window, so text takes a darker shade of each. All pass
        /// WCAG AA (4.5:1); ThemeContrastTests checks them.
        public static let holdText = system(holdTextNS)
        public static let landedText = system(landedTextNS)
        /// Errors and failures, marks and text.
        public static let cutaway = system(cutawayNS)
        public static let holdTextNS = dynamicNS(0x9A4F00, 0xFFB340)
        public static let landedTextNS = dynamicNS(0x1B7431, 0x30DB5B)
        public static let cutawayNS = dynamicNS(0xC8102E, 0xFF6961)
        public static let ink = system(.labelColor)
        public static let ink2 = system(.secondaryLabelColor)
        /// The quietest text. Tertiary labels are too faint to read as text.
        public static let ink3 = system(.secondaryLabelColor)
        public static let hairline = system(.separatorColor)
        public static let hairlineStrong = system(.tertiaryLabelColor)
        public static let surface = system(.windowBackgroundColor)
        public static let surfaceSunken = system(.quaternarySystemFill)
        public static let materialTint = system(.windowBackgroundColor).opacity(0.5)
        /// The app icon's tile, top and bottom, and its two pointers (PilotLogo;
        /// scripts/make_icon.swift draws the same).
        public static let tileTop = Color(nsColor: NSColor(hex: 0x24744A))
        public static let tileBottom = Color(nsColor: NSColor(hex: 0x0B3A22))
        public static let tileEdge = Color(nsColor: NSColor(hex: 0x175A37))
        public static let wingman = Color(nsColor: NSColor(hex: 0x04170D))
        public static let steelDeep = Color(nsColor: NSColor(hex: 0xB9C5C1))
        public static let stratos = Color(nsColor: NSColor(hex: 0x1F1E1D))
    }

    /// Flat fills: one colour per state, no glow and no sky.
    public enum Gradient {
        public static func color(for s: BuddyState) -> Color {
            switch s {
            case .waiting, .paused, .error: return Tag.look(s).fill
            default: return Palette.cloak
            }
        }
        /// The practice stage's backdrop: the plain window colour.
        public static let altitude = LinearGradient(colors: [Palette.surface, Palette.surface],
                                                    startPoint: .top, endPoint: .bottom)
    }

    /// The name tag's colours for each state. Text on every one is 4.5:1 or more (ThemeContrastTests).
    public enum Tag {
        public struct Look { public let fill, text, edge: Color; public let fillNS, textNS: NSColor }
        public static func look(_ s: BuddyState) -> Look {
            func make(_ fill: UInt32, _ text: UInt32, _ edge: Color) -> Look {
                let f = NSColor(hex: fill), t = NSColor(hex: text)
                return Look(fill: Color(nsColor: f), text: Color(nsColor: t), edge: edge, fillNS: f, textNS: t)
            }
            // A thin light line, so a dark tag keeps its shape on a dark window.
            let line = Color.white.opacity(Accessibility.increaseContrast ? 0.9 : 0.22)
            switch s {
            case .waiting, .paused: return make(0xB84A00, 0xFFFFFF, line)
            case .error: return make(0x8E1B26, 0xFFFFFF, line)
            case .done: return make(0xEDF3EF, 0x14532F, Color(nsColor: NSColor(hex: 0x14532F)))
            default: return make(0x14532F, 0xFFFFFF, line)
            }
        }
    }

    public enum Typography {
        /// The system font throughout: macOS text styles in windows, fixed
        /// sizes for the bubble and pill the companion draws over other apps.
        public static let title = Font.title2.weight(.semibold)
        public static let headline = Font.headline
        public static let body = Font.body
        public static let bubble = Font.system(size: 13.5, weight: .medium)
        public static let label = Font.system(size: 12, weight: .semibold)
        public static let callout = Font.callout
        public static let caption = Font.subheadline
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
        /// Where the pointer's body sits in its 28 x 28 box: it turns, breathes and rings around this point.
        public static let center = CGPoint(x: 12, y: 12)
        public static let tipToCenter = CGSize(width: center.x - tip.x, height: center.y - tip.y)
        public static let restOffset = CGSize(width: 24, height: 20)
        /// Body centre above the bottom of the usable screen: room for the pill and half a bubble.
        public static let homeInset: CGFloat = 76
        public static let breathPeriod: Double = 3.6
        public static func flightDuration(_ d: CGFloat) -> Double { min(max(Double(d) / 900, 0.55), 1.2) / speed.factor }

        /// How fast the companion glides to a target (Settings > General).
        public enum Speed: String, CaseIterable, Sendable {
            case slow, normal, fast
            public var factor: Double { self == .slow ? 0.65 : self == .fast ? 1.6 : 1 }
        }
        nonisolated(unsafe) public static var speed: Speed = .normal
        /// How long the companion takes along a drag of `d` points, after it
        /// has landed where the button went down: brisk, but slow enough to see.
        public static func dragDuration(_ d: CGFloat) -> Double { min(max(Double(d) / 900, 0.25), 0.9) / speed.factor }
        public static func arcLift(_ d: CGFloat) -> CGFloat { min(d * 0.22, 110) }
        public static let trailSamples = 12
        public static let trailStep: Double = 0.022
        public static let maxTilt: Double = 40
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
