import PixelPilotClient
import PixelPilotCore
import SwiftUI

typealias P = Theme.Palette
typealias T = Theme.Typography

/// The 2PixelPilot mark, without its tile: two pointers in formation.
struct PilotMark: View {
    var size: CGFloat = 16
    var body: some View {
        let mark = Formation.small(in: CGRect(x: 0, y: 0, width: size, height: size))
        ZStack {
            mark.back.fill(P.canopy.opacity(0.5))
            mark.front.fill(P.canopy)
        }
        .frame(width: size, height: size)
            .accessibilityHidden(true)
    }
}

struct Keycap: View {
    let text: String
    var lit = false
    var body: some View {
        Text(text)
            .font(T.mono)
            .foregroundStyle(P.ink2)
            .padding(.horizontal, 6)
            .frame(height: 20)
            .background(RoundedRectangle(cornerRadius: 5).fill(P.surface))
            .overlay(RoundedRectangle(cornerRadius: 5).stroke(lit ? P.action : P.hairlineStrong, lineWidth: lit ? 1.5 : 0.5))
    }
}

/// Dry-run | Background | Drive | Guide: the standard segmented control.
/// Drive stays unpicked until it is allowed in Settings.
struct ModeSegments: View {
    @Binding var mode: InputMode
    var driveAllowed: Bool
    var body: some View {
        Picker("Mode", selection: Binding(get: { mode }, set: { m in if m != .drive || driveAllowed { mode = m } })) {
            ForEach(InputMode.allCases, id: \.self) { m in Text(m.title).tag(m) }
        }
        .pickerStyle(.segmented)
        .labelsHidden()
        .help(driveAllowed ? mode.note : "Drive needs Allow Drive mode in Settings > Privacy & Safety.")
    }
}

extension InputMode {
    var title: String {
        switch self {
        case .dryRun: return "Dry-run"
        case .background: return "Background"
        case .drive: return "Drive"
        case .guide: return "Guide"
        }
    }
    var note: String {
        switch self {
        case .dryRun: return "Shows what it would do. Nothing is clicked."
        case .background: return "Acts in your apps while you keep working. Your pointer stays put."
        case .drive: return "Uses your real mouse and keyboard. Move to take over."
        case .guide: return "Explains, points and draws. You do the clicking; it never acts."
        }
    }
}

/// Status of a step or task, in SF Symbols; a running step shows the system spinner.
struct StepGlyph: View {
    let status: Step.Status
    var body: some View {
        Group {
            switch status {
            case .done: Image(systemName: "checkmark.circle.fill").foregroundStyle(P.landed)
            case .active: ProgressView().controlSize(.mini)
            case .waiting: Image(systemName: "clock.fill").foregroundStyle(P.hold)
            case .todo: Image(systemName: "circle").foregroundStyle(.tertiary)
            case .failed: Image(systemName: "xmark.circle.fill").foregroundStyle(P.cutaway)
            }
        }
        .font(.system(size: 14))
        .frame(width: 16, height: 16)
        .accessibilityHidden(true)
    }
}

struct SectionHeader: View {
    let text: String
    var trailing: AnyView? = nil
    var body: some View {
        HStack {
            ListHeader(text)
            Spacer()
            trailing
        }
    }
}

func formatDuration(_ s: Double) -> String {
    if s < 10 { return String(format: "%.1f s", s) }
    if s < 60 { return String(format: "%.0f s", s) }
    if s < 3600 { return String(format: "%.0f min", s / 60) }
    return String(format: "%.0f h", s / 3600)
}

// MARK: - Liquid Glass

extension View {
    /// A pane that floats above the window (a sidebar, a bar of buttons):
    /// Liquid Glass on macOS 26 and later, a material before.
    @ViewBuilder func glassPane<S: Shape>(_ shape: S) -> some View {
        if #available(macOS 26, *) {
            glassEffect(.regular, in: shape)
        } else {
            background(.regularMaterial, in: shape)
        }
    }

    /// A button on a floating pane: the glass button styles on macOS 26 and
    /// later (the prominent one takes the tint), bordered ones before.
    @ViewBuilder func glassButton(prominent: Bool = false) -> some View {
        if #available(macOS 26, *) {
            // Plain glass takes no tint: only the prominent one has the accent colour.
            if prominent { buttonStyle(.glassProminent) } else { buttonStyle(.glass).tint(nil) }
        } else {
            if prominent { buttonStyle(.borderedProminent) } else { buttonStyle(.bordered) }
        }
    }
}

/// A window with a sidebar floating on Liquid Glass, as in System Settings
/// on macOS 26: the window buttons sit on the glass, the page on the right.
struct GlassSidebarLayout<Sidebar: View, Detail: View>: View {
    var width: CGFloat
    @ViewBuilder var sidebar: Sidebar
    @ViewBuilder var detail: Detail

    var body: some View {
        HStack(spacing: 0) {
            sidebar
                .padding(.top, 46)  // under the window buttons
                .frame(maxHeight: .infinity, alignment: .top)
                .glassPane(RoundedRectangle(cornerRadius: 18, style: .continuous))
                .padding(8)
                .frame(width: width)
                .ignoresSafeArea(.container, edges: .top)
            detail.frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }
}

/// The standard search field (AppKit's), for a sidebar.
struct SearchField: NSViewRepresentable {
    @Binding var text: String
    var prompt = "Search"

    func makeNSView(context: Context) -> NSSearchField {
        let f = NSSearchField()
        f.placeholderString = prompt
        f.delegate = context.coordinator
        f.sendsSearchStringImmediately = true
        return f
    }

    func updateNSView(_ f: NSSearchField, context: Context) {
        if f.stringValue != text { f.stringValue = text }
    }

    func makeCoordinator() -> Coordinator { Coordinator(text: $text) }

    final class Coordinator: NSObject, NSSearchFieldDelegate {
        var text: Binding<String>
        init(text: Binding<String>) { self.text = text }
        func controlTextDidChange(_ note: Notification) {
            if let f = note.object as? NSSearchField { text.wrappedValue = f.stringValue }
        }
    }
}
