import AppKit
import Foundation
import PixelPilotCore

/// Exact names published by the application, including those for locales
/// other than the current user's. No substring or frontmost-app fallback.
enum ApplicationNames {
    /// How a name matched a bundle. `identity`: its filename, bundle
    /// identifier, or a name in its own Info.plist. `localized`: only a
    /// translated name from one of its InfoPlist.strings.
    enum Match: Equatable { case identity, localized }

    static func match(_ query: String, url: URL) -> Match? {
        func equal(_ candidate: String?) -> Bool {
            candidate?.caseInsensitiveCompare(query) == .orderedSame
        }
        if equal(url.lastPathComponent) || equal(url.deletingPathExtension().lastPathComponent) { return .identity }
        guard let bundle = Bundle(url: url) else { return nil }
        if equal(bundle.bundleIdentifier) { return .identity }
        let keys = ["CFBundleDisplayName", "CFBundleName"]
        if keys.contains(where: { equal(bundle.infoDictionary?[$0] as? String) }) { return .identity }
        for key in keys {
            for tag in bundle.localizations {
                let value: String?
                if #available(macOS 15.4, *), tag != "Base" {
                    value = bundle.localizedString(forKey: key, value: nil, table: "InfoPlist",
                                                   localizations: [Locale.Language(identifier: tag)])
                } else {
                    value = bundle.url(forResource: tag, withExtension: "lproj")
                        .flatMap { Bundle(url: $0) }?.localizedString(forKey: key, value: nil, table: "InfoPlist")
                }
                if value != key, equal(value) { return .localized }
            }
        }
        return nil
    }

    static func matches(_ query: String, url: URL) -> Bool { match(query, url: url) != nil }

    /// Fallback when the ordinary filename and running-app lookups miss.
    /// A localized name never wins over another app's identity: when any
    /// bundle matches by filename, bundle identifier or Info.plist name, only
    /// those count. Two matches at the deciding level resolve to nothing.
    static func installed(_ name: String, directories: [String] = OpenTarget.appDirectories(
        home: FileManager.default.homeDirectoryForCurrentUser.path
    )) -> OpenTarget? {
        let fm = FileManager.default
        let query = name.trimmingCharacters(in: .whitespaces)
        guard !query.isEmpty, !query.contains("/"), !query.hasPrefix("~") else { return nil }
        var identity: [URL] = [], localized: [URL] = []
        for dir in directories {
            let urls = (try? fm.contentsOfDirectory(at: URL(fileURLWithPath: dir), includingPropertiesForKeys: nil)) ?? []
            for url in urls where isApp(url) {
                switch match(query, url: url) {
                case .identity?: identity.append(url)
                case .localized?: localized.append(url)
                case nil: break
                }
            }
        }
        let hits = identity.isEmpty ? localized : identity
        guard hits.count == 1, let url = hits.first else { return nil }
        return .app(path: url.path)
    }

    // MARK: - names that were heard, not read

    private static func isApp(_ url: URL) -> Bool { url.pathExtension.lowercased() == "app" }

    /// An Info.plist switch: true, 1, "1" or "YES".
    private static func isOn(_ value: Any?) -> Bool {
        (value as? Bool) ?? ["1", "yes", "true"].contains((value as? String)?.lowercased())
    }

    /// The apps in the usual folders and one folder deeper ("Chrome Apps",
    /// "Adobe Photoshop 2026"), and those in `also` (the Dock and the running
    /// apps, wherever they are). Reads names only.
    static func catalog(directories: [String] = OpenTarget.appDirectories(
        home: FileManager.default.homeDirectoryForCurrentUser.path
    ), also: [URL] = atHand()) -> [AppNameMatch.App] {
        let fm = FileManager.default
        // Not `.skipsHiddenFiles`: Safari in /Applications is a link that macOS marks hidden.
        func list(_ dir: URL) -> [URL] {
            ((try? fm.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil)) ?? [])
                .filter { !$0.lastPathComponent.hasPrefix(".") }
        }
        // Where the app really is: a running Safari reports the end of that link.
        func real(_ url: URL) -> String { url.resolvingSymlinksInPath().standardizedFileURL.path }
        let near = Set(also.map(real))
        var seen: Set<String> = [], apps: [AppNameMatch.App] = []
        func add(_ url: URL) {
            let path = url.standardizedFileURL.path, place = real(url)
            guard seen.insert(place).inserted else { return }
            let info = Bundle(url: url)?.infoDictionary
            // A helper that never shows a window ("Claude Code URL Handler"):
            // opening it looks as if nothing happened.
            guard !isOn(info?["LSBackgroundOnly"]) else { return }
            var names = [url.deletingPathExtension().lastPathComponent]
            for case let name as String in [info?["CFBundleDisplayName"], info?["CFBundleName"]]
            where !name.isEmpty && !names.contains(name) { names.append(name) }
            // "Word" is Microsoft Word: the maker, as the app's own identifier
            // names it, is not said. "Settings" is macOS's own.
            let id = (info?["CFBundleIdentifier"] as? String ?? "").lowercased().split(separator: ".")
            if id.joined(separator: ".") == "com.apple.systempreferences" { names.append("Settings") }
            for name in names {
                let parts = name.split(separator: " ", maxSplits: 1)
                guard parts.count == 2, id.count > 1, parts[0].lowercased() == id[1], !names.contains(String(parts[1])) else { continue }
                names.append(String(parts[1]))
            }
            apps.append(.init(path: path, names: names, familiar: near.contains(place)))
        }
        for dir in directories {
            for url in list(URL(fileURLWithPath: dir)) {
                if isApp(url) { add(url) } else if url.hasDirectoryPath { list(url).filter(isApp).forEach(add) }
            }
        }
        also.filter { isApp($0) && fm.fileExists(atPath: $0.path) }.forEach(add)
        return apps
    }

    /// The apps in the Dock and the ones running with a window or a Dock
    /// icon: what this user most likely means.
    static func atHand() -> [URL] {
        let dock = UserDefaults(suiteName: "com.apple.dock")
        let kept = ["persistent-apps", "recent-apps"].flatMap { dock?.array(forKey: $0) ?? [] }
        let docked = kept.compactMap { tile -> URL? in
            guard let data = (tile as? [String: Any])?["tile-data"] as? [String: Any],
                  let file = data["file-data"] as? [String: Any],
                  let text = file["_CFURLString"] as? String else { return nil }
            return text.hasPrefix("/") ? URL(fileURLWithPath: text) : URL(string: text)
        }
        let running = NSWorkspace.shared.runningApplications.filter { $0.activationPolicy == .regular }
        return docked.filter(\.isFileURL) + running.compactMap(\.bundleURL)
    }

    /// The names of those apps, as they show under their icons.
    static func namesAtHand() -> [String] {
        var seen = Set<String>()
        let names = atHand().map { FileManager.default.displayName(atPath: $0.path).replacingOccurrences(of: ".app", with: "") }
        return Array(names.filter { !$0.isEmpty && $0.count <= 80 && seen.insert($0).inserted }.prefix(80))
    }

    /// The app at `path` when one of its own names is exactly `name`:
    /// how an app outside the usual folders is opened by name.
    static func inCatalog(_ name: String, apps: [AppNameMatch.App]) -> OpenTarget? {
        let query = name.trimmingCharacters(in: .whitespaces)
        let hits = apps.filter { $0.names.contains { $0.caseInsensitiveCompare(query) == .orderedSame } }
        let named = hits.filter { $0.names[0].caseInsensitiveCompare(query) == .orderedSame }
        guard let hit = named.count == 1 ? named.first : hits.count == 1 ? hits.first : nil else { return nil }
        return .app(path: hit.path)
    }
}
