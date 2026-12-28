import AppKit
import SwiftUI

/// A self-contained backdrop for overlay demos and screenshots: an Altitude
/// sky with a small search card, so captures never include the user's own
/// windows. Used by `pixelpilot-client overlay-demo` and the app's onboarding preview.
public struct DemoStageView: View {
    @ObservedObject var card: DemoCard
    public init(card: DemoCard) { self.card = card }

    public var body: some View {
        ZStack {
            Theme.Gradient.altitude
            VStack(alignment: .leading, spacing: 12) {
                HStack(spacing: 6) {
                    Circle().fill(Color(nsColor: NSColor(hex: 0xFF5F57))).frame(width: 11, height: 11)
                    Circle().fill(Color(nsColor: NSColor(hex: 0xFEBC2E))).frame(width: 11, height: 11)
                    Circle().fill(Color(nsColor: NSColor(hex: 0x28C840))).frame(width: 11, height: 11)
                    Spacer()
                }
                Text("Directory").font(Theme.Typography.title).foregroundStyle(Color(nsColor: NSColor(hex: 0x1D1D1F)))
                HStack(spacing: 8) {
                    HStack(spacing: 6) {
                        Image(systemName: "magnifyingglass").font(.system(size: 11)).foregroundStyle(.gray)
                        Text(card.query.isEmpty ? "Search" : card.query)
                            .font(Theme.Typography.body)
                            .foregroundStyle(card.query.isEmpty ? Color.gray : Color(nsColor: NSColor(hex: 0x1D1D1F)))
                        Spacer()
                    }
                    .padding(.horizontal, 8)
                    .frame(width: 220, height: 26)
                    .background(RoundedRectangle(cornerRadius: 7).fill(.white))
                    .overlay(RoundedRectangle(cornerRadius: 7).stroke(card.query.isEmpty ? Color.black.opacity(0.12) : Color.black.opacity(0.35), lineWidth: card.query.isEmpty ? 0.5 : 1.5))
                    Text("Search").font(Theme.Typography.headline).foregroundStyle(Color(nsColor: NSColor(hex: 0x1D1D1F)))
                        .padding(.horizontal, 10).frame(height: 26)
                        .background(RoundedRectangle(cornerRadius: 7).fill(Color(nsColor: NSColor(hex: 0xF2F2F5))))
                        .overlay(RoundedRectangle(cornerRadius: 7).stroke(Color.black.opacity(0.12), lineWidth: 0.5))
                }
                Text(card.result).font(Theme.Typography.mono).foregroundStyle(Color(nsColor: NSColor(hex: 0x5F5F64)))
                Spacer()
            }
            .padding(16)
            .frame(width: 360, height: 190)
            .background(
                RoundedRectangle(cornerRadius: 12).fill(.white)
                    .shadow(color: Color(white: 0, opacity: 0.08), radius: 10, y: 4)
            )
            .environment(\.colorScheme, .light)
            .offset(x: -60, y: -20)
        }
    }
}

public final class DemoCard: ObservableObject {
    @Published public var query = ""
    @Published public var result = "No search yet"
    public init() {}
}

/// The pointer with its name tag, as the overlay places them.
struct CompanionSample: View {
    let state: BuddyState
    let text: String
    let time: Double
    var level: Double = 0
    var body: some View {
        ZStack(alignment: .topLeading) {
            BuddyView(state: state, time: time)
            if state != .idle {
                LabelPill(state: state, text: text, time: time, level: level, onStop: {}).offset(x: 20, y: 20.5)
            }
        }
        .padding(.trailing, state == .idle ? 0 : 20)
        .padding(.bottom, state == .idle ? 0 : 20)
    }
}

/// Every buddy state side by side, with its tag, like the design strip.
public struct BuddySheetView: View {
    public init() {}
    let states: [(BuddyState, String, String)] = [
        (.idle, "Idle", "Follows your cursor"),
        (.listening, "Listening", "Bars follow your voice"),
        (.thinking, "Thinking", "A light shimmer"),
        (.working, "Working", "Flies, leaves a trail"),
        (.paused, "Paused", "Amber and still"),
        (.error, "Can't find Search", "One shake, plain words"),
        (.done, "Done", "Landed, verified"),
    ]

    public var body: some View {
        TimelineView(.animation) { ctx in
            let t = ctx.date.timeIntervalSinceReferenceDate
            HStack(spacing: 12) {
                ForEach(states, id: \.0) { s in
                    VStack(spacing: 0) {
                        ZStack {
                            Theme.Palette.surfaceSunken
                            CompanionSample(state: s.0, text: s.1, time: t, level: 0.45 + 0.35 * sin(t * 5))
                        }
                        .frame(height: 120)
                        VStack(alignment: .leading, spacing: 3) {
                            Text(s.0 == .error ? "Error" : s.1).font(Theme.Typography.headline).foregroundStyle(Theme.Palette.ink)
                            Text(s.2).font(Theme.Typography.callout).foregroundStyle(Theme.Palette.ink2)
                        }
                        .frame(maxWidth: .infinity, minHeight: 40, maxHeight: 40, alignment: .topLeading)
                        .padding(10)
                    }
                    .frame(width: 150)
                    .background(Theme.Palette.surface)
                    .clipShape(RoundedRectangle(cornerRadius: Theme.Radius.card))
                    .overlay(RoundedRectangle(cornerRadius: Theme.Radius.card).stroke(Theme.Palette.hairline, lineWidth: 0.5))
                }
            }
            .padding(16)
            .background(Theme.Palette.surfaceSunken)
        }
    }
}
