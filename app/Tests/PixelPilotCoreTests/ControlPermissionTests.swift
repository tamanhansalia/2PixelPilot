import Foundation
import Testing
@testable import PixelPilotCore

/// Public #1508: on macOS 27.3 the Accessibility link opens "System & App
/// Protection Override", while 2PixelPilot still said Accessibility and gave no
/// word on limiting it to chosen apps.
@Suite struct ControlPermissionTests {
    func v(_ major: Int, _ minor: Int) -> OperatingSystemVersion {
        OperatingSystemVersion(majorVersion: major, minorVersion: minor, patchVersion: 0)
    }

    @Test func olderMacOSKeepsAccessibilityAndNoNote() {
        for version in [v(14, 0), v(26, 6)] {
            #expect(ControlPermission.name(version) == "Accessibility")
            #expect(ControlPermission.note(version) == nil)
            #expect(ControlPermission.settingsHint(version) == "Opens Privacy & Security > Accessibility. Turn on 2PixelPilot there.")
        }
    }

    /// Public #1582: on 27.0 to 27.2 the Accessibility link opens Device
    /// Control and Data Access, so the note and hint say where it leads.
    @Test func macOS27BeforePoint3SaysTheLinkOpensDeviceControl() {
        for version in [v(27, 0), v(27, 2)] {
            #expect(ControlPermission.name(version) == "Accessibility")
            #expect(ControlPermission.note(version)?.contains("under Device Control and Data Access") == true)
            #expect(ControlPermission.settingsHint(version) == "Opens Device Control and Data Access. Turn on 2PixelPilot there.")
        }
    }

    @Test func macOS27Point3AndLaterNameTheOverridePage() {
        for version in [v(27, 3), v(27, 4), v(28, 0)] {
            #expect(ControlPermission.name(version) == "System & App Protection Override")
            let note = ControlPermission.note(version) ?? ""
            #expect(note.contains("System & App Protection Override"))
            #expect(note.contains("choose only the apps 2PixelPilot may control"))
            #expect(note.contains("instead of Override System Protections"))
            #expect(ControlPermission.settingsHint(version)
                == "Opens Privacy & Security > System & App Protection Override. Add 2PixelPilot there with the + button.")
        }
    }

    /// macOS 27.3 refuses an app dropped onto the list, so nothing may tell the user to drag it there.
    @Test func onlyOlderMacOSIsToldToDragIntoTheList() {
        for version in [v(14, 0), v(26, 6), v(27, 2)] {
            #expect(ControlPermission.listsTakeDrops(version))
            #expect(ControlPermission.steps(app: "2PixelPilot Dev", version).joined().contains("Drag this icon into the list"))
        }
        for version in [v(27, 3), v(28, 0)] {
            #expect(!ControlPermission.listsTakeDrops(version))
            let steps = ControlPermission.steps(app: "2PixelPilot Dev", version)
            #expect(steps.first == "Click + under the list." && steps[1].contains("2PixelPilot Dev"))
            #expect(!(steps + ControlPermission.screenSteps(app: "2PixelPilot Dev", version)).joined().lowercased().contains("drag"))
        }
    }

    /// System Settings leaves out an app macOS cannot find, as `make dev` from a temporary folder showed.
    @Test func aCopyMacOSCannotFindIsToldToMove() {
        let app = "2PixelPilot Dev", tmp = "/private/tmp/x/app/build/2PixelPilot Dev.app", inApps = "/Applications/2PixelPilot Dev.app"
        #expect(AppPlace(path: inApps, found: [inApps]) == .applications)
        #expect(AppPlace(path: inApps, found: []) == .applications)  // just installed: macOS may still be reading it
        #expect(AppPlace(path: "/Users/a/2PixelPilot/app/build/2PixelPilot.app", found: ["/Users/a/2PixelPilot/app/build/2PixelPilot.app"]) == .elsewhere)
        #expect(AppPlace(path: tmp, found: []) == .hidden)
        #expect(ControlPermission.notListed(app: app, place: .hidden, menu: false).contains("Move 2PixelPilot Dev to Applications"))
        #expect(ControlPermission.notListed(app: app, place: .applications, menu: false)
            == "Not in the list? Click +, then pick 2PixelPilot Dev in Applications.")
        #expect(ControlPermission.notListed(app: app, place: .applications, menu: true)
            == "Not under +? Click Choose App…, then pick 2PixelPilot Dev in Applications.")
    }

    @Test func setupGoesOnAfterQuitAndReopenButNotTheNextDay() throws {
        let suite = "pixelpilot-permission-setup-test"
        let d = try #require(UserDefaults(suiteName: suite))
        defer { d.removePersistentDomain(forName: suite) }
        let t = Date(timeIntervalSince1970: 1_800_000_000)
        #expect(!PermissionSetup.inProgress(d, now: t))
        PermissionSetup.begin(d, now: t)
        #expect(PermissionSetup.inProgress(d, now: t.addingTimeInterval(60)))
        #expect(!PermissionSetup.inProgress(d, now: t.addingTimeInterval(86_400)))
        PermissionSetup.end(d)
        #expect(!PermissionSetup.inProgress(d, now: t.addingTimeInterval(60)))
    }

    @Test func theProblemTextSaysAddOnTheOverridePageAndTurnOnElsewhere() {
        let added = InputReadiness.accessibility(controlName: ControlPermission.overrideName, page: ControlPermission.overrideName)
        #expect(added.full.contains("click + and pick 2PixelPilot") && !added.full.contains("turn it off and on"))
        let switched = InputReadiness.accessibility(controlName: "Accessibility", page: "Accessibility")
        #expect(switched.full.contains("turn on 2PixelPilot") && !switched.full.contains("click +"))
    }

    /// Public #1582, #1595: the readiness text names the page that holds the
    /// switch, which on 27.0 to 27.2 is not called Accessibility.
    @Test func pageIsDeviceControlOnlyOn27BeforePoint3() {
        for version in [v(27, 0), v(27, 2)] {
            #expect(ControlPermission.page(version) == "Device Control and Data Access")
        }
        for version in [v(14, 0), v(26, 6)] {
            #expect(ControlPermission.page(version) == "Accessibility")
        }
        for version in [v(27, 3), v(28, 0)] {
            #expect(ControlPermission.page(version) == "System & App Protection Override")
        }
    }
}
