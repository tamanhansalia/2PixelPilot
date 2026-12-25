import Foundation

/// The macOS permission that lets 2PixelPilot press and type in other apps.
/// macOS 27.3 moved it from Accessibility to "System & App Protection
/// Override" (support.apple.com/149699), and the Accessibility link opens
/// that page. 2PixelPilot names the page the user lands on, and says that it can
/// be limited to chosen apps (public #1508). On macOS 27.0 to 27.2 the same
/// link opens "Device Control and Data Access" while the permission is still
/// called Accessibility (seen on 27.2.1, public #1582 by jb510).
public enum ControlPermission {
    public static let overrideName = "System & App Protection Override"
    public static let deviceControlName = "Device Control and Data Access"

    static func movesToOverride(_ v: OperatingSystemVersion) -> Bool {
        v.majorVersion > 27 || (v.majorVersion == 27 && v.minorVersion >= 3)
    }

    static func opensDeviceControl(_ v: OperatingSystemVersion) -> Bool {
        v.majorVersion == 27 && v.minorVersion < 3
    }

    /// The name System Settings shows for it on macOS `v`.
    public static func name(_ v: OperatingSystemVersion = ProcessInfo.processInfo.operatingSystemVersion) -> String {
        movesToOverride(v) ? overrideName : "Accessibility"
    }

    /// The page under Privacy & Security that holds the switch on macOS `v`:
    /// Device Control and Data Access on 27.0 to 27.2, its name otherwise.
    public static func page(_ v: OperatingSystemVersion = ProcessInfo.processInfo.operatingSystemVersion) -> String {
        opensDeviceControl(v) ? deviceControlName : name(v)
    }

    /// One line under the permission row, nil where the link opens the page its name says.
    public static func note(_ v: OperatingSystemVersion = ProcessInfo.processInfo.operatingSystemVersion) -> String? {
        if opensDeviceControl(v) {
            return "On this macOS, System Settings shows this permission under \(deviceControlName). Turn on \(AppIdentity.current.name) there."
        }
        guard movesToOverride(v) else { return nil }
        return "On this macOS, Accessibility for apps like 2PixelPilot is called \(overrideName). "
            + "You can choose only the apps 2PixelPilot may control (Ask First or Always) "
            + "instead of Override System Protections."
    }

    /// The VoiceOver hint of the button that opens System Settings for it.
    public static func settingsHint(_ v: OperatingSystemVersion = ProcessInfo.processInfo.operatingSystemVersion) -> String {
        let page = opensDeviceControl(v) ? deviceControlName : "Privacy & Security > \(name(v))"
        if movesToOverride(v) { return "Opens \(page). Add \(AppIdentity.current.name) there with the + button." }
        return "Opens \(page). Turn on \(AppIdentity.current.name) there."
    }

    /// Whether an app can be dropped onto a Privacy & Security list. macOS 27.3
    /// took that away on purpose: a drop does nothing, on every one of the lists.
    public static func listsTakeDrops(_ v: OperatingSystemVersion = ProcessInfo.processInfo.operatingSystemVersion) -> Bool {
        !movesToOverride(v)
    }

    /// What to click on the page, in System Settings' own words (27.3, build 26C62).
    public static func steps(app: String = AppIdentity.current.name,
                             _ v: OperatingSystemVersion = ProcessInfo.processInfo.operatingSystemVersion) -> [String] {
        guard !listsTakeDrops(v) else { return ["Drag this icon into the list in System Settings, then turn it on."] }
        return ["Click + under the list.",
                "Pick \(app) under Recently Requested.",
                "Click Override System Protections.",
                "Click OK on every item, then Allow System & App Protection Override.",
                "Confirm with Touch ID or your password."]
    }

    /// The same for the Screen Recording page, which lists an app once it has asked.
    public static func screenSteps(app: String = AppIdentity.current.name,
                                   _ v: OperatingSystemVersion = ProcessInfo.processInfo.operatingSystemVersion) -> [String] {
        guard !listsTakeDrops(v) else { return ["Drag this icon into the list in System Settings, then turn it on."] }
        return ["Turn on \(app) in the list.",
                "Confirm with Touch ID or your password.",
                "Click Quit & Reopen when macOS asks."]
    }

    /// Under the steps, from macOS 27.3: what to do when the app is not where
    /// the steps say. The file window behind + opens on Applications; on the
    /// Override page (`menu`) + shows a menu first.
    public static func notListed(app: String = AppIdentity.current.name, place: AppPlace, menu: Bool) -> String {
        let find = menu ? "Not under +? Click Choose App…, then" : "Not in the list? Click +, then"
        switch place {
        case .applications: return "\(find) pick \(app) in Applications."
        case .elsewhere: return "\(find) drag this icon into the window that opens. The list itself takes no drops."
        case .hidden: return "macOS cannot list this copy: it runs from a temporary folder. Move \(app) to Applications and open it there."
        }
    }
}

/// Where this copy of the app is, as far as the privacy lists care.
public enum AppPlace: Equatable, Sendable {
    /// In /Applications, where the + button of a privacy list opens.
    case applications
    /// Somewhere else macOS finds it: listed, but to be looked for behind +.
    case elsewhere
    /// macOS finds no app with this id, as in a temporary folder. System
    /// Settings then leaves its row out, even once the app has asked.
    case hidden

    /// `found`: the paths macOS gives for the app's bundle id.
    public init(path: String, found: [String]) {
        if path.hasPrefix("/Applications/") { self = .applications } else { self = found.isEmpty ? .hidden : .elsewhere }
    }
}

/// Permission setup survives the Quit & Reopen macOS asks for after Screen
/// Recording: reopened soon after, the app shows what is still to allow.
public enum PermissionSetup {
    public static let key = "permissionSetupStarted"
    static let window: TimeInterval = 10 * 60

    public static func begin(_ d: UserDefaults, now: Date = Date()) { d.set(now.timeIntervalSince1970, forKey: key) }
    public static func end(_ d: UserDefaults) { d.removeObject(forKey: key) }
    public static func inProgress(_ d: UserDefaults, now: Date = Date()) -> Bool {
        guard let t = d.object(forKey: key) as? Double else { return false }
        return (0..<window).contains(now.timeIntervalSince1970 - t)
    }
}
