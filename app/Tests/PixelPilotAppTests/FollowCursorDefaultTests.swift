import Foundation
import Testing
@testable import PixelPilotApp

/// The companion follows the pointer until the user turns it off, and the
/// choice reaches the overlay and is kept.
@MainActor @Test func turningOffFollowingReachesTheCompanionAndIsKept() {
    let suite = "io.github.tamanhansalia.pixelpilot.app.follow-cursor-tests"
    let store = UserDefaults(suiteName: suite)!
    store.removePersistentDomain(forName: suite)
    defer { store.removePersistentDomain(forName: suite) }
    let fresh = AppState(store: store)
    #expect(fresh.followCursor)
    fresh.followCursor = false
    #expect(!fresh.overlay.model.followPointer)
    #expect(!AppState(store: store).followCursor)
}
