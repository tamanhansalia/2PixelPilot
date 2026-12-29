import AppKit
import Combine
import PixelPilotClient
import PixelPilotCore
import SwiftUI

/// The command pill's window: no title bar and no frame of its own (the pill
/// draws its surface). Its buttons work while another app is in front and
/// leave that app in front; only the field takes the keyboard, and then
/// 2PixelPilot becomes the active app, so the keyboard can be handed back.
final class CommandBarPanel: NSPanel {
    var onCancel: () -> Void = {}
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
    override func cancelOperation(_ sender: Any?) { onCancel() }
    override func becomeKey() {
        super.becomeKey()
        if !NSApp.isActive { NSApp.activate(ignoringOtherApps: true) }
    }

    /// Do not let AppKit clamp the panel while it rises out of or returns to the
    /// Dock; `CommandBox.barFrame` already clamps the resting position.
    override func constrainFrameRect(_ frameRect: NSRect, to screen: NSScreen?) -> NSRect { frameRect }

    /// The pill stays up while 2PixelPilot works: what it posts itself never
    /// presses Close or Stop, or types into the field.
    override func sendEvent(_ event: NSEvent) {
        if InjectedInput.isOurInput(event) { return }
        super.sendEvent(event)
    }
}

/// Shows the command pill (CommandBar.swift) at the top centre of the screen
/// the pointer is on, a little under the menu bar, and keeps it there as it
/// grows and shrinks. Dragged by its mark, it stays where it was put.
///
/// The pill and Hands-free go together: a click on the Dock icon rises the pill
/// smoothly up from the Dock with the microphone on, and closing it (a second
/// click there, Close, Esc, the menu-bar icon) turns the microphone off and
/// glides the pill back, so 2PixelPilot never listens with the pill gone.
///
/// It stays while a task runs and shows the step. It must not get in the way
/// of the clicks 2PixelPilot makes in the app beneath: like the overlay's
/// status pill it takes the mouse only under the user's own pointer, and lets
/// everything through while a click is on its way (OwnWindows.yieldPill).
final class CommandBarController {
    /// `defaults write <bundle id> commandBar -bool false` brings back the
    /// popover under the menu-bar icon.
    static var enabled: Bool { AppState.store.object(forKey: "commandBar") as? Bool ?? true }

    private let state: AppState
    private let openSettings: () -> Void
    private let openHistory: () -> Void
    /// Hands the keyboard back to the app the user was in, if nothing of ours needs it.
    private let giveBack: () -> Void
    private(set) var panel: CommandBarPanel? { didSet { state.overlay.needsEveryStep = panel != nil } }
    private var dock = DockClick()
    /// The user sent the pill away, and has not asked for it since.
    private(set) var dismissed = false
    let stage = PillStage()
    private var closing = false
    private var animating = false
    /// Whether the currently open pill rose from the Dock (so Close returns it there).
    private var openedFromDock = false
    /// Opened by the user while a task runs: they may be typing in it.
    private var keptOpen = false
    private var wasBusy = false
    /// Where the user dragged it: the top centre of its window, in screen coordinates.
    private var anchor: CGPoint?
    /// The pill is being placed by this code, not dragged.
    private var placing = false
    private var watch: [NSObjectProtocol] = []
    private var activity: AnyCancellable?
    private var animator: PillAnimator?
    private var currentPose: PillPose?
    /// Where the pointer was at the click that opened it from the Dock: the
    /// way back, when macOS does not say where the icon is.
    private var dockClick: CGPoint?
    /// Where 2PixelPilot's own click left the pointer, until the user moves it.
    private var parked: CGPoint?
    /// Steps of an opening or closing that a newer one replaced do nothing.
    private var motion = 0
    /// Tests: whether it moves, and how its window is put on screen.
    var moves: () -> Bool = { !Theme.Motion.reduce }
    var inView: (CommandBarPanel) -> Bool = { $0.isVisible && $0.isOnActiveSpace }
    var clock: () -> Double = { ProcessInfo.processInfo.systemUptime }
    var order: (CommandBarPanel, _ takingKeyboard: Bool) -> Void = { p, takingKeyboard in
        if takingKeyboard {
            NSApp.activate(ignoringOtherApps: true)
            p.makeKeyAndOrderFront(nil)
        } else {
            p.orderFrontRegardless()
        }
    }

