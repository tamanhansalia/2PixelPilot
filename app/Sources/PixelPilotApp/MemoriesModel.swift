import AppKit
import PixelPilotClient
import PixelPilotCore

/// The brain's memory for Settings and the popover's Undo: runs its
/// `memory --json` with the brain's own Python (the bundled one first), one at
/// a time and off the main thread, and keeps what it answered.
final class MemoriesModel: ObservableObject {
    @Published private(set) var answer: Memories.Answer?
    @Published private(set) var error: String?
    /// The installed brain has no memory of its own (an older one, or none).
    @Published private(set) var unavailable = false
    @Published private var pending = 0
    var working: Bool { pending > 0 }
    private let work = DispatchQueue(label: "io.github.tamanhansalia.pixelpilot.memories")
    /// Runs the command and gives its output; tests replace it.
    var runner: ([String]) -> Data?

    init(appPath: String = Bundle.main.bundleURL.path) {
        runner = { arguments in
            guard let cmd = try? BrainLaunch.pythonCommand(
                arguments, install: BrainProcess.readInstall(), bundlePath: appPath,
                uvCandidates: BrainProcess.uvCandidates, exists: { FileManager.default.fileExists(atPath: $0) })
            else { return nil }
            return UpdateCheck.Runner(command: cmd).run(arguments, timeout: 30)
        }
    }

    func refresh() { run(Memories.listArguments) }
    func add(_ text: String, done: @escaping (Bool) -> Void = { _ in }) { run(Memories.addArguments(text), done: done) }
    func remove(_ id: Int) { run(Memories.removeArguments(id)) }
    func undo(_ id: Int) { run(Memories.undoArguments(id)) }
    func setInstructions(_ text: String, done: @escaping (Bool) -> Void = { _ in }) {
        run(Memories.instructionsArguments(text), done: done)
    }
    func clear(done: @escaping (Bool) -> Void = { _ in }) { run(Memories.clearArguments, done: done) }

    private func run(_ arguments: [String], done: @escaping (Bool) -> Void = { _ in }) {
        pending += 1
        let runner = self.runner
        work.async { [weak self] in
            let got = runner(arguments).flatMap(Memories.parse)
            DispatchQueue.main.async {
                guard let self else { return }
                self.pending -= 1
                if let got {
                    self.answer = got
                    self.error = got.ok ? nil : got.error
                    self.unavailable = false
                } else if self.answer == nil {
                    self.unavailable = true  // it never answered: the app's own memory is what there is
                } else {
                    self.error = "The brain did not answer. Try again in a moment."
                }
                done(got?.ok == true)
            }
        }
    }
}
