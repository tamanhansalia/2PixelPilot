import AVFoundation
import AppKit
import PixelPilotCore

extension AXNode: ContextNode {}
extension AXNode: PointNode {}

/// What `AXSearch.at` reads of an element, beyond the context rules: AXNode
/// in the app, a plain tree in tests.
protocol PointNode: ContextNode {
    var frame: CGRect? { get }
    var enabled: Bool { get }
    var identifier: String { get }
    func string(_ name: String) -> String?
}

/// Answers `ax.query`: the actionable elements of the target app (or, only
/// in a session without a target, the frontmost app) with their frames in
/// screenshot pixels. The brain matches spoken targets ("the search field",
/// "the second result") against these before it pays for a grounding model.
public enum AXSearch {
    private static let chromeBundles: Set<String> = [
        "com.google.Chrome", "com.google.Chrome.beta", "com.google.Chrome.dev", "com.google.Chrome.canary",
    ]

    // Chrome names the group containing just the other profiles. A page can
    // present the same labels, so require a complete native chain as well.
    private static func profileGroup(_ name: String) -> Bool {
        name.caseInsensitiveCompare("Other Chrome profiles") == .orderedSame
    }

    private static func profileRow<N: ContextNode>(_ chain: [ChainEntry<N>], at index: Int) -> Bool {
        guard index + 1 < chain.count, ["AXMenuItem", "AXButton"].contains(chain[index].role),
              !chain.contains(where: { $0.role == "AXWebArea" }) else { return false }
        let group = chain[index + 1]
        return group.role == "AXGroup" && profileGroup(group.title.isEmpty ? group.label : group.title)
    }

    /// In Chrome the toolbar button is named after the active profile ("You",
    /// "Person 1", etc.). Only the native toolbar in the focused window counts.
    /// The page can duplicate the controls and their labels, even a toolbar.
    static func profileButton<N: ContextNode>(_ toolbar: N) -> N? {
        guard toolbar.role == "AXToolbar" else { return nil }
        let children = toolbar.children
        guard let last = children.last, last.role == "AXPopUpButton",
              (last.title.isEmpty ? last.label : last.title) == "Chrome",
              let avatar = children.dropLast().last, avatar.role == "AXButton" else { return nil }
        let chain = ElementContext.chain(from: toolbar)
        guard chain.last?.role == "AXWindow", !chain.contains(where: { $0.role == "AXWebArea" }) else { return nil }
        return avatar
    }

    static func profileButton(of window: AXNode?) -> AXNode? {
        guard let window else { return nil }
        var stack = [window]
        for _ in 0..<100 {
            guard let node = stack.popLast() else { break }
            let role = node.role
            if role == "AXWebArea" || isSecure(role: role, subrole: node.subrole) { continue }
            if role == "AXToolbar", let button = profileButton(node),
               button.actions.contains(kAXShowMenuAction), button.enabled { return button }
            stack.append(contentsOf: node.children.reversed())
        }
        return nil
    }

    static let roles: Set<String> = AXNode.textRoles.union(AXNode.pressRoles).union([
        "AXStaticText", "AXCell", "AXRow", "AXImage", "AXLink", "AXDisclosureTriangle",
    ])

    /// The app AX may read. With a target set, only that target: the process
    /// instance the capture is bound to (pid plus start time) when there is
    /// one, else the target by name, bundle id or pid; nil when it is not
    /// running. Never another app then, not even the frontmost one. Only a
    /// session without a target falls back to the frontmost app.
    public static func app(target: String?, bound: ProcessIdentity? = nil) -> NSRunningApplication? {
        if let t = target {
            if let b = bound {
                guard ProcessIdentity.stillBound(b, current: ProcessIdentity.of(b.pid)) else { return nil }
                return NSRunningApplication(processIdentifier: b.pid)
            }
            return ScreenCapturer.targetProcess(t)
        }
        let own = ProcessInfo.processInfo.processIdentifier
        if let f = Apps.frontmost, f.processIdentifier != own { return f }
        return nil
    }

    /// Password fields (NSSecureTextField reports role AXTextField with
    /// subrole AXSecureTextField) are listed by role and frame only, so their
    /// names and values never leave.
    public static func isSecure(role: String, subrole: String) -> Bool {
        ElementContext.isSecure(role: role, subrole: subrole)
    }

