import AppKit
import SwiftUI

/// The overlay's parts on one sheet, for `pixelpilot-client overlay-shots`:
/// rendered offscreen (ImageRenderer), so nothing on the real screen is read.
public struct OverlayGallery: View {
    public init() {}
    let t = 100.3

    public var body: some View {
        VStack(alignment: .leading, spacing: 26) {
            row("Status") {
                LabelPill(state: .listening, text: "Listening", time: t, onStop: {})
                LabelPill(state: .thinking, text: "Thinking", time: t, onStop: {})
                LabelPill(state: .working, text: "Working", time: t, onStop: {})
                LabelPill(state: .done, text: "Done", time: t, onStop: {})
                LabelPill(state: .error, text: "Can't find Search", time: t, onStop: {})
            }
            row("What it heard, and what it answers") {
                SpeechBubble(bubble: .init(text: "open Chrome and search YouTube for beast mode", style: .transcript, start: 0),
                             time: t, tailOnLeft: true)
                SpeechBubble(bubble: .init(text: "Opened YouTube in a new Chrome tab and searched for beast mode.", style: .say, start: 99),
                             time: t, tailOnLeft: true)
            }
            row("Asking first") {
                ConfirmPill(summary: "press return (the focused element is unknown)", remaining: 14, total: 20,
                            onApprove: { _ in }, onCancel: {})
                ConfirmPill(summary: "click 512 300 (button \"Send\")", remaining: 6, total: 20, voice: true,
                            onApprove: { _ in }, onCancel: {})
            }
        }
        .padding(28)
        .frame(width: 980, alignment: .leading)
        .background(LinearGradient(colors: [Color(nsColor: NSColor(hex: 0x6F7C8C)), Color(nsColor: NSColor(hex: 0x39424E))],
                                   startPoint: .topLeading, endPoint: .bottomTrailing))
    }

    func row<V: View>(_ title: String, @ViewBuilder _ content: () -> V) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(title).font(.system(size: 11, weight: .semibold)).foregroundStyle(.white.opacity(0.75))
            HStack(alignment: .top, spacing: 16) { content() }
        }
    }
}
