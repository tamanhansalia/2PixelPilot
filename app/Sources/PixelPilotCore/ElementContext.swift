import Foundation

/// What the brain's safety gate reads around an element besides its own
/// name: the dialog it sits in and, for an element with no name, its nearest
/// named ancestor. Pure rules, so they are testable without the
/// Accessibility API.
public enum ElementContext {
    public static let dialogLimit = 200
    public static let nameLimit = 120

    /// A container whose title and text make the context of the buttons in
    /// it: a sheet, a dialog or alert window, or a web page's dialog (a group
    /// with subrole AXApplicationDialog or AXApplicationAlertDialog, from
    /// role="dialog" and role="alertdialog"). An OK button under "Delete
    /// “Report 12”? This cannot be undone." is a delete. Titled groups are
    /// not: a settings pane titled "Notifications for sent mail" would make
    /// every switch in it ask.
    public static func isDialog(role: String, subrole: String, title: String) -> Bool {
        role == "AXSheet" || role == "AXDialog" || subrole == "AXDialog" || subrole == "AXSystemDialog"
            || subrole == "AXApplicationDialog" || subrole == "AXApplicationAlertDialog"
    }

    /// Containers that open on top of an app for a moment: an open menu, a
    /// popover, a sheet, a dialog or alert window. What sits in one is what
    /// the user is looking at, and controls behind it are often covered, so
    /// the element table lists it first (`layer`).
    public static func layer(role: String, subrole: String) -> String? {
        switch role {
        case "AXMenu": return "menu"
        case "AXPopover": return "popover"
        case "AXSheet": return "sheet"
        case "AXDialog": return "dialog"
        default:
            return subrole == "AXDialog" || subrole == "AXSystemDialog" || subrole == "AXApplicationDialog"
                || subrole == "AXApplicationAlertDialog" ? "dialog" : nil
        }
    }

    /// The dialog's title, then its texts, on one line and capped.
    public static func dialogText(title: String, texts: [String], limit: Int = dialogLimit) -> String {
        let parts = ([title] + texts).map { $0.split(whereSeparator: \.isWhitespace).joined(separator: " ") }
            .filter { !$0.isEmpty }
        var seen = Set<String>()
        let unique = parts.filter { seen.insert($0).inserted }
        return String(unique.joined(separator: " ").prefix(limit))
    }

    /// The name an element is reported by: title, description, placeholder,
    /// then help (tooltip). Empty when it has none of them.
    public static func name(title: String, label: String, placeholder: String, help: String) -> String {
        let n = [title, label, placeholder, help].first { !$0.trimmingCharacters(in: .whitespaces).isEmpty } ?? ""
        return String(n.prefix(nameLimit))
    }

    /// The name an unnamed element inherits for its children: its own title
    /// or description, else the one it inherited. Windows pass theirs on
    /// to nobody: a document title ("Blog post draft") says nothing about
    /// the buttons in it.
    public static func ancestor(role: String, ownName: String, inherited: String) -> String {
        if role == "AXWindow" { return "" }
        return ownName.isEmpty ? inherited : String(ownName.prefix(nameLimit))
    }

    /// An unnamed control is listed when it has a tooltip or a named
    /// ancestor, so a pixel click on it can still be named for the gate.
    public static func listsUnnamed(pressable: Bool, help: String, ancestor: String) -> Bool {
        pressable && !(help.isEmpty && ancestor.isEmpty)
    }

    /// A password field: never read, and nothing under it either.
    public static func isSecure(role: String, subrole: String) -> Bool {
        role == "AXSecureTextField" || subrole == "AXSecureTextField"
    }

    /// A dialog's title and the text in it (static texts, a bounded walk,
    /// never under a password field), for the gate: "Delete “Report 12”?
    /// This cannot be undone."
    public static func dialogText<N: ContextNode>(of d: N, title: String, maxNodes: Int = 80) -> String {
        var texts: [String] = []
        var stack = d.children.reversed().map { ($0, "") }
        var seen = 0
        while seen < maxNodes, let (n, echo) = stack.popLast() {
            seen += 1
            let role = n.role
            if isSecure(role: role, subrole: n.subrole) { continue }
            if role == "AXStaticText" {
                // A value and its description can differ. Keep any warning
                // even if a second attribute only echoes the button's name.
                texts += [n.value ?? "", n.title, n.label].filter { !$0.isEmpty && $0 != echo }
            }
            let children = n.children
            var repeated = ""
            if role == "AXButton", children.count == 1 {
                let title = n.title
                let name = title.isEmpty ? n.label : title
                if ["ok", "cancel", "continue"].contains(name.lowercased()) { repeated = name }
            }
            stack.append(contentsOf: children.reversed().map { ($0, repeated) })
        }
        return dialogText(title: title, texts: texts)
    }

