import Foundation

/// Which installed app did the user mean?
///
/// Speech arrives spelled the way the recognizer heard it: "chat GPT" for
/// ChatGPT, "Grogboat" for Grok Bot, "Cloud" for Claude. This compares the
/// sound of what was said with the names of the apps on this computer. There
/// is no list of apps or of known mistakes: the only names it knows are the
/// ones it is given.
///
/// Pure, so tests need no real apps. Used only after an exact name found
/// nothing, so an app called by its own name always wins.
public enum AppNameMatch {
    public struct App: Equatable, Sendable {
        public let path: String
        /// Every name the app goes by, the one to show first.
        public let names: [String]
        /// In the Dock or running: an app this user surely has in mind.
        public let familiar: Bool

        public init(path: String, names: [String], familiar: Bool = false) {
            self.path = path
            self.names = names
            self.familiar = familiar
        }
    }

    public struct Result: Equatable, Sendable {
        /// Best first, at most `maxNear`.
        public let near: [App]
        /// The first one can be opened without asking.
        public let sure: Bool

        public static let none = Result(near: [], sure: false)
    }

    public static let maxNear = 3
    static let maxLength = 60

    /// How alike two names must sound (0 to 1) before the first is opened
    /// without asking: for an app in the Dock or running, and for any other.
    /// Measured on spoken app names and on the names of apps that are not
    /// installed (see AppNameMatchTests): lower lets a wrong app open.
    static let sureFamiliar = 0.88
    static let sureOther = 0.92
    /// The next app must be at least this much less alike.
    static let lead = 0.08
    /// Below this an app is not worth naming.
    static let worthNaming = 0.62

    public static func find(_ said: String, in apps: [App]) -> Result {
        let query = words(said)
        guard !query.isEmpty, said.count <= maxLength else { return .none }
        var scored: [(app: App, score: Double)] = []
        for app in apps {
            let score = app.names.map { likeness(query, words($0)) }.max() ?? 0
            if score >= worthNaming { scored.append((app, score)) }
        }
        // Best first; among equals the one the user has at hand, then the
        // shorter name (Antigravity before Antigravity IDE).
        scored.sort {
            if abs($0.score - $1.score) > 0.001 { return $0.score > $1.score }
            if $0.app.familiar != $1.app.familiar { return $0.app.familiar }
            return ($0.app.names.first?.count ?? 0) < ($1.app.names.first?.count ?? 0)
        }
        guard let best = scored.first else { return .none }
        let near = Array(scored.prefix(maxNear).map(\.app))
        // "Open file" is not Bluetooth File Exchange: a word that is only a
        // small part of a long name is a guess, unless the app is at hand.
        let guess = !best.app.familiar && best.score < 0.95 && best.app.names.allSatisfy {
            query.joined().count * 4 < words($0).joined().count
        }
        // Nor is "contact us" Contacts: the name is there without the last
        // word said, so that word means something else.
        let more = !best.app.familiar && best.score < 0.999 && query.count > 1 && best.app.names.contains {
            alike(sounds(query.dropLast()), sounds(words($0))) >= sureFamiliar
        }
        guard !guess, !more else { return Result(near: near, sure: false) }
        let needed = best.app.familiar ? sureFamiliar : sureOther
        guard best.score >= needed - 0.001 else { return Result(near: near, sure: false) }
        // An app at hand is not held back by one that is not, unless that one
        // fits just as well ("studio": OBS Studio, Meld Studio, VoiceStudio).
        // Nor by a longer name that starts with this one, when no more was
        // said than this one ("ante gravity": Antigravity, not Antigravity IDE).
        let rival = scored.dropFirst().first {
            (!best.app.familiar || $0.app.familiar || $0.score >= best.score - 0.001)
                && !(extends($0.app, best.app) && saidShorter(query, best.app, than: $0.app))
        }
        let clear = rival.map { best.score - $0.score >= lead } ?? true
        return Result(near: near, sure: clear || best.score >= 0.999)
    }

