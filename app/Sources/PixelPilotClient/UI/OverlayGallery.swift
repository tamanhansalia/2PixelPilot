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
                CompanionSample(state: .idle, text: "", time: t)
                HomeMark()
                CompanionSample(state: .listening, text: "Listening", time: t, level: 0.6)
                CompanionSample(state: .thinking, text: "Thinking", time: t)
                CompanionSample(state: .working, text: "Clicking Share", time: t)
                CompanionSample(state: .paused, text: "Paused", time: t)
                CompanionSample(state: .done, text: "Done", time: t)
                CompanionSample(state: .error, text: "Can't find Search", time: t)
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
        .frame(width: 1080, alignment: .leading)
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

/// The overlay as a screen draws it, on a light and a dark page at once, for
/// `overlay-shots`: the tag at each edge, the question, a bubble, the dashed place.
public struct OverlayScenes: View {
    public init() {}
    static let size = CGSize(width: 760, height: 430)

    public var body: some View {
        VStack(spacing: 12) {
            HStack(spacing: 12) {
                scene(CGPoint(x: 330, y: 150), .working, "Clicking Share")
                scene(CGPoint(x: 330, y: 150), .waiting, "Waiting for you", ask: true)
            }
            HStack(spacing: 12) {
                scene(CGPoint(x: 330, y: 150), .listening, "Listening", bubble: .init(text: "Share the trip photos with Mina", style: .transcript, start: 0))
                scene(CGPoint(x: 735, y: 150), .working, "Opening Trip photos", bubble: .init(text: "Opening the folder now.", style: .transcript, start: 0))
            }
            HStack(spacing: 12) {
                scene(CGPoint(x: 330, y: 405), .done, "Done", bubble: .init(text: "Shared with Mina.", style: .transcript, start: 0))
                scene(CGPoint(x: 735, y: 405), .waiting, "Waiting for you", ask: true)
            }
        }
        .padding(12)
        .background(Color.gray)
    }

    func scene(_ tip: CGPoint, _ state: BuddyState, _ text: String, ask: Bool = false, bubble: BuddyModel.Bubble? = nil) -> some View {
        let model = BuddyModel()
        model.sample(tip: tip, pointer: CGPoint(x: 120, y: 260), state: state, text: text, ask: ask, bubble: bubble)
        return ZStack {
            HStack(spacing: 0) {
                Color.white
                Color(nsColor: NSColor(hex: 0x1F2023))
            }
            OverlayRootView(model: model, origin: .zero, size: Self.size)
        }
        .frame(width: Self.size.width, height: Self.size.height)
        .clipped()
    }
}