    /// The role the brain sees. A search field is a text field with subrole
    /// AXSearchField and is reported as AXSearchField: the safety gate lets
    /// Return there search without asking, and never trusts a field's label
    /// for that ("Email address" is a form field).
    public static func reportedRole(role: String, subrole: String) -> String {
        role == "AXTextField" && subrole == "AXSearchField" ? "AXSearchField" : role
    }

    public static func elements(of a: NSRunningApplication?, mapping: Mapping?, limit: Int = 300, maxNodes: Int = 4000,
                                profilesOnly: Bool = false) -> (String?, [AXElementInfo]) {
        let (name, found) = collect(of: a, mapping: mapping, limit: limit, maxNodes: maxNodes, profilesOnly: profilesOnly)
        return (name, found.map(\.1))
    }

    /// The walk behind `elements` and the element table (`ElementReader`):
    /// each listed element with its AX handle.
    static func collect(of a: NSRunningApplication?, mapping: Mapping?, limit: Int, maxNodes: Int,
                        profilesOnly: Bool = false, focusedWindow: AXNode? = nil) -> (String?, [(AXNode, AXElementInfo)]) {
        guard let a, let m = mapping else { return (nil, []) }
        if profilesOnly && !chromeBundles.contains(a.bundleIdentifier ?? "") { return (a.localizedName, []) }
        let root = AXNode.application(pid: a.processIdentifier)
        var out: [(AXNode, AXElementInfo)] = []
        var windows = focusedWindow.map { [$0] } ?? root.allWindows
        let front = profilesOnly ? root.node(kAXFocusedWindowAttribute) ?? root.node(kAXMainWindowAttribute) : nil
        let profile = profileButton(of: front)
        if let front, let i = windows.firstIndex(where: { CFEqual($0.element, front.element) }) {
            windows.append(windows.remove(at: i))  // the stack pops the focused browser window first
        }
        // Open menus, popovers, sheets and dialogs are walked first, so the
        // node and element caps never cut them for controls behind them.
        // Only this app's tree: the same root, the same secure-field rule.
        let transient = transientRoots(root, windows: windows, focusedWindow: focusedWindow)
        // Each node with the nearest named ancestor and the dialog text it
        // inherits (ElementContext), for the brain's safety gate, and the
        // open container it sits in (`layer`).
        // The last field is true only for an open container's own entry.
        var stack: [(AXNode, String, String, String?, Bool)] = windows.map { ($0, "", "", nil, false) }
        // An open container starts with the dialog text of the dialog it sits
        // in (a popover in a "Delete account?" dialog window), as it would
        // have had walked from its window: the gate reads it.
        stack += transient.reversed().map { ($0.node, "", ElementContext.inheritedDialogText($0.node), $0.layer, true) }
        var seen = 0
        while let (n, ancestor, dialog, inherited, isRoot) = stack.popLast(), seen < maxNodes, out.count < limit {
            seen += 1
            // An open container is walked once, from its own entry: not again
            // from its window, nor from a dialog window it sits in (a popover
            // or sheet inside a dialog).
            if !isRoot, transient.contains(where: { CFEqual($0.node.element, n.element) }) { continue }
            let role = n.role, subrole = n.subrole
            if profilesOnly && (role == "AXWebArea" || isSecure(role: role, subrole: subrole)) { continue }
            if focusedWindow != nil && AXSurface.skip(role: role, subrole: subrole, editable: AXSurface.editable(n)) { continue }
            if isSecure(role: role, subrole: subrole) {
                // Listed by role and frame only (never a name or value), so
                // the brain's gate can tell a click or typing lands in a
                // password field; nothing under it is walked.
                if let f = n.frame, f.width > 1, f.height > 1, let r = shotRect(f, m) {
                    out.append((n, AXElementInfo(role: "AXSecureTextField", x: r.x, y: r.y, w: r.w, h: r.h)))
                }
                continue
            }
            let layer = ElementContext.layer(role: role, subrole: subrole) ?? inherited
            if focusedWindow != nil, let notice = AXSurface.noticeRole(role: role, subrole: subrole),
               let f = n.frame, f.width > 1, f.height > 1, let r = shotRect(f, m),
               let text = AXSurface.notice(n, mapping: m, editable: AXSurface.editable) {
                out.append((n, AXElementInfo(role: notice, value: text, x: r.x, y: r.y, w: r.w, h: r.h,
                                              dialog: dialog.nilIfEmpty, layer: layer)))
            }
            let title = n.title, label = n.label
            let menu = profile.map { CFEqual($0.element, n.element) } ?? false
            let other = profilesOnly && profileGroup(ancestor) && n.enabled && profileRow(ElementContext.chain(from: n), at: 0)
            if !profilesOnly || menu || other, roles.contains(role), let f = n.frame, f.width > 1, f.height > 1, let r = shotRect(f, m) {
                let id = n.identifier
                let placeholder = n.string("AXPlaceholderValue") ?? ""
                let help = String((n.string(kAXHelpAttribute) ?? "").prefix(ElementContext.nameLimit))
                let search = subrole == "AXSearchField" || role == "AXSearchField" ||
                    (role == "AXTextField" && [title, label, placeholder].contains { $0.lowercased().hasPrefix("search") })
                let value = focusedWindow == nil || role == "AXStaticText" || search ? String((n.value ?? "").prefix(120)) : ""
                let named = !(title.isEmpty && label.isEmpty && id.isEmpty && placeholder.isEmpty && value.isEmpty)
                if named || ElementContext.listsUnnamed(pressable: AXNode.pressRoles.contains(role), help: help, ancestor: ancestor) {
                    let unnamed = title.isEmpty && label.isEmpty && placeholder.isEmpty && help.isEmpty && id.isEmpty
                    var info = AXElementInfo(role: reportedRole(role: role, subrole: subrole), title: title.nilIfEmpty,
                                             label: label.nilIfEmpty, placeholder: placeholder.nilIfEmpty,
                                             id: id.nilIfEmpty, value: value.nilIfEmpty,
                                             x: r.x, y: r.y, w: r.w, h: r.h,
                                             help: help.nilIfEmpty, ancestor: unnamed ? ancestor.nilIfEmpty : nil,
                                             dialog: dialog.nilIfEmpty, layer: layer)
                    if focusedWindow != nil, AXNode.pressRoles.contains(role), !n.enabled { info.enabled = false }
                    if menu { info.chrome_profile = "menu" }
                    if other { info.chrome_profile = "other" }
                    out.append((n, info))
                }
            }
            // Text fields and buttons rarely hold more actionable children.
            if !AXNode.textRoles.contains(role) {
                let own = title.isEmpty ? label : title
                let childAncestor = ElementContext.ancestor(role: role, ownName: own, inherited: ancestor)
                let childDialog = ElementContext.isDialog(role: role, subrole: subrole, title: own) ? dialogText(n, title: own) : dialog
                stack.append(contentsOf: n.children.reversed().map { ($0, childAncestor, childDialog, layer, false) })
            }
        }
        return (a.localizedName, out)
    }

