import AppKit
import ApplicationServices
import PixelPilotCore

/// `2PixelPilot --ax-at OUT.json [--app NAME] X Y [X Y ...]`: what `ax.query`
/// with `at` would answer for points of the main display's frame, and how
/// long each took. A check from the command line: no session, no capture, no
/// microphone, no input; it reads the named app (else the one in front) and
/// writes one JSON file.
public enum AXProbe {
    public static func run(to path: String, argv: [String]) -> Bool {
        var name: String?
        var numbers: [Int] = []
        var i = 0
        var panel: NSPanel?
        var page: String?
        var redact = false
        var pid: pid_t?
        while i < argv.count {
            if argv[i] == "--app", i + 1 < argv.count {
                name = argv[i + 1]
                i += 2
            } else if argv[i] == "--pid", i + 1 < argv.count {
                pid = pid_t(argv[i + 1])
                i += 2
            } else if argv[i] == "--page", i + 1 < argv.count {
                page = argv[i + 1]
                i += 2
            } else if argv[i] == "--redact" {
                redact = true
                i += 1
            } else if argv[i] == "--overlay", let screen = NSScreen.main {
                // The overlay's own window (click-through, above everything),
                // as while a session runs: the hit test must look through it.
                let p = OverlayPanel(screen: screen, displayID: CGMainDisplayID())
                p.orderFrontRegardless()
                RunLoop.current.run(until: Date().addingTimeInterval(0.4))
                panel = p
                i += 1
            } else {
                if let n = Int(argv[i]) { numbers.append(n) }
                i += 1
            }
        }
        let own = ProcessInfo.processInfo.processIdentifier
        let app = pid.flatMap { NSRunningApplication(processIdentifier: $0) } ?? name.flatMap(Apps.find)
            ?? Apps.frontmost.flatMap { $0.processIdentifier == own ? nil : $0 }
        let m = Displays.mapping(for: Displays.main)
        var out: [String: Any] = [
            "trusted": AXIsProcessTrusted(), "app": app?.localizedName ?? NSNull(), "frame": [m.shotW, m.shotH],
            "front": Apps.frontmost?.localizedName ?? NSNull(), "overlay": panel != nil,
        ]
        var points: [[String: Any]] = []
        if let app {
            // As while capture runs: a Chromium browser builds its page tree only when asked.
            SecureFieldMask.enableManualAccessibility(pid: app.processIdentifier)
            let root = AXNode.application(pid: app.processIdentifier)
            let t0 = Date()
            // The tree of a page that was just asked for appears a moment later.
            while Date().timeIntervalSince(t0) < 3, root.first(maxNodes: 400, where: { $0.role == "AXWebArea" && !$0.children.isEmpty }) == nil {
                if !(app.bundleIdentifier.map(SecureFieldMask.chromiumBrowsers.contains) ?? false) { break }
                usleep(150_000)
            }
            out["ready_ms"] = Int(Date().timeIntervalSince(t0) * 1000)
            for k in stride(from: 0, to: numbers.count - 1, by: 2) {
                let (x, y) = (numbers[k], numbers[k + 1])
                let g = m.toGlobal(Double(x), Double(y))
                let lands = AXSearch.clickLands(on: app.processIdentifier, at: CGPoint(x: g.x, y: g.y))
                let t = Date()
                let els = AXSearch.at(x: x, y: y, of: app, mapping: m, lands: { _, _ in true })
                let ms = Date().timeIntervalSince(t) * 1000
                let json = els.compactMap { try? JSONSerialization.jsonObject(with: JSONEncoder().encode($0)) }
                let gp = CGPoint(x: g.x, y: g.y)
                let t2 = Date()
                let top = AXNode.systemWide.element(at: gp)
                let topMs = Date().timeIntervalSince(t2) * 1000
                let topApp = top.flatMap { NSRunningApplication(processIdentifier: $0.pid)?.localizedName } ?? "nil"
                let info = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] ?? []
                let stack: [String] = info.compactMap { w in
                    guard let b = w[kCGWindowBounds as String] as? [String: CGFloat] else { return nil }
                    let r = CGRect(x: b["X"] ?? 0, y: b["Y"] ?? 0, width: b["Width"] ?? 0, height: b["Height"] ?? 0)
                    guard r.contains(gp) else { return nil }
                    let alpha = (w[kCGWindowAlpha as String] as? NSNumber)?.doubleValue ?? -1
                    return "\(w[kCGWindowOwnerName as String] as? String ?? "?") layer \(w[kCGWindowLayer as String] as? Int ?? -1) alpha \(alpha) \(Int(r.width))x\(Int(r.height))"
                }
                points.append(["at": [x, y], "lands": lands, "ms": (ms * 10).rounded() / 10, "elements": json,
                               "top": "\(topApp) \(top?.role ?? "")", "top_ms": (topMs * 10).rounded() / 10,
                               "stack": Array(stack.prefix(4))])
            }
            if let page { out["page"] = controls(of: root, page: page, redact: redact) }
            SecureFieldMask.restoreManualAccessibility()
        }
        panel?.orderOut(nil)
        out["points"] = points
        guard let data = try? JSONSerialization.data(withJSONObject: out, options: [.prettyPrinted, .sortedKeys]) else { return false }
        return (try? data.write(to: URL(fileURLWithPath: path))) != nil
    }

    /// `--page TEXT`: the controls of the web page whose title holds TEXT,
    /// wherever its window is (even off the screen), each with what the
    /// app's hit test answers at its centre and how long that took. Names
    /// are cut to 24 characters, or with `--redact` given as lengths only
    /// (except buttons and checkboxes: a toolbar's own words).
    static func controls(of root: AXNode, page: String, redact: Bool) -> [String: Any] {
        let t0 = Date()
        // The page's window first (its title holds the page's), then the page in it.
        let windows = root.allWindows
        // A window that gives no title (an occluded one) is searched too.
        let mine = windows.filter { $0.title.contains(page) || $0.title.isEmpty }
        var area: AXNode?
        for w in mine where area == nil {
            let end = Date().addingTimeInterval(4)
            repeat {
                area = w.first(maxNodes: 3000, where: { $0.role == "AXWebArea" && !$0.children.isEmpty })
                if area == nil { usleep(200_000) }
            } while area == nil && Date() < end
        }
        guard let area else {
            return ["found": false, "search_ms": Int(Date().timeIntervalSince(t0) * 1000), "windows": windows.count, "matching": mine.count,
                    "titles": windows.map { "\($0.role)/\($0.subrole) title \($0.title.count) chars, \($0.children.count) children: "
                        + $0.children.prefix(12).map { $0.role }.joined(separator: " ") }]
        }
        // Frames may lie off every display: a frame as large as any desktop, one px per point.
        let m = Mapping(shotW: 20000, shotH: 20000, display: DisplayGeometry(id: 0, x: -5000, y: -5000, widthPt: 20000, heightPt: 20000, scale: 1))
        let interesting = AXSearch.roles
        func name(_ role: String, _ parts: [String?]) -> String {
            let n = parts.compactMap { $0 }.first(where: { !$0.isEmpty }) ?? ""
            if redact, !["AXButton", "AXCheckBox", "AXMenuItem", "AXTextField", "AXSearchField", "AXComboBox"].contains(role) { return "<\(n.count)>" }
            return String(n.prefix(24))
        }
        var rows: [[String: Any]] = []
        var stack = [area]
        var seen = 0
        var times: [Double] = []
        while let n = stack.popLast(), seen < 5000, rows.count < 70 {
            seen += 1
            let role = n.role
            if interesting.contains(role), let f = n.frame, f.width > 1, f.height > 1 {
                let p = CGPoint(x: f.midX, y: f.midY)
                let t = Date()
                let hit = root.elementOrDeepest(at: p, maxNodes: 300)
                let els = hit.map { AXSearch.describe($0, at: p, mapping: m) } ?? []
                let ms = Date().timeIntervalSince(t) * 1000
                times.append(ms)
                rows.append([
                    "role": role, "name": name(role, [n.title, n.label, n.value]),
                    "frame": [Int(f.minX), Int(f.minY), Int(f.width), Int(f.height)],
                    "ms": (ms * 10).rounded() / 10,
                    "hit": els.map { "\($0.role) \(name($0.role, [$0.title, $0.label, $0.help, $0.value]))" },
                ])
            }
            stack.append(contentsOf: n.children.reversed())
        }
        times.sort()
        return ["found": true, "title": redact ? "<\(area.title.count)>" : area.title, "nodes": seen, "rows": rows,
                "search_ms": Int(Date().timeIntervalSince(t0) * 1000),
                "hit_ms_median": times.isEmpty ? 0 : (times[times.count / 2] * 10).rounded() / 10,
                "hit_ms_max": ((times.last ?? 0) * 10).rounded() / 10]
    }
}
