import AppKit
import Carbon
import Combine
import PixelPilotClient
import PixelPilotCore
import SwiftUI

// 2PixelPilot: a Dock app with a menu-bar icon. The Drop lives on screen; this shell
// is the quiet utility around it (popover, onboarding, settings, history).
//
//   2PixelPilot.app                      normal launch
//   PixelPilotApp --shot popover|bar|onboarding|settings|history [--theme light|dark] [--frame-file PATH] [--png PATH]
//                                     render one window with sample data for screenshots
//                                     (no brain connection, no microphone, no prompts)
//   2PixelPilot --self-test DIR          onboarding to the Demo model and a dry run with the
//                                     app's own brain, settings isolated (see SelfTest.swift)
//   PixelPilotApp --render-onboarding DIR
//                                     every onboarding screen to PNG (ImageRenderer, light
//                                     and dark); needs no visible screen

final class AppDelegate: NSObject, NSApplicationDelegate, NSPopoverDelegate {
    let state = AppState.shared
    var statusItem: NSStatusItem?
    let popover = NSPopover()
    var windows: [String: NSWindow] = [:]
    var hotkey: Hotkey?
    var stopHotkey: Hotkey?
    var openHotkey: Hotkey?
    /// The command box as a floating window, when the menu-bar icon cannot hold the popover.
    var commandPanel: NSPanel?
    /// The command box as one small pill at the top centre of the screen
    /// (CommandBar.swift), in place of the popover unless it is turned off.
    lazy var commandBar = CommandBarController(state: state, openSettings: { [weak self] in self?.show("settings") },
                                               openHistory: { [weak self] in self?.show("history") },
                                               giveBack: { [weak self] in self?.returnFocusIfDone() })
    private var indicatorObserver: AnyCancellable?
    /// Built-in updates (design: src/pixelpilot/update.py): nothing is asked until the user clicks
    /// "Check for Updates…" or turns on the daily check.
    var updates: UpdateController?
    let updateItem = NSMenuItem(title: "Check for Updates…", action: nil, keyEquivalent: "")

    let focus = FocusReturn()
    private var closeWatch: NSObjectProtocol?