    // MARK: one point (`ax.query` with `at`)

    /// Roles a click acts on by itself: the walk up from a hit element is
    /// reported up to the first of these.
    static let controlRoles: Set<String> = AXNode.textRoles.union(AXNode.pressRoles).union(["AXSecureTextField"])

    /// What a click at a frame point lands on right now: the element the
    /// app's own hit test finds there, then what it sits in, innermost
    /// first, up to and including its first control (a button, a link, a
    /// checkbox, a text field...). The innermost is reported whatever its
    /// role, so the brain can tell a control from a row or a bare group.
    /// For the safety gate (Session.elements_at), which names a pixel click
    /// by it; so every doubt answers with nothing:
    ///
    /// - another app's window, a 2PixelPilot window that takes clicks, the
    ///   Dock or nothing at all is on top at the point (`lands`);
    /// - the app does not answer, or answers with an element of another
    ///   process or one whose frame does not hold the point;
    /// - the tree above the element is deeper than the walk goes.
    ///
    /// One hit test and a walk up a few parents, not a walk of the window:
    /// a mail list with thousands of nodes answers as fast as a dialog.
    public static func at(x: Int, y: Int, of a: NSRunningApplication?, mapping: Mapping?,
                          hitWindow: ((AXNode?) -> Void)? = nil,
                          lands: (pid_t, CGPoint) -> Bool = AXSearch.clickLands) -> [AXElementInfo] {
        guard let a, let m = mapping, x >= 0, y >= 0, x < m.shotW, y < m.shotH else { return [] }
        let g = m.toGlobal(Double(x), Double(y))
        let p = CGPoint(x: g.x, y: g.y)
        let pid = a.processIdentifier
        guard lands(pid, p) else { return [] }
        let root = AXNode.application(pid: pid)
        // An app that hangs answers late: the brain stopped waiting long before.
        AXUIElementSetMessagingTimeout(root.element, 0.5)
        guard let hit = root.elementOrDeepest(at: p, maxNodes: 300), hit.pid == pid else { return [] }
        hitWindow?(hit.node(kAXWindowAttribute))
        let chrome = chromeBundles.contains(a.bundleIdentifier ?? "")
        var info = describe(hit, at: p, mapping: m, chrome: chrome)
        if chrome, info.last?.role == "AXButton", info.last?.chrome_profile == nil,
           let button = hit.role == "AXButton" ? hit : hit.parent, button.parent?.role == "AXToolbar",
           let profile = profileButton(of: root.node(kAXFocusedWindowAttribute) ?? root.node(kAXMainWindowAttribute)),
           CFEqual(profile.element, button.element) {
            info[info.count - 1].chrome_profile = "menu"
        }
        return info
    }

