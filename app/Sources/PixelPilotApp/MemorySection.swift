import PixelPilotCore
import SwiftUI

/// Settings > Privacy > Memory: the switch, how the user wants 2PixelPilot to
/// work, every memory and earlier task with a way to forget it.
struct MemorySection: View {
    @ObservedObject var state: AppState
    @ObservedObject var memories: MemoriesModel
    @ViewState private var instructions = ""
    @ViewState private var newFact = ""
    @ViewState private var showTasks = false
    @ViewState private var askClear = false
    @ViewState private var old = MemoryStore.Contents()

    /// The app's own small memory is in use: the open brain keeps none, or
    /// the installed one cannot (older versions, a brain on another computer).
    var usesOwn: Bool { state.status == .connected ? state.brainMemory == nil : memories.unavailable }

    var body: some View {
        Section(header: FormHeader("Memory")) {
            Toggle(isOn: $state.companion.memoryEnabled) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Remember me and my tasks")
                    Text(usesOwn ? Self.ownNote : Self.note).font(T.callout).foregroundStyle(P.ink2)
                }
            }
            if usesOwn { own } else { kept }
        }
        .onAppear {
            old = state.memory.load()
            memories.refresh()
        }
    }

    static let note = "Say \u{201C}remember that my boss is Sarah\u{201D}, or just mention it: after a request, the model you picked reads your words once more for facts worth keeping. 2PixelPilot also keeps your earlier tasks and how they ended. All of it stays on this Mac in ~/.pixelpilot/memories.json, readable by you alone; what helps with a request goes to that model with it. Passwords, PINs and card numbers are never kept."
    static let ownNote = "This brain keeps no memory itself, so 2PixelPilot keeps your recent tasks and stated preferences in ~/.pixelpilot/memory.json (readable by you alone). A short summary goes to the model you picked with each request."

    @ViewBuilder private var kept: some View {
        if let a = memories.answer {
            if !a.enabled {
                Text("Memory is off in the brain's config (memory = false), so nothing is kept or sent.")
                    .font(T.callout).foregroundStyle(P.ink3)
            }
            TextField("Instructions", text: $instructions,
                      prompt: Text("How 2PixelPilot should work for you, for example: keep answers short"), axis: .vertical)
                .lineLimit(2...6)
                .onAppear { instructions = a.instructions }
                .onChange(of: a.instructions) { _, saved in instructions = saved }
            if instructions != a.instructions {
                Button("Save instructions") {
                    memories.setInstructions(String(instructions.prefix(Memories.instructionsChars)))
                }
                .disabled(memories.working)
            }
            if a.facts.isEmpty {
                Text("Nothing remembered about you yet.").font(T.callout).foregroundStyle(P.ink3)
            }
            ForEach(a.facts) { f in row(f.text, id: f.id) }
            TextField("Add", text: $newFact, prompt: Text("For example: I use Arc for work"))
                .onSubmit(add)
            Button("Add memory", action: add)
                .disabled(memories.working || newFact.trimmingCharacters(in: .whitespaces).isEmpty)
            if !a.tasks.isEmpty {
                DisclosureGroup("Earlier tasks (\(a.tasks.count))", isExpanded: $showTasks) {
                    ForEach(a.tasks) { t in row(t.request, detail: t.result, id: t.id) }
                }
            }
            Button("Forget everything", role: .destructive) { askClear = true }
                .disabled(memories.working || a.isEmpty)
                .confirmationDialog("Forget everything?", isPresented: $askClear, titleVisibility: .visible) {
                    Button("Forget everything", role: .destructive) { state.forgetEverything() }
                    Button("Cancel", role: .cancel) {}
                } message: {
                    Text("Your instructions, every memory and every earlier task are deleted. This cannot be undone.")
                }
        } else {
            Text("Loading.").font(T.callout).foregroundStyle(P.ink3)
        }
        if let why = memories.error { Text(why).font(T.callout).foregroundStyle(P.cutaway) }
    }

    private func add() {
        let text = newFact.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        memories.add(text) { ok in if ok { newFact = "" } }  // refused: the text stays, with the reason below
    }

    private func row(_ text: String, detail: String = "", id: Int) -> some View {
        HStack(alignment: .top) {
            VStack(alignment: .leading, spacing: 2) {
                Text(text).font(T.callout).lineLimit(3).textSelection(.enabled)
                if !detail.isEmpty { Text(detail).font(T.caption).foregroundStyle(P.ink3).lineLimit(2) }
            }
            Spacer()
            Button("Forget") { memories.remove(id) }
                .disabled(memories.working)
                .accessibilityLabel("Forget: \(text)")
        }
    }

    /// The app's own memory, as before.
    @ViewBuilder private var own: some View {
        if old.isEmpty {
            Text("Nothing remembered yet.").font(T.callout).foregroundStyle(P.ink3)
        } else {
            ForEach(old.preferences) { e in
                LabeledContent("Preference") { Text(e.text).font(T.callout).lineLimit(2).textSelection(.enabled) }
            }
            ForEach(old.tasks) { e in
                LabeledContent("Task") { Text(e.text).font(T.callout).lineLimit(1).truncationMode(.middle).textSelection(.enabled) }
            }
        }
        Button("Clear memory") {
            state.clearMemory()
            old = state.memory.load()
        }
        .disabled(old.isEmpty)
    }
}
