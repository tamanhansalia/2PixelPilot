import AppKit
import PixelPilotClient
import PixelPilotCore
import SwiftUI

/// The two permissions switched on in a System Settings list.
enum PermissionKind: CaseIterable, Equatable {
    case control, screen

    init?(pane: String) {
        guard let k = Self.allCases.first(where: { $0.pane == pane }) else { return nil }
        self = k
    }
    var pane: String { self == .control ? "Privacy_Accessibility" : "Privacy_ScreenCapture" }
    var title: String { self == .control ? ControlPermission.name() : "Screen Recording" }
    var steps: [String] { self == .control ? ControlPermission.steps() : ControlPermission.screenSteps() }
    func granted(_ p: InputReadiness.Permissions) -> Bool { self == .control ? p.accessibility : p.screenRecordingWorks }
    static func missing(_ p: InputReadiness.Permissions) -> [PermissionKind] { allCases.filter { !$0.granted(p) } }
}

/// The small window beside System Settings while a permission is off: what to
/// click there, and whether macOS allows it yet. Before macOS 27.3 it also has
/// this app's icon to drag into the list.
final class PermissionHelper: ObservableObject {
    static let shared = PermissionHelper()
    @Published private(set) var kind = PermissionKind.control
    @Published private(set) var granted = false
    @Published private(set) var next: PermissionKind?
    private var panel: NSPanel?
    private var timer: Timer?
    private var placeTries = 0

    let place: AppPlace

    init(_ kind: PermissionKind = .control, place: AppPlace = PermissionHelper.currentPlace()) {
        self.kind = kind
        self.place = place
    }

    static func currentPlace() -> AppPlace {
        let found = Bundle.main.bundleIdentifier.map { NSWorkspace.shared.urlsForApplications(withBundleIdentifier: $0) } ?? []
        return AppPlace(path: Bundle.main.bundleURL.path, found: found.map(\.path))
    }

    /// After Quit & Reopen in the middle of setup: the next permission still off.
    func resume() {
        guard PermissionSetup.inProgress(.standard) else { return }
        guard let k = PermissionKind.missing(PermissionsModel.current).first else { return PermissionSetup.end(.standard) }
        show(k)
    }

    func show(_ k: PermissionKind) {
        kind = k
        refresh()
        guard !granted else { return close() }
        PermissionSetup.begin(.standard)
        if panel == nil { panel = makePanel() }
        placeTries = 8  // System Settings may take some seconds to open
        placePanel()
        panel?.orderFrontRegardless()
        timer?.invalidate()
        let t = Timer(timeInterval: 1, repeats: true) { [weak self] _ in self?.tick() }
        RunLoop.main.add(t, forMode: .common)
        timer = t
    }

    func close() {
        timer?.invalidate()
        timer = nil
        panel?.orderOut(nil)
    }

    private func refresh() {
        let missing = PermissionKind.missing(PermissionsModel.current)
        granted = !missing.contains(kind)
        next = missing.first { $0 != kind }
    }

