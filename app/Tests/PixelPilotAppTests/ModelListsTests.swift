import Foundation
import PixelPilotCore
import Testing
@testable import PixelPilotApp

/// The model menu's loader, driven by a fake `models` tool. No brain, no
/// network, no Keychain.
@MainActor
@Suite(.serialized) struct ModelListsTests {
    func lists(_ script: String, environment: [String: String] = [:]) -> ModelLists {
        let m = ModelLists()
        m.tool = { _, arguments in
            ModelLists.Tool(executable: "/bin/sh", arguments: ["-c", script, "tool"] + arguments, environment: environment)
        }
        return m
    }

    func finish(_ m: ModelLists, _ provider: String) async {
        for _ in 0..<500 where m.status[provider] == .loading { try? await Task.sleep(nanoseconds: 20_000_000) }
    }

    @Test func loadsTheProvidersModels() async {
        let m = lists(#"printf '{"models":[{"id":"%s","fast":true}]}' "$3""#)
        m.load("ChatGPT plan")
        #expect(m.status["ChatGPT plan"] == .loading)
        await finish(m, "ChatGPT plan")
        #expect(m.status["ChatGPT plan"] == .ready)
        #expect(m.entries["ChatGPT plan"] == [ModelList.Entry(id: "chatgpt", fast: true)])
    }

    @Test func aFailureKeepsTheLastListAndNeverShowsTheKey() async {
        let m = lists(#"printf '{"models":[{"id":"a"}]}'"#)
        m.load("Anthropic")
        await finish(m, "Anthropic")
        m.tool = lists(#"echo "error: refused $ANTHROPIC_API_KEY" >&2; exit 1"#, environment: ["ANTHROPIC_API_KEY": "plainsecretvalue"]).tool
        m.load("Anthropic")
        await finish(m, "Anthropic")
        #expect(m.status["Anthropic"] == .failed("Could not load the model list: refused [redacted]"))
        #expect(m.entries["Anthropic"]?.map(\.id) == ["a"])
    }

    @Test func aToolThatHangsIsStopped() async {
        let m = lists("exec sleep 30")
        m.timeout = 0.3
        m.load("OpenAI")
        await finish(m, "OpenAI")
        guard case .failed = m.status["OpenAI"] else { return #expect(Bool(false), "still loading") }
    }

    @Test func theDemoModelHasNoList() {
        let m = lists("exit 1")
        m.load("Demo")
        #expect(m.status["Demo"] == nil)
    }
}
