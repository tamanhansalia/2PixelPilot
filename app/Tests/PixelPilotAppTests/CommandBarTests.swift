import AppKit
import PixelPilotClient
import SwiftUI
import Testing
@testable import PixelPilotApp

/// The command bar: one narrow row at the top centre of the screen, which
/// grows downwards for an answer and steps aside while a task runs.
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

@Test func theCommandBarStepsAsideOnlyWhileATaskRuns() {
    for label in [BuddyState.thinking, .working, .waiting, .paused] {
        #expect(CommandBarController.busy(label))
    }
    // At rest, while only listening, and once it ended, the bar stays or comes back.
    for label in [BuddyState.idle, .listening, .done, .error] {
        #expect(!CommandBarController.busy(label))
    }
}