    var menuActions: AppMenus.Actions {
        .init(target: self, ask: #selector(openCommandBoxAction), history: #selector(openHistoryWindow),
              settings: #selector(openSettingsWindow), stop: #selector(stopAction))
    }

    func installMenu() {
        updateItem.target = updates
        updateItem.action = #selector(UpdateController.menuAction)
        let (menu, window) = AppMenus.main(menuActions, update: updateItem)
        NSApp.mainMenu = menu
        NSApp.windowsMenu = window
    }

    func applicationDockMenu(_ sender: NSApplication) -> NSMenu? {
        AppMenus.dock(menuActions, running: state.menuBarActivity.isActive)
    }

    /// A window or the popover closed: once the close is done, the app the
    /// user was in comes back to the front if nothing of ours is open.
    func returnFocusIfDone() {
        DispatchQueue.main.async { [weak self] in
            guard let self else { return }
            let open = NSApp.windows.contains { $0.isVisible && $0.styleMask.contains(.titled) }
            if FocusReturn.due(active: NSApp.isActive, modal: NSApp.modalWindow != nil,
                               popoverShown: self.popover.isShown, windowsOpen: open) {
                self.focus.giveBack()
            }
            if !open { self.commandBar.dropKeyboard() }
        }
    }

    func applicationDidFinishLaunching(_ n: Notification) {
        let atLogin = LaunchReason.isLoginItem(NSAppleEventManager.shared().currentAppleEvent)
        focus.start()
        if AppIdentity.current.isDev { NSApp.dockTile.badgeLabel = "DEV" }  // same icon as the installed app
        state.returnFocus = { [weak self] in
            self?.focus.giveBack()
            self?.commandBar.dropKeyboard()
        }
        closeWatch = NotificationCenter.default.addObserver(
            forName: NSWindow.willCloseNotification, object: nil, queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated { self?.returnFocusIfDone() }
        }
        // Apps a crashed or killed run asked for their accessibility tree go back first.
        try? FileManager.default.createDirectory(at: UpdateController.profile, withIntermediateDirectories: true)
        SecureFieldMask.manualStateFile = UpdateController.profile.appendingPathComponent("manual-accessibility.json")
        SecureFieldMask.restoreAfterCrash()
        let u = UpdateController(state: state)
        u.changed = { [weak self] in self?.refreshUpdateItem() }
        state.openUpdate = { [weak self, weak u] in
            self?.popover.performClose(nil)
            u?.menuAction()
        }
        updates = u
        installMenu()
        u.start()
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        item.button?.image = StatusIcon.image(running: false)
        item.button?.target = self
        item.button?.action = #selector(togglePopover)
        item.button?.sendAction(on: [.leftMouseUp, .rightMouseUp])
        item.button?.setAccessibilityLabel("2PixelPilot")
        statusItem = item

        popover.behavior = .transient
        popover.delegate = self

        state.overlay.model.visible = state.showBuddy
        state.overlay.model.followPointer = state.followCursor
        state.overlay.show()
        indicatorObserver = state.$status.combineLatest(state.$live, state.$captureMode, state.$privateApp)
            .combineLatest(state.$label, state.$listening)
            .sink { [weak self] _ in
                // Published emits before the properties are set.
                DispatchQueue.main.async { self?.refreshIndicator() }
            }
        _ = commandBar  // follows tasks from now on: it hands the keyboard back when one begins
        state.showDisclosure = { [weak self] in
            guard let self, self.windows["onboarding"]?.isVisible != true else { return }
            self.show("disclosure")
        }
        state.showSettings = { [weak self] front in self?.show("settings", front: front) }

        state.runOnboarding = { [weak self] in self?.rerunOnboarding() }
        state.shortcutsChanged = { [weak self] in self?.registerShortcuts() }
        registerShortcuts()
        state.recordStatus()  // what `pixelpilot-client doctor` reports for this app, not for a terminal
        PermissionHelper.shared.resume()
        // Look for a signed-in Codex CLI up front, so a user on the Demo model
        // or without a key is offered the ChatGPT plan without opening Settings.
        // A provider the user never chose is the first model that works here
        // (ModelChoice.firstWorking); the slow checks finish before connecting.
        if !state.onboarded {
            state.pickFirstModel {}
            show("onboarding")
        } else {
            // Opened by the user: show that it runs. A moment later, once the menu-bar icon has its place.
            if !atLogin {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { [weak self] in self?.openFromDock(listen: false) }
            }
            state.pickFirstModel { [weak self] in
                guard let self else { return }
                if self.state.modelOffer != nil, self.state.chatgptSignIn == .unchecked { self.state.checkChatGPTPlan() }
                self.state.connect()
                // Opened by a click, as a click on the Dock icon later on: it listens.
                // Not after a restart of its own (an update, a new permission), or once the pill was closed again.
                if !atLogin, !LaunchReason.isRelaunch(), CommandBarController.enabled, !self.commandBar.dismissed {
                    self.commandBar.startHandsFree()
                }
            }
        }
    }

    /// Settings > General > Run onboarding again: a fresh flow from the welcome.
    /// The consent already given stays; the disclosure page asks again only for a new company.
    func rerunOnboarding() {
        windows["settings"]?.close()
        windows["onboarding"]?.close()
        windows["onboarding"] = nil
        show("onboarding")
    }

    /// A click on the Dock icon (or opening 2PixelPilot again from Finder or
    /// Spotlight) flies the command pill out of it and starts Hands-free, so
    /// it is reachable even when the menu-bar icon hides behind the notch.
    /// The next one closes the pill and stops listening.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !state.onboarded {
            show("onboarding")
        } else if CommandBarController.enabled {
            commandBar.dockClicked()
        } else {
            openCommandBox()
        }
        return false
    }

    /// The pill, listening where Hands-free is offered (`listen`); the
    /// popover, when the pill is turned off, only opens.
    func openFromDock(listen: Bool = true) {
        guard CommandBarController.enabled else { return openCommandBox() }
        popover.performClose(nil)
        commandPanel?.close()
        commandBar.openFromDock(listen: listen)
    }

    /// The command box: the popover under the menu-bar icon when the icon is
    /// on screen and clear of the notch, else a floating window (CommandBox).
    func openCommandBox() {
        NSApp.activate(ignoringOtherApps: true)
        showCommandBox()
    }

    /// The menu-bar click and the open shortcut both come here. The popover
    /// is sized for the screen of the icon before it is shown, and checked
    /// once shown: if any of it is outside that screen's visible frame
    /// (under the menu bar, behind the notch, past an edge), the floating
    /// window opens on that screen instead (public #1007, #854).
    func showCommandBox() {
        guard !popover.isShown else { return }
        if CommandBarController.enabled {
            commandPanel?.close()
            commandBar.show()
            return
        }
        if let p = commandPanel, p.isVisible {  // already open, maybe because the popover did not fit
            p.makeKeyAndOrderFront(nil)
            return
        }
        guard commandBoxPresentation == .popover, let b = statusItem?.button, let screen = b.window?.screen else {
            showCommandPanel()
            return
        }
        commandPanel?.close()
        popover.contentViewController = commandView(on: screen).makeController()
        popover.show(relativeTo: b.bounds, of: b, preferredEdge: .minY)
    }

    func commandView(on screen: NSScreen) -> PopoverView {
        PopoverView(state: state, openSettings: { [weak self] in self?.show("settings") },
                    openHistory: { [weak self] in self?.show("history") },
                    maximumHeight: CommandBox.maxHeight(visibleFrame: screen.visibleFrame), asksForPermissions: true)
    }

    /// Watches the shown popover's window; AppKit can move or grow it after
    /// it opens (the opening animation, content that grows).
    private var popoverWatch: [NSObjectProtocol] = []

    func popoverDidShow(_ notification: Notification) {
        guard let w = popover.contentViewController?.view.window else { return }
        let check: @Sendable (Notification) -> Void = { [weak self] _ in
            MainActor.assumeIsolated { self?.keepPopoverOnScreen() }
        }
        popoverWatch = [NSWindow.didResizeNotification, NSWindow.didMoveNotification].map {
            NotificationCenter.default.addObserver(forName: $0, object: w, queue: .main, using: check)
        }
        keepPopoverOnScreen()
    }

    func popoverDidClose(_ notification: Notification) {
        popoverWatch.forEach(NotificationCenter.default.removeObserver)
        popoverWatch = []
        returnFocusIfDone()
    }

    /// The popover's content (the box under its arrow) must lie inside the
    /// visible frame of its screen; otherwise it gives way to the floating
    /// window there, which is always placed inside it.
    func keepPopoverOnScreen() {
        guard popover.isShown, let v = popover.contentViewController?.view, let w = v.window,
              let screen = w.screen ?? statusItem?.button?.window?.screen else { return }
        let content = w.convertToScreen(v.convert(v.bounds, to: nil))
        if CommandBox.fits(content, in: screen.visibleFrame) { return }
        popover.performClose(nil)
        showCommandPanel(on: screen)
    }

    /// macOS acts on this shortcut itself: an input-source shortcut
    /// (symbolic hotkeys 60 and 61) with more than one keyboard input source.
    func systemHolds(_ s: Shortcut) -> Bool {
        SystemShortcuts.holds(s, symbolicHotKeys: AppState.symbolicHotKeys, keyboardSources: AppState.keyboardSources)
    }

    var commandBoxPresentation: CommandBox.Presentation {
        guard let b = statusItem?.button, let w = b.window else { return .floating }
        let frame = w.convertToScreen(b.convert(b.bounds, to: nil))
        let screen = w.screen
        let notch = screen.flatMap { CommandBox.notch(leftArea: $0.auxiliaryTopLeftArea, rightArea: $0.auxiliaryTopRightArea) }
        return CommandBox.presentation(button: frame, visible: w.occlusionState.contains(.visible),
                                       screen: screen?.frame, notch: notch)
    }

    /// Keeps the floating window inside its screen's visible frame as its
    /// content grows (an NSWindow grows up from its bottom edge); removed
    /// when the window closes.
    private var panelWatch: [NSObjectProtocol] = []

    /// The floating command box, on `screen` or else the screen the pointer
    /// is on, sized for it and placed inside its visible frame. 2PixelPilot is
    /// made the active app first, so typing and Esc go to the box even when
    /// it opens from a menu-bar click (or the popover fallback) while
    /// another app is in front.
    func showCommandPanel(on screen: NSScreen? = nil) {
        NSApp.activate(ignoringOtherApps: true)
        popover.performClose(nil)
        if let p = commandPanel, p.isVisible, screen == nil || p.screen == screen {
            p.makeKeyAndOrderFront(nil)
            return
        }
        commandPanel?.close()
        let screens = NSScreen.screens
        let pointer = CommandBox.visibleFrame(at: NSEvent.mouseLocation, screens: screens.map { ($0.frame, $0.visibleFrame) })
        guard let screen = screen ?? screens.first(where: { $0.visibleFrame == pointer }) ?? NSScreen.main else { return }
        let host = NSHostingController(rootView: commandView(on: screen))
        host.sizingOptions = [.preferredContentSize]
        host.view.setFrameSize(host.preferredContentSize)  // placed from its real size, as the popover
        let p = NSPanel(contentViewController: host)
        if #available(macOS 26, *), !Theme.Accessibility.reduceTransparency {
            // Liquid Glass like the menu-bar popover, not a solid sheet.
            let glass = NSGlassEffectView()
            glass.cornerRadius = 16
            glass.contentView = host.view
            p.contentView = glass
            p.isOpaque = false
            p.backgroundColor = .clear
        } else {
            host.view.wantsLayer = true
            host.view.layer?.backgroundColor = NSColor.windowBackgroundColor.cgColor
        }
        p.styleMask = [.titled, .closable, .fullSizeContentView]
        p.title = AppIdentity.current.name
        p.titleVisibility = .hidden
        p.titlebarAppearsTransparent = true
        p.level = .floating
        p.hidesOnDeactivate = false
        p.isReleasedWhenClosed = false
        p.collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary]
        p.setAccessibilityLabel("2PixelPilot command box")
        p.setFrameOrigin(CommandBox.floatingOrigin(size: p.frame.size, visibleFrame: screen.visibleFrame))
        stopPanelWatch()
        let center = NotificationCenter.default
        panelWatch = [
            center.addObserver(forName: NSWindow.didResizeNotification, object: p, queue: .main) { [weak p] _ in
                MainActor.assumeIsolated {
                    guard let p else { return }
                    let inside = CommandBox.clamped(p.frame, to: (p.screen ?? screen).visibleFrame)
                    if inside != p.frame { p.setFrame(inside, display: true) }
                }
            },
            center.addObserver(forName: NSWindow.willCloseNotification, object: p, queue: .main) { [weak self] note in
                MainActor.assumeIsolated {
                    // Only this window's close: a replaced window's close must not drop the new one's watch.
                    guard let self, (note.object as? NSWindow) === self.commandPanel else { return }
                    self.stopPanelWatch()
                }
            },
        ]
        commandPanel = p
        p.makeKeyAndOrderFront(nil)
    }

    func stopPanelWatch() {
        panelWatch.forEach(NotificationCenter.default.removeObserver)
        panelWatch = []
    }

    /// Talk (hold), open the command box, and the optional extra stop
    /// shortcut, from Settings. Esc twice is separate (the input tap) and always on.
    func registerShortcuts() {
        hotkey = nil
        stopHotkey = nil
        openHotkey = nil
        var taken: [String] = []
        let talk = state.companion.talk
        refreshIndicator()  // the tooltip names the chosen talk shortcut
        let h = Hotkey(id: 1, keyCode: UInt32(talk.keyCode), modifiers: talk.carbonModifiers,
                       down: { [weak self] in self?.state.startListening() },
                       up: { [weak self] in self?.state.stopListening() })
        if h.registered { hotkey = h } else { taken.append(talk.display) }
        if let stop = state.companion.stop {
            let s = Hotkey(id: 2, keyCode: UInt32(stop.keyCode), modifiers: stop.carbonModifiers,
                           down: { [weak self] in self?.state.stop() }, up: {})
            if s.registered { stopHotkey = s } else { taken.append(stop.display) }
        }
        // The open shortcut: refused when it is the talk or stop shortcut, or
        // one macOS holds itself; said so in Settings and onboarding.
        let c = state.companion
        var openProblem = CommandBox.openShortcutProblem(open: c.open, talk: c.talk, stop: c.stop,
                                                         systemHeld: c.open.map(systemHolds) ?? false)
        if let open = c.open, openProblem == nil {
            let o = Hotkey(id: 3, keyCode: UInt32(open.keyCode), modifiers: open.carbonModifiers,
                           down: { [weak self] in self?.openCommandBox() }, up: {})
            if o.registered {
                openHotkey = o
            } else {
                openProblem = CommandBox.openShortcutProblem(open: open, talk: c.talk, stop: c.stop,
                                                             systemHeld: false, registered: false)
            }
        }
        state.openShortcutNote = openProblem
        let held = systemHolds(talk)
        state.shortcutNote = !taken.isEmpty
            ? "\(taken.joined(separator: " and ")) is already used by another app. Pick another shortcut."
            : (held ? SystemShortcuts.note(talk) : nil)
    }

    func applicationWillTerminate(_ n: Notification) {
        state.session?.close()
        state.cancelChatGPTSignIn?()  // a `codex login` still waiting stops with the app
        state.brain.stop()  // only stops a brain this app started
        SecureFieldMask.restoreManualAccessibility()  // Electron apps and browsers go back as they were
    }

    /// "Screen → OpenAI" next to the icon while frames stream, with the full
    /// sentence as tooltip and accessibility label; the bare icon otherwise.
    func refreshIndicator() {
        guard let item = statusItem, let b = item.button else { return }
        let activity = state.menuBarActivity
        b.image = StatusIcon.image(running: activity.isActive)
        let label = activity.displayLabel
        let word = label == .idle ? "" : ", \(label.word)"
        if state.status == .connected {
            item.length = NSStatusItem.variableLength
            b.imagePosition = .imageLeading
            b.title = " " + state.menuBarTitle
            b.toolTip = "\(state.sendingText). Hold \(state.companion.talk.display) to talk."
            b.setAccessibilityLabel("2PixelPilot\(word). \(state.sendingText)")
        } else {
            item.length = NSStatusItem.squareLength
            b.title = ""
            b.imagePosition = .imageOnly
            b.toolTip = "2PixelPilot: hold \(state.companion.talk.display) to talk. Not sending anything."
            b.setAccessibilityLabel("2PixelPilot\(word)")
        }
    }

    @objc func togglePopover() {
        guard let b = statusItem?.button else { return }
        if let e = NSApp.currentEvent, e.type == .rightMouseUp || e.modifierFlags.contains(.control) {
            popover.performClose(nil)
            statusMenu().popUp(positioning: nil, at: NSPoint(x: 0, y: b.bounds.height + 4), in: b)
            return
        }
        if popover.isShown {
            popover.performClose(nil)
        } else if commandBar.isVisible {
            commandBar.close()
        } else if let p = commandPanel, p.isVisible {
            p.close()
        } else {
            showCommandBox()
        }
    }

    /// Right-click (or Control-click) on the menu-bar icon.
    func statusMenu() -> NSMenu {
        let m = NSMenu()
        m.autoenablesItems = false
        if let u = updates {
            let check = NSMenuItem(title: u.menuTitle, action: #selector(UpdateController.menuAction), keyEquivalent: "")
            check.target = u
            check.isEnabled = u.menuEnabled
            m.addItem(check)
            if let old = u.installer.rollbackVersion {
                let back = NSMenuItem(title: "Go back to 2PixelPilot \(old)…", action: #selector(UpdateController.rollbackAction),
                                      keyEquivalent: "")
                back.target = u
                m.addItem(back)
            }
            m.addItem(.separator())
        }
        if state.lastAnswer != nil {
            let show = NSMenuItem(title: "Show Last Answer", action: #selector(showLastAnswer), keyEquivalent: "")
            show.isEnabled = state.drawingOn
            let copy = NSMenuItem(title: "Copy Last Answer", action: #selector(copyLastAnswer), keyEquivalent: "")
            for item in [show, copy] {
                item.target = self
                m.addItem(item)
            }
            m.addItem(.separator())
        }
        let settings = NSMenuItem(title: "Settings…", action: #selector(openSettingsWindow), keyEquivalent: ",")
        settings.target = self
        m.addItem(settings)
        m.addItem(withTitle: "Quit \(AppIdentity.current.name)", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        return m
    }

    @objc func openSettingsWindow() { show("settings") }
    @objc func openHistoryWindow() { show("history") }
    @objc func showLastAnswer() { state.showLastAnswer() }
    @objc func copyLastAnswer() { state.copyLastAnswer() }
    @objc func openCommandBoxAction() { openCommandBox() }
    @objc func stopAction() { state.stop() }

    /// The app menu's update item follows the update phase (title, progress, enabled).
    func refreshUpdateItem() {
        guard let u = updates else { return }
        updateItem.title = u.menuTitle
        updateItem.isEnabled = u.menuEnabled
    }

    /// `front`: take the keyboard too. Background opens nothing that way: the
    /// user is typing elsewhere, so the window only comes up.
    func show(_ name: String, front: Bool = true) {
        popover.performClose(nil)
        func bringUp(_ w: NSWindow) {
            guard front else { return w.orderFrontRegardless() }
            w.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
        }
        if let w = windows[name] { return bringUp(w) }
        let w = AppWindows.make(name, state: state) { [weak self] in
            self?.windows[name]?.close()
            if name != "disclosure" { self?.state.connect() }  // accepting connects by itself
        }
        w.isReleasedWhenClosed = false
        w.center()
        windows[name] = w
        bringUp(w)
    }
}

/// The agent can bring Settings up (`open "2PixelPilot"`), and the switch for
/// its own confirmations is in there: what it posts never works this window.
final class SettingsWindow: NSWindow {
    override func sendEvent(_ event: NSEvent) {
        if InjectedInput.isOurInput(event) { return }
        super.sendEvent(event)
    }
}

enum AppWindows {
    static func make(_ name: String, state: AppState, onboardingDone: @escaping () -> Void = {}) -> NSWindow {
        if name == "settings" { return settings(SettingsView(state: state)) }
        let view: AnyView
        var style: NSWindow.StyleMask = [.titled, .closable, .miniaturizable]
        var title = "2PixelPilot"
        switch name {
        case "onboarding":
            // A first run picks up where it left off (a relaunch for Screen
            // Recording); Run onboarding again starts from the agent page.
            let flow = state.onboarded ? OnboardingFlow()
                : OnboardingFlow.resume(saved: state.onboardingResumeStep,
                                        .init(consentCovered: state.disclosureAccepted,
                                              permissionsGranted: PermissionsModel.allGranted))
            view = AnyView(OnboardingView(state: state, flow: flow, finish: onboardingDone))
            style.insert(.fullSizeContentView)
        case "history":
            view = AnyView(HistoryView(state: state))
            title = "History"
            style.insert(.fullSizeContentView)
        case "disclosure":
            view = AnyView(DisclosureView(state: state, done: onboardingDone))
            title = "What 2PixelPilot sends"
        default:
            view = AnyView(PopoverView(state: state).background(.regularMaterial))
        }
        let host = NSHostingController(rootView: view)
        let w = NSWindow(contentViewController: host)
        w.styleMask = style
        w.title = title
        if name == "onboarding" {
            w.titlebarAppearsTransparent = true
            w.titleVisibility = .hidden
            addToolbar(w)
        }
        if name == "history" {
            // Quiet chrome like the mock: no visible title, content runs under the bar.
            w.titleVisibility = .hidden
            w.titlebarAppearsTransparent = true
            addToolbar(w)
        }
        return w
    }

    /// The Settings window, as System Settings: the sidebar runs the full
    /// height under the window buttons, the page's name and Back sit in the
    /// title bar (they come from the view), and only the height can be dragged.
    static func settings(_ view: SettingsView) -> NSWindow {
        // A hosting view, not a controller: a window takes its title from
        // its content controller, which would hide the page's name.
        let host = NSHostingView(rootView: view)
        host.sceneBridgingOptions = [.title, .toolbars]
        host.sizingOptions = []  // the window keeps its size, not the page shown
        let size = NSSize(width: SettingsView.width, height: SettingsView.height)
        let w = SettingsWindow(contentRect: NSRect(origin: .zero, size: size),
                               styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                               backing: .buffered, defer: false)
        w.title = "Settings"
        w.toolbarStyle = .unified
        w.contentView = host
        w.contentMinSize = NSSize(width: SettingsView.width, height: SettingsView.minHeight)
        w.contentMaxSize = NSSize(width: SettingsView.width, height: 10_000)
        return w
    }

    /// An empty unified toolbar: it sets the window buttons in from the
    /// corner, onto the floating glass sidebar, as in System Settings.
    static func addToolbar(_ w: NSWindow) {
        w.toolbar = NSToolbar(identifier: "\(w.title).toolbar")
        w.toolbarStyle = .unified
    }
}

/// Menu-bar icon: the two pointers. During a task or while the microphone is
/// open, an orange dot takes the second pointer's place.
enum StatusIcon {
    static func image(running: Bool) -> NSImage {
        let img = NSImage(size: NSSize(width: 18, height: 18), flipped: true) { r in
            let mark = Formation.small(in: r)
            // Not a template while the dot is orange, so the pointer picks the
            // menu bar's own text colour instead: dark on light, light on dark.
            (running ? NSColor.labelColor : .black).setFill()
            NSBezierPath(cgPath: mark.front.cgPath).fill()
            if running {
                NSColor.systemOrange.setFill()
                NSBezierPath(ovalIn: NSRect(x: 11, y: 11, width: 5.5, height: 5.5)).fill()
            } else {
                NSColor.black.withAlphaComponent(0.5).setFill()
                NSBezierPath(cgPath: mark.back.cgPath).fill()
            }
            return true
        }
        img.isTemplate = !running
        return img
    }
}

/// Global hotkey with press and release (push to talk), via Carbon.
final class Hotkey {
    var ref: EventHotKeyRef?
    var handler: EventHandlerRef?
    let id: UInt32
    let down: () -> Void
    let up: () -> Void
    /// False when another app already registered the same shortcut.
    private(set) var registered = false

    init(id: UInt32, keyCode: UInt32, modifiers: UInt32, down: @escaping () -> Void, up: @escaping () -> Void) {
        self.id = id
        self.down = down
        self.up = up
        var types = [EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed)),
                     EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyReleased))]
        let me = Unmanaged.passUnretained(self).toOpaque()
        InstallEventHandler(GetApplicationEventTarget(), { _, event, data in
            guard let data, let event else { return OSStatus(eventNotHandledErr) }
            let hk = Unmanaged<Hotkey>.fromOpaque(data).takeUnretainedValue()
            var hid = EventHotKeyID()
            GetEventParameter(event, EventParamName(kEventParamDirectObject), EventParamType(typeEventHotKeyID), nil,
                              MemoryLayout<EventHotKeyID>.size, nil, &hid)
            // Each shortcut has its own handler: pass the others' events on.
            guard hid.id == hk.id else { return OSStatus(eventNotHandledErr) }
            if GetEventKind(event) == UInt32(kEventHotKeyPressed) { hk.down() } else { hk.up() }
            return noErr
        }, 2, &types, me, &handler)
        let status = RegisterEventHotKey(keyCode, modifiers, EventHotKeyID(signature: OSType(0x4646_4C4C), id: id),
                                         GetApplicationEventTarget(), 0, &ref)
        registered = status == noErr
    }

    deinit {
        if let ref { UnregisterEventHotKey(ref) }
        if let handler { RemoveEventHandler(handler) }
    }
}