    /// The dialog text an open container inherits when the walk starts at
    /// the container itself rather than at its window: that of its nearest
    /// dialog ancestor, up to and including its window. A popover in a
    /// "Delete account? This cannot be undone." dialog keeps that text for
    /// the gate. "" when no ancestor up to the window is a dialog.
    public static func inheritedDialogText<N: ContextNode>(_ n: N, maxDepth: Int = 32) -> String {
        var p = n.parent
        var depth = 0
        while let a = p, depth < maxDepth {
            depth += 1
            let own = a.title.isEmpty ? a.label : a.title
            if isDialog(role: a.role, subrole: a.subrole, title: own) { return dialogText(of: a, title: own) }
            if a.role == "AXWindow" || a.role == "AXApplication" { return "" }
            p = a.parent
        }
        return ""
    }
}

/// A node of the accessibility tree as the context rules read it: AXNode
/// in the client, a small fake tree in tests.
/// One element on the way from a hit-tested element up to its window
/// (`ElementContext.chain`), with the context the element list gives it.
public struct ChainEntry<N: ContextNode> {
    public let node: N
    public let role: String
    public let subrole: String
    public let title: String
    public let label: String
    /// Its nearest named ancestor below the window, "" when none.
    public let ancestor: String
    /// The title and text of the nearest dialog around it, "" when none.
    public let dialog: String
    /// The open menu, popover, sheet or dialog it is or sits in.
    public let layer: String?
}

extension ElementContext {
    /// The element a hit test found and everything it sits in, innermost
    /// first, up to and including its window, each with the context
    /// `AXSearch.collect` gives a listed element: nearest named ancestor,
    /// dialog text, open container.
    ///
    /// A password field on the way cuts off everything inside it: the chain
    /// then starts at that field. Empty when the walk does not reach a
    /// window or the application, because the tree is deeper than `maxDepth`
    /// or an element did not give its parent (an app that answers late): a
    /// cut chain could miss the dialog that says what its OK button does.
    public static func chain<N: ContextNode>(from hit: N, maxDepth: Int = 64) -> [ChainEntry<N>] {
        var nodes: [(n: N, role: String, subrole: String, title: String, label: String)] = []
        var cur: N? = hit
        var rooted = false
        while let n = cur, nodes.count < maxDepth {
            let role = n.role
            if role == "AXApplication" { rooted = true; break }
            let subrole = n.subrole
            if isSecure(role: role, subrole: subrole) { nodes.removeAll() }
            nodes.append((n, role, subrole, n.title, n.label))
            if role == "AXWindow" { rooted = true; break }
            cur = n.parent
        }
        guard rooted else { return [] }
        var dialogs: [Int: String] = [:]
        func own(_ j: Int) -> String { nodes[j].title.isEmpty ? nodes[j].label : nodes[j].title }
        return nodes.indices.map { i in
            var ancestor = ""
            for j in nodes.indices.dropFirst(i + 1) {
                if nodes[j].role == "AXWindow" { break }
                if !own(j).isEmpty { ancestor = String(own(j).prefix(nameLimit)); break }
            }
            var dialog = ""
            for j in nodes.indices.dropFirst(i + 1) where isDialog(role: nodes[j].role, subrole: nodes[j].subrole, title: own(j)) {
                if dialogs[j] == nil { dialogs[j] = dialogText(of: nodes[j].n, title: own(j)) }
                dialog = dialogs[j] ?? ""
                break
            }
            let layer = nodes.indices.dropFirst(i).lazy.compactMap { ElementContext.layer(role: nodes[$0].role, subrole: nodes[$0].subrole) }.first
            return ChainEntry(node: nodes[i].n, role: nodes[i].role, subrole: nodes[i].subrole, title: nodes[i].title,
                              label: nodes[i].label, ancestor: ancestor, dialog: dialog, layer: layer)
        }
    }
}

public protocol ContextNode {
    var role: String { get }
    var subrole: String { get }
    var title: String { get }
    var label: String { get }
    var value: String? { get }
    var children: [Self] { get }
    var parent: Self? { get }
}
