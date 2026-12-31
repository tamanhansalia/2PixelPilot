import Foundation
import Testing
@testable import PixelPilotCore

/// `ElementContext.chain`: a hit-tested element and what it sits in, with the
/// same context the element list gives (`ax.query` with `at`).
@Suite struct PointChainTests {
    @Test func theChainRunsFromTheHitUpToItsWindow() {
        let app = FakeNode("AXApplication")
        let window = app.add(FakeNode("AXWindow", title: "Inbox"))
        let toolbar = window.add(FakeNode("AXGroup", label: "Mail actions"))
        let button = toolbar.add(FakeNode("AXButton"))
        let text = button.add(FakeNode("AXStaticText", value: "Delete"))
        let chain = ElementContext.chain(from: text)
        #expect(chain.map(\.role) == ["AXStaticText", "AXButton", "AXGroup", "AXWindow"])
        // An unnamed button is named by its nearest named ancestor; a window never names.
        #expect(chain[1].ancestor == "Mail actions")
        #expect(chain[2].ancestor == "")
        #expect(chain.allSatisfy { $0.dialog.isEmpty && $0.layer == nil })
    }

    @Test func aButtonInADialogCarriesItsText() {
        let window = FakeNode("AXWindow", title: "Inbox")
        let dialog = window.add(FakeNode("AXGroup", subrole: "AXApplicationAlertDialog", title: "Delete 8 conversations?"))
        dialog.add(FakeNode("AXStaticText", value: "This cannot be undone."))
        let ok = dialog.add(FakeNode("AXButton", title: "OK"))
        let chain = ElementContext.chain(from: ok)
        #expect(chain[0].dialog.contains("Delete 8 conversations?"))
        #expect(chain[0].dialog.contains("This cannot be undone."))
        #expect(chain[0].layer == "dialog")
        // The dialog itself sits in no other dialog, and is its own layer.
        #expect(chain[1].dialog == "")
        #expect(chain[1].layer == "dialog")
    }

    @Test func dialogContextOmitsRepeatedNeutralButtonsButKeepsWarnings() {
        let window = FakeNode("AXWindow")
        let dialog = window.add(FakeNode("AXGroup", subrole: "AXApplicationAlertDialog", title: "Confirm bulk action"))
        dialog.add(FakeNode("AXStaticText", title: "Move 127 conversations to Trash?"))
        let cancel = dialog.add(FakeNode("AXButton", title: "Cancel"))
        cancel.add(FakeNode("AXStaticText", value: "Cancel"))
        let ok = dialog.add(FakeNode("AXButton", title: "OK"))
        ok.add(FakeNode("AXStaticText", value: "OK"))
        #expect(ElementContext.chain(from: ok)[0].dialog == "Confirm bulk action Move 127 conversations to Trash?")
        let another = dialog.add(FakeNode("AXButton", title: "Continue"))
        another.add(FakeNode("AXStaticText", label: "Permanently delete", value: "Continue"))
        #expect(ElementContext.chain(from: ok)[0].dialog.contains("Permanently delete"))
        ok.add(FakeNode("AXStaticText", value: "This cannot be undone."))
        #expect(ElementContext.chain(from: ok)[0].dialog.contains("This cannot be undone."))
    }

    @Test func anItemOfAnOpenMenuIsInThatLayer() {
        let app = FakeNode("AXApplication")
        let menu = app.add(FakeNode("AXMenu"))
        let item = menu.add(FakeNode("AXMenuItem", title: "Move to Trash"))
        let chain = ElementContext.chain(from: item)
        #expect(chain.map(\.role) == ["AXMenuItem", "AXMenu"])
        #expect(chain[0].layer == "menu")
    }

    @Test func aPasswordFieldCutsOffWhatIsInsideIt() {
        let window = FakeNode("AXWindow")
        let field = window.add(FakeNode("AXTextField", subrole: "AXSecureTextField", title: "Password"))
        let dots = field.add(FakeNode("AXStaticText", value: "hunter2"))
        let chain = ElementContext.chain(from: dots)
        #expect(chain.map(\.role) == ["AXTextField", "AXWindow"])
        #expect(chain[0].subrole == "AXSecureTextField")
    }

    @Test func aTreeDeeperThanTheWalkAnswersWithNothing() {
        let window = FakeNode("AXWindow")
        var node = window.add(FakeNode("AXGroup"))
        for _ in 0..<80 { node = node.add(FakeNode("AXGroup")) }
        let button = node.add(FakeNode("AXButton", title: "OK"))
        #expect(ElementContext.chain(from: button).isEmpty)
        #expect(ElementContext.chain(from: button, maxDepth: 200).count == 83)
    }

    @Test func anElementThatDoesNotGiveItsParentAnswersWithNothing() {
        // The parent read failed half way up: what is above is unknown.
        let orphan = FakeNode("AXGroup")
        let button = orphan.add(FakeNode("AXButton", title: "OK"))
        #expect(ElementContext.chain(from: button).isEmpty)
    }

    @Test func theApplicationItselfIsNoElement() {
        #expect(ElementContext.chain(from: FakeNode("AXApplication")).isEmpty)
    }
}
