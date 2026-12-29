import Foundation
import PixelPilotClient
import PixelPilotCore
import SwiftUI

/// Loads each provider's model list with the brain's `models` command, off
/// the main thread, one run per provider at a time. The provider's key goes
/// to that process as its environment, as for the brain; never as an argument.
final class ModelLists: ObservableObject {
    enum Status: Equatable { case loading, ready, failed(String) }
    struct Tool {
        var executable: String
        var arguments: [String]
        var environment: [String: String]
    }

    static let shared = ModelLists()
    @Published private(set) var entries: [String: [ModelList.Entry]] = [:]
    @Published private(set) var status: [String: Status] = [:]
    var timeout: TimeInterval = 45

    /// Runs off the main thread (it reads the Keychain); a fake tool in tests.
    var tool: (_ provider: String, _ arguments: [String]) throws -> Tool = { provider, arguments in
        let c = try BrainProcess.tool(arguments)
        let accounts = [BrainLaunch.provider(named: provider).keyAccount].compactMap { $0 }
        return Tool(executable: c.executable, arguments: c.arguments,
                    environment: BrainLaunch.childEnvironment(base: ProcessInfo.processInfo.environment,
                                                              keys: KeychainStore.keys(for: accounts)))
    }

    func load(_ provider: String, fresh: Bool = false) {
        guard status[provider] != .loading, let arguments = ModelList.arguments(provider: provider, fresh: fresh) else { return }
        status[provider] = .loading
        let tool = tool, timeout = timeout
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let (list, why) = Self.run({ try tool(provider, arguments) }, timeout: timeout)
            DispatchQueue.main.async {
                if let list, list.isEmpty, provider == ChatGPTPlan.providerName {
                    self?.status[provider] = .failed("Codex returned no compatible models. Check your ChatGPT sign-in and reload the list.")
                } else if let list {
                    self?.entries[provider] = list
                    self?.status[provider] = .ready
                } else {
                    self?.status[provider] = .failed(why)
                }
            }
        }
    }

    private static func run(_ tool: () throws -> Tool, timeout: TimeInterval) -> (list: [ModelList.Entry]?, why: String) {
        guard let t = try? tool() else { return (nil, BrainLaunch.notInstalledMessage) }
        let p = Process(), out = Pipe(), err = Pipe()
        p.executableURL = URL(fileURLWithPath: t.executable)
        p.arguments = t.arguments
        p.environment = t.environment
        p.standardOutput = out
        p.standardError = err
        p.standardInput = FileHandle.nullDevice
        guard (try? p.run()) != nil else { return (nil, ModelList.failure(stderr: "")) }
        let stop = DispatchWorkItem { if p.isRunning { p.terminate() } }
        DispatchQueue.global().asyncAfter(deadline: .now() + timeout, execute: stop)
        // Both pipes are read at once: a full one would block the tool.
        var said = Data()
        let reading = DispatchGroup()
        DispatchQueue.global().async(group: reading) {
            while let d = PipeRead.wait(err.fileHandleForReading) { said.append(d) }
        }
        var answer = Data()
        while let d = PipeRead.wait(out.fileHandleForReading) { answer.append(d) }
        reading.wait()
        p.waitUntilExit()
        stop.cancel()
        if p.terminationStatus == 0, let list = ModelList.decode(answer) { return (list, "") }
        return (nil, ModelList.failure(stderr: BrainLaunch.redact(String(decoding: said, as: UTF8.self),
                                                                  secrets: Array(t.environment.filter { $0.key.hasSuffix("_API_KEY") }.values))))
    }
}

/// The model menu: what the provider offers this user, or a typed name.
/// `apply` runs after each pick (Settings and onboarding restart the brain).
struct ModelMenu: View {
    @ObservedObject var state: AppState
    @ObservedObject var lists: ModelLists = .shared
    /// The side of the row it sits on: trailing in Settings, leading in onboarding.
    var side: HorizontalAlignment = .trailing
    var hint = "The models this provider offers you."
    var apply: () -> Void
    @ViewState private var typing = false

    private var entries: [ModelList.Entry] { lists.entries[state.provider] ?? [] }
    private var loadingFirstList: Bool { lists.status[state.provider] == .loading && entries.isEmpty }

    var body: some View {
        let providerToLoad = loadProvider
        VStack(alignment: side, spacing: 4) {
            HStack(spacing: 6) {
                if side == .trailing { loading }
                Menu(loadingFirstList ? "Loading models…" : ModelList.title(state.model, in: entries, provider: state.provider)) {
                    ForEach(ModelList.groups(entries, provider: state.provider, selected: state.model)) { g in
                        if g.title.isEmpty {
                            items(g.options)
                        } else {
                            Menu(g.title) { items(g.options) }
                        }
                    }
                    Divider()
                    Button("Type a model name") { typing = true }
                    Button("Reload the list") { lists.load(state.provider, fresh: true) }
                }
                .disabled(loadingFirstList)
                .fixedSize()
                .accessibilityLabel("Model")
                .accessibilityHint(hint)
                .accessibilityValue(ModelList.title(state.model, in: entries, provider: state.provider))
                if side != .trailing { loading }
            }
            if typing {
                TextField("Model name", text: $state.model).font(T.mono).textFieldStyle(.roundedBorder).frame(width: 230)
                    .onSubmit {
                        typing = false
                        apply()
                    }
            }
            if case .failed(let why) = lists.status[state.provider] {
                Text(why).font(T.callout).foregroundStyle(P.ink2).fixedSize(horizontal: false, vertical: true)
                Button("Retry") { lists.load(state.provider, fresh: true) }.buttonStyle(.link)
            }
        }
        // A ChatGPT login can finish while this provider is already selected.
        .task(id: providerToLoad) { if let providerToLoad { lists.load(providerToLoad) } }
        .onChange(of: state.provider) { _, _ in typing = false }
    }

    @ViewBuilder private var loading: some View {
        if lists.status[state.provider] == .loading { ProgressView().controlSize(.small) }
    }

    private var loadProvider: String? {
        if state.useChatGPTPlan { return state.chatgptSignIn.usable ? state.provider : nil }
        if let account = BrainLaunch.provider(named: state.provider).keyAccount, !state.keyIsSaved(account) { return nil }
        return state.provider
    }

    private func items(_ options: [ModelList.Option]) -> some View {
        ForEach(options) { o in
            Toggle(o.title, isOn: Binding(get: { state.model == o.id }, set: { _ in
                typing = false
                guard state.model != o.id else { return }
                state.model = o.id
                apply()
            }))
            // Settings uses a custom switch. Inside a macOS menu it creates
            // empty rows for the switch's spacer and button instead of a checkmark.
            .toggleStyle(.automatic)
        }
    }
}

/// "Fast" for a ChatGPT plan model.
struct ChatGPTFastRow: View {
    @ObservedObject var state: AppState
    @ObservedObject var lists: ModelLists = .shared

    var body: some View {
        if BrainLaunch.provider(named: state.provider).vendor == "chatgpt" {
            let works = ModelList.fastAvailable(provider: state.provider, model: state.model,
                                                entries: lists.entries[state.provider] ?? [])
            Toggle(isOn: $state.chatgptFast) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Fast")
                    Text(works ? "Answers sooner. Uses more of your ChatGPT plan." : "This model has no Fast speed.")
                        .font(T.callout).foregroundStyle(P.ink2)
                }
            }
            .disabled(!works)
        }
    }
}