    /// The processes that show macOS's permission prompts (the brain's
    /// permission_prompts.PROMPT_APPS) and its shut down, log out and Force
    /// Quit windows. None is ever the app in front, so `at` cannot name them.
    static let systemHosts: Set<String> = ["com.apple.usernotificationcenter", "com.apple.coreservices.uiagent",
                                           "com.apple.universalaccessauthwarn", "com.apple.loginwindow"]

    static func isSystemHost(_ bundle: String?) -> Bool {
        bundle.map { systemHosts.contains($0.lowercased()) } ?? false
    }

    /// What `at` cannot name because macOS's own prompt is on top at the
    /// point: its bundle id and its elements there. Nil for any other window.
    /// The brain refuses or asks by it, and runs nothing it would not run
    /// without it.
    public static func systemWindow(x: Int, y: Int, mapping: Mapping?) -> (owner: String, elements: [AXElementInfo])? {
        guard let m = mapping, x >= 0, y >= 0, x < m.shotW, y < m.shotH else { return nil }
        let g = m.toGlobal(Double(x), Double(y))
        let p = CGPoint(x: g.x, y: g.y)
        let system = AXNode.systemWide
        AXUIElementSetMessagingTimeout(system.element, 0.5)
        guard let top = system.element(at: p),
              let owner = NSRunningApplication(processIdentifier: top.pid)?.bundleIdentifier, isSystemHost(owner) else { return nil }
        return (owner, describe(top, at: p, mapping: m))
    }

    /// `at` once the element is found: the reply's elements.
    static func describe<N: PointNode>(_ hit: N, at p: CGPoint, mapping m: Mapping, chrome: Bool = false) -> [AXElementInfo] {
        var out: [AXElementInfo] = []
        let chain = ElementContext.chain(from: hit)
        for (i, e) in chain.enumerated() {
            if e.role == "AXWindow" { break }
            guard let f = e.node.frame, f.width > 1, f.height > 1, f.contains(p), let r = shotRect(f, m) else {
                // The element under the point must hold it; an ancestor that
                // does not (a clipped or scrolled container) is not what the
                // click lands on, and nothing above it is either.
                if i == 0 { return [] }
                break
            }
            if isSecure(role: e.role, subrole: e.subrole) {
                // By role and frame only, as in the list (never a name or value).
                out.append(AXElementInfo(role: "AXSecureTextField", x: r.x, y: r.y, w: r.w, h: r.h))
                break
            }
            let n = e.node
            let id = n.identifier
            let placeholder = n.string("AXPlaceholderValue") ?? ""
            let help = String((n.string(kAXHelpAttribute) ?? "").prefix(ElementContext.nameLimit))
            let value = String((n.value ?? "").prefix(120))
            let unnamed = e.title.isEmpty && e.label.isEmpty && placeholder.isEmpty && help.isEmpty && id.isEmpty
            let role = reportedRole(role: e.role, subrole: e.subrole)
            out.append(AXElementInfo(role: role, title: e.title.nilIfEmpty, label: e.label.nilIfEmpty, placeholder: placeholder.nilIfEmpty,
                                     id: id.nilIfEmpty, value: value.nilIfEmpty, x: r.x, y: r.y, w: r.w, h: r.h,
                                     help: help.nilIfEmpty, ancestor: unnamed ? e.ancestor.nilIfEmpty : nil,
                                     dialog: e.dialog.nilIfEmpty, layer: e.layer))
            if AXNode.pressRoles.contains(e.role), !n.enabled { out[out.count - 1].enabled = false }
            if chrome, profileRow(chain, at: i), n.enabled { out[out.count - 1].chrome_profile = "other" }
            if controlRoles.contains(e.role) { break }
        }
        return out
    }