    private func tick() {
        guard panel?.isVisible == true else {  // closed by the user
            PermissionSetup.end(.standard)
            return close()
        }
        let before = granted
        refresh()
        if granted, !before, next == nil {
            PermissionSetup.end(.standard)
            DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in
                if self?.granted == true { self?.close() }
            }
        }
        if placeTries > 0 { placePanel() }
    }

    private func makePanel() -> NSPanel {
        let host = NSHostingController(rootView: PermissionHelperView(helper: self))
        host.sizingOptions = [.preferredContentSize]
        let p = NSPanel(contentViewController: host)
        p.styleMask = [.titled, .closable, .nonactivatingPanel]
        p.title = "Allow \(AppIdentity.current.name)"
        p.level = .floating
        p.hidesOnDeactivate = false
        p.isReleasedWhenClosed = false
        p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        return p
    }

    private func placePanel() {
        guard let panel, let main = NSScreen.screens.first else { return }
        panel.layoutIfNeeded()  // its size for this permission, not the last one
        let settings = Self.settingsWindow().map { r in
            CGRect(x: r.minX, y: main.frame.maxY - r.maxY, width: r.width, height: r.height)  // Quartz to AppKit
        }
        if settings != nil { placeTries = 0 } else { placeTries -= 1 }  // placed once; the user may move it
        let screen = settings.flatMap { s in NSScreen.screens.first { $0.frame.intersects(s) } } ?? NSScreen.main ?? main
        panel.setFrameOrigin(Self.origin(size: panel.frame.size, beside: settings, visible: screen.visibleFrame))
    }

    /// System Settings' window (Quartz points); owner and bounds need no permission.
    static func settingsWindow() -> CGRect? {
        let pids = Set(NSRunningApplication.runningApplications(withBundleIdentifier: "com.apple.systempreferences").map(\.processIdentifier))
        guard !pids.isEmpty, let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly], kCGNullWindowID) as? [[String: Any]] else { return nil }
        for w in list where w[kCGWindowLayer as String] as? Int == 0 {
            guard let pid = w[kCGWindowOwnerPID as String] as? pid_t, pids.contains(pid),
                  let b = w[kCGWindowBounds as String] as? NSDictionary, let r = CGRect(dictionaryRepresentation: b),
                  r.width > 300, r.height > 200 else { continue }
            return r
        }
        return nil
    }

    /// Right of the Settings window, else left of it, else the bottom right corner; always on screen.
    static func origin(size: CGSize, beside w: CGRect?, visible v: CGRect, gap: CGFloat = 12) -> CGPoint {
        var p = CGPoint(x: v.maxX - size.width - gap, y: v.minY + gap)
        if let w {
            if w.maxX + gap + size.width <= v.maxX {
                p = CGPoint(x: w.maxX + gap, y: w.midY - size.height / 2)
            } else if w.minX - gap - size.width >= v.minX {
                p = CGPoint(x: w.minX - gap - size.width, y: w.midY - size.height / 2)
            }
        }
        return CGPoint(x: min(max(p.x, v.minX), v.maxX - size.width), y: min(max(p.y, v.minY), v.maxY - size.height))
    }
}

struct PermissionHelperView: View {
    @ObservedObject var helper: PermissionHelper
    private var name: String { AppIdentity.current.name }

    var body: some View {
        VStack(spacing: 10) {
            Text(helper.kind.title).font(T.title).foregroundStyle(P.ink).multilineTextAlignment(.center)
            if helper.granted {
                Label("Allowed", systemImage: "checkmark.circle.fill").font(T.headline).foregroundStyle(P.landed)
                if let next = helper.next {
                    Button("Next: \(next.title)") { PermissionsModel.open(next.pane) }.buttonStyle(.borderedProminent)
                }
            } else {
                if ControlPermission.listsTakeDrops() { dragIn } else { clickThrough }
                HStack(spacing: 14) {
                    Button("Open Settings") { PermissionsModel.open(helper.kind.pane) }.buttonStyle(.borderless).foregroundStyle(P.accentText)
                    Button("Show in Finder") { NSWorkspace.shared.activateFileViewerSelecting([Bundle.main.bundleURL]) }
                        .buttonStyle(.borderless).foregroundStyle(P.accentText)
                    if helper.kind == .screen {
                        Button("Quit & Reopen") { Relaunch.now() }.buttonStyle(.borderless).foregroundStyle(P.accentText)
                    }
                }
                .fixedSize()
            }
        }
        .padding(16)
        .frame(width: 320)
        .background(P.surface)
    }

    /// Before macOS 27.3: the list takes the app itself.
    @ViewBuilder private var dragIn: some View {
        ForEach(helper.kind.steps, id: \.self) { s in
            Text(s).font(T.body).foregroundStyle(P.ink2).multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
        }
        AppIconDrag(url: Bundle.main.bundleURL, name: name).frame(width: 84, height: 84)
        Text(name).font(T.headline).foregroundStyle(P.ink)
        Text("Already in the list? Just turn it on.").font(T.caption).foregroundStyle(P.ink2)
        if helper.kind == .screen {
            Text("macOS applies this one after \(name) reopens.").font(T.caption).foregroundStyle(P.ink2)
        }
    }