    init(state: AppState, openSettings: @escaping () -> Void, openHistory: @escaping () -> Void,
         giveBack: @escaping () -> Void = {}) {
        self.state = state
        self.openSettings = openSettings
        self.openHistory = openHistory
        self.giveBack = giveBack
        activity = state.$label.removeDuplicates().sink { [weak self] _ in
            // Published emits before the property is set.
            DispatchQueue.main.async { self?.follow() }
        }
        state.overlay.onStep = { [weak self] in self?.yield(to: $0) }
    }

    var isVisible: Bool { panel?.isVisible ?? false && !closing }

    /// A task is thinking, acting, asking or paused.
    static func busy(_ label: BuddyState) -> Bool {
        label == .thinking || label == .working || label == .waiting || label == .paused
    }

    // MARK: - Opening

    /// A click on the Dock icon: the pill comes up listening, and the next
    /// click closes it, which stops the listening too (`DockClick`).
    func dockClicked() {
        look()
        switch dock.answer(now: clock()) {
        case .open: openFromDock()
        case .nothing: break
        case .close:
            close()
            // The click can bring 2PixelPilot to the front after the pill has gone.
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.6) { [weak self] in
                if let self, self.panel == nil { self.giveBack() }
            }
        }
    }

    private func look() { dock.see(!closing && panel.map(inView) ?? false, now: clock()) }

    /// Opened to type in: the shortcut, the menus, the menu-bar icon.
    /// `takingKeyboard` false is for pictures (`--shot bar`): nothing of the user's loses the keyboard.
    func show(takingKeyboard: Bool = true) {
        present(takingKeyboard: takingKeyboard, fromDock: false)
    }

    /// A click on the Dock icon, or the app opened by the user: the command pill
    /// itself rises smoothly out of the Dock, listening. `listen` false only shows it.
    func openFromDock(listen: Bool = true) {
        if panel == nil || closing { dockClick = NSEvent.mouseLocation }
        if listen { startHandsFree() }
        // Listening, or asking first what may be sent: the keyboard is not the pill's.
        present(takingKeyboard: !state.live && !state.wantsLive, fromDock: true)
    }

    /// Hands-free where it is offered (the ChatGPT plan in Drive mode). Cloud
    /// Live, which sends the voice away, only for a click on the Dock icon by
    /// someone who picked it under Speak replies, never by opening the app.
    func startHandsFree() {
        if state.talksLive {
            state.talkLive()
        } else {
            guard state.offersHandsFree else { return }
            if !state.live { state.setLive(true) }
        }
        guard state.live else { return }
        // What is said is for the app the user was in. The click in the Dock
        // brought 2PixelPilot to the front, sometimes only after this.
        for wait in [0.05, 0.6] {
            DispatchQueue.main.asyncAfter(deadline: .now() + wait) { [weak self] in
                guard let self, self.state.live, self.state.draft.isEmpty else { return }
                self.giveBack()
            }
        }
    }

    private func present(takingKeyboard: Bool, fromDock: Bool) {
        keptOpen = Self.busy(state.label)
        dismissed = false
        if let p = panel {
            if closing {
                // Re-opened while dismissing: reverse smoothly back to rest.
                if moves(), let screen = p.screen ?? screen() {
                    openedFromDock = openedFromDock || fromDock
                    let restFrame = frame(size: p.frame.size, on: screen)
                    let restCenter = Self.pillCenter(restFrame)
                    let start = currentPose ?? PillPose(center: Self.pillCenter(p.frame), width: stage.width,
                                                        scale: stage.scale, alpha: p.alphaValue, content: stage.content)
                    let end = PillPose(center: restCenter, width: PopoverView.barWidth, scale: 1, alpha: 1, content: 1)
                    let trajectory = PillTrajectory(kind: openedFromDock ? .dockOpen : .barOpen,
                                                    start: start, end: end,
                                                    duration: openedFromDock ? PillTiming.dockOpen * 0.75 : PillTiming.barOpen)
                    closing = false
                    order(p, takingKeyboard)
                    runOpen(p, on: screen, trajectory: trajectory, elevated: openedFromDock)
                    return
                }
                rest()
                if let screen = p.screen ?? screen() { place(p, on: screen) }
            }
            order(p, takingKeyboard)
            return
        }
        guard let screen = screen() else { return }
        openedFromDock = fromDock
        let shouldAnimate = moves() && (fromDock || takingKeyboard)  // `--shot bar` shows it at rest
        if !shouldAnimate {
            rest()
            let p = makePanel()
            panel = p
            place(p, on: screen)
            follow(p)
            order(p, takingKeyboard)
            yield(to: Displays.pointer)
            return
        }

        // Compute the resting frame of the single row first and initialize the
        // stage to frame 0 before ordering the panel, so it never flashes at rest.
        let m = PopoverView.barMargin
        let rowSize = CGSize(width: PopoverView.barWidth + m.leading + m.trailing,
                             height: PopoverView.barRow + m.top + m.bottom)
        let restFrame = frame(size: rowSize, on: screen)
        let restCenter = Self.pillCenter(restFrame)
        let trajectory: PillTrajectory
        if fromDock {
            let icon = DockIcon.center(on: screen, pointer: dockClick)
            DockIcon.log.debug("dockOpen icon=\(icon.x, privacy: .public),\(icon.y, privacy: .public) rest=\(restCenter.x, privacy: .public),\(restCenter.y, privacy: .public)")
            trajectory = .dockOpen(from: icon, to: restCenter)
        } else {
            trajectory = .barOpen(at: restCenter)
        }

        motion += 1
        animator?.cancel()
        animator = nil
        closing = false
        animating = true
        stage.apply(trajectory.start, cards: false)

        let p = makePanel()
        panel = p
        apply(trajectory.start, to: p, elevated: fromDock)
        p.contentView?.layoutSubtreeIfNeeded()
        follow(p)
        order(p, takingKeyboard)
        CATransaction.flush()
        yield(to: Displays.pointer)
        runOpen(p, on: screen, trajectory: trajectory, elevated: fromDock)
    }

    private func makePanel() -> CommandBarPanel {
        let view = PopoverView(state: state, openSettings: openSettings, openHistory: openHistory,
                               asksForPermissions: true, compact: true, stage: stage, close: { [weak self] in self?.close() })
        let host = view.makeController()
        let p = CommandBarPanel(contentRect: NSRect(origin: .zero, size: host.preferredContentSize),
                                styleMask: [.borderless, .fullSizeContentView, .nonactivatingPanel], backing: .buffered, defer: false)
        p.contentViewController = host
        p.onCancel = { [weak self] in self?.close() }
        p.isOpaque = false
        p.backgroundColor = .clear
        p.hasShadow = false  // the pill draws its own, inside its margin
        p.level = .floating
        p.hidesOnDeactivate = false
        p.becomesKeyOnlyIfNeeded = true
        p.allowsToolTipsWhenApplicationIsInactive = true
        p.isReleasedWhenClosed = false
        p.collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary]
        p.setAccessibilityLabel("2PixelPilot command pill")
        return p
    }

    /// Keeps the pill's top edge where it is as it grows, and lets go of the
    /// window once it closes.
    private func follow(_ p: CommandBarPanel) {
        let center = NotificationCenter.default
        watch = [
            center.addObserver(forName: NSWindow.didResizeNotification, object: p, queue: .main) { [weak self, weak p] _ in
                MainActor.assumeIsolated {
                    guard let self, let p, !self.animating else { return }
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
                    guard let self, let p = note.object as? NSWindow, p === self.panel else { return }
                    self.animator?.cancel()
                    self.animator = nil
                    self.animating = false
                    self.closing = false
                    self.currentPose = nil
                    self.watch.forEach(NotificationCenter.default.removeObserver)
                    self.watch = []
                    self.panel = nil  // its view and the permission check end with it
                    OwnWindows.setTakingClicks([], source: OwnWindows.bar)
                    OwnWindows.set(p.windowNumber, ignoresMouseEvents: false)  // the number may go to another window of ours
                }
            },
        ]
    }

    // MARK: - Closing

    /// Closed by the user: Close, Esc, the Dock or the menu-bar icon. It stops
    /// listening at once, and a task it was doing by voice with it.
    func close() {
        guard let p = panel, !closing else { return }
        dismissed = true
        if state.live || state.wantsLive {  // Hands-free or Live, or one that waits for consent
            if Self.busy(state.label) { state.stop() }
            state.setLive(false)
        } else if state.talkPending {  // push to talk, still waiting for the connection
            state.cancelTalk()
        } else if state.listening {  // push to talk, dropped half-way
            state.stopListening()
            state.stop()
        }
        keptOpen = false
        guard p.isVisible, moves(), let screen = p.screen else {
            rest()
            p.close()
            return
        }
        closing = true
        dismiss(p, on: screen)
    }

    // MARK: - Motion

    /// The pill as it is at rest, whatever was moving.
    private func rest() {
        motion += 1
        closing = false
        animating = false
        animator?.cancel()
        animator = nil
        currentPose = nil
        stage.setRest()
        if let p = panel {
            p.level = .floating
            p.alphaValue = 1
        }
    }

    /// Visual centre of the top pill row on screen, from the frame of its window.
    static func pillCenter(_ window: CGRect) -> CGPoint {
        let m = PopoverView.barMargin
        return CGPoint(x: window.midX, y: window.maxY - m.top - PopoverView.barRow / 2)
    }

    /// Window origin (bottom-left) that places the top pill row's centre at `center`.
    static func windowOrigin(for center: CGPoint, size: CGSize) -> CGPoint {
        let m = PopoverView.barMargin
        return CGPoint(x: center.x - size.width / 2, y: center.y - (size.height - m.top - PopoverView.barRow / 2))
    }

    private func apply(_ pose: PillPose, to p: CommandBarPanel, elevated: Bool) {
        currentPose = pose
        stage.apply(pose, cards: false)
        let targetLevel: NSWindow.Level = elevated ? .statusBar : .floating
        if p.level != targetLevel { p.level = targetLevel }
        p.alphaValue = pose.alpha
        let origin = Self.windowOrigin(for: pose.center, size: p.frame.size)
        if origin != p.frame.origin {
            placing = true
            p.setFrameOrigin(origin)
            placing = false
        }
    }

    private func runOpen(_ p: CommandBarPanel, on screen: NSScreen, trajectory: PillTrajectory, elevated: Bool) {
        motion += 1
        let mine = motion
        animator?.cancel()
        animating = true
        animator = PillAnimator(
            trajectory: trajectory,
            screen: screen,
            onFrame: { [weak self, weak p] pose in
                guard let self, let p, self.motion == mine else { return }
                self.apply(pose, to: p, elevated: elevated)
            },
            onComplete: { [weak self, weak p] in
                guard let self, let p, self.motion == mine else { return }
                self.animator = nil
                self.animating = false
                self.currentPose = nil
                p.level = .floating
                p.alphaValue = 1
                self.place(p, on: screen)
                self.stage.width = PopoverView.barWidth
                self.stage.scale = 1
                self.stage.content = 1
                withAnimation(.easeOut(duration: 0.18)) { self.stage.cards = true }
                self.yield(to: Displays.pointer)
            }
        )
    }

    private func dismiss(_ p: CommandBarPanel, on screen: NSScreen) {
        motion += 1
        let mine = motion
        animator?.cancel()
        animating = true
        let start = currentPose ?? PillPose(center: Self.pillCenter(p.frame), width: stage.width,
                                            scale: stage.scale, alpha: p.alphaValue, content: stage.content)
        stage.cards = false
        let elevated = openedFromDock
        let trajectory: PillTrajectory = openedFromDock
            ? .dockClose(from: start, to: DockIcon.center(on: screen, pointer: dockClick))
            : .barClose(from: start)
        yield(to: Displays.pointer)
        animator = PillAnimator(
            trajectory: trajectory,
            screen: screen,
            onFrame: { [weak self, weak p] pose in
                guard let self, let p, self.motion == mine else { return }
                self.apply(pose, to: p, elevated: elevated)
            },
            onComplete: { [weak self, weak p] in
                guard let self, let p, self.motion == mine else { return }
                self.animator = nil
                self.animating = false
                self.closing = false
                self.currentPose = nil
                p.close()
            }
        )
    }

    // MARK: - While it is up

    /// A task began: the keyboard goes back to the user's app, which Drive
    /// types into, unless they opened the pill while it already ran.
    private func follow() {
        let busy = Self.busy(state.label)
        defer { wasBusy = busy }
        if !busy { keptOpen = false }
        if busy, !wasBusy, !keptOpen, panel != nil, !closing { giveBack() }
    }

    /// Each frame: the pill takes the mouse only while the user's pointer is on it.
    func yield(to pointer: CGPoint) {
        look()
        guard let p = panel else { return }
        guard p.isVisible else { return OwnWindows.setTakingClicks([], source: OwnWindows.bar) }  // the app is hidden
        let m = PopoverView.barMargin
        let f = CGRect(x: p.frame.minX + m.leading, y: p.frame.minY + m.bottom,
                       width: p.frame.width - m.leading - m.trailing, height: p.frame.height - m.top - m.bottom)
        let top = (NSScreen.screens.first?.frame.maxY ?? 0) - f.maxY
        let pill = CGRect(x: f.minX, y: top, width: f.width, height: f.height)  // Quartz: y from the top
        let yields = OwnWindows.pillYields || closing || animating
        parked = Self.parked(parked, pointer: pointer, clicking: OwnWindows.pillYields)
        let (ignores, takes) = Self.clicks(on: pill, pointer: parked == nil ? pointer : nil, yields: yields)
        // Not in the middle of the user's own drag (the mark, a text selection).
        if ignores != p.ignoresMouseEvents, yields || NSEvent.pressedMouseButtons == 0 { p.ignoresMouseEvents = ignores }
        // Drive counts the pill as covering what is under it until it has let go.
        OwnWindows.set(p.windowNumber, ignoresMouseEvents: true)
        OwnWindows.setTakingClicks(takes, source: OwnWindows.bar)
    }

    /// Whether the pill lets the mouse through now, and where Drive must
    /// count it as covering what is under it. `pointer` is nil while it is
    /// not the user's.
    static func clicks(on pill: CGRect, pointer: CGPoint?, yields: Bool) -> (ignores: Bool, takes: [CGRect]) {
        (yields || !(pointer.map(pill.contains) ?? false), yields ? [] : [pill])
    }

    /// The pointer stays where 2PixelPilot's click put it until the user moves it.
    static func parked(_ before: CGPoint?, pointer: CGPoint, clicking: Bool) -> CGPoint? {
        if clicking { return pointer }
        return before.flatMap { hypot(pointer.x - $0.x, pointer.y - $0.y) > 2 ? nil : $0 }
    }

    /// The keyboard goes back with the front: a panel can keep it while
    /// another app is in front, and Drive's keys would end up here.
    func dropKeyboard() {
        guard let p = panel, p.isVisible, p.isKeyWindow, !NSApp.isActive else { return }
        p.orderOut(nil)
        p.orderFrontRegardless()
    }

    /// The screen the pill was dragged to, else the one the pointer is on.
    private func screen() -> NSScreen? {
        let screens = NSScreen.screens
        if let a = anchor, let s = screens.first(where: { $0.visibleFrame.insetBy(dx: -1, dy: -1).contains(a) }) { return s }
        let pointer = CommandBox.visibleFrame(at: NSEvent.mouseLocation, screens: screens.map { ($0.frame, $0.visibleFrame) })
        return screens.first { $0.visibleFrame == pointer } ?? NSScreen.main
    }

    private func frame(size: CGSize, on screen: NSScreen) -> CGRect {
        let onScreen = anchor.map { screen.visibleFrame.insetBy(dx: -1, dy: -1).contains($0) } ?? false
        return CommandBox.barFrame(size: size, top: onScreen ? anchor?.y : nil, midX: onScreen ? anchor?.x : nil,
                                   visibleFrame: screen.visibleFrame)
    }

    private func place(_ p: NSPanel, on screen: NSScreen?) {
        guard let screen = screen ?? NSScreen.main else { return }
        let frame = frame(size: p.frame.size, on: screen)
        guard frame != p.frame else { return }
        placing = true
        p.setFrame(frame, display: true)
        placing = false
    }
}
