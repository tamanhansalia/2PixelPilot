import Foundation

/// The models one provider offers this user, for the model menu in Settings >
/// Models and onboarding. The brain asks the provider (`pixelpilot models
/// --json`, src/pixelpilot/model_list.py); this is the pure part: reading its
/// answer and what the menu shows.
public enum ModelList {
    public struct Entry: Decodable, Equatable, Sendable {
        public var id: String
        public var name: String
        /// Has a Fast speed (ChatGPT plan models only).
        public var fast: Bool
        /// Passed the 2PixelPilot benchmark.
        public var tested: Bool

        public init(id: String, name: String? = nil, fast: Bool = false, tested: Bool = false) {
            self.id = id
            let label = name?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            self.name = label.isEmpty ? id : label
            self.fast = fast
            self.tested = tested
        }

        enum CodingKeys: String, CodingKey { case id, name, fast, tested }
        public init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            let id = try c.decode(String.self, forKey: .id)
            self.init(id: id, name: try c.decodeIfPresent(String.self, forKey: .name),
                      fast: try c.decodeIfPresent(Bool.self, forKey: .fast) ?? false,
                      tested: try c.decodeIfPresent(Bool.self, forKey: .tested) ?? false)
        }
    }

    /// The tool's arguments for a provider, nil when it has no list (Demo).
    /// Only models that see the screen and take tools can drive 2PixelPilot.
    /// `fresh` skips the saved copy of a public list (OpenRouter, a day old at most).
    public static func arguments(provider name: String, fresh: Bool = false) -> [String]? {
        let p = BrainLaunch.provider(named: name)
        return p.scripted ? nil : ["models", "--provider", p.vendor, "--vision", "--tools", "--json"] + (fresh ? ["--refresh"] : [])
    }

    public static func decode(_ data: Data) -> [Entry]? {
        struct Answer: Decodable { var models: [Entry] }
        return (try? JSONDecoder().decode(Answer.self, from: data))?.models.filter { !$0.id.isEmpty }
    }

    /// Why the list did not load: the tool's own `error:` line, in one sentence.
    public static func failure(stderr: String) -> String {
        let line = stderr.split(whereSeparator: \.isNewline).last { $0.hasPrefix("error: ") }
        guard let line else { return "Could not load the model list. Type a model name, or try again." }
        let why = line.dropFirst("error: ".count).trimmingCharacters(in: .whitespaces)
        return "Could not load the model list: \(why.prefix(200))"
    }

    public struct Option: Equatable, Identifiable, Sendable {
        public var id: String
        public var title: String
    }

    /// A submenu when `title` is not empty.
    public struct Group: Equatable, Identifiable, Sendable {
        public var title: String
        public var options: [Option]
        public var id: String { title }
    }

    /// Longer lists (OpenRouter) are split by the company before the "/".
    public static let longList = 30

    /// What the menu shows. The provider's default and the model in use are
    /// always there, also when the list has not loaded or no longer has them.
    public static func groups(_ entries: [Entry], provider name: String, selected: String,
                              picks: ModelPicks = .shared) -> [Group] {
        func option(_ id: String) -> Option { Option(id: id, title: title(id, in: entries, provider: name, picks: picks)) }
        let best = ModelChoice.preselectedModel(provider: name, picks: picks)
        let listed = Set(entries.map(\.id))
        var top: [Option] = []
        for id in [best, selected] where !id.isEmpty && !listed.contains(id) && !top.contains(where: { $0.id == id }) {
            top.append(option(id))
        }
        if entries.count <= longList {
            return [Group(title: "", options: top + entries.map { option($0.id) })]
        }
        for id in [best, selected] where listed.contains(id) && !top.contains(where: { $0.id == id }) {
            top.append(option(id))
        }
        var companies: [String: [Option]] = [:]
        for e in entries {
            let company = e.id.contains("/") ? String(e.id.prefix { $0 != "/" }) : "other"
            companies[company, default: []].append(option(e.id))
        }
        return [Group(title: "", options: top)] + companies.keys.sorted().map { Group(title: $0, options: companies[$0]!) }
    }

    /// The name people know, else the id. "default" is Codex's own choice.
    public static func title(_ id: String, in entries: [Entry], provider name: String,
                             picks: ModelPicks = .shared) -> String {
        let vendor = BrainLaunch.provider(named: name).vendor
        if vendor == "chatgpt", id == "default" { return "Codex default" }
        let shown = entries.first { $0.id == id }?.name ?? id
        // Only a benchmark result is a recommendation, never a plain default.
        return picks.defaultModel(vendor: vendor, fallback: "") == id ? shown + " (recommended)" : shown
    }

    /// Whether the Fast switch does something for this model. Unknown (no
    /// list yet, "default", a typed name) counts as yes: Codex ignores it for
    /// a model without Fast.
    public static func fastAvailable(provider name: String, model: String, entries: [Entry]) -> Bool {
        guard BrainLaunch.provider(named: name).vendor == "chatgpt" else { return false }
        return entries.first { $0.id == model }?.fast ?? true
    }

    /// `serve` arguments for the Fast switch: only for the ChatGPT plan, and
    /// always said, so "off" also wins over a Codex config set to fast.
    public static func speedArguments(provider name: String, fast: Bool) -> [String] {
        guard BrainLaunch.provider(named: name).vendor == "chatgpt" else { return [] }
        return ["--codex-speed", fast ? "fast" : "standard"]
    }
}
