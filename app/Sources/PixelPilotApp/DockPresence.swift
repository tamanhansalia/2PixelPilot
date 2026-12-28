import AppKit
import Carbon
import PixelPilotCore

// 2PixelPilot as a normal Mac app: an icon in the Dock and in Cmd+Tab, a row in
// Force Quit, a full menu bar. The menu-bar icon stays the quick way in.

/// The menu bar and the Dock icon's menu.
enum AppMenus {
    /// What the items call on the app delegate.
    struct Actions {
        var target: AnyObject
        var ask: Selector
        var history: Selector
        var settings: Selector
        var stop: Selector
    }

    /// The menu bar. AppKit also finds the editing shortcuts (Cmd+V, Cmd+C,
    /// Cmd+A, Cmd+Z) through it: without them a key could not be pasted.
    static func main(_ a: Actions, update: NSMenuItem) -> (menu: NSMenu, window: NSMenu) {
        let name = AppIdentity.current.name
        let main = NSMenu()
        func add(_ m: NSMenu) {
            let item = NSMenuItem()
            item.submenu = m
            main.addItem(item)
        }

        let app = NSMenu(title: name)
        app.addItem(withTitle: "About \(name)", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        app.addItem(update)
        app.addItem(.separator())
        app.addItem(item("Settings…", a.settings, a.target, key: ","))
        app.addItem(.separator())
        app.addItem(withTitle: "Hide \(name)", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        let others = app.addItem(withTitle: "Hide Others", action: #selector(NSApplication.hideOtherApplications(_:)), keyEquivalent: "h")
        others.keyEquivalentModifierMask = [.command, .option]
        app.addItem(withTitle: "Show All", action: #selector(NSApplication.unhideAllApplications(_:)), keyEquivalent: "")
        app.addItem(.separator())
        app.addItem(withTitle: "Quit \(name)", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        add(app)

        let edit = NSMenu(title: "Edit")
        edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "Z")
        edit.addItem(.separator())
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        add(edit)

        let window = NSMenu(title: "Window")
        window.addItem(item("Ask 2PixelPilot…", a.ask, a.target, key: "n"))
        window.addItem(item("History", a.history, a.target))
        window.addItem(.separator())
        window.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        window.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        add(window)
        return (main, window)
    }

    /// Right-click on the Dock icon; macOS adds Quit itself.
    static func dock(_ a: Actions, running: Bool) -> NSMenu {
        let m = NSMenu()
        if running {
            m.addItem(item("Stop", a.stop, a.target))
            m.addItem(.separator())
        }
        m.addItem(item("Ask 2PixelPilot…", a.ask, a.target))
        m.addItem(item("History", a.history, a.target))
        m.addItem(item("Settings…", a.settings, a.target))
        return m
    }

    private static func item(_ title: String, _ action: Selector, _ target: AnyObject, key: String = "") -> NSMenuItem {
        let i = NSMenuItem(title: title, action: action, keyEquivalent: key)
        i.target = target
        return i
    }
}

enum LaunchReason {
    /// macOS opened the app at login: no window then, only the icons.
    static func isLoginItem(_ event: NSAppleEventDescriptor?) -> Bool {
        guard let event, event.eventID == AEEventID(kAEOpenApplication) else { return false }
        return event.paramDescriptor(forKeyword: AEKeyword(keyAEPropData))?.enumCodeValue == OSType(keyAELaunchedAsLogInItem)
    }

    /// 2PixelPilot started itself again (`Relaunch`): nobody clicked it, so it does not start to listen.
    static let relaunched = "--relaunched"
    static func isRelaunch(_ arguments: [String] = CommandLine.arguments) -> Bool { arguments.contains(relaunched) }
}

/// Hands the front back to the app the user was in. A Dock app stays in front
/// after its last window closes (a menu-bar-only app does not), and Drive mode
/// types into the app in front: that must never be 2PixelPilot with no window.
/// Main thread only, like the rest of the app shell.
final class FocusReturn {
    private var previous: NSRunningApplication?
    private var tokens: [NSObjectProtocol] = []

    /// Remembers each other app that comes to the front.
    func start() {
        let own = NSRunningApplication.current
        if let front = NSWorkspace.shared.frontmostApplication, front != own { previous = front }
        tokens.append(NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didActivateApplicationNotification, object: nil, queue: .main
        ) { [weak self] note in
            let app = note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication
            if let app, app != own { self?.previous = app }
        })
    }

    func giveBack() {
        guard NSApp.isActive else { return }
        guard let app = previous.flatMap({ $0.isTerminated ? nil : $0 }) ?? Self.behind() else { return NSApp.deactivate() }
        NSApp.yieldActivation(to: app)
        if !app.activate(from: .current, options: []) { app.activate() }
    }

    /// The app with the frontmost window that is not ours: at launch 2PixelPilot
    /// is already in front, so no other app was seen there yet.
    static func behind() -> NSRunningApplication? {
        let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]]
        let owners = (list ?? []).filter { $0[kCGWindowLayer as String] as? Int == 0 }
            .compactMap { $0[kCGWindowOwnerPID as String] as? pid_t }
        return firstOther(owners, own: getpid()) { NSRunningApplication(processIdentifier: $0)?.activationPolicy == .regular }
            .flatMap(NSRunningApplication.init(processIdentifier:))
    }

    /// The first window owner, front to back, that is another Dock app.
    static func firstOther(_ owners: [pid_t], own: pid_t, isDockApp: (pid_t) -> Bool) -> pid_t? {
        owners.first { $0 != own && isDockApp($0) }
    }

    /// Only once nothing of 2PixelPilot's is left to use.
    static func due(active: Bool, modal: Bool, popoverShown: Bool, windowsOpen: Bool) -> Bool {
        active && !modal && !popoverShown && !windowsOpen
    }
}
