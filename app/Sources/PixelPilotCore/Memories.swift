import Foundation

/// The user's memory: facts about them, how they want 2PixelPilot to work, and
/// their earlier tasks. The brain keeps it (its `memory` command,
/// src/pixelpilot/memory); Settings > Privacy & Safety shows and edits it through that
/// command with `--json`, as with the per-app notes (AppNotes.swift).
public enum Memories {
    public struct Fact: Decodable, Equatable, Sendable, Identifiable {
        public var id: Int
        public var text: String
        /// "said", "learned", "added" or "imported".
        public var source: String
        /// Unix time; 0 when unknown.
        public var at: Double
    }

    public struct PastTask: Decodable, Equatable, Sendable, Identifiable {
        public var id: Int
        public var request: String
        public var result: String
        public var end: String
        public var at: Double
    }

    /// What `memory --json` prints: the outcome, and everything remembered.
    public struct Answer: Decodable, Equatable, Sendable {
        public var ok: Bool
        public var error: String?
        public var instructions: String
        public var facts: [Fact]
        public var tasks: [PastTask]
        /// false: the brain's config turns memory off.
        public var enabled: Bool

        public var isEmpty: Bool { instructions.isEmpty && facts.isEmpty && tasks.isEmpty }
    }

    /// What was just saved, for the popover's Undo.
    public struct Notice: Equatable, Sendable {
        public var ids: [Int]
        public var line: String

        /// nil when nothing was saved: forgetting has its own answer.
        public init?(_ m: MemoryUpdated) {
            guard m.action == "saved" || m.action == "updated", !m.items.isEmpty else { return nil }
            ids = m.items.map(\.id)
            line = (m.action == "saved" ? "Remembered: " : "Memory updated: ") + m.items.map(\.text).joined(separator: " · ")
        }
    }

    /// The last JSON line of the tool's output, or nil (an older brain has no
    /// `memory` command and prints none).
    public static func parse(_ output: Data) -> Answer? {
        let lines = String(decoding: output, as: UTF8.self).split(separator: "\n")
        guard let last = lines.last(where: { $0.hasPrefix("{") }) else { return nil }
        return try? JSONDecoder().decode(Answer.self, from: Data(last.utf8))
    }

    public static let module = ["-m", "pixelpilot.cli", "memory", "--json"]
    public static var listArguments: [String] { module + ["list"] }
    // "--" ends the options: a memory that starts with "-" is still read as one.
    public static func addArguments(_ text: String) -> [String] { module + ["add", "--", text] }
    public static func removeArguments(_ id: Int) -> [String] { module + ["remove", String(id)] }
    public static func undoArguments(_ id: Int) -> [String] { module + ["undo", String(id)] }
    public static func instructionsArguments(_ text: String) -> [String] { module + ["instructions", "--", text] }
    public static var clearArguments: [String] { module + ["clear"] }

    /// MAX_INSTRUCTIONS_CHARS and MAX_FACT_CHARS in src/pixelpilot/memory.
    public static let instructionsChars = 1_500
    public static let factChars = 300
}