    /// What was said is closer in length to `app`'s name than to `longer`'s.
    private static func saidShorter(_ query: [String], _ app: App, than longer: App) -> Bool {
        let n = sounds(query).count
        func off(_ a: App) -> Int { a.names.map { abs(sounds(words($0)).count - n) }.min() ?? .max }
        return off(app) < off(longer)
    }

    /// One of `longer`'s names is one of `app`'s with more words after it.
    private static func extends(_ longer: App, _ app: App) -> Bool {
        app.names.contains { short in
            let s = words(short)
            return longer.names.contains { let l = words($0); return l.count > s.count && Array(l.prefix(s.count)) == s }
        }
    }

    // MARK: - how alike

    /// 1: the same sounds. A name said only in part ("Meld" for Meld Studio)
    /// counts a little less than the whole name.
    static func likeness(_ query: [String], _ name: [String]) -> Double {
        guard !query.isEmpty, !name.isEmpty else { return 0 }
        // Spelled the same but for spaces, dots and capitals.
        if query.joined() == name.joined() { return 1 }
        // Spelled another way but sounding the same: a hair less, so the app
        // spelled that way comes first.
        let whole = min(0.99, alike(sounds(query), sounds(name)))
        guard query.count < name.count else { return whole }
        // Whole words of a longer name, from any word on, in order.
        var part = 0.0
        for start in 0...(name.count - query.count) {
            let some = Array(name[start..<(start + query.count)])
            let same = some.joined() == query.joined() ? 1 : alike(sounds(query), sounds(some))
            // The first words of a name stand for it better than the last:
            // "editor" or "assistant" may be anything on the screen, so
            // Script Editor and Migration Assistant open by their last word
            // only when they are at hand (`sureOther`).
            part = max(part, same * (start == 0 ? 0.94 : 0.915))
        }
        // One or two letters, or one sound, are no part of a name worth opening.
        return query.joined().count < 3 || sounds(query).count < 2 ? whole : max(whole, part)
    }

    /// "T3 Code (Nightly)" -> ["3" as said, ...]: lower case, no accents,
    /// "GitHubDesktop" split at its capitals, numbers as they are said.
    static func words(_ text: String) -> [String] {
        let plain = text.folding(options: [.diacriticInsensitive, .widthInsensitive], locale: nil)
        var out: [String] = [], word = ""
        var before: Character?
        func end() {
            if !word.isEmpty { out.append(word.lowercased()) }
            word = ""
        }
        for c in plain {
            defer { before = c }
            guard c.isLetter || c.isNumber else {
                // "What's", "what’s": one word.
                if c != "'" && c != "’" { end() }
                continue
            }
            if let b = before, (c.isUppercase && b.isLowercase) || c.isNumber != b.isNumber { end() }
            word.append(c)
        }
        end()
        return out.map { numbers[$0] ?? $0 }
    }

    /// Digits and number words are one thing to the ear.
    private static let numbers = [
        "0": "zero", "1": "one", "2": "two", "3": "three", "4": "four", "5": "five",
        "6": "six", "7": "seven", "8": "eight", "9": "nine", "10": "ten",
    ]

    // MARK: - sounds

    /// The words as a row of sounds: consonants by how they are said ("c" in
    /// "chat", "cloud" and "cell"), runs of vowels as one vowel.
    static func sounds(_ words: [String]) -> [Character] {
        var out: [Character] = []
        for word in words {
            let isSpelled = !word.contains(where: vowels.contains) && word.count <= 5
            // A sound that ends one word and begins the next is said once.
            for s in isSpelled ? Array(word) : sounds(ofWord: Array(word)) {
                if s == out.last, !isSpelled { continue }
                out.append(s)
            }
        }
        return out
    }

    private static let vowels: Set<Character> = ["a", "e", "i", "o", "u", "y"]

