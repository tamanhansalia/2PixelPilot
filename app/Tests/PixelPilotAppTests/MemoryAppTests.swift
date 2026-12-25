import Foundation
import Testing
@testable import PixelPilotApp
@testable import PixelPilotClient
@testable import PixelPilotCore

/// Who keeps the memory: a brain that says it does, or (older brains) the app
/// as before; and Undo for what was just saved. No brain runs and no real
/// memory file is touched.
@MainActor @Suite struct MemoryAppTests {
    private final class Runs: @unchecked Sendable {
        private let lock = NSLock()
        private var list: [[String]] = []
        func add(_ a: [String]) { lock.withLock { list.append(Array(a.dropFirst(Memories.module.count))) } }
        var all: [[String]] { lock.withLock { list } }
    }

    private struct Setup {
        let state: AppState
        let session: ClientSession
        let runs: Runs
        let sent: () -> [Envelope]
        let folder: URL
    }

    /// A connected session of a brain that reports `memory`.
    private func connected(memory: Bool?, before: (AppState) -> Void = { _ in }) -> Setup {
        KeychainStore.service = "io.github.tamanhansalia.pixelpilot.onboarding-tests"
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent("pixelpilot-memory-\(UUID().uuidString)")
        let suite = "io.github.tamanhansalia.pixelpilot.app.memory-tests-\(UUID().uuidString)"
        let store = UserDefaults(suiteName: suite)!
        defer { store.removePersistentDomain(forName: suite) }
        let state = AppState(store: store, memory: MemoryStore(directory: folder))
        state.persistsHistory = false
        state.keyIsSaved = { _ in false }
        state.chatgptSignIn = .chatgpt
        state.provider = "Demo"
        state.consent = Disclosure.Consent(accepted: Set(state.recipients(includeLive: true)))
        let runs = Runs()
        state.memories.runner = { arguments in
            runs.add(arguments)
            return Data(#"{"ok": true, "error": null, "instructions": "", "facts": [], "tasks": [], "enabled": true}"#.utf8)
        }
        before(state)
        let session = ClientSession(config: SessionConfig())
        var sent: [Envelope] = []
        session.connection.sentTap = { sent.append($0) }
        state.session = session
        state.wire(session)
        var created = SessionCreated(session: "s_1", brain: "pixelpilot/0.3", provider: "fake:demo", decider: "local")
        created.stt = "off"
        created.memory = memory
        session.events.connected(created)
        return Setup(state: state, session: session, runs: runs, sent: { sent.filter { $0.type == EventType.memorySet } },
                     folder: folder)
    }

    private func finish(_ m: MemoriesModel) async throws {
        for _ in 0..<200 where m.working { try await Task.sleep(nanoseconds: 5_000_000) }
        #expect(!m.working)
    }

    private let task = TaskUpdated(taskID: "1", state: "active", title: "remember that I use Arc", origin: "user")

    @Test func aBrainThatKeepsTheMemoryIsTurnedOnAndTheAppKeepsNone() {
        let t = connected(memory: true)
        #expect(t.state.status == .connected && t.state.brainMemory == true)
        #expect(t.sent().map { $0.data["enabled"]?.bool } == [true])
        t.state.taskUpdated(task)
        #expect(t.state.memory.contents.isEmpty && !FileManager.default.fileExists(atPath: t.folder.path))
        t.state.companion.memoryEnabled = false
        #expect(t.sent().last?.data["enabled"]?.bool == false)
    }

    @Test func anOlderBrainGetsTheAppsOwnMemoryAsBefore() {
        let t = connected(memory: nil)
        #expect(t.sent().map { $0.data["text"]?.string } == [""] && t.sent().first?.data["enabled"] == nil)
        t.state.taskUpdated(task)
        #expect(t.state.memory.contents.preferences.map(\.text) == ["I use Arc"])
        #expect(t.sent().last?.data["text"]?.string?.contains("I use Arc") == true)
        try? FileManager.default.removeItem(at: t.folder)
    }

    @Test func memoryTurnedOffInTheConfigStaysOff() {
        let t = connected(memory: false)
        t.state.taskUpdated(task)
        #expect(t.sent().isEmpty && t.state.memory.contents.isEmpty)
    }

    @Test func theFirstDryRunTeachesNothing() {
        let t = connected(memory: true) { $0.forcedMode = .dryRun }
        #expect(t.sent().map { $0.data["enabled"]?.bool } == [false])
    }

    @Test func whatWasSavedShowsWithUndo() async throws {
        let t = connected(memory: true)
        t.session.events.memory(MemoryUpdated(action: "saved", items: [.init(id: 7, text: "My boss is Sarah")]))
        #expect(t.state.memoryNotice?.line == "Remembered: My boss is Sarah")
        t.state.undoMemory()
        #expect(t.state.memoryNotice == nil)
        try await finish(t.state.memories)
        #expect(t.runs.all == [["list"], ["undo", "7"]])
        // Forgetting takes the old notice away.
        t.session.events.memory(MemoryUpdated(action: "saved", items: [.init(id: 8, text: "x")]))
        t.session.events.memory(MemoryUpdated(action: "forgotten"))
        #expect(t.state.memoryNotice == nil)
        try await finish(t.state.memories)
    }

    @Test func forgettingEverythingAlsoClearsTheAppsOwnFile() async throws {
        let t = connected(memory: true)
        t.state.memory.record(task: "remember that I use Arc")
        #expect(FileManager.default.fileExists(atPath: t.state.memory.url.path))
        t.state.forgetEverything()
        try await finish(t.state.memories)
        #expect(t.runs.all == [["clear"]] && t.state.memory.contents.isEmpty)
        #expect(!FileManager.default.fileExists(atPath: t.state.memory.url.path))
        try? FileManager.default.removeItem(at: t.folder)
    }

    @Test func aBrainWithoutTheCommandFallsBackToTheAppsOwnMemory() async throws {
        let m = MemoriesModel()
        m.runner = { _ in Data("usage: pixelpilot [-h]".utf8) }
        m.refresh()
        try await finish(m)
        #expect(m.unavailable && m.answer == nil && m.error == nil)
    }
}
