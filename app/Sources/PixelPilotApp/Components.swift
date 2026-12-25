import PixelPilotClient
import PixelPilotCore
import SwiftUI

typealias P = Theme.Palette
typealias T = Theme.Typography

/// The 2PixelPilot mark.
struct PilotMark: View {
    var size: CGFloat = 16
    var body: some View {
        PilotShape().fill(P.canopy)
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
            .overlay(RoundedRectangle(cornerRadius: 5).stroke(lit ? P.canopy : P.hairlineStrong, lineWidth: lit ? 1.5 : 0.5))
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
            case .done: Image(systemName: "checkmark.circle.fill").foregroundStyle(P.canopy)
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
