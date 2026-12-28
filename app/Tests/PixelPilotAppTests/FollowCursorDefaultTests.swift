import Foundation
import Testing
@testable import PixelPilotApp

/// The companion follows the pointer only for a user who asked for it.
@MainActor @Test func followingTheCursorIsOptIn() {
    let suite = "io.github.tamanhansalia.pixelpilot.app.follow-cursor-tests"
    let store = UserDefaults(suiteName: suite)!
    store.removePersistentDomain(forName: suite)
    defer { store.removePersistentDomain(forName: suite) }
    let fresh = AppState(store: store)
    #expect(!fresh.followCursor)
    fresh.followCursor = true
    #expect(fresh.overlay.model.followPointer)
    #expect(AppState(store: store).followCursor)  // the choice is kept
}
