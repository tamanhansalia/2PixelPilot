import AppKit
import PixelPilotClient
import SwiftUI

/// Onboarding look: the app's paper, ink and clay (Theme.Palette), big type,
/// every text pair at least WCAG AA (4.5:1) in light and dark. The colours are
/// hex pairs so the contrast test can check the exact values drawn.
enum OB {
    struct Pair: Equatable { let light: UInt32, dark: UInt32 }

    // Text and surfaces
    static let inkHex = Pair(light: 0x1F1E1D, dark: 0xFAF9F5)
    static let ink2Hex = Pair(light: 0x5E5D59, dark: 0xC2C0B6)
    static let surfaceHex = Pair(light: 0xFAF9F5, dark: 0x262624)
    static let cardHex = Pair(light: 0xF0EEE6, dark: 0x30302E)
    static let cardOnHex = Pair(light: 0xF7EBE4, dark: 0x3D2C25)
    /// Buttons and the selected border. White text on it passes AA in both modes.
    static let actionHex = Pair(light: 0xB5532F, dark: 0xB5532F)
    static let actionTextHex = Pair(light: 0xFFFFFF, dark: 0xFFFFFF)
    /// Accent text (links, "Selected"): on surface and card.
    static let accentTextHex = Pair(light: 0x9C4829, dark: 0xE59A7C)
    /// Granted.
    static let okHex = Pair(light: 0x3B6E3F, dark: 0x8FC28A)
    static let lineHex = Pair(light: 0xDEDCD1, dark: 0x45443F)
    /// Hero text on the top band.
    static let heroInkHex = Pair(light: 0x1F1E1D, dark: 0xFAF9F5)

    static func color(_ p: Pair) -> Color {
        Color(nsColor: NSColor(name: nil) { app in
            let dark = app.bestMatch(from: [.darkAqua, .vibrantDark, .accessibilityHighContrastDarkAqua]) != nil
            return NSColor(hex: dark ? p.dark : p.light)
        })
    }

    // System colours, so the setup window sits in macOS (and its glass) like
    // Settings does. The hex pairs above stay for the contrast tests.
    static let ink = Color.primary
    static let ink2 = Color.secondary
    static let surface = Color(nsColor: .windowBackgroundColor)
    static let card = Color(nsColor: .quaternarySystemFill)
    static let cardOn = color(cardOnHex)
    static let action = color(actionHex)
    static let actionText = color(actionTextHex)
    static let accentText = color(accentTextHex)
    static let ok = color(okHex)
    static let line = Color(nsColor: .separatorColor)
    static let heroInk = color(heroInkHex)

    /// Text drawn on a background; the contrast test walks this list.
    static let textPairs: [(name: String, text: Pair, on: Pair)] = [
        ("ink on surface", inkHex, surfaceHex), ("ink2 on surface", ink2Hex, surfaceHex),
        ("ink on card", inkHex, cardHex), ("ink2 on card", ink2Hex, cardHex),
        ("ink on selected card", inkHex, cardOnHex), ("ink2 on selected card", ink2Hex, cardOnHex),
        ("accent on surface", accentTextHex, surfaceHex), ("accent on card", accentTextHex, cardHex),
        ("accent on selected card", accentTextHex, cardOnHex),
        ("ok on card", okHex, cardHex), ("ok on surface", okHex, surfaceHex),
        ("button text", actionTextHex, actionHex),
    ]

    /// The top band: plain paper, a shade darker than the page. Hero text sits
    /// on it; every stop is checked.
    static let skyLight: [UInt32] = [0xF0EEE6, 0xF0EEE6]
    static let skyDark: [UInt32] = [0x1F1E1D, 0x1F1E1D]

    static func sky(_ scheme: ColorScheme) -> LinearGradient {
        LinearGradient(colors: (scheme == .dark ? skyDark : skyLight).map { Color(nsColor: NSColor(hex: $0)) },
                       startPoint: .top, endPoint: .bottom)
    }

    // MARK: - WCAG

    static func luminance(_ hex: UInt32) -> Double {
        func ch(_ v: UInt32) -> Double {
            let c = Double(v) / 255
            return c <= 0.03928 ? c / 12.92 : pow((c + 0.055) / 1.055, 2.4)
        }
        return 0.2126 * ch((hex >> 16) & 0xFF) + 0.7152 * ch((hex >> 8) & 0xFF) + 0.0722 * ch(hex & 0xFF)
    }

    static func contrast(_ a: UInt32, _ b: UInt32) -> Double {
        let la = luminance(a), lb = luminance(b)
        return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)
    }
}

extension NSColor {
    convenience init(hex: UInt32) {
        self.init(srgbRed: CGFloat((hex >> 16) & 0xFF) / 255, green: CGFloat((hex >> 8) & 0xFF) / 255,
                  blue: CGFloat(hex & 0xFF) / 255, alpha: 1)
    }
}

// MARK: - VoiceOver

/// What the onboarding views gave VoiceOver while rendering. Tests turn it on,
/// render each screen and check that every control has a label and a hint.
@MainActor
enum OBAccessibilityLog {
    struct Entry: Equatable { let label: String; let hint: String?; let control: Bool }
    static var recording = false
    static var entries: [Entry] = []
}

extension View {
    /// A control: label and hint for VoiceOver (and the onboarding accessibility test).
    @MainActor
    func obControl(_ label: String, hint: String, value: String? = nil) -> some View {
        if OBAccessibilityLog.recording { OBAccessibilityLog.entries.append(.init(label: label, hint: hint, control: true)) }
        return accessibilityLabel(label).accessibilityHint(hint).accessibilityValue(value ?? "")
    }