    private static func sounds(ofWord w: [Character]) -> [Character] {
        var out: [Character] = []
        var i = 0
        func at(_ k: Int) -> Character? { k >= 0 && k < w.count ? w[k] : nil }
        func add(_ s: Character) { if out.last != s { out.append(s) } }
        while i < w.count {
            let c = w[i], next = at(i + 1)
            var used = 1
            switch c {
            case "c":
                // "chrome", "chloe": a "k" before "r" and "l".
                if next == "h" { add(at(i + 2) == "r" || at(i + 2) == "l" ? "k" : "C"); used = 2 }
                else if next == "k" { add("k"); used = 2 }
                else if let n = next, "eiy".contains(n) { add("s") }
                else { add("k") }
            case "g":
                if next == "h", i > 0 { used = 2 } // "right", "through"
                else { add("g") }
            case "p" where next == "h": add("f"); used = 2
            case "s" where next == "h": add("S"); used = 2
            case "t" where next == "h": add("t"); used = 2
            case "w" where next == "h": add("w"); used = 2
            case "w" where next == "r" && i == 0: add("r"); used = 2
            case "k" where next == "n" && i == 0: add("n"); used = 2
            case "q": add("k")
            case "x":
                if i == 0 { add("s") } else { add("k"); add("s") }
            case "h":
                if i == 0 { add("h") } // silent, or part of the vowel, elsewhere
            case "w" where i > 0 && vowels.contains(w[i - 1]): break // "claw", "window": part of the vowel
            case "y" where i == 0: add("y")
            case _ where vowels.contains(c):
                let lastE = c == "e" && i == w.count - 1 && i > 1 && !vowels.contains(w[i - 1])
                if !lastE { // "Claude", "Groke": not said
                    // One sound per run of vowels, named after its first;
                    // "ee" and "ea" are the "i" of "machine".
                    if let last = out.last, vowels.contains(last), i > 0, vowels.contains(w[i - 1]) { break }
                    out.append(c == "y" || (c == "e" && (next == "e" || next == "a")) ? "i" : c)
                }
            default: add(c)
            }
            i += used
        }
        return out
    }

    /// 1 - (cost of turning one row of sounds into the other) / its length.
    static func alike(_ a: [Character], _ b: [Character]) -> Double {
        guard !a.isEmpty, !b.isEmpty else { return 0 }
        /// "note" for Notes: a last "s" is easily lost, or heard where there is none.
        func drop(_ s: [Character], _ k: Int) -> Double { s[k] == "s" && k > 1 && k == s.count - 1 ? 0.3 : dropCost(s[k]) }
        var above: [Double] = [], row = [0.0]
        for j in b.indices { row.append(row[j] + drop(b, j)) }
        for (i, x) in a.enumerated() {
            var next = [row[0] + drop(a, i)]
            for (j, y) in b.enumerated() {
                var cost = min(row[j] + swapCost(x, y), row[j + 1] + drop(a, i), next[j] + drop(b, j))
                // "GTP" for GPT.
                if i > 0, j > 0, x == b[j - 1], y == a[i - 1] { cost = min(cost, above[j - 1] + 0.6) }
                next.append(cost)
            }
            // The first sound is the one people get right: a different one counts double.
            if i == 0 { for j in 1..<next.count { next[j] += swapCost(x, b[0]) >= 1 ? 1 : 0 } }
            (above, row) = (row, next)
        }
        return max(0, 1 - row.last! / Double(max(a.count, b.count)))
    }

    private static func dropCost(_ s: Character) -> Double { vowels.contains(s) || s == "h" ? 0.5 : 1 }

    /// Pairs that sound alike, and that recognizers and accents mix up.
    private static let close: [Set<Character>] = [
        ["b", "p"], ["d", "t"], ["g", "k"], ["v", "f"], ["z", "s"], ["j", "C"], ["C", "S"], ["s", "S"],
        ["v", "w"], ["m", "n"], ["g", "j"], ["j", "z"], ["v", "b"],
    ]

    /// Short stops, told apart only by a click of the tongue ("Gropbot").
    private static let stops: Set<Character> = ["p", "t", "k", "b", "d", "g"]

    private static func swapCost(_ x: Character, _ y: Character) -> Double {
        if x == y { return 0 }
        if vowels.contains(x), vowels.contains(y) { return 0.3 }
        if close.contains([x, y]) { return 0.3 }
        return stops.contains(x) && stops.contains(y) ? 0.7 : 1
    }
}
