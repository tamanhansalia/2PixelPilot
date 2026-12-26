import PixelPilotCore
import SwiftUI

/// Settings > Privacy & Safety > Memory: the switch, how the user wants 2PixelPilot to
/// work, every memory and earlier task with a way to forget it. A page of its
/// own: these are its groups, for a grouped form.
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
        Section {
            Toggle(isOn: $state.companion.memoryEnabled) {
                Text("Remember me and my tasks")
                Text(usesOwn ? Self.ownNote : Self.note)
            }
            .onAppear {
                old = state.memory.load()
                memories.refresh()
            }
        }
        if usesOwn { own } else { kept }
    }

    static let note = "Say \u{201C}remember that my boss is Sarah\u{201D}, or just mention it: after a request, the model you picked reads your words once more for facts worth keeping. 2PixelPilot also keeps your earlier tasks and how they ended. All of it stays on this Mac in ~/.pixelpilot/memories.json, readable by you alone; what helps with a request goes to that model with it. Passwords, PINs and card numbers are never kept."
    static let ownNote = "This brain keeps no memory itself, so 2PixelPilot keeps your recent tasks and stated preferences in ~/.pixelpilot/memory.json (readable by you alone). A short summary goes to the model you picked with each request."

    @ViewBuilder private var kept: some View {
        if let a = memories.answer {
            Section {
                if !a.enabled {
                    Text("Memory is off in the brain's config (memory = false), so nothing is kept or sent.")
                        .font(.callout).foregroundStyle(.secondary)
                }
                TextField("Instructions", text: $instructions,
                          prompt: Text("How 2PixelPilot should work for you, for example: keep answers short"), axis: .vertical)
                    .labelsHidden()
                    .lineLimit(2...6)
                    .onAppear { instructions = a.instructions }
                    .onChange(of: a.instructions) { _, saved in instructions = saved }
                if instructions != a.instructions {
                    LabeledContent("Not saved yet") {
                        Button("Save Instructions") {
                            memories.setInstructions(String(instructions.prefix(Memories.instructionsChars)))
                        }
                        .disabled(memories.working)
                    }
                }
            } header: { Text("Instructions") }
            Section {
                if a.facts.isEmpty {
                    Text("Nothing remembered about you yet.").foregroundStyle(.secondary)
                }
                ForEach(a.facts) { f in row(f.text, id: f.id) }
                HStack(spacing: 8) {
                    TextField("Add", text: $newFact, prompt: Text("For example: I use Arc for work"))
                        .labelsHidden()
                        .onSubmit(add)
                    Button("Add Memory", action: add)
                        .disabled(memories.working || newFact.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            } header: { Text("About You") }
            if !a.tasks.isEmpty {
                Section {
                    DisclosureGroup("Earlier tasks (\(a.tasks.count))", isExpanded: $showTasks) {
                        ForEach(a.tasks) { t in row(t.request, detail: t.result, id: t.id) }
                    }
                }
            }
            Section {
                LabeledContent {
                    Button("Forget Everything…", role: .destructive) { askClear = true }
                        .disabled(memories.working || a.isEmpty)
                        .confirmationDialog("Forget everything?", isPresented: $askClear, titleVisibility: .visible) {
                            Button("Forget everything", role: .destructive) { state.forgetEverything() }
                            Button("Cancel", role: .cancel) {}
                        } message: {
                            Text("Your instructions, every memory and every earlier task are deleted. This cannot be undone.")
                        }
                } label: {
                    Text("Forget everything")
                    Text("Deletes your instructions, every memory and every earlier task.")
                }
            }
        } else {
            Section { Text("Loading.").foregroundStyle(.secondary) }
        }
        if let why = memories.error {
            Section { Text(why).font(.callout).foregroundStyle(P.cutaway) }
        }
    }

    private func add() {
        let text = newFact.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        memories.add(text) { ok in if ok { newFact = "" } }  // refused: the text stays, with the reason below
    }

    private func row(_ text: String, detail: String = "", id: Int) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            VStack(alignment: .leading, spacing: 2) {
                Text(text).lineLimit(3).textSelection(.enabled)
                if !detail.isEmpty { Text(detail).font(.callout).foregroundStyle(.secondary).lineLimit(2) }
            }
            Spacer()
            Button("Forget") { memories.remove(id) }
                .disabled(memories.working)
                .accessibilityLabel("Forget: \(text)")
        }
    }

    /// The app's own memory, as before.
    @ViewBuilder private var own: some View {
        Section {
            if old.isEmpty {
                Text("Nothing remembered yet.").foregroundStyle(.secondary)
            } else {
                ForEach(old.preferences) { e in
                    LabeledContent("Preference") { Text(e.text).lineLimit(2).textSelection(.enabled) }
                }
                ForEach(old.tasks) { e in
                    LabeledContent("Task") { Text(e.text).lineLimit(1).truncationMode(.middle).textSelection(.enabled) }
                }
            }
        } header: { Text("Kept on This Mac") }
        Section {
            LabeledContent {
                Button("Clear Memory") {
                    state.clearMemory()
                    old = state.memory.load()
                }
                .disabled(old.isEmpty)
            } label: {
                Text("Clear memory")
                Text("Deletes the recent tasks and preferences kept here.")
            }
        }
    }
}
