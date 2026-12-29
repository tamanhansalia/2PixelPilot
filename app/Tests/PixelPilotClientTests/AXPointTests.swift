import AppKit
import Foundation
import Testing
@testable import PixelPilotClient
@testable import PixelPilotCore

/// `AXSearch.describe`: what the app reports for one point (`ax.query` with
/// `at`). The safety gate names a pixel click by it, so every doubt must
/// come out as nothing or as an element the brain will not take for a control.
@Suite struct AXPointTests {
    /// A 1280 x 800 frame of a 1280 x 800 pt display: frame px == global points.
    let m = Mapping(shotW: 1280, shotH: 800, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1280, heightPt: 800, scale: 1))

    func tree() -> (window: PointFake, toolbar: PointFake) {
        let window = PointFake("AXWindow", title: "Inbox", frame: CGRect(x: 0, y: 0, width: 1280, height: 800))
        let toolbar = window.add(PointFake("AXGroup", frame: CGRect(x: 200, y: 160, width: 900, height: 60)))
        return (window, toolbar)
    }

    @Test func theProfileMenuButtonBelongsToTheNativeToolbar() {
        let (window, _) = tree()
        func toolbar(_ parent: PointFake) -> PointFake {
            let bar = parent.add(PointFake("AXToolbar", frame: nil))
            bar.add(PointFake("AXButton", title: "Person 1", frame: nil))
            bar.add(PointFake("AXPopUpButton", title: "Chrome", frame: nil))
            return bar
        }
        #expect(AXSearch.profileButton(toolbar(window))?.title == "Person 1")
        #expect(AXSearch.profileButton(toolbar(window.add(PointFake("AXWebArea", frame: nil)))) == nil)
        #expect(AXSearch.profileButton(toolbar(PointFake("AXGroup", frame: nil))) == nil)
    }

    @Test func chromeProfilesAreNativeRowsOnly() {
        let (window, toolbar) = tree()
        let frame = CGRect(x: 420, y: 170, width: 80, height: 40)
        func row(_ parent: PointFake, chrome: Bool = true, enabled: Bool = true) -> Bool {
            let group = parent.add(PointFake("AXGroup", label: "Other Chrome Profiles", frame: frame))
            let button = group.add(PointFake("AXMenuItem", title: "Work", frame: frame))
            button.enabled = enabled
            let text = button.add(PointFake("AXStaticText", value: "Work", frame: frame))
            return AXSearch.describe(text, at: CGPoint(x: 440, y: 180), mapping: m, chrome: chrome).last?.chrome_profile == "other"
        }
        #expect(row(window))
        #expect(!row(window, chrome: false))
        #expect(!row(window, enabled: false))
        #expect(!row(toolbar.add(PointFake("AXWebArea", frame: frame))))
        #expect(!row(PointFake("AXGroup", frame: frame)))
        let account = toolbar.add(PointFake("AXButton", label: "Google Account", frame: frame))
        #expect(AXSearch.describe(account, at: CGPoint(x: 440, y: 180), mapping: m, chrome: true).last?.chrome_profile == nil)
    }

    @Test func aCheckboxIsReportedAlone() {
        let (_, toolbar) = tree()
        let box = toolbar.add(PointFake("AXCheckBox", label: "Select", value: "0", frame: CGRect(x: 280, y: 180, width: 20, height: 20)))
        let out = AXSearch.describe(box, at: CGPoint(x: 289.5, y: 192.5), mapping: m)
        #expect(out.map(\.role) == ["AXCheckBox"])
        #expect(out[0].label == "Select")
        let box0: [Int] = [out[0].x, out[0].y, out[0].w, out[0].h]
        #expect(box0 == [280, 180, 20, 20])
    }

    @Test func textOnAButtonIsReportedWithItsButton() {
        let (_, toolbar) = tree()
        let button = toolbar.add(PointFake("AXButton", frame: CGRect(x: 420, y: 170, width: 80, height: 40), help: "Delete"))
        let text = button.add(PointFake("AXStaticText", value: "Delete", frame: CGRect(x: 430, y: 180, width: 60, height: 20)))
        let out = AXSearch.describe(text, at: CGPoint(x: 446.5, y: 192.5), mapping: m)
        #expect(out.map(\.role) == ["AXStaticText", "AXButton"])
        #expect(out[0].value == "Delete")
        #expect(out[1].help == "Delete")
    }

    @Test func whatLiesBetweenTextAndItsControlIsReported() {
        // A group with its own role between the text and the button: the
        // brain sees it and does not take the click for the button's.
        let (_, toolbar) = tree()
        let button = toolbar.add(PointFake("AXButton", title: "Row", frame: CGRect(x: 420, y: 170, width: 200, height: 40)))
        let inner = button.add(PointFake("AXGroup", label: "Remove", frame: CGRect(x: 580, y: 175, width: 30, height: 30)))
        let text = inner.add(PointFake("AXStaticText", value: "x", frame: CGRect(x: 588, y: 180, width: 12, height: 20)))
        let out = AXSearch.describe(text, at: CGPoint(x: 592.5, y: 190.5), mapping: m)
        #expect(out.map(\.role) == ["AXStaticText", "AXGroup", "AXButton"])
    }

    @Test func aRowIsReportedAsARowUpToNoControl() {
        let (window, _) = tree()
        let table = window.add(PointFake("AXTable", frame: CGRect(x: 200, y: 240, width: 1000, height: 500)))
        let row = table.add(PointFake("AXRow", frame: CGRect(x: 200, y: 240, width: 1000, height: 40)))
        let text = row.add(PointFake("AXStaticText", value: "Invoice 4821", frame: CGRect(x: 400, y: 250, width: 200, height: 20)))
        let out = AXSearch.describe(text, at: CGPoint(x: 450.5, y: 260.5), mapping: m)
        #expect(out.map(\.role) == ["AXStaticText", "AXRow", "AXTable"])
    }

    @Test func aPasswordFieldIsReportedByRoleAndFrameOnly() {
        let (window, _) = tree()
        let field = window.add(PointFake("AXTextField", subrole: "AXSecureTextField", title: "Password", value: "hunter2",
                                         frame: CGRect(x: 500, y: 400, width: 200, height: 24)))
        let dots = field.add(PointFake("AXStaticText", value: "hunter2", frame: CGRect(x: 504, y: 402, width: 80, height: 20)))
        let out = AXSearch.describe(dots, at: CGPoint(x: 520.5, y: 410.5), mapping: m)
        #expect(out == [AXElementInfo(role: "AXSecureTextField", x: 500, y: 400, w: 200, h: 24)])
    }

    @Test func anElementThatDoesNotHoldThePointIsNothing() {
        let (_, toolbar) = tree()
        let button = toolbar.add(PointFake("AXButton", title: "Delete", frame: CGRect(x: 420, y: 170, width: 80, height: 40)))
        #expect(AXSearch.describe(button, at: CGPoint(x: 700, y: 190), mapping: m).isEmpty)
        // No frame at all (the app did not say): nothing.
        let ghost = toolbar.add(PointFake("AXButton", title: "Delete", frame: nil))
        #expect(AXSearch.describe(ghost, at: CGPoint(x: 446, y: 192), mapping: m).isEmpty)
    }

    @Test func aSearchFieldKeepsItsReportedRoleAndAnUnnamedControlItsAncestor() {
        let (window, toolbar) = tree()
        let field = window.add(PointFake("AXTextField", subrole: "AXSearchField", frame: CGRect(x: 300, y: 120, width: 400, height: 30),
                                         placeholder: "Search mail"))
        let out = AXSearch.describe(field, at: CGPoint(x: 433.5, y: 135.5), mapping: m)
        #expect(out.map(\.role) == ["AXSearchField"])
        #expect(out[0].placeholder == "Search mail")
        let named = toolbar.add(PointFake("AXGroup", label: "Mail actions", frame: CGRect(x: 400, y: 160, width: 300, height: 60)))
        let icon = named.add(PointFake("AXButton", frame: CGRect(x: 420, y: 170, width: 40, height: 40)))
        let out2 = AXSearch.describe(icon, at: CGPoint(x: 440.5, y: 190.5), mapping: m)
        #expect(out2.map(\.role) == ["AXButton"])
        #expect(out2[0].ancestor == "Mail actions")
    }

    @Test func aPointOffTheFrameOrWhereAnotherWindowIsOnTopIsNothing() {
        let me = NSRunningApplication.current
        #expect(AXSearch.at(x: -1, y: 10, of: me, mapping: m, lands: { _, _ in true }).isEmpty)
        #expect(AXSearch.at(x: 1280, y: 10, of: me, mapping: m, lands: { _, _ in true }).isEmpty)
        #expect(AXSearch.at(x: 10, y: 10, of: nil, mapping: m, lands: { _, _ in true }).isEmpty)
        #expect(AXSearch.at(x: 10, y: 10, of: me, mapping: nil, lands: { _, _ in true }).isEmpty)
        var asked = false
        #expect(AXSearch.at(x: 10, y: 10, of: me, mapping: m, lands: { _, _ in asked = true; return false }).isEmpty)
        #expect(asked)
    }

    /// A permission prompt is not the app in front, so `at` finds nothing
    /// there and a click on Allow ran unread. Its host is named instead.
    @Test func onlyTheSystemsOwnPromptWindowsAreNamedAsOwner() throws {
        #expect(AXSearch.isSystemHost("com.apple.UserNotificationCenter"))
        #expect(AXSearch.isSystemHost("com.apple.loginwindow"))
        for other in ["com.apple.dock", "com.apple.finder", "com.google.Chrome", "io.github.tamanhansalia.pixelpilot.app"] {
            #expect(!AXSearch.isSystemHost(other))
        }
        #expect(!AXSearch.isSystemHost(nil))
        #expect(AXSearch.systemWindow(x: -1, y: 10, mapping: m) == nil)
        #expect(AXSearch.systemWindow(x: 10, y: 10, mapping: nil) == nil)
        let r = AXResult(queryID: "ax_1", app: "Safari", elements: [], frame: [1280, 800], at: [446, 192],
                         owner: "com.apple.UserNotificationCenter")
        let json = String(decoding: try JSONEncoder().encode(r), as: UTF8.self)
        #expect(json.contains(#""owner":"com.apple.UserNotificationCenter""#))
    }

    @Test func theQueryAndItsAnswerCarryThePoint() throws {
        let q = try JSONDecoder().decode(AXQuery.self, from: Data(#"{"query_id":"ax_1","at":[446,192]}"#.utf8))
        #expect(q.at == [446, 192])
        #expect(try JSONDecoder().decode(AXQuery.self, from: Data(#"{"query_id":"ax_1"}"#.utf8)).at == nil)
        let r = AXResult(queryID: "ax_1", app: "Mail", elements: [], frame: [1280, 800], at: [446, 192])
        let json = String(decoding: try JSONEncoder().encode(r), as: UTF8.self)
        #expect(json.contains(#""at":[446,192]"#))
        #expect(!json.contains("windows"))
        #expect(!json.contains("owner"))
        #expect(PixelPilot.capabilities.contains("ax.at"))
    }
}

/// A small accessibility tree with frames, for `AXSearch.describe`.
final class PointFake: PointNode {
    var enabled = true
    let role: String, subrole: String, title: String, label: String, value: String?
    let frame: CGRect?
    let identifier: String
    let help: String, placeholder: String
    var children: [PointFake] = []
    /// Strong: a test may hold only the leaf it hit-tests (a cycle here is harmless).
    var parent: PointFake?

    init(_ role: String, subrole: String = "", title: String = "", label: String = "", value: String? = nil, frame: CGRect?,
         identifier: String = "", help: String = "", placeholder: String = "") {
        (self.role, self.subrole, self.title, self.label, self.value) = (role, subrole, title, label, value)
        (self.frame, self.identifier, self.help, self.placeholder) = (frame, identifier, help, placeholder)
    }

    func string(_ name: String) -> String? {
        switch name {
        case "AXPlaceholderValue": return placeholder.isEmpty ? nil : placeholder
        case kAXHelpAttribute: return help.isEmpty ? nil : help
        default: return nil
        }
    }

    @discardableResult func add(_ child: PointFake) -> PointFake {
        child.parent = self
        children.append(child)
        return child
    }
}