// MARK: - Entry

let argv = CommandLine.arguments
let app = NSApplication.shared
if let i = argv.firstIndex(of: "--render-onboarding"), i + 1 < argv.count {
    exit(MainActor.assumeIsolated { OnboardingRender.run(to: argv[i + 1]) } ? 0 : 1)
} else if let i = argv.firstIndex(of: "--render-app"), i + 1 < argv.count {
    exit(MainActor.assumeIsolated { AppRender.run(to: argv[i + 1]) } ? 0 : 1)
} else if let i = argv.firstIndex(of: "--shot"), i + 1 < argv.count {
    Shots.run(name: argv[i + 1], argv: argv)
} else if let i = argv.firstIndex(of: "--self-test"), i + 1 < argv.count {
    SelfTest.run(outDir: argv[i + 1])
} else if let i = argv.firstIndex(of: "--save-key"), i + 1 < argv.count {
    // `--save-key GEMINI_API_KEY < key`: the same as pasting it in Settings.
    // macOS lets the app build that saved a key read it back without a
    // password prompt, so an installer saves it through the app. Read from
    // stdin only: arguments show in `ps`.
    let key = (readLine(strippingNewline: true) ?? "").trimmingCharacters(in: .whitespaces)
    let ok = BrainLaunch.keyAccounts.contains(argv[i + 1]) && !key.isEmpty && KeychainStore.save(key, account: argv[i + 1])
    print(ok ? "saved" : "not saved")
    exit(ok ? 0 : 1)
} else if let i = argv.firstIndex(of: "--ax-at"), i + 1 < argv.count {
    exit(AXProbe.run(to: argv[i + 1], argv: Array(argv[(i + 2)...])) ? 0 : 1)
} else {
    let delegate = AppDelegate()
    app.delegate = delegate
    app.setActivationPolicy(.regular)  // Dock, Cmd+Tab and Force Quit
    withExtendedLifetime(delegate) { app.run() }
}
