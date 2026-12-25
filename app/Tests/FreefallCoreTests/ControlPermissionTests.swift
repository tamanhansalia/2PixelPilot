import Foundation
import Testing
@testable import FreefallCore

/// Public #1508: on macOS 27.3 the Accessibility link opens "System & App
/// Protection Override", while Freefall still said Accessibility and gave no
/// word on limiting it to chosen apps.
@Suite struct ControlPermissionTests {
    func v(_ major: Int, _ minor: Int) -> OperatingSystemVersion {
        OperatingSystemVersion(majorVersion: major, minorVersion: minor, patchVersion: 0)
    }

    @Test func olderMacOSKeepsAccessibilityAndNoNote() {
        for version in [v(14, 0), v(26, 6)] {
            #expect(ControlPermission.name(version) == "Accessibility")
            #expect(ControlPermission.note(version) == nil)
            #expect(ControlPermission.settingsHint(version) == "Opens Privacy & Security > Accessibility. Turn on Freefall there.")
        }
    }

    /// Public #1582: on 27.0 to 27.2 the Accessibility link opens Device
    /// Control and Data Access, so the note and hint say where it leads.
    @Test func macOS27BeforePoint3SaysTheLinkOpensDeviceControl() {
        for version in [v(27, 0), v(27, 2)] {
            #expect(ControlPermission.name(version) == "Accessibility")
            #expect(ControlPermission.note(version)?.contains("under Device Control and Data Access") == true)
            #expect(ControlPermission.settingsHint(version) == "Opens Device Control and Data Access. Turn on Freefall there.")
        }
    }

    @Test func macOS27Point3AndLaterNameTheOverridePage() {
        for version in [v(27, 3), v(27, 4), v(28, 0)] {
            #expect(ControlPermission.name(version) == "System & App Protection Override")
            let note = ControlPermission.note(version) ?? ""
            #expect(note.contains("System & App Protection Override"))
            #expect(note.contains("choose only the apps Freefall may control"))
            #expect(note.contains("instead of Override System Protections"))
            #expect(ControlPermission.settingsHint(version)
                == "Opens Privacy & Security > System & App Protection Override. Add Freefall there with the + button.")
        }
    }

    /// macOS 27.3 refuses an app dropped onto the list, so nothing may tell the user to drag it there.
    @Test func onlyOlderMacOSIsToldToDragIntoTheList() {
        for version in [v(14, 0), v(26, 6), v(27, 2)] {
            #expect(ControlPermission.listsTakeDrops(version))
            #expect(ControlPermission.steps(app: "Freefall Dev", version).joined().contains("Drag this icon into the list"))
        }
        for version in [v(27, 3), v(28, 0)] {
            #expect(!ControlPermission.listsTakeDrops(version))
            let steps = ControlPermission.steps(app: "Freefall Dev", version)
            #expect(steps.first == "Click + under the list." && steps[1].contains("Freefall Dev"))
            #expect(!(steps + ControlPermission.screenSteps(app: "Freefall Dev", version)).joined().lowercased().contains("drag"))
        }
    }

    @Test func theProblemTextSaysAddOnTheOverridePageAndTurnOnElsewhere() {
        let added = InputReadiness.accessibility(controlName: ControlPermission.overrideName, page: ControlPermission.overrideName)
        #expect(added.full.contains("click + and pick Freefall") && !added.full.contains("turn it off and on"))
        let switched = InputReadiness.accessibility(controlName: "Accessibility", page: "Accessibility")
        #expect(switched.full.contains("turn on Freefall") && !switched.full.contains("click +"))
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
