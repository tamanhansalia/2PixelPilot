import Foundation
import Testing
@testable import PixelPilotCore

/// The brain's memory as Settings and the popover read it.
@Suite struct MemoriesTests {
    @Test func runsTheBrainsMemoryCommand() {
        #expect(Memories.listArguments == ["-m", "pixelpilot.cli", "memory", "--json", "list"])
        // "--" ends the options, so a memory that starts with a dash is still one.
        #expect(Memories.addArguments("--config=/tmp/x").suffix(3) == ["add", "--", "--config=/tmp/x"])
        #expect(Memories.instructionsArguments("").suffix(3) == ["instructions", "--", ""])
        #expect(Memories.removeArguments(4).suffix(2) == ["remove", "4"])
        #expect(Memories.undoArguments(4).suffix(2) == ["undo", "4"])
        #expect(Memories.clearArguments.last == "clear")
    }

    @Test func readsTheBrainsAnswer() throws {
        let out = Data("""
        warning: something else
        {"ok": true, "error": null, "instructions": "Be brief", "facts": [{"id": 2, "text": "My boss is Sarah", "source": "said", "at": 1800000000.5}], "tasks": [{"id": 3, "request": "export the report", "result": "Saved report.pdf", "end": "done", "at": 1800000000}], "enabled": true}
        """.utf8)
        let a = try #require(Memories.parse(out))
        #expect(a.ok && a.enabled && a.error == nil && !a.isEmpty)
        #expect(a.facts.map(\.text) == ["My boss is Sarah"] && a.tasks.first?.result == "Saved report.pdf")
        let refused = try #require(Memories.parse(Data(
            #"{"ok": false, "error": "never saved", "instructions": "", "facts": [], "tasks": [], "enabled": false}"#.utf8)))
        #expect(!refused.ok && refused.error == "never saved" && refused.isEmpty && !refused.enabled)
        // An older brain prints its usage and no JSON.
        #expect(Memories.parse(Data("usage: pixelpilot [-h]".utf8)) == nil)
        #expect(Memories.parse(Data()) == nil)
    }

    @Test func onlySomethingSavedOffersUndo() throws {
        let saved = try #require(Memories.Notice(MemoryUpdated(action: "saved", items: [
            .init(id: 4, text: "My wife is Priya"), .init(id: 5, text: "I use Arc"),
        ])))
        #expect(saved.ids == [4, 5] && saved.line == "Remembered: My wife is Priya · I use Arc")
        let changed = try #require(Memories.Notice(MemoryUpdated(action: "updated", items: [.init(id: 4, text: "x")])))
        #expect(changed.line == "Memory updated: x")
        #expect(Memories.Notice(MemoryUpdated(action: "forgotten")) == nil)
        #expect(Memories.Notice(MemoryUpdated(action: "cleared")) == nil)
        #expect(Memories.Notice(MemoryUpdated(action: "saved")) == nil)
    }
}
