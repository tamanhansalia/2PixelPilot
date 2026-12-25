import PixelPilotClient
import PixelPilotCore
import SwiftUI

/// Settings: four pages, sidebar + grouped forms, 700 x 520.
/// General (startup, the companion, shortcuts, help), Models (provider, model,
/// keys, the brain under Advanced), Voice, and Privacy (safety, what is sent,
/// memory, app notes, permissions).
struct SettingsView: View {
    enum Pane: String, CaseIterable, Identifiable {
        case general = "General", models = "Models", voice = "Voice", privacy = "Privacy"
        var id: String { rawValue }
        var icon: String {
            switch self {
            case .general: return "gearshape"
            case .models: return "cpu"
            case .voice: return "waveform"
            case .privacy: return "hand.raised"
            }
        }
    }

    @ObservedObject var state: AppState
    @ViewState var pane: Pane? = .general
    @StateObject var mic = MicrophonePermission()
    @StateObject var appNotes = AppNotesModel()
    @ViewState var reportNote: String?
    @ViewState var noteApp = ""
    @ViewState var noteText = ""
    /// The app whose notes Remove is about to delete (asks first).
    @ViewState var removeNotesApp: String?
    @ViewState var showAdvanced = false

    var body: some View {
        NavigationSplitView {
            List(Pane.allCases, selection: $pane) { p in
                Label {
                    Text(p.rawValue).font(T.body)
                } icon: {
                    Image(systemName: p.icon).font(.system(size: 13, weight: .regular)).foregroundStyle(P.ink2)
                        .frame(width: 18)
                }
                .tag(p)
            }
            .navigationSplitViewColumnWidth(168)
        } detail: {
            Group {
                switch pane ?? .general {
                case .general: general
                case .models: models
                case .voice: voice
                case .privacy: privacy
                }
            }
            .formStyle(.grouped)
            .scrollContentBackground(.hidden)
            .background(P.surface)
            .toggleStyle(CanopySwitch())
            .safeAreaInset(edge: .top, spacing: 0) {
                Text((pane ?? .general).rawValue).font(T.display).foregroundStyle(P.ink)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 22).padding(.top, 18).padding(.bottom, 2)
                    .background(P.surface)
            }
        }
        .tint(P.canopy)
        .frame(width: 700, height: 520)
    }

    // MARK: - General

    var general: some View {
        Form {
            startupSection
            Section(header: FormHeader("On screen")) {
                Toggle("Show the companion", isOn: $state.showBuddy)
                Toggle(isOn: $state.drawingOn) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Let 2PixelPilot draw on my screen")
                        Text("Boxes, arrows and short notes. Esc clears them.").font(T.callout).foregroundStyle(P.ink2)
                    }
                }
            }
            shortcutsSection
            Section(header: FormHeader("Help")) {
                LabeledContent("Something not working?") {
                    HStack(spacing: 8) {
                        if let reportNote { Text(reportNote).font(T.caption).foregroundStyle(P.ink2) }
                        Button("Copy a report") { reportNote = state.pasteboard.write(state.diagnosticReport()) ? "Copied" : "Could not copy" }
                    }
                }
                Text(DiagnosticReport.contents).font(T.callout).foregroundStyle(P.ink2)
                LabeledContent("Setup") {
                    Button("Run setup again") { state.runOnboarding() }
                        .accessibilityHint("Opens the first-run setup from the start. Your settings and consent stay.")
                }
            }
            Section {
                HStack(spacing: 12) {
                    PilotMark(size: 28)
                    VStack(alignment: .leading, spacing: 2) {
                        Text("2PixelPilot \(PixelPilot.version)").font(T.headline).foregroundStyle(P.ink)
                        Text("Based on Freefall by Walid Boulanouar and its contributors, under the MIT licence.")
                            .font(T.callout).foregroundStyle(P.ink2)
                    }
                    Spacer()
                    Link("Freefall", destination: URL(string: "https://github.com/walidboulanouar/freefall")!)
                        .font(T.callout)
                }
            }
        }
    }

    var shortcutsSection: some View {
        Section(header: FormHeader("Shortcuts")) {
            LabeledContent("Talk (hold)") {
                ShortcutRecorder(current: state.companion.talk, others: [state.companion.stop, state.companion.open],
                                 clearable: false) { s in
                    if let s { state.companion.talk = s }
                }
            }
            LabeledContent("Open the command box") {
                ShortcutRecorder(current: state.companion.open, others: [state.companion.talk, state.companion.stop],
                                 clearable: true) { s in
                    state.companion.open = s
                }
            }
            if let note = state.openShortcutNote { Text(note).font(T.callout).foregroundStyle(P.cutaway) }
            LabeledContent("Stop everything") {
                HStack(spacing: 6) {
                    Keycap(text: "Esc Esc")
                    ShortcutRecorder(current: state.companion.stop, others: [state.companion.talk, state.companion.open],
                                     clearable: true) { s in
                        state.companion.stop = s
                    }
                }
            }
            if let note = state.shortcutNote { Text(note).font(T.callout).foregroundStyle(P.cutaway) }
            Text("Esc twice always stops everything. Shortcuts macOS already uses are refused.")
                .font(T.callout).foregroundStyle(P.ink2)
            if state.companion.talk != .defaultTalk {
                Button("Restore ⌃Space") { state.companion.talk = .defaultTalk }.buttonStyle(LinkButton())
            }
        }
    }

    // MARK: - Models

    var modelSection: some View {
        Section(header: FormHeader("Model")) {
            LabeledContent("Provider") {
                Picker("", selection: Binding(get: { state.provider }, set: { name in
                    state.provider = name
                    state.model = ModelChoice.preselectedModel(provider: name)
                    state.brainSettingsChanged()
                })) {
                    ForEach(BrainLaunch.providers, id: \.name) { Text($0.name).tag($0.name) }
                }.labelsHidden().fixedSize()
            }
            if !BrainLaunch.provider(named: state.provider).scripted {
                LabeledContent("Model") { ModelMenu(state: state) { state.brainSettingsChanged() } }
            }
            ChatGPTFastRow(state: state)
            ModelPicksNote(provider: state.provider, model: state.model)
            ChatGPTPlanRow(state: state)
        }
    }

    var brainSection: some View {
        Section {
            DisclosureGroup("Advanced", isExpanded: $showAdvanced) {
                LabeledContent("Brain address") {
                    HStack(spacing: 8) {
                        statusDot
                        TextField("", text: $state.brainURL).font(T.mono).textFieldStyle(.roundedBorder).frame(width: 230)
                        if state.offersRetry { Button("Retry") { state.connect() } }
                    }
                }
                if let note = state.brainNote {
                    Text(note).font(T.callout).foregroundStyle(P.ink2).textSelection(.enabled)
                }
                Toggle(isOn: $state.autoStartBrain) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Start the brain automatically")
                        Text("When nothing answers at a local address, 2PixelPilot starts one with your model and keys.")
                            .font(T.callout).foregroundStyle(P.ink2)
                    }
                }
            }
        }
    }

    var statusDot: some View {
        let (text, color): (String, Color) = {
            switch state.status {
            case .connected: return ("Connected", P.landed)
            case .connecting: return ("Connecting", P.hold)
            case .unreachable: return ("Not reachable", P.cutaway)
            case .off: return ("Not connected", P.ink3)
            }
        }()
        return HStack(spacing: 5) {
            Circle().fill(color).frame(width: 6, height: 6)
            Text(text).font(T.caption).foregroundStyle(P.ink2)
        }
    }

    @ViewState var keyDraft = KeychainDraft()
    @ViewState var keyAccount = "OPENAI_API_KEY"

    var models: some View {
        Form {
            modelSection
            Section(header: FormHeader("API keys")) {
                Picker("Key", selection: $keyAccount) {
                    ForEach(BrainLaunch.keyAccounts, id: \.self) { Text($0).font(T.mono) }
                }
                .onChange(of: keyAccount) { _, _ in
                    keyDraft = KeychainDraft()
                }
                if KeychainStore.has(account: keyAccount) && !keyDraft.replacing {
                    LabeledContent("Saved in Keychain") {
                        Button("Replace") { keyDraft.beginReplacement() }
                    }
                } else {
                    HStack {
                        SecureField("Paste the key", text: $keyDraft.value)
                        Button("Save") {
                            if keyDraft.save(using: { KeychainStore.save($0, account: keyAccount) }) {
                                state.keySaved(account: keyAccount)
                            }
                        }.disabled(!keyDraft.canSave)
                    }
                }
                if keyDraft.saveFailed { Text("Could not save to Keychain. Try again.").foregroundStyle(P.cutaway) }
                Text("Keys stay in your login Keychain and go only to the brain 2PixelPilot starts on this Mac: never over the network, never to files or logs.")
                    .font(T.callout).foregroundStyle(P.ink2)
            }
            brainSection
        }
    }

    var safetySection: some View {
        Section(header: FormHeader("Safety")) {
            LabeledContent("Mode") {
                ModeSegments(mode: $state.mode, driveAllowed: state.driveConsent).frame(width: 320)
            }
            Toggle(isOn: $state.confirmRisky) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Ask before sending, deleting, paying or entering a password")
                    Text("Off: 2PixelPilot still asks before quitting an app or closing a window or tab.").font(T.callout).foregroundStyle(P.ink2)
                }
            }
            Toggle(isOn: $state.driveConsent) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Allow Drive mode")
                    Text("Drive uses your real mouse and keyboard.").font(T.callout).foregroundStyle(P.ink2)
                }
            }
            LabeledContent("Stop") { Text("Esc twice, always on").foregroundStyle(P.ink2) }
            VStack(alignment: .leading, spacing: 4) {
                Picker("Pointer tolerance", selection: $state.pointerTolerance) {
                    ForEach(PointerTolerance.allCases, id: \.self) { Text($0.title).tag($0) }
                }
                .pickerStyle(.segmented)
                Text(state.pointerTolerance.note + " Used in Drive and Dry-run.").font(T.callout).foregroundStyle(P.ink2)
            }
        }
    }

    var privacy: some View {
        Form {
            safetySection
            Section(header: FormHeader("What leaves your Mac")) {
                Picker("Share", selection: $state.captureMode) {
                    Text("Whole screen").tag(CaptureMode.screen)
                    Text("Private mode: one app").tag(CaptureMode.app)
                }
                if state.captureMode == .app {
                    Picker("App to share", selection: $state.privateApp) {
                        Text("Pick an app").tag("")
                        ForEach(Self.appChoices(state.privateApp), id: \.self) { Text($0).tag($0) }
                    }
                }
                Text(state.sendingText + ".").font(T.callout).foregroundStyle(P.ink2)
                Text(state.captureMode == .screen
                     ? "Every window on the display you are using streams to the model while 2PixelPilot runs, plus your voice and the text of the app you are using."
                     : "Only that app's windows are sent; everything else is blacked out, and 2PixelPilot reads and acts in that app only.")
                    .font(T.callout).foregroundStyle(P.ink2)
                if state.companion.memoryEnabled {
                    Text(state.shownRecipients.isEmpty ? Disclosure.memoryLocal : Disclosure.memorySent)
                        .font(T.callout).foregroundStyle(P.ink2)
                }
                if appNotes.answer.enabled, !appNotes.answer.apps.isEmpty {
                    Text(Disclosure.appNotesLine(recipient: state.notesRecipient))
                        .font(T.callout).foregroundStyle(P.ink2)
                }
            }
            Section {
                Text("Password managers and password prompts are always blacked out before a frame is sent. 2PixelPilot's own windows are never sent.")
                    .font(T.callout).foregroundStyle(P.ink2)
            }
            MemorySection(state: state, memories: state.memories)
            appNotesSection
            Section(header: FormHeader("Permissions")) {
                let granted = state.currentPermissions()
                permissionRow("Screen Recording", granted.screenRecordingWorks) {
                    PermissionsModel.open("Privacy_ScreenCapture")
                }
                permissionRow(ControlPermission.name(), granted.accessibility) {
                    PermissionsModel.open("Privacy_Accessibility")
                }
                if let note = ControlPermission.note() {
                    Text(note).font(T.callout).foregroundStyle(P.ink2)
                }
                if let stale = InputReadiness.staleGrantNote(granted) {
                    Text(stale).font(T.callout).foregroundStyle(P.ink2)
                }
                permissionRow("Microphone", mic.status == .authorized,
                              button: mic.status == .notDetermined ? "Allow" : "Open") {
                    Task { await mic.resolve { PermissionsModel.open("Privacy_Microphone") } }
                }
                .disabled(mic.requesting)
                .onAppear { mic.refresh() }
                .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
                    mic.refresh()
                }
            }
        }
    }

    /// Running apps for the Private mode picker, keeping the saved one listed.
    static func appChoices(_ saved: String) -> [String] {
        var apps = AppState.shareableApps()
        if !saved.isEmpty, !apps.contains(saved) { apps.insert(saved, at: 0) }
        return apps
    }

    func permissionRow(_ name: String, _ ok: Bool, button: String = "Open", action: @escaping () -> Void) -> some View {
        LabeledContent(name) {
            HStack {
                Image(systemName: ok ? "checkmark.circle.fill" : "circle").foregroundStyle(ok ? P.landed : P.ink3)
                Button(button, action: action)
            }
        }
    }

    @ViewState var microphoneList: [AudioInputDevice] = []

    var voice: some View {
        Form {
            Section(header: FormHeader("Microphone")) {
                Picker("Microphone", selection: Binding(get: { state.companion.microphoneUID ?? "" },
                                                        set: { state.companion.microphoneUID = $0.isEmpty ? nil : $0 })) {
                    Text("System default").tag("")
                    ForEach(microphoneList) { Text($0.name).tag($0.uid) }
                    if let uid = state.companion.microphoneUID, MicrophoneChoice.resolve(uid: uid, in: microphoneList) == nil {
                        Text("Not connected (system default)").tag(uid)
                    }
                }
                Text("The microphone opens only while you hold the talk keys, or while Live is on.")
                    .font(T.callout).foregroundStyle(P.ink2)
            }
            Section(header: FormHeader("Speech to text")) {
                Toggle(isOn: Binding(get: { state.voiceLocal }, set: { on in state.setVoiceLocal(on) })) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Voice stays on this Mac")
                        Text("Speech is turned into text on this Mac (\(BrainLaunch.Voice.localURL)), never by a cloud service. Live mode stays off while this is on.")
                            .font(T.callout).foregroundStyle(P.ink2)
                        if let m = LocalSpeechModel.named(state.speechModel) {
                            // The model wins over this switch, so off here does not mean Live can start.
                            Text("\(m.name) is picked below, in Speech recognition. Live mode stays off while it is, even with this switch off.")
                                .font(T.callout).foregroundStyle(P.ink2)
                        }
                    }
                }
                Picker("Language", selection: Binding(get: { state.voiceLanguage }, set: { code in
                    state.voiceLanguage = code
                    state.brainSettingsChanged()
                })) {
                    ForEach(BrainLaunch.Voice.languages, id: \.code) { Text($0.name).tag($0.code) }
                }
            }
            SpeechRecognitionSection(state: state)
            Section(header: FormHeader("Spoken replies")) {
                Toggle(isOn: $state.voiceOn) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Speak replies")
                        Text("Answers are always written on screen; this reads them out loud too.")
                            .font(T.callout).foregroundStyle(P.ink2)
                    }
                }
                Picker("Voice engine", selection: $state.voiceEngine) {
                    Text("On this Mac").tag(SpeechSettings.Engine.system)
                    Text("OpenAI (cloud)").tag(SpeechSettings.Engine.openai)
                }
                .disabled(!state.voiceOn)
                .onChange(of: state.voiceEngine) { _, _ in state.voiceName = "" }
                Picker("Voice", selection: $state.voiceName) {
                    Text("Default").tag("")
                    if state.voiceEngine == .system {
                        ForEach(SystemSpeech.voices, id: \.id) { v in Text(v.name).tag(v.id) }
                    } else {
                        ForEach(SpeechSettings.cloudVoices, id: \.self) { Text($0.capitalized).tag($0) }
                    }
                }
                .disabled(!state.voiceOn)
                LabeledContent("Test") {
                    Button("Play a test reply") { state.playTestReply() }
                        .accessibilityHint("Speaks one sample line in the chosen voice. No microphone needed.")
                }
                .disabled(!state.voiceOn)
                Text(state.voiceEngine == .system
                     ? "Spoken on this Mac: no key, nothing leaves your computer. The talk keys or Esc stop it at once."
                     : (KeychainStore.has(account: "OPENAI_API_KEY")
                        ? "Each reply's text goes to OpenAI with your OpenAI key and plays as it streams. The talk keys or Esc stop it at once."
                        : "Needs an OpenAI key (Settings > Models). Until then replies are spoken on this Mac."))
                    .font(T.callout).foregroundStyle(P.ink2)
            }
        }
        .onAppear { microphoneList = state.microphones.inputDevices() }
    }

    @ViewState var launchAtLogin = false
    @ViewState var launchNote: String?

    var startupSection: some View {
        Section(header: FormHeader("Startup")) {
            Toggle("Open 2PixelPilot at login", isOn: Binding(get: { launchAtLogin }, set: { on in
                state.loginItem.set(on)
                launchAtLogin = state.loginItem.isOn
                launchNote = state.loginItem.note
            }))
            if let launchNote { Text(launchNote).font(T.callout).foregroundStyle(P.ink2) }
            Toggle(isOn: $state.updateDaily) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Check for updates once a day")
                    Text("Only tells you; nothing downloads without your OK.").font(T.callout).foregroundStyle(P.ink2)
                }
            }
        }
        .onAppear {
            launchAtLogin = state.loginItem.isOn
            launchNote = state.loginItem.note
        }
    }

    /// Per-app notes (#143): the brain keeps them and sends an app's notes
    /// only while that app is the one 2PixelPilot works in or the one in front.
    var appNotesSection: some View {
        Section(header: FormHeader("Notes for one app")) {
            Text("Instructions the model follows in one app only, such as how to sign emails in your mail app. An app's notes are sent only with requests while that app is the one 2PixelPilot works in or the one in front, never for other apps. They never turn confirmations off.")
                .font(T.callout).foregroundStyle(P.ink2)
            Text(Disclosure.appNotesLine(recipient: state.notesRecipient)).font(T.callout).foregroundStyle(P.ink2)
            if !appNotes.answer.enabled {
                Text("Notes are off in the brain's config (app_notes = false), so none are sent.")
                    .font(T.callout).foregroundStyle(P.ink3)
            }
            ForEach(appNotes.answer.appNames, id: \.self) { app in
                LabeledContent(app) {
                    HStack(alignment: .top) {
                        VStack(alignment: .leading, spacing: 2) {
                            // Keyed by position, never by the text: two equal notes
                            // would make SwiftUI log a fault that quotes them.
                            ForEach(Array((appNotes.answer.apps[app] ?? []).enumerated()), id: \.offset) { _, line in
                                Text(line).font(T.callout).lineLimit(2).textSelection(.enabled)
                            }
                        }
                        Button("Remove") { removeNotesApp = app }
                            .disabled(appNotes.working)
                    }
                }
            }
            Picker("App", selection: $noteApp) {
                Text("Choose a running app").tag("")
                ForEach(appNotes.choices, id: \.self) { Text($0).tag($0) }
            }
            TextField("Note", text: $noteText, prompt: Text("One line, up to 200 characters"))
            Button("Add note") {
                appNotes.add(app: noteApp, note: noteText) { ok in if ok { noteText = "" } }
            }
            .disabled(appNotes.working || noteApp.isEmpty || noteText.trimmingCharacters(in: .whitespaces).isEmpty)
            if let why = appNotes.error { Text(why).font(T.callout).foregroundStyle(P.cutaway) }
        }
        .confirmationDialog(
            "Remove all notes for \(removeNotesApp ?? "this app")?",
            isPresented: Binding(get: { removeNotesApp != nil }, set: { if !$0 { removeNotesApp = nil } }),
            titleVisibility: .visible
        ) {
            Button("Remove all notes", role: .destructive) {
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
}
