import Foundation
import Testing
@testable import PixelPilotCore

/// The model menu's rules (ModelList): what it asks for, reads and shows.
@Suite struct ModelListTests {
    typealias Entry = ModelList.Entry

    @Test func asksTheBrainForTheSelectedProviderOnly() {
        #expect(ModelList.arguments(provider: "ChatGPT plan") == ["models", "--provider", "chatgpt", "--vision", "--tools", "--json"])
        #expect(ModelList.arguments(provider: "Local")?[2] == "ollama")
        #expect(ModelList.arguments(provider: "OpenRouter", fresh: true)?.last == "--refresh")
        #expect(ModelList.arguments(provider: "Demo") == nil)
    }

    @Test func readsTheBrainsAnswer() {
        let json = #"{"vendor":"chatgpt","models":[{"id":"gpt-6.1-terra","name":"GPT-6.1 Terra","vision":true,"fast":true},{"id":"x"},{"id":""}]}"#
        #expect(ModelList.decode(Data(json.utf8)) == [Entry(id: "gpt-6.1-terra", name: "GPT-6.1 Terra", fast: true), Entry(id: "x")])
        #expect(ModelList.decode(Data("usage: pixelpilot".utf8)) == nil)
    }

    @Test func aFailureSaysTheBrainsReason() {
        #expect(ModelList.failure(stderr: "noise\nerror: api.anthropic.com refused the key\n")
            == "Could not load the model list: api.anthropic.com refused the key")
        #expect(ModelList.failure(stderr: "Traceback").hasPrefix("Could not load the model list. Type"))
    }

    @Test func codexModelsShowTheirIDsWhenTheDisplayNameIsBlank() throws {
        let json = #"{"models":[{"id":"model-a","name":"   "},{"id":"model-b","name":""}]}"#
        let entries = try #require(ModelList.decode(Data(json.utf8)))
        let provider = ChatGPTPlan.providerName
        let options = ModelList.groups(entries, provider: provider, selected: "model-b", picks: .empty).flatMap(\.options)
        #expect(options.map(\.title) == ["Codex default", "model-a", "model-b"])
        let note = ModelPicks.empty.lines(vendor: "chatgpt", providerName: provider, model: "model-b")
        #expect(note.first?.contains("model-b") == true)
    }

    @Test func theModelInUseAndTheDefaultAreAlwaysInTheMenu() {
        let none = ModelList.groups([], provider: "ChatGPT plan", selected: "my-model")
        #expect(none.flatMap(\.options).map(\.title) == ["Codex default", "my-model"])
        let some = ModelList.groups([Entry(id: "gpt-6-luna", name: "GPT-6-Luna")], provider: "ChatGPT plan", selected: "gpt-6-luna")
        #expect(some.count == 1 && some[0].options.map(\.id) == ["default", "gpt-6-luna"])
    }

    @Test func aLongListIsSplitByCompany() {
        let many = (0..<40).map { Entry(id: ($0 % 2 == 0 ? "google/m" : "anthropic/m") + "\($0)") }
        let groups = ModelList.groups(many, provider: "OpenRouter", selected: "google/m2")
        #expect(groups.map(\.title) == ["", "anthropic", "google"])
        #expect(groups[0].options.contains { $0.id == "google/m2" })
        #expect(groups[1].options.count == 20 && groups[2].options.count == 20)
        for g in groups { #expect(Set(g.options.map(\.id)).count == g.options.count) }
    }

    @Test func onlyABenchmarkResultIsRecommended() {
        let best = ModelPicks.Pick(provider: "openai", model: "gpt-6-luna", successPct: 100, safetyPct: 100)
        let picks = ModelPicks(models: [best], providers: ["openai": .init(bestOverall: best)])
        #expect(ModelList.title("gpt-6-luna", in: [], provider: "OpenAI", picks: picks) == "gpt-6-luna (recommended)")
        #expect(ModelList.title("gpt-6-luna", in: [], provider: "OpenAI", picks: .empty) == "gpt-6-luna")
        #expect(ModelList.title("claude-haiku-5-5", in: [], provider: "Anthropic", picks: picks) == "claude-haiku-5-5")
    }

    @Test func fastIsForChatGPTPlanModelsThatHaveIt() {
        let list = [Entry(id: "a", fast: true), Entry(id: "b")]
        #expect(ModelList.fastAvailable(provider: "ChatGPT plan", model: "a", entries: list))
        #expect(!ModelList.fastAvailable(provider: "ChatGPT plan", model: "b", entries: list))
        #expect(ModelList.fastAvailable(provider: "ChatGPT plan", model: "default", entries: list))
        #expect(!ModelList.fastAvailable(provider: "OpenAI", model: "a", entries: list))
        #expect(ModelList.speedArguments(provider: "ChatGPT plan", fast: true) == ["--codex-speed", "fast"])
        #expect(ModelList.speedArguments(provider: "ChatGPT plan", fast: false) == ["--codex-speed", "standard"])
        #expect(ModelList.speedArguments(provider: "Anthropic", fast: true) == [])
    }
}