    /// Would a click at a global point reach a window of `pid`? Asked of the
    /// system's own hit test (the system-wide accessibility element): it
    /// answers with the element of whichever app takes a pointer event
    /// there, across apps and window layers, and looks through windows that
    /// let events through. The list of on-screen windows cannot tell: the
    /// Dock owns an invisible window over the whole screen (macOS 27), and a
    /// window's frame says nothing of where it takes clicks. A 2PixelPilot
    /// window on top where it takes clicks (the status pill, a drawn card)
    /// answers with this process, so the point is not the app's.
    public static func clickLands(on pid: pid_t, at p: CGPoint) -> Bool {
        let system = AXNode.systemWide
        AXUIElementSetMessagingTimeout(system.element, 0.5)
        guard let top = system.element(at: p) else { return false }
        return top.pid == pid
    }

    /// An AX frame (global points) in screenshot pixels, clipped to the
    /// display; nil when its top-left is off the frame.
    static func shotRect(_ f: CGRect, _ m: Mapping) -> (x: Int, y: Int, w: Int, h: Int)? {
        guard let p0 = m.toShot(f.minX, f.minY),
              let p1 = m.toShot(min(f.maxX, m.display.x + m.display.widthPt - 0.5), min(f.maxY, m.display.y + m.display.heightPt - 0.5))
        else { return nil }
        return (p0.x, p0.y, max(1, p1.x - p0.x), max(1, p1.y - p0.y))
    }

    /// The app's open menus, popovers, sheets and dialogs, found cheaply
    /// (a few attribute reads, no tree walk): dialog windows, sheets and
    /// popovers directly in a window, menus and popovers hanging off the
    /// app (context and pop-up menus), the open menu of the menu bar, and
    /// the container the focused element sits in. Closed menus have no
    /// frame and are left out. Never another app: everything comes from `root`.
    static func transientRoots(_ root: AXNode, windows: [AXNode], focusedWindow: AXNode? = nil) -> [(node: AXNode, layer: String)] {
        var out: [(node: AXNode, layer: String)] = []
        func add(_ n: AXNode) {
            guard let layer = ElementContext.layer(role: n.role, subrole: n.subrole) else { return }
            guard let f = n.frame, f.width > 1, f.height > 1 else { return }
            if out.contains(where: { CFEqual($0.node.element, n.element) }) { return }
            out.append((n, layer))
        }
        if focusedWindow == nil { root.children.forEach(add) }  // context and pop-up menus
        for w in windows {
            add(w)  // a dialog or alert window
            w.children.forEach(add)  // its sheet or popover
        }
        // An open menu bar menu hangs off its selected item.
        if focusedWindow == nil, let bar = root.node(kAXMenuBarAttribute) {
            for item in bar.children where (item.attr(kAXSelectedAttribute) as? Bool) == true { item.children.forEach(add) }
        }
        // Focus sits in what just opened (a menu item, a popover's field).
        var p = root.focused
        if let focusedWindow {
            guard let owner = p?.node(kAXWindowAttribute), CFEqual(owner.element, focusedWindow.element) else { return out }
        }
        for _ in 0..<64 {
            guard let n = p else { break }
            let role = n.role
            if ElementContext.layer(role: role, subrole: n.subrole) != nil {
                add(n)
                break
            }
            if role == "AXApplication" || role == "AXWindow" { break }
            p = n.parent
        }
        return out
    }

