import AppKit
import Carbon
import Testing
@testable import PixelPilotApp

/// 2PixelPilot shows in the Dock, Cmd+Tab and Force Quit, and gives the front back.
@MainActor @Suite struct DockPresenceTests {
    final class Target: NSObject {
        @objc func ask() {}
        @objc func history() {}
        @objc func settings() {}
        @objc func stop() {}
    }
    let target = Target()
    var actions: AppMenus.Actions {
        .init(target: target, ask: #selector(Target.ask), history: #selector(Target.history),
              settings: #selector(Target.settings), stop: #selector(Target.stop))
    }

    @Test func theBundleIsNotAMenuBarOnlyApp() throws {
        let app = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        let data = try Data(contentsOf: app.appendingPathComponent("Resources/2PixelPilot-Info.plist"))
        let plist = try #require(try PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any])
        #expect(plist["LSUIElement"] == nil)
        #expect(plist["LSBackgroundOnly"] == nil)
    }

    @Test func theMenuBarKeepsTheUsualShortcuts() {
        let (menu, window) = AppMenus.main(actions, update: NSMenuItem(title: "Check for Updates…", action: nil, keyEquivalent: ""))
        let items = menu.items.compactMap(\.submenu).flatMap(\.items)
        for (key, title) in [("q", "Quit 2PixelPilot"), (",", "Settings…"), ("w", "Close"), ("m", "Minimize"),
                             ("v", "Paste"), ("c", "Copy"), ("a", "Select All"), ("z", "Undo"), ("n", "Ask 2PixelPilot…")] {
            #expect(items.first { $0.keyEquivalent == key }?.title == title)
        }
        #expect(menu.items.last?.submenu === window)
    }

    @Test func theDockMenuOffersStopOnlyWhileSomethingRuns() {
        #expect(AppMenus.dock(actions, running: true).items.first?.title == "Stop")
        let idle = AppMenus.dock(actions, running: false).items.map(\.title)
        #expect(idle == ["Ask 2PixelPilot…", "History", "Settings…"])
    }

    @Test func onlyALoginLaunchStaysQuiet() {
        func open(_ reason: Int?) -> NSAppleEventDescriptor {
            let e = NSAppleEventDescriptor(eventClass: AEEventClass(kCoreEventClass), eventID: AEEventID(kAEOpenApplication),
                                           targetDescriptor: nil, returnID: 0, transactionID: 0)
            if let reason { e.setParam(.init(enumCode: OSType(reason)), forKeyword: AEKeyword(keyAEPropData)) }
            return e
        }
        #expect(LaunchReason.isLoginItem(open(Int(keyAELaunchedAsLogInItem))))
        #expect(!LaunchReason.isLoginItem(open(nil)))
        #expect(!LaunchReason.isLoginItem(nil))
    }

    @Test func theFrontGoesBackOnlyWhenNothingOfOursIsOpen() {
        #expect(FocusReturn.due(active: true, modal: false, popoverShown: false, windowsOpen: false))
        #expect(!FocusReturn.due(active: false, modal: false, popoverShown: false, windowsOpen: false))
        #expect(!FocusReturn.due(active: true, modal: true, popoverShown: false, windowsOpen: false))
        #expect(!FocusReturn.due(active: true, modal: false, popoverShown: true, windowsOpen: false))
        #expect(!FocusReturn.due(active: true, modal: false, popoverShown: false, windowsOpen: true))
    }

    @Test func theAppBehindIsTheNextDockAppInWindowOrder() {
        let dockApps: Set<pid_t> = [10, 30, 40]
        #expect(FocusReturn.firstOther([10, 20, 30, 40], own: 10) { dockApps.contains($0) } == 30)
        #expect(FocusReturn.firstOther([10, 20], own: 10) { dockApps.contains($0) } == nil)
    }
}
