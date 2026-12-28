import AppKit
import PixelPilotClient
import PixelPilotCore
import SwiftUI
import Testing
@testable import PixelPilotApp

/// The command pill: one small row at the top centre of the screen, which
/// grows downwards for an answer.
@MainActor
@Test func theCommandBarIsOneRowAndGrowsDownwardsForAnAnswer() async throws {
    _ = NSApplication.shared
    let suite = "io.github.tamanhansalia.pixelpilot.command-bar-tests"
    let store = try #require(UserDefaults(suiteName: suite))
    store.removePersistentDomain(forName: suite)
    defer { store.removePersistentDomain(forName: suite) }
    let state = AppState(store: store)
    state.keyIsSaved = { _ in true }
    state.chatgptSignIn = .missing
    state.status = .connected
    state.tasks = []
    let host = PopoverView(state: state, compact: true).makeController()
    let margin = PopoverView.barMargin
    let width = PopoverView.barWidth + margin.leading + margin.trailing
    // AppKit places the window from this size, before the first layout.
    #expect(host.preferredContentSize.width == width)
    let window = NSWindow(contentViewController: host)
    defer { window.orderOut(nil) }

    func height() -> CGFloat {
        host.view.layoutSubtreeIfNeeded()
        return host.sizeThatFits(in: CGSize(width: width, height: 2000)).height
    }
    let row = height()
    #expect(row >= PopoverView.barRow + margin.top + margin.bottom)
    state.answer = "One result: Jev Lindqvist, in Directory."
    var grown = row
    for _ in 0..<200 where grown <= row {
        try await Task.sleep(for: .milliseconds(10))
        grown = height()
    }
    #expect(grown > row)
    #expect(host.sizeThatFits(in: CGSize(width: width, height: 2000)).width == width)
}

@Test func thePillShowsAStepOnlyWhileATaskRuns() {
    for label in [BuddyState.thinking, .working, .waiting, .paused] {
        #expect(CommandBarController.busy(label))
    }
    // At rest, while only listening, and once it ended, the field is there.
    for label in [BuddyState.idle, .listening, .done, .error] {
        #expect(!CommandBarController.busy(label))
    }
}

/// The answer whose card has closed: a line in the pill at rest, not while it
/// listens or works over the user's app; the card itself comes back on Show.
@MainActor
@Test func theLastAnswerIsInThePillAtRestAndComesBack() throws {
    let suite = "io.github.tamanhansalia.pixelpilot.last-answer-tests"
    let store = try #require(UserDefaults(suiteName: suite))
    store.removePersistentDomain(forName: suite)
    defer { store.removePersistentDomain(forName: suite) }
    let state = AppState(store: store)
    state.tasks = []
    state.status = .connected
    let clipboard = Clipboard()
    state.pasteboard = clipboard
    let pill = PopoverView(state: state, compact: true)
    #expect(!pill.barLastAnswer)

    let cards = state.overlay.drawing.store
    try cards.add(DrawItem(spec: DrawSpec(shape: .answer, text: "At **3 pm**."), place: DrawPlacement(rect: .zero, anchor: .zero), start: 0))
    #expect(state.lastAnswer == "At **3 pm**." && pill.barLastAnswer)
    state.live = true
    #expect(!pill.barLastAnswer)
    state.live = false
    state.answer = "Another reply."
    #expect(!pill.barLastAnswer)
    state.answer = nil

    cards.clear(byUser: true)
    state.showLastAnswer()
    #expect(cards.items.map(\.spec.text) == ["At **3 pm**."])
    state.copyLastAnswer()
    #expect(clipboard.text == "At **3 pm**." && state.lastAnswerCopied)
}

private final class Clipboard: PasteboardWriting {
    var text: String?
    func write(_ text: String) -> Bool { self.text = text; return true }
}