    /// A dialog's title and the text in it (static texts, a bounded walk,
    /// never under a password field), for the gate: "Delete “Report 12”?
    /// This cannot be undone."
    static func dialogText(_ d: AXNode, title: String, maxNodes: Int = 80) -> String {
        ElementContext.dialogText(of: d, title: title, maxNodes: maxNodes)
    }

    /// The focused element of the app AX may read (`app(target:bound:)`):
    /// its role, name (title, description, placeholder, help, else its
    /// nearest named ancestor) and the dialog around it. Never a value.
    /// Call it off the main thread: an app that hangs answers late.
    public static func focus(of a: NSRunningApplication?) -> (role: String, title: String, context: String)? {
        guard let a else { return nil }
        let root = AXNode.application(pid: a.processIdentifier)
        AXUIElementSetMessagingTimeout(root.element, 0.1)
        guard let f = root.focused else { return nil }
        let role = isSecure(role: f.role, subrole: f.subrole) ? "AXSecureTextField" : reportedRole(role: f.role, subrole: f.subrole)
        var title = ElementContext.name(title: f.title, label: f.label, placeholder: f.string("AXPlaceholderValue") ?? "",
                                        help: f.string(kAXHelpAttribute) ?? "")
        var context = ""
        var p = f.parent
        var depth = 0
        while let n = p, depth < 12, n.role != "AXApplication" {
            depth += 1
            let own = n.title.isEmpty ? n.label : n.title
            if title.isEmpty, n.role != "AXWindow", !own.isEmpty { title = String(own.prefix(ElementContext.nameLimit)) }
            if context.isEmpty, ElementContext.isDialog(role: n.role, subrole: n.subrole, title: own) {
                context = dialogText(n, title: own)
            }
            if !title.isEmpty && !context.isEmpty { break }
            p = n.parent
        }
        return (role, title, context)
    }

    /// The app's on-screen window rectangles in frame pixels (the same
    /// rectangles the capture mask keeps), so the brain can check that a
    /// frame shows nothing outside them.
    public static func windowRects(of a: NSRunningApplication?, mapping: Mapping?) -> [[Int]] {
        guard let a, let m = mapping else { return [] }
        return CaptureSource.maskRects(windows: ScreenCapturer.windowBounds(pid: a.processIdentifier), mapping: m)
    }
}

extension String {
    var nilIfEmpty: String? { isEmpty ? nil : self }
}

