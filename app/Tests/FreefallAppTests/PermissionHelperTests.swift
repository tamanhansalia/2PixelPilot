import AppKit
import FreefallCore
import Testing
@testable import FreefallApp

@Test func theDevAppSharesNothingThatClashes() {
    let app = AppIdentity(bundleID: "ai.freefall.app"), dev = AppIdentity(bundleID: "ai.freefall.app.dev")
    #expect(app == AppIdentity(bundleID: nil))
    #expect(app.name == "Freefall" && dev.name == "Freefall Dev")
    #expect(app.folder != dev.folder && app.keychainService != dev.keychainService)
    #expect(!(app.brainPort...app.brainPort + 10).contains(dev.brainPort))
    #expect(Set([app.talk.display, app.open.display, dev.talk.display, dev.open.display]).count == 4)
    #expect(ShortcutRules.allowed(dev.talk) && ShortcutRules.allowed(dev.open, others: [dev.talk]))
}

@Test func missingPermissionsAreListedWithTheirPage() {
    func p(_ screen: Bool, _ ax: Bool, frames: Bool = false) -> InputReadiness.Permissions {
        .init(screenRecording: screen, accessibility: ax, microphone: .allowed, screenFramesSeen: frames)
    }
    #expect(PermissionKind.missing(p(false, false)) == [.control, .screen])
    #expect(PermissionKind.missing(p(false, true, frames: true)).isEmpty)
    #expect(PermissionKind(pane: "Privacy_ScreenCapture") == .screen)
    #expect(PermissionKind(pane: "Privacy_Accessibility") == .control)
    #expect(PermissionKind(pane: "Privacy_Microphone") == nil)
}

@Test func theDragWindowSitsBesideSystemSettingsAndOnScreen() {
    let v = CGRect(x: 0, y: 0, width: 1500, height: 900), size = CGSize(width: 270, height: 300)
    let right = PermissionHelper.origin(size: size, beside: CGRect(x: 200, y: 200, width: 700, height: 600), visible: v)
    #expect(right == CGPoint(x: 912, y: 350))
    let left = PermissionHelper.origin(size: size, beside: CGRect(x: 700, y: 200, width: 700, height: 600), visible: v)
    #expect(left == CGPoint(x: 418, y: 350))
    for w in [nil, CGRect(x: 100, y: -300, width: 1380, height: 500)] as [CGRect?] {
        #expect(v.contains(CGRect(origin: PermissionHelper.origin(size: size, beside: w, visible: v), size: size)))
    }
}

@MainActor @Test func theDraggedItemIsTheAppAndIsNeverMoved() throws {
    let url = URL(fileURLWithPath: "/System/Applications/Calculator.app")
    let view = AppIconDragView(url: url, name: "Freefall Dev")
    let board = NSPasteboard(name: .init("freefall-drag-test"))
    board.clearContents()
    #expect(board.writeObjects([view.url as NSURL]))
    #expect(NSURL(from: board)?.path == url.path)
    #expect(view.accessibilityLabel()?.contains("Freefall Dev") == true)
}