    /// From macOS 27.3: the list refuses drops. The app has asked, so it is in
    /// the list or under + already; only a copy outside Applications still has
    /// an icon to drag, into the file window behind +.
    @ViewBuilder private var clickThrough: some View {
        if helper.place != .hidden {
            VStack(alignment: .leading, spacing: 7) {
                ForEach(Array(helper.kind.steps.enumerated()), id: \.offset) { i, s in
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        Text("\(i + 1)").font(T.headline).foregroundStyle(P.accentText).frame(width: 12)
                        Text(s).font(T.body).foregroundStyle(P.ink).fixedSize(horizontal: false, vertical: true)
                    }
                    .accessibilityElement(children: .combine)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        HStack(spacing: 10) {
            if helper.place == .elsewhere {
                AppIconDrag(url: Bundle.main.bundleURL, name: name).frame(width: 44, height: 44)
            } else {
                Image(nsImage: NSWorkspace.shared.icon(forFile: Bundle.main.bundlePath)).resizable()
                    .frame(width: 32, height: 32).accessibilityHidden(true)
            }
            Text(ControlPermission.notListed(place: helper.place, menu: helper.kind == .control))
                .font(T.caption).foregroundStyle(P.ink2).fixedSize(horizontal: false, vertical: true)
        }
        .padding(8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: Theme.Radius.field).fill(P.surfaceSunken))
        if helper.place != .hidden {
            HStack(spacing: 6) {
                ProgressView().controlSize(.small)
                Text("Waiting for you to turn it on…").font(T.caption).foregroundStyle(P.ink2)
            }
            .accessibilityElement(children: .combine)
        }
    }
}

/// The app's icon as a draggable file: System Settings takes the app itself.
struct AppIconDrag: NSViewRepresentable {
    let url: URL
    let name: String
    func makeNSView(context: Context) -> AppIconDragView { AppIconDragView(url: url, name: name) }
    func updateNSView(_ v: AppIconDragView, context: Context) {}
}

final class AppIconDragView: NSView, NSDraggingSource {
    let url: URL
    private let icon: NSImage
    private var dragging = false

    init(url: URL, name: String) {
        self.url = url
        icon = NSWorkspace.shared.icon(forFile: url.path)
        super.init(frame: NSRect(x: 0, y: 0, width: 84, height: 84))
        setAccessibilityElement(true)
        setAccessibilityRole(.image)
        setAccessibilityLabel("\(name) icon, drag into System Settings")
        toolTip = "Drag into System Settings"
    }
    required init?(coder: NSCoder) { nil }

    override var mouseDownCanMoveWindow: Bool { false }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    override func draw(_ dirtyRect: NSRect) { icon.draw(in: bounds) }
    override func resetCursorRects() { addCursorRect(bounds, cursor: .openHand) }
    override func mouseDown(with event: NSEvent) {}  // a drag starts once the pointer moves
    override func mouseDragged(with event: NSEvent) {
        guard !dragging else { return }
        dragging = true
        let item = NSDraggingItem(pasteboardWriter: url as NSURL)
        item.setDraggingFrame(bounds, contents: icon)
        beginDraggingSession(with: [item], event: event, source: self)
    }
    func draggingSession(_ s: NSDraggingSession, sourceOperationMaskFor c: NSDraggingContext) -> NSDragOperation {
        [.copy, .link, .generic]  // never .move: the app stays where it is
    }
    func draggingSession(_ s: NSDraggingSession, endedAt p: NSPoint, operation: NSDragOperation) { dragging = false }
}

enum Relaunch {
    /// Open the app again once this process has exited, so the new one never
    /// meets this one's brain or shortcuts, then quit.
    static func now(_ appURL: URL = Bundle.main.bundleURL) {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/sh")
        p.arguments = ["-c", "while kill -0 \"$1\" 2>/dev/null; do sleep 0.2; done; /usr/bin/open \"$2\" --args \"$3\"", "sh",
                       String(ProcessInfo.processInfo.processIdentifier), appURL.path, LaunchReason.relaunched]
        try? p.run()
        NSApp.terminate(nil)
    }
}
