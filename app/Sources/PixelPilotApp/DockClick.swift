import AppKit

/// What a click on the Dock icon does to the command pill: the first one
/// brings it up, the next one sends it back down.
///
/// Only a pill the user could see before they clicked goes down. The click
/// itself brings 2PixelPilot forward, and with it a pill that was hidden
/// (Cmd+H) or left on another desktop: that click asks for the pill.
struct DockClick {
    enum Answer: Equatable { case open, close, nothing }

    /// Longer than a double-click, and than macOS takes from the click to
    /// telling 2PixelPilot about it.
    static let settle = 0.4

    private var inViewSince: Double?
    private var closedAt = -Double.infinity

    /// Each frame: whether the pill is up, on the desktop the user is on.
    mutating func see(_ inView: Bool, now: Double) {
        if !inView { inViewSince = nil } else if inViewSince == nil { inViewSince = now }
    }

    mutating func answer(now: Double) -> Answer {
        if now - closedAt < Self.settle { return .nothing }  // the second half of a double-click
        guard let since = inViewSince, now - since >= Self.settle else { return .open }
        inViewSince = nil
        closedAt = now
        return .close
    }
}
