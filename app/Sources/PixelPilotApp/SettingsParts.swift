import PixelPilotCore
import SwiftUI

/// A System Settings style icon: a white symbol on a coloured rounded square.
struct IconTile: View {
    let symbol: String
    let color: Color
    var size: CGFloat = 20
    var body: some View {
        Image(systemName: symbol)
            .font(.system(size: size * 0.52, weight: .semibold))
            .foregroundStyle(.white)
            .frame(width: size, height: size)
            .background(RoundedRectangle(cornerRadius: size * 0.24, style: .continuous).fill(color))
            .accessibilityHidden(true)
    }
}

/// A Settings page's icon.
struct PaneIcon: View {
    let pane: SettingsView.Pane
    var size: CGFloat = 20
    var body: some View { IconTile(symbol: pane.symbol, color: pane.tile, size: size) }
}

/// A row's name with one line under it and, as in the lists of System
/// Settings, an icon tile in front.
struct SettingName: View {
    let title: String
    var detail: String?
    var symbol: String?
    var tile = Color(nsColor: .systemGray)

    var body: some View {
        HStack(spacing: 10) {
            if let symbol { IconTile(symbol: symbol, color: tile, size: 26) }
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                if let detail {
                    Text(detail).font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .accessibilityElement(children: .combine)
    }
}

/// The sidebar's search: every setting by the name its row shows, and the
/// page it is on.
enum SettingsSearch {
    struct Hit: Identifiable, Equatable {
        let title: String
        let pane: SettingsView.Pane
        var sub: SettingsView.Sub?
        var id: String { "\(pane.rawValue)/\(sub?.rawValue ?? "")/\(title)" }
        /// Where it is, under the name: "Privacy & Safety > Memory".
        var place: String { sub.map { "\(pane.rawValue) > \($0.rawValue)" } ?? pane.rawValue }
    }

    static let index: [Hit] = names(.general, [
        "Open at login", "Check for updates daily", "Show the companion", "Follow my cursor", "Pointer speed",
        "Let 2PixelPilot draw on my screen", "Let the model see its drawings", "Written answers", "Keyboard shortcuts", "Talk (hold)",
        "Open the command box", "Stop everything", "Confirm / cancel", "Diagnostic report", "First-run setup",
        "Version", "Credits",
    ]) + names(.models, [
        "Provider", "Model", "Fast", "Use my ChatGPT plan", "API keys", "Brain address", "Start the brain automatically",
    ]) + names(.voice, [
        "Microphone", "Language", "Format", "Use a speech server on this Mac", "Speech recognition",
        "Understand speech with", "Models on this Mac", "Speak replies", "Voice engine", "Voice", "Rate",
        "Play sample", "Gemini Live", "Live voice", "Hands-free Drive",
    ]) + names(.privacy, [
        "Mode", "Speed", "Ask before sending, deleting, paying or entering a password", "Manual approval timeout",
        "Auto-approve after countdown", "Allow Drive mode",
        "Pointer tolerance", "Stop everything", "Share", "App to share (Private mode)", "Sent to",
        "Hide password managers", "Let the model see 2PixelPilot", "Screen Recording", "Accessibility", "Microphone",
    ]) + names(.privacy, sub: .memory, [
        "Memory", "Remember me and my tasks", "Instructions", "Earlier tasks", "Forget everything",
    ]) + names(.privacy, sub: .appNotes, ["Notes for one app"])

    private static func names(_ pane: SettingsView.Pane, sub: SettingsView.Sub? = nil, _ titles: [String]) -> [Hit] {
        titles.map { Hit(title: $0, pane: pane, sub: sub) }
    }

    /// The settings a search finds: by their own name, or all of a page by
    /// the page's name. nil while the field is empty (the sidebar shows the pages).
    static func hits(_ query: String) -> [Hit]? {
        let term = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !term.isEmpty else { return nil }
        return index.filter {
            $0.title.localizedCaseInsensitiveContains(term) || $0.place.localizedCaseInsensitiveContains(term)
        }
    }
}

/// Privacy & Safety > Notes for One App (#143): the brain keeps the notes and
/// sends an app's notes only while that app is the one 2PixelPilot works in
/// or the one in front.
struct AppNotesPage: View {
    @ObservedObject var state: AppState
    @StateObject private var appNotes = AppNotesModel()
    @ViewState private var noteApp = ""
    @ViewState private var noteText = ""
    /// The app whose notes Remove is about to delete (asks first).
    @ViewState private var removeNotesApp: String?

    var body: some View {
        Form {
            Section {
                if !appNotes.answer.enabled {
                    Text("Notes are off in the brain's config (app_notes = false), so none are sent.")
                        .font(.callout).foregroundStyle(.secondary)
                }
                if appNotes.answer.appNames.isEmpty {
                    Text("No notes yet.").foregroundStyle(.secondary)
                }
                ForEach(appNotes.answer.appNames, id: \.self) { app in
                    LabeledContent(app) {
                        HStack(alignment: .top, spacing: 10) {
                            VStack(alignment: .trailing, spacing: 2) {
                                // Keyed by position, never by the text: two equal notes
                                // would make SwiftUI log a fault that quotes them.
                                ForEach(Array((appNotes.answer.apps[app] ?? []).enumerated()), id: \.offset) { _, line in
                                    Text(line).lineLimit(2).textSelection(.enabled)
                                }
                            }
                            Button("Remove…") { removeNotesApp = app }
                                .disabled(appNotes.working)
                                .accessibilityLabel("Remove the notes for \(app)")
                        }
                    }
                }
            } header: {
                Text("Notes")
            } footer: {
                Text("Instructions the model follows in one app only, such as how to sign emails in your mail app. "
                     + Disclosure.appNotesLine(recipient: state.notesRecipient) + " They never turn confirmations off.")
            }
            Section {
                Picker("App", selection: $noteApp) {
                    Text("Choose a running app").tag("")
                    ForEach(appNotes.choices, id: \.self) { Text($0).tag($0) }
                }
                HStack(spacing: 8) {
                    TextField("Note", text: $noteText, prompt: Text("One line, up to 200 characters"))
                        .onSubmit(add)
                    Button("Add", action: add).disabled(!canAdd)
                }
                if let why = appNotes.error { Text(why).font(.callout).foregroundStyle(P.cutaway) }
            } header: { Text("Add a Note") }
        }
        .confirmationDialog(
            "Remove all notes for \(removeNotesApp ?? "this app")?",
            isPresented: Binding(get: { removeNotesApp != nil }, set: { if !$0 { removeNotesApp = nil } }),
            titleVisibility: .visible
        ) {
            Button("Remove All Notes", role: .destructive) {
                if let app = removeNotesApp { appNotes.remove(app: app) }
                removeNotesApp = nil
            }
            Button("Cancel", role: .cancel) { removeNotesApp = nil }
        } message: {
            Text("Every note for this app is deleted. This cannot be undone.")
        }
        .onAppear {
            appNotes.refreshChoices()
            appNotes.refresh()
        }
    }

    private var canAdd: Bool {
        !appNotes.working && !noteApp.isEmpty && !noteText.trimmingCharacters(in: .whitespaces).isEmpty
    }

    private func add() {
        guard canAdd else { return }
        appNotes.add(app: noteApp, note: noteText) { ok in if ok { noteText = "" } }
    }
}
