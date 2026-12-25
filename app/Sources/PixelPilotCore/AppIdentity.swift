import Foundation

/// Which 2PixelPilot this is. `make dev` builds "2PixelPilot Dev", an app of its own
/// next to an installed 2PixelPilot: another name and bundle id, so macOS keeps
/// its permissions apart, and its own settings, keys, folders, brain port and
/// shortcuts. Task memory and speech models (~/.pixelpilot and the models
/// folder) stay shared, and so does the lock that lets one 2PixelPilot act at a time.
public struct AppIdentity: Equatable, Sendable {
    public static let releaseBundleID = "io.github.tamanhansalia.pixelpilot.app"
    public static let devBundleID = "io.github.tamanhansalia.pixelpilot.app.dev"
    public static let current = AppIdentity(bundleID: Bundle.main.bundleIdentifier)

    public let isDev: Bool

    public init(bundleID: String?) { isDev = bundleID == Self.devBundleID }

    /// As the Dock, Force Quit and System Settings show it.
    public var name: String { isDev ? "2PixelPilot Dev" : "2PixelPilot" }
    /// Under ~/Library/Application Support and ~/Library/Logs.
    public var folder: String { name }
    public var keychainService: String { isDev ? Self.devBundleID : Self.releaseBundleID }
    /// Clear of the release app's port and the ten it may move to (8765 to 8775).
    public var brainPort: Int { isDev ? 8785 : 8765 }
    /// Hold ⌃Space; ⌃⇧Space in 2PixelPilot Dev.
    public var talk: Shortcut { Shortcut(keyCode: 49, modifiers: isDev ? [.control, .shift] : [.control]) }
    /// ⇧⌘Space; ⌥⇧⌘Space in 2PixelPilot Dev.
    public var open: Shortcut { Shortcut(keyCode: 49, modifiers: isDev ? [.option, .shift, .cmd] : [.shift, .cmd]) }
}
