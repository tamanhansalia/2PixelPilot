import AppKit
import Combine
import PixelPilotClient
import PixelPilotCore
import SwiftUI

/// The command bar's window: no title bar and no frame of its own (the bar
/// draws its surface), yet it takes typing, and Esc closes it.
final class CommandBarPanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
    override func cancelOperation(_ sender: Any?) { close() }
}

/// Shows the command bar (CommandBar.swift) at the top centre of the screen
/// the pointer is on, a little under the menu bar, and keeps it there as it
/// grows and shrinks. Dragged by its mark, it stays where it was put.
///
/// While a task runs the bar steps aside: it is an ordinary window, and in
/// Drive mode a window of ours on top takes or blocks the clicks meant for
/// the app under it (Executor.clickStack). The overlay's status pill, which
/// lets those clicks through, says what is happening meanwhile. When the
/// task ends the bar comes back with the answer, without taking the keyboard.
final class CommandBarController {
    /// `defaults write <bundle id> commandBar -bool false` brings back the
    /// popover under the menu-bar icon.
    static var enabled: Bool { AppState.store.object(forKey: "commandBar") as? Bool ?? true }

    private let state: AppState
    private let openSettings: () -> Void
    private let openHistory: () -> Void
    private(set) var panel: CommandBarPanel?
    /// Stepped aside for a running task; comes back when it ends.
    private var steppedAside = false
    /// Opened by the user while a task runs: it stays until they close it.
    private var keptOpen = false
    /// Where the user dragged it: the top centre of its window, in screen coordinates.
    private var anchor: CGPoint?
    /// The bar is being placed by this code, not dragged.
    private var placing = false
    private var watch: [NSObjectProtocol] = []
    private var activity: AnyCancellable?

    init(state: AppState, openSettings: @escaping () -> Void, openHistory: @escaping () -> Void) {
        self.state = state
        self.openSettings = openSettings
        self.openHistory = openHistory
        activity = state.$label.removeDuplicates().sink { [weak self] _ in
            // Published emits before the property is set.
            DispatchQueue.main.async { self?.follow() }
        }
    }

    var isVisible: Bool { panel?.isVisible ?? false }

    /// A task is thinking, acting, asking or paused.
    static func busy(_ label: BuddyState) -> Bool {
        label == .thinking || label == .working || label == .waiting || label == .paused
    }

    /// Opened by the user: the menu-bar icon, the shortcut, the Dock.
    /// `takingKeyboard` false is for pictures (`--shot bar`): nothing of the user's loses the keyboard.
    func show(takingKeyboard: Bool = true) {
        steppedAside = false
        keptOpen = Self.busy(state.label)
        present(takingKeyboard: takingKeyboard)
    }

    /// Closed by the user: Esc or the menu-bar icon.
    func close() {
        steppedAside = false
        keptOpen = false
        panel?.close()
    }

    private func follow() {
        if Self.busy(state.label) {
            guard isVisible, !keptOpen else { return }
            steppedAside = true
            panel?.close()
        } else {
            keptOpen = false
            guard steppedAside else { return }
            // Not on the short gap between two steps of the same task.
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) { [weak self] in
                guard let self, self.steppedAside, !Self.busy(self.state.label) else { return }
                self.steppedAside = false
                self.present(takingKeyboard: false)
            }
        }
    }

    private func present(takingKeyboard: Bool) {
        if takingKeyboard { NSApp.activate(ignoringOtherApps: true) }
        if let p = panel, p.isVisible {
            if takingKeyboard { p.makeKeyAndOrderFront(nil) }
            return
        }
        guard let screen = screen() else { return }
        let view = PopoverView(state: state, openSettings: openSettings, openHistory: openHistory,
                               asksForPermissions: true, compact: true, close: { [weak self] in self?.close() })
        let host = view.makeController()
        let p = CommandBarPanel(contentRect: NSRect(origin: .zero, size: host.preferredContentSize),
                                styleMask: [.borderless, .fullSizeContentView], backing: .buffered, defer: false)
        p.contentViewController = host
        p.isOpaque = false
        p.backgroundColor = .clear
        p.hasShadow = false  // the bar draws its own, inside its margin
        p.level = .floating
        p.hidesOnDeactivate = false
        p.isReleasedWhenClosed = false
        p.collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary]
        p.setAccessibilityLabel("2PixelPilot command bar")
        panel = p
        place(p, on: screen)
        let center = NotificationCenter.default
        watch = [
            // It grows and shrinks under its top edge, which stays put.
            center.addObserver(forName: NSWindow.didResizeNotification, object: p, queue: .main) { [weak self, weak p] _ in
                MainActor.assumeIsolated {
                    guard let self, let p else { return }
                    self.place(p, on: p.screen)
                }
            },
            center.addObserver(forName: NSWindow.didMoveNotification, object: p, queue: .main) { [weak self, weak p] _ in
                MainActor.assumeIsolated {
                    guard let self, let p, !self.placing else { return }
                    self.anchor = CGPoint(x: p.frame.midX, y: p.frame.maxY)  // dragged
                }
            },
            center.addObserver(forName: NSWindow.willCloseNotification, object: p, queue: .main) { [weak self] note in
                MainActor.assumeIsolated {
                    guard let self, (note.object as? NSWindow) === self.panel else { return }
                    self.watch.forEach(NotificationCenter.default.removeObserver)
                    self.watch = []
                    self.panel = nil  // its view and the permission check end with it
                }
            },
        ]
        if takingKeyboard { p.makeKeyAndOrderFront(nil) } else { p.orderFrontRegardless() }
    }

    /// The screen the bar was dragged to, else the one the pointer is on.
    private func screen() -> NSScreen? {
        let screens = NSScreen.screens
        if let a = anchor, let s = screens.first(where: { $0.visibleFrame.insetBy(dx: -1, dy: -1).contains(a) }) { return s }
        let pointer = CommandBox.visibleFrame(at: NSEvent.mouseLocation, screens: screens.map { ($0.frame, $0.visibleFrame) })
        return screens.first { $0.visibleFrame == pointer } ?? NSScreen.main
    }

    private func place(_ p: NSPanel, on screen: NSScreen?) {
        guard let screen = screen ?? NSScreen.main else { return }
        let onScreen = anchor.map { screen.visibleFrame.insetBy(dx: -1, dy: -1).contains($0) } ?? false
        let frame = CommandBox.barFrame(size: p.frame.size, top: onScreen ? anchor?.y : nil, midX: onScreen ? anchor?.x : nil,
                                        visibleFrame: screen.visibleFrame)
        guard frame != p.frame else { return }
        placing = true
        p.setFrame(frame, display: true)
        placing = false
    }
}