    /// Something VoiceOver reads that is not a control (a heading, a status).
    @MainActor
    func obLabel(_ label: String) -> some View {
        if OBAccessibilityLog.recording { OBAccessibilityLog.entries.append(.init(label: label, hint: nil, control: false)) }
        return accessibilityLabel(label)
    }
}

/// A selectable card: icon, title, one line, and who gets the data. The
/// selected card has a thick border and a "Selected" tag, not colour alone.
struct OBChoiceCard: View {
    let icon: String
    let title: String
    let line: String
    var footnote: String?
    let selected: Bool
    var enabled = true
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            VStack(alignment: .leading, spacing: 5) {
                HStack(spacing: 10) {
                    Image(systemName: icon).font(.system(size: 15, weight: .semibold))
                        .foregroundStyle(selected ? OB.actionText : OB.ink)
                        .frame(width: 30, height: 30)
                        .background(RoundedRectangle(cornerRadius: 7).fill(selected ? OB.action : OB.card))
                        .accessibilityHidden(true)
                    Text(title).font(.headline).foregroundStyle(OB.ink)
                    Spacer(minLength: 4)
                    if selected {
                        Label("Selected", systemImage: "checkmark.circle.fill")
                            .font(.system(.callout, weight: .semibold)).foregroundStyle(OB.accentText)
                            .labelStyle(.titleAndIcon)
                    }
                }
                Text(line).font(.callout).foregroundStyle(OB.ink2).fixedSize(horizontal: false, vertical: true)
                if let footnote {
                    Text(footnote).font(.system(.callout, weight: .semibold)).foregroundStyle(OB.ink)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .padding(12)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            .background(RoundedRectangle(cornerRadius: 10).fill(selected ? OB.cardOn : OB.surface))
            .overlay(RoundedRectangle(cornerRadius: 10).stroke(selected ? OB.action : OB.line, lineWidth: selected ? 2 : 1))
            .contentShape(RoundedRectangle(cornerRadius: 10))
            .opacity(enabled ? 1 : 0.6)
        }
        .buttonStyle(.plain)
        .accessibilityElement(children: .ignore)
        .obControl(title, hint: [line, footnote].compactMap { $0 }.joined(separator: ". "),
                   value: selected ? "Selected" : "Not selected")
        .accessibilityAddTraits(selected ? [.isButton, .isSelected] : .isButton)
    }
}

/// A two or three way choice: the standard segmented control.
struct OBSegments<V: Hashable>: View {
    let label: String
    let options: [(value: V, title: String)]
    @Binding var selection: V
    var enabled = true

    var body: some View {
        // VoiceOver reads each segment as its own button ("Share, Whole
        // screen"): the onboarding accessibility test hears them the same way.
        if OBAccessibilityLog.recording {
            for o in options {
                OBAccessibilityLog.entries.append(.init(label: "\(label): \(o.title)",
                                                        hint: "Choose \(o.title) for \(label.lowercased())", control: true))
            }
        }
        return Picker(label, selection: $selection) {
            ForEach(options.indices, id: \.self) { i in Text(options[i].title).tag(options[i].value) }
        }
        .pickerStyle(.segmented)
        .labelsHidden()
        .fixedSize()
        .disabled(!enabled)
        .accessibilityLabel(label)
        .accessibilityHint("Choose " + options.map(\.title).joined(separator: " or "))
    }
}

/// Rows in one rounded group, divided like a System Settings list. Each
/// row is padded and carries a hairline on top; the first one's sits on the
/// group's own border.
struct OBGroup<Content: View>: View {
    @ViewBuilder var content: Content
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            content
                .padding(.horizontal, 14).padding(.vertical, 11)
                .frame(maxWidth: .infinity, alignment: .leading)
                .overlay(alignment: .top) { Rectangle().fill(OB.line).frame(height: 1).padding(.leading, 14) }
        }
        .background(RoundedRectangle(cornerRadius: 12).fill(OB.card))
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(OB.line, lineWidth: 1))
    }
}

/// A settings row with the standard switch.
struct OBSwitch: View {
    let title: String
    var detail: String?
    @Binding var isOn: Bool
    var hint: String

    var body: some View {
        HStack(alignment: .center, spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text(title).foregroundStyle(OB.ink)
                if let detail {
                    Text(detail).font(.callout).foregroundStyle(OB.ink2).fixedSize(horizontal: false, vertical: true)
                }
            }
            Spacer(minLength: 8)
            Toggle(title, isOn: $isOn).toggleStyle(.switch).labelsHidden()
                .obControl(title, hint: hint, value: isOn ? "On" : "Off")
        }
    }
}

/// "Allowed" with a check, or "Not yet" with an empty circle: a symbol and
/// a word, never colour alone.
struct OBStatusTag: View {
    let on: Bool
    var onText = "On"
    var offText = "Off"
    var body: some View {
        Label(on ? onText : offText, systemImage: on ? "checkmark.circle.fill" : "circle")
            .labelStyle(.titleAndIcon)
            .font(.callout)
            .foregroundStyle(on ? OB.ok : OB.ink2)
    }
}

struct OBKeycap: View {
    let text: String
    var small = false
    var body: some View {
        Text(text).font(.system(small ? .callout : .title3, design: .rounded, weight: .semibold)).foregroundStyle(OB.ink)
            .padding(.horizontal, small ? 7 : 12).frame(minWidth: small ? 32 : 44, minHeight: small ? 26 : 40)
            .background(RoundedRectangle(cornerRadius: 9).fill(OB.surface))
            .overlay(RoundedRectangle(cornerRadius: 9).stroke(OB.line, lineWidth: 1))
            .shadow(color: .black.opacity(0.06), radius: 0, y: 1)
    }
}