/// Plays the live agent's voice (PCM16 24 kHz mono chunks) as it streams in.
///
/// A reply arrives faster than it plays, so most of it waits here. macOS stops
/// the engine when the sound device changes (headphones connect, or switch
/// profile as the microphone opens): what has not played yet is kept and goes
/// on as soon as the engine runs again. `flush` is the only way to drop it.
public final class VoicePlayer {
    let engine = AVAudioEngine()
    // Initializing a speech provider or cancelling an unused reply needs
    // no audio component. Playback first accesses the node under lock.
    private(set) var playerNode: AVAudioPlayerNode?
    var node: AVAudioPlayerNode {
        if let playerNode { return playerNode }
        let new = AVAudioPlayerNode()
        playerNode = new
        return new
    }
    let format = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 24_000, channels: 1, interleaved: false)!
    /// Setup, scheduling and flushing never overlap: a node is attached before
    /// it is connected, and scheduling on it in between crashes.
    private let lock = NSLock()
    /// Guards `waiting` and `round` alone. Never held while calling the node:
    /// stopping it runs the completion handlers, which take this lock.
    private let listLock = NSLock()
    /// Scheduled and not yet played to the end, oldest first. `ends`: the
    /// earliest time the buffer can have finished playing.
    private var waiting: [(id: Int, buffer: AVAudioPCMBuffer, ends: TimeInterval)] = []
    /// Changes when the node is stopped: handlers from before do not count.
    private var round = 0
    private var nextID = 0
    private let recovery = DispatchQueue(label: "pixelpilot.voice.recovery")
    private var observer: NSObjectProtocol?
    static let maxRetries = 6
    public var onLevel: ((Double) -> Void)?
    /// Plain-words lines for the client log.
    public var onLog: ((String) -> Void)?

    public init() {
        observer = NotificationCenter.default.addObserver(
            forName: .AVAudioEngineConfigurationChange, object: engine, queue: nil
        ) { [weak self] _ in
            // Never restart on the notification's own thread: the engine posts it while it reconfigures.
            self?.recovery.async { self?.resume() }
        }
    }

    deinit { observer.map(NotificationCenter.default.removeObserver) }

    public func play(_ pcm: Data) {
        let n = pcm.count / 2
        guard n > 0, let buf = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(n)) else { return }
        buf.frameLength = AVAudioFrameCount(n)
        var samples = [Int16](repeating: 0, count: n)
        _ = samples.withUnsafeMutableBytes { pcm.copyBytes(to: $0) }
        let dst = buf.floatChannelData![0]
        for i in 0..<n { dst[i] = Float(Int16(littleEndian: samples[i])) / 32768 }
        onLevel?(AudioLevel.level(samples))
        lock.lock()
        defer { lock.unlock() }
        if node.engine == nil {
            engine.attach(node)
            engine.connect(node, to: engine.mainMixerNode, format: format)
        }
        nextID += 1
        let id = nextID
        let now = listLock.withLock {
            // A handler that never came must not bring old audio back later.
            if engine.isRunning { waiting.removeAll { $0.ends < Self.clock() - 2 } }
            waiting.append((id, buf, 0))
            return round
        }
        guard engine.isRunning else {
            if !restart() { retry(1) }
            return
        }
        schedule(id, buf, now)
        if !node.isPlaying { node.play() }
    }

    static func clock() -> TimeInterval { ProcessInfo.processInfo.systemUptime }

    /// Something is still waiting to be heard. A buffer whose handler never
    /// came does not count for long (as in `play`).
    public var isPlaying: Bool {
        listLock.withLock { waiting.contains { $0.ends == 0 || $0.ends > Self.clock() - 2 } }
    }

    private func schedule(_ id: Int, _ buf: AVAudioPCMBuffer, _ scheduledIn: Int) {
        listLock.withLock {
            guard let i = waiting.firstIndex(where: { $0.id == id }) else { return }
            let starts = max(Self.clock(), i > 0 ? waiting[i - 1].ends : 0)
            waiting[i].ends = starts + Double(buf.frameLength) / buf.format.sampleRate
        }
        node.scheduleBuffer(buf, completionCallbackType: .dataPlayedBack) { [weak self] _ in
            guard let self else { return }
            self.listLock.withLock {
                // A stopping engine reports buffers it never played as played
                // back: one that cannot have finished yet stays for `restart`.
                guard self.round == scheduledIn, let i = self.waiting.firstIndex(where: { $0.id == id }),
                      Self.clock() >= self.waiting[i].ends - 0.05 else { return }
                self.waiting.remove(at: i)
            }
        }
    }

    /// Start the stopped engine and schedule everything still waiting. `lock` is held.
    private func restart() -> Bool {
        let now = listLock.withLock { round += 1; return round }
        node.stop()
        do { try engine.start() } catch { return false }
        for w in listLock.withLock({ waiting }) { schedule(w.id, w.buffer, now) }
        node.play()
        return true
    }

    private func resume(attempt: Int = 0) {
        lock.lock()
        defer { lock.unlock() }
        guard !engine.isRunning, listLock.withLock({ !waiting.isEmpty }) else { return }
        if restart() {
            onLog?("voice: the sound device changed during a reply; the reply goes on")
        } else if attempt < Self.maxRetries {
            retry(attempt + 1)
        } else {
            drop()
            onLog?("voice: no sound device took the rest of the reply")
        }
    }

    /// A Bluetooth device can take a second or two before it accepts audio.
    private func retry(_ attempt: Int) {
        recovery.asyncAfter(deadline: .now() + 0.25 * Double(attempt)) { [weak self] in self?.resume(attempt: attempt) }
    }

    /// Forget what is waiting and stop the node. `lock` is held.
    private func drop() {
        listLock.withLock { round += 1; waiting.removeAll() }
        if let playerNode, playerNode.engine != nil { playerNode.stop() }
    }

    /// Barge-in: drop whatever is still queued.
    public func flush() {
        lock.lock()
        defer { lock.unlock() }
        drop()
    }

    public func stop() {
        lock.lock()
        defer { lock.unlock() }
        drop()
        engine.stop()
    }
}
