import PixelPilotClient
import PixelPilotCore
import SwiftUI

/// Settings, built from the parts System Settings is built from: a split view
/// with a searchable sidebar, the page's name in the title bar, and grouped
/// forms of standard controls. Memory and the per-app notes open as pages of
/// their own, with Back in the title bar. 720 wide; the height is the user's.
struct SettingsView: View {
    enum Pane: String, CaseIterable, Identifiable {
        case general = "General", models = "Models", voice = "Voice", privacy = "Privacy & Safety"
        var id: String { rawValue }
        var symbol: String {
            switch self {
            case .general: return "gearshape.fill"
            case .models: return "cpu.fill"
            case .voice: return "waveform"
            case .privacy: return "hand.raised.fill"
            }
        }
        /// AppKit's colours: SwiftUI's change shade in the selected row.
        var tile: Color {
            switch self {
            case .general: return Color(nsColor: .systemGray)
            case .models: return Color(nsColor: .systemIndigo)
            case .voice: return Color(nsColor: .systemPink)
            case .privacy: return Color(nsColor: .systemBlue)
            }
        }
        var blurb: String {
            switch self {
            case .general: return "Startup, what shows on screen, keyboard shortcuts and help."
            case .models: return "The model that plans each step, and the keys it uses."
            case .voice: return "Your microphone, how speech becomes text, and spoken replies."
            case .privacy: return "What it may do without asking, what leaves your Mac, and what it remembers."
            }
        }
    }

    /// A page that opens from a row of Privacy & Safety.
    enum Sub: String, Hashable {
        case memory = "Memory", appNotes = "Notes for One App"
    }

    static let width: CGFloat = 720
    static let height: CGFloat = 600
    static let minHeight: CGFloat = 440
    static let sidebarWidth: CGFloat = 220

    @ObservedObject var state: AppState
    @ViewState var pane: Pane? = .general
    /// The pages opened on top of the pane, newest last.
    @ViewState var path: [Sub] = []
    @ViewState var query = ""
    /// The sidebar has the keyboard when the window opens (not the search
    /// field), so the chosen page shows in the accent colour and the arrow
    /// keys move between pages.
    @FocusState var sidebarFocused: Bool
    @StateObject var mic = MicrophonePermission()
    @ViewState var reportNote: String?
    @ViewState var showAdvanced = false
    /// The key account whose field is open (Add or Replace), if any.
    @ViewState var editingKey: String?
    @ViewState var keyDraft = KeychainDraft()

    var body: some View {
        NavigationSplitView(columnVisibility: .constant(.all)) {
            sidebar
                .frame(minWidth: Self.sidebarWidth, idealWidth: Self.sidebarWidth, maxWidth: Self.sidebarWidth)
                .navigationSplitViewColumnWidth(min: Self.sidebarWidth, ideal: Self.sidebarWidth, max: Self.sidebarWidth)
                .toolbar(removing: .sidebarToggle)
        } detail: {
            NavigationStack(path: $path) {
                page(pane ?? .general)
                    .navigationDestination(for: Sub.self) { sub in
                        Group {
                            switch sub {
                            case .memory: Form { MemorySection(state: state, memories: state.memories) }
                            case .appNotes: AppNotesPage(state: state)
                            }
                        }
                        .formStyle(.grouped)
                        .navigationTitle(sub.rawValue)
                    }
            }
        }
        .frame(minWidth: Self.width, idealWidth: Self.width, maxWidth: Self.width,
               minHeight: Self.minHeight, idealHeight: Self.height, maxHeight: .infinity)
        .onAppear { openRequestedPane() }
        .onChange(of: state.settingsPaneRequest) { _, _ in openRequestedPane() }
        .onChange(of: pane) { _, _ in path = [] }
    }

    func openRequestedPane() {
        guard let name = state.settingsPaneRequest else { return }
        if let p = Pane.allCases.first(where: { String(describing: $0) == name }) { pane = p }
        state.settingsPaneRequest = nil
    }

    func page(_ p: Pane) -> some View {
        Group {
            switch p {
            case .general: general
            case .models: models
            case .voice: voice
            case .privacy: privacy
            }
        }
        .formStyle(.grouped)
        .navigationTitle(p.rawValue)
    }

    // MARK: - Sidebar

    var sidebar: some View {
        List(selection: $pane) {
            if let hits = SettingsSearch.hits(query) {
                if hits.isEmpty {
                    Text("No Results").foregroundStyle(.secondary).selectionDisabled()
                }
                ForEach(hits) { hit in
                    Button { open(hit) } label: {
                        Label {
                            VStack(alignment: .leading, spacing: 1) {
                                Text(hit.title)
                                Text(hit.place).font(.caption).foregroundStyle(.secondary)
                            }
                        } icon: { PaneIcon(pane: hit.pane, size: 20) }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .selectionDisabled()
                }
            } else {
                Section { appCard }
                Section {
                    ForEach(Pane.allCases) { p in
                        Label { Text(p.rawValue) } icon: { PaneIcon(pane: p, size: 20) }
                            .tag(p)
                    }
                }
            }
        }
        .listStyle(.sidebar)
        .focused($sidebarFocused)
        .searchable(text: $query, placement: .sidebar, prompt: "Search")
        .onAppear { sidebarFocused = true }
    }

    /// A search result: its page, and the page on top of it if it has one.
    func open(_ hit: SettingsSearch.Hit) {
        pane = hit.pane
        // After the pane's own change has cleared the path.
        DispatchQueue.main.async { path = hit.sub.map { [$0] } ?? [] }
    }

    /// The app and how it is doing, at the top of the sidebar (like the
    /// account card in System Settings). Opens the Models page.
    var appCard: some View {
        HStack(spacing: 10) {
            PilotLogo(size: 40)
            VStack(alignment: .leading, spacing: 1) {
                Text("2PixelPilot").font(.headline)
                HStack(spacing: 4) {
                    Circle().fill(statusColor).frame(width: 6, height: 6)
                    Text(modelLine).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
            }
        }
        .padding(.vertical, 4)
        .frame(maxWidth: .infinity, alignment: .leading)
        .contentShape(Rectangle())
        .selectionDisabled()
        .onTapGesture { pane = .models }
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isButton)
        .accessibilityHint("Opens Models")
    }

    var modelLine: String {
        let p = BrainLaunch.provider(named: state.provider)
        return p.scripted ? "Demo model" : "\(state.provider) · \(state.model)"
    }

    var statusColor: Color {
        switch state.status {
        case .connected: return P.landed
        case .connecting: return P.hold
        case .unreachable: return P.cutaway
        case .off: return P.ink3
        }
    }

    /// The top of a page, as in System Settings: its icon, its name and one
    /// line on what it is for, centred in a group of their own.
    func hero(_ p: Pane) -> some View {
        Section {
            VStack(spacing: 6) {
                PaneIcon(pane: p, size: 56)
                    .padding(.bottom, 2)
                Text(p.rawValue).font(.title2.weight(.bold))
                Text(p.blurb).foregroundStyle(.secondary)
                    .multilineTextAlignment(.center).fixedSize(horizontal: false, vertical: true)
            }
            .frame(maxWidth: .infinity)
            .padding(.vertical, 10)
            .accessibilityElement(children: .combine)
        }
    }

    // MARK: - General

    var general: some View {
        Form {
            hero(.general)
            startupSection
            Section {
                Toggle(isOn: $state.showBuddy) {
                    Text("Show the companion")
                    Text("The pointer appears while 2PixelPilot is active and hides when it stops.")
                }
                Toggle(isOn: $state.followCursor) {
                    Text("Follow my cursor")
                    Text("While listening or thinking, the companion stays beside your cursor. Turn this off to keep it above the Dock.")
                }
                .disabled(!state.showBuddy)
                Picker("Pointer speed", selection: $state.cursorSpeed) {
                    Text("Slow").tag(Theme.Buddy.Speed.slow)
                    Text("Normal").tag(Theme.Buddy.Speed.normal)
                    Text("Fast").tag(Theme.Buddy.Speed.fast)
                }
                .pickerStyle(.segmented)
                .disabled(!state.showBuddy)
            } header: { Text("Companion") }
            Section {
                Toggle(isOn: $state.drawingOn) {
                    Text("Let 2PixelPilot draw on my screen")
                    Text("Boxes, arrows, numbered steps, notes and written answers. Esc clears them; click one to dismiss it.")
                }
                Toggle(isOn: $state.drawingsVisible) {
                    Text("Let the model see its drawings")
                    Text("Guide and Dry-run can check the drawings in screenshots. Drive, Background and Private mode always hide them from capture.")
                }
                .disabled(!state.drawingOn)
                Picker(selection: $state.answersStay) {
                    Text("Close by themselves").tag(false)
                    Text("Stay until I close them").tag(true)
                } label: {
                    Text("Written answers")
                    Text(state.answersStay
                        ? "The next answer takes the last one’s place, unless you pinned it."
                        : "After \(Int(AnswerTime.shortest)) to \(Int(AnswerTime.longest)) seconds, by length. One waits while the pointer is on it or it is read aloud; its pin keeps it open.")
                }
                .disabled(!state.drawingOn)
            } header: { Text("Drawing on Screen") }
            shortcutsSection
            Section {
                LabeledContent {
                    HStack(spacing: 8) {
                        if let reportNote { Text(reportNote).foregroundStyle(.secondary) }
                        Button("Copy Report") { reportNote = state.pasteboard.write(state.diagnosticReport()) ? "Copied" : "Could not copy" }
                    }
                } label: {
                    Text("Diagnostic report")
                    Text(DiagnosticReport.contents)
                }
                LabeledContent {
                    Button("Run Setup Again…") { state.runOnboarding() }
                        .accessibilityHint("Opens the first-run setup from the start. Your settings and consent stay.")
                } label: {
                    Text("First-run setup")
                    Text("Your settings and consent stay.")
                }
            } header: { Text("Help") }
            Section {
                LabeledContent("Version", value: PixelPilot.version)
                LabeledContent {
                    Link("Freefall on GitHub", destination: URL(string: "https://github.com/walidboulanouar/freefall")!)
                } label: {
                    Text("Credits")
                    Text("Based on Freefall by Walid Boulanouar and its contributors, under the MIT licence.")
                }
            } header: { Text("About") }
        }
    }

    @ViewState var launchAtLogin = false
    @ViewState var launchNote: String?

    var startupSection: some View {
        Section {
            Toggle(isOn: Binding(get: { launchAtLogin }, set: { on in
                state.loginItem.set(on)
                launchAtLogin = state.loginItem.isOn
                launchNote = state.loginItem.note
            })) {
                Text("Open at login")
                if let launchNote { Text(launchNote) }
            }
            Toggle(isOn: $state.updateDaily) {
                Text("Check for updates daily")
                Text("Only tells you; nothing downloads without your OK.")
            }
        } header: { Text("Startup") }
        .onAppear {
            launchAtLogin = state.loginItem.isOn
            launchNote = state.loginItem.note
        }
    }

    var shortcutsSection: some View {
        Section {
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
            if let note = state.openShortcutNote { Text(note).font(.callout).foregroundStyle(P.cutaway) }
            LabeledContent("Stop everything") {
                HStack(spacing: 6) {
                    Keycap(text: "Esc Esc")
                    ShortcutRecorder(current: state.companion.stop, others: [state.companion.talk, state.companion.open],
                                     clearable: true) { s in
                        state.companion.stop = s
                    }
                }
            }
            LabeledContent("Confirm / cancel") {
                HStack(spacing: 6) { Keycap(text: "Return"); Keycap(text: "Esc") }
            }
            if let note = state.shortcutNote { Text(note).font(.callout).foregroundStyle(P.cutaway) }
            if state.companion.talk != .defaultTalk {
                LabeledContent("Talk shortcut as it came") {
                    Button("Restore ⌃Space") { state.companion.talk = .defaultTalk }
                }
            }
        } header: {
            Text("Keyboard Shortcuts")
        } footer: {
            Text("Esc twice always stops everything. Shortcuts macOS already uses are refused.")
        }
    }

    // MARK: - Models

    var models: some View {
        Form {
            hero(.models)
            Section {
                LabeledContent("Provider") {
                    Picker("Provider", selection: Binding(get: { state.provider }, set: { state.chooseModel($0) })) {
                        ForEach(BrainLaunch.providers, id: \.name) { Text($0.name).tag($0.name) }
                    }.labelsHidden().fixedSize()
                }
                if !BrainLaunch.provider(named: state.provider).scripted {
                    LabeledContent("Model") { ModelMenu(state: state) { state.brainSettingsChanged() } }
                }
                ChatGPTFastRow(state: state)
                ModelPicksNote(provider: state.provider, model: state.model)
                ChatGPTPlanRow(state: state)
            } header: { Text("Model") }
            Section {
                ForEach(BrainLaunch.providers.filter { $0.keyAccount != nil }, id: \.name) { p in
                    keyRow(p.name, account: p.keyAccount!)
                }
            } header: {
                Text("API Keys")
            } footer: {
                Text("Keys stay in your login Keychain and go only to the brain 2PixelPilot starts on this Mac: never over the network, never to files or logs.")
            }
            Section {
                LabeledContent {
                    HStack(spacing: 10) {
                        statusDot
                        Button("Advanced…") { showAdvanced = true }
                            .accessibilityHint("The brain's address, and whether 2PixelPilot starts it.")
                    }
                } label: {
                    Text("Brain")
                    Text("The part of 2PixelPilot that talks to the model.")
                }
            }
        }
        .sheet(isPresented: $showAdvanced) { advanced }
    }

    /// Models > Advanced…: where the brain is, as a sheet with Done.
    var advanced: some View {
        VStack(spacing: 0) {
            Form {
                Section {
                    LabeledContent("Brain address") {
                        HStack(spacing: 8) {
                            TextField("Brain address", text: $state.brainURL).labelsHidden()
                                .font(.body.monospaced()).textFieldStyle(.roundedBorder).frame(width: 280)
                            if state.offersRetry { Button("Retry") { state.connect() } }
                        }
                    }
                    LabeledContent("Status") { statusDot }
                    if let note = state.brainNote {
                        Text(note).font(.callout).foregroundStyle(.secondary).textSelection(.enabled)
                    }
                    Toggle(isOn: $state.autoStartBrain) {
                        Text("Start the brain automatically")
                        Text("When nothing answers at a local address, 2PixelPilot starts one with your model and keys.")
                    }
                } header: { Text("Advanced") }
            }
            .formStyle(.grouped)
            Divider()
            HStack {
                Spacer()
                Button("Done") { showAdvanced = false }
                    .keyboardShortcut(.defaultAction)
            }
            .padding(16)
        }
        .frame(width: 560, height: 330)
    }

    /// One provider's key: whether it is saved, and Add or Replace, which
    /// opens a secure field right in the row.
    @ViewBuilder func keyRow(_ name: String, account: String) -> some View {
        let saved = state.keyIsSaved(account)
        LabeledContent {
            if editingKey != account {
                HStack(spacing: 8) {
                    if saved {
                        Label("Saved", systemImage: "checkmark.circle.fill").labelStyle(.titleAndIcon)
                            .foregroundStyle(P.landedText)
                    } else {
                        Text("Not added").foregroundStyle(.secondary)
                    }
                    Button(saved ? "Replace…" : "Add…") {
                        keyDraft = KeychainDraft()
                        if saved { keyDraft.beginReplacement() }
                        editingKey = account
                    }
                }
            }
        } label: {
            Text(name)
            Text(account).font(.caption.monospaced())
        }
        if editingKey == account {
            HStack(spacing: 8) {
                SecureField("Paste the \(name) key", text: $keyDraft.value).textFieldStyle(.roundedBorder)
                    .onSubmit { saveKey(account) }
                Button("Cancel") { editingKey = nil; keyDraft = KeychainDraft() }
                Button("Save") { saveKey(account) }.buttonStyle(.borderedProminent).disabled(!keyDraft.canSave)
            }
            if keyDraft.saveFailed { Text("Could not save to Keychain. Try again.").font(.callout).foregroundStyle(P.cutaway) }
        }
    }

    func saveKey(_ account: String) {
        if keyDraft.save(using: { KeychainStore.save($0, account: account) }) {
            editingKey = nil
            state.keySaved(account: account)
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
            Circle().fill(color).frame(width: 7, height: 7)
            Text(text).foregroundStyle(.secondary)
        }
        .accessibilityElement(children: .combine)
    }

    // MARK: - Voice

    @ViewState var microphoneList: [AudioInputDevice] = []

    var voice: some View {
        Form {
            hero(.voice)
            Section {
                Picker("Microphone", selection: Binding(get: { state.companion.microphoneUID ?? "" },
                                                        set: { state.companion.microphoneUID = $0.isEmpty ? nil : $0 })) {
                    Text("System default").tag("")
                    ForEach(microphoneList) { Text($0.name).tag($0.uid) }
                    if let uid = state.companion.microphoneUID, MicrophoneChoice.resolve(uid: uid, in: microphoneList) == nil {
                        Text("Not connected (system default)").tag(uid)
                    }
                }
                Picker("Language", selection: Binding(get: { state.voiceLanguage }, set: { code in
                    state.voiceLanguage = code
                    state.brainSettingsChanged()
                })) {
                    ForEach(BrainLaunch.Voice.languages, id: \.code) { Text($0.name).tag($0.code) }
                }
                LabeledContent("Format", value: "24 kHz mono, 40 ms chunks")
            } header: {
                Text("Input")
            } footer: {
                Text("The microphone opens only while you hold the talk keys, or while Live is on.")
            }
            Section {
                Toggle(isOn: Binding(get: { state.voiceLocal }, set: { on in state.setVoiceLocal(on) })) {
                    Text("Use a speech server on this Mac")
                    Text("Speech is turned into text at \(BrainLaunch.Voice.localURL), never by a cloud service. Live mode stays off while this is on.")
                }
                if let m = LocalSpeechModel.named(state.speechModel) {
                    // The model wins over this switch, so off here does not mean Live can start.
                    Text("\(m.name) is picked below, in Speech recognition. Live mode stays off while it is, even with this switch off.")
                        .font(.callout).foregroundStyle(.secondary)
                }
            } header: { Text("Speech to Text") }
            SpeechRecognitionSection(state: state)
            Section {
                Toggle(isOn: $state.voiceOn) {
                    Text("Speak replies")
                    Text("Answers are always written on screen; this reads them out loud too.")
                }
                Picker("Voice engine", selection: $state.replyVoice) {
                    Text("On this Mac").tag(ReplyVoice.engine(.system))
                    Text("OpenAI (cloud)").tag(ReplyVoice.engine(.openai))
                    ForEach(LiveProviders.choices, id: \.spec) { c in Text(c.name).tag(ReplyVoice.live(c.spec)) }
                }
                .disabled(!state.voiceOn)
                .onChange(of: state.voiceEngine) { _, _ in state.voiceName = "" }
                if state.picksLive { keyRow(liveChoice.company, account: liveChoice.keyAccount) }
                if !state.picksLive {
                    Picker("Voice", selection: $state.voiceName) {
                        Text("Default").tag("")
                        if state.voiceEngine == .system {
                            ForEach(SystemSpeech.voices, id: \.id) { v in Text(v.name).tag(v.id) }
                        } else {
                            ForEach(SpeechSettings.cloudVoices, id: \.self) { Text($0.capitalized).tag($0) }
                        }
                    }
                    .disabled(!state.voiceOn)
                    if state.voiceOn, state.voiceEngine == .openai { keyRow("OpenAI", account: "OPENAI_API_KEY") }
                    LabeledContent("Rate") {
                        HStack(spacing: 8) {
                            Text("Slow").font(.callout).foregroundStyle(.secondary)
                            Slider(value: $state.voiceRate, in: 0...1).frame(width: 170)
                                .accessibilityLabel("Speech rate")
                            Text("Fast").font(.callout).foregroundStyle(.secondary)
                        }
                        .fixedSize()
                    }
                    .disabled(!state.voiceOn)
                    LabeledContent("Test") {
                        Button("Play Sample") { state.playTestReply() }
                            .accessibilityHint("Speaks one sample line in the chosen voice. No microphone needed.")
                    }
                    .disabled(!state.voiceOn)
                }
            } header: {
                Text("Spoken Replies")
            } footer: {
                Text(state.picksLive ? state.liveVoiceNote : state.voiceEngine == .system
                     ? "Spoken on this Mac: no key, nothing leaves your computer. The talk keys or Esc stop it at once."
                     : (KeychainStore.has(account: "OPENAI_API_KEY")
                        ? "Each reply's text goes to OpenAI with your OpenAI key and plays as it streams. The talk keys or Esc stop it at once."
                        : "No OpenAI key is saved, so replies use this Mac's voice for now. Add a key above to use the cloud voice; a ChatGPT plan does not include one."))
            }
            if state.offersHandsFree {
                Section {
                    Text("\(state.picksLive ? "Right-click the pill and pick Hands-free" : "Click 2PixelPilot in the Dock") to start. To stop, click the Dock icon again or close the pill. Speak without a wake word. What you say while Drive is busy runs by itself when the task ends. Say “stop” to cancel and close the mic.")
                } header: {
                    Text("Hands-free Drive")
                } footer: {
                    Text("Speech is recognized on this Mac. Your ChatGPT plan handles commands and screen context. No voice API key is needed. With Memory on, Drive checks titles locally for 90 seconds after scrolling. Say “forget this page” to clear recent scrolls.")
                }
                LiveModeSection(state: state) { liveRows }
            } else {
                liveSection
            }
        }
        .onAppear { microphoneList = state.microphones.inputDevices() }
    }

    /// Live mode's own voice model (not the planner): which one, and its key.
    var liveSection: some View {
        Section {
            liveRows
        } header: {
            Text("Live Mode")
        } footer: {
            Text("While Live is on, your voice and screen stream to \(liveChoice.company == "Gemini" ? "Google" : "OpenAI"). Cloud Live requires its own API key. For Drive with your ChatGPT plan, click 2PixelPilot in the Dock to start Hands-free. Speech stays on this Mac.")
        }
    }

    private var liveChoice: (spec: String, name: String, company: String, keyAccount: String) {
        state.liveChoice
    }

    @ViewBuilder var liveRows: some View {
        let spec = state.liveSpec
        Picker(selection: Binding(get: { spec }, set: { new in
            guard new != spec else { return }
            state.liveProvider = new
            state.brainSettingsChanged()  // the brain gets that model's key
        })) {
            ForEach(LiveProviders.choices, id: \.spec) { c in Text(c.name).tag(c.spec) }
        } label: {
            Text("Live voice")
            Text("Cloud Live streams audio to the voice model you select here.")
        }
        if !state.picksLive { keyRow(liveChoice.company, account: liveChoice.keyAccount) }  // else under Speak replies
    }

    // MARK: - Privacy & Safety

    var safetySection: some View {
        Section {
            VStack(alignment: .leading, spacing: 8) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Mode")
                    Text(state.mode.note).font(.callout).foregroundStyle(.secondary)
                }
                ModeSegments(mode: $state.mode, driveAllowed: state.driveConsent)
            }
            LabeledContent {
                HStack(spacing: 8) {
                    Text("Careful").font(.callout).foregroundStyle(.secondary)
                    Slider(value: $state.speed, in: 0...1, step: 0.5).frame(width: 170)
                        .accessibilityLabel("Speed")
                    Text("Fast").font(.callout).foregroundStyle(.secondary)
                }
                .fixedSize()
            } label: {
                Text("Speed")
                Text("Careful waits for the screen to settle between steps. Fast checks busy apps more often. Changes apply to the next task.")
            }
            Toggle(isOn: $state.confirmRisky) {
                Text("Ask before sending, deleting, paying or entering a password")
                Text("Off: it still asks before quitting an app or closing a window or tab.")
            }
            LabeledContent {
                HStack(spacing: 6) {
                    Text("\(state.countdown) seconds").monospacedDigit().foregroundStyle(.secondary)
                    Stepper("Countdown", value: $state.countdown, in: 1...60).labelsHidden()
                }
            } label: {
                Text("Manual approval timeout")
                Text("A step marked “Skips in” is canceled if you don’t answer. Voice replies get at least 20 seconds.")
            }
            Toggle(isOn: $state.autoApprove) {
                Text("Auto-approve after countdown")
                Text("If you stay silent, steps marked “Continues in” run when the timer ends. This can move selected mail to Trash. Payments and permanent deletion still need approval.")
            }
            .disabled(!state.autoStartBrain)
            if state.autoStartBrain && state.autoApprove {
                Picker("Auto-approve after", selection: Binding(get: { state.approvalDelay }, set: { state.continueAfter = Int($0) })) {
                    let delay = state.approvalDelay
                    if !AppState.continueDelays.map(Double.init).contains(delay) {
                        Text("\(delay.formatted()) seconds").tag(delay)
                    }
                    ForEach(AppState.continueDelays, id: \.self) { seconds in
                        Text("\(seconds) seconds").tag(Double(seconds))
                    }
                }
            }
            Text(state.autoStartBrain
                 ? "In Hands-free or Gemini Live, look for “Say yes or no”. Say “yes”, “allow” or “approve that” to act now. Say “no” or “cancel” to skip. Hover over the card to pause the timer."
                 : "The connected brain controls automatic approval. Change this setting on the computer running it.")
                .font(.callout).foregroundStyle(.secondary)
            Toggle(isOn: $state.driveConsent) {
                Text("Allow Drive mode")
                Text("Drive uses your real mouse and keyboard.")
            }
            Picker(selection: $state.pointerTolerance) {
                ForEach(PointerTolerance.allCases, id: \.self) { Text($0.title).tag($0) }
            } label: {
                Text("Pointer tolerance")
                Text(state.pointerTolerance.note + " Used in Drive and Dry-run.")
            }
            LabeledContent("Stop everything", value: "Esc twice, always on")
        } header: { Text("Safety") }
    }

    var privacy: some View {
        Form {
            hero(.privacy)
            safetySection
            Section {
                Picker("Share", selection: $state.captureMode) {
                    Text("Whole screen").tag(CaptureMode.screen)
                    Text("One app (Private mode)").tag(CaptureMode.app)
                }
                if state.captureMode == .app {
                    Picker("App to share", selection: $state.privateApp) {
                        Text("Pick an app").tag("")
                        ForEach(Self.appChoices(state.privateApp), id: \.self) { Text($0).tag($0) }
                    }
                }
                LabeledContent("Sent to") { Text(state.sendingText).foregroundStyle(.secondary).multilineTextAlignment(.trailing) }
                Toggle(isOn: $state.hidePasswordManagers) {
                    Text("Hide password managers")
                    Text("On: the visible part of 1Password, Bitwarden, KeePassXC, Dashlane, LastPass, Proton Pass, Keychain Access, Passwords and password prompt windows is black in every frame. Browser extension popups are not covered.")
                }
                Toggle(isOn: $state.letModelSeePixelPilot) {
                    Text("Let the model see 2PixelPilot")
                    Text("Drive and Background always hide the companion and floating panels from capture so they don’t cover the target.")
                }
            } header: {
                Text("What Leaves Your Mac")
            } footer: {
                VStack(alignment: .leading, spacing: 4) {
                    Text(state.captureMode == .screen
                         ? "Every window on the display you are using streams to the model while 2PixelPilot runs, plus your voice and the text of the app you are using."
                         : "Only that app's windows are sent; everything else is blacked out, and 2PixelPilot reads and acts in that app only.")
                    Text((state.hidePasswordManagers ? "Password managers and password prompts are blacked out. "
                                                     : "Password managers are not hidden. ")
                         + (state.letModelSeePixelPilot ? "2PixelPilot's own windows are sent too." : "2PixelPilot's own windows are never sent."))
                    if state.companion.memoryEnabled {
                        Text(state.shownRecipients.isEmpty ? Disclosure.memoryLocal : Disclosure.memorySent)
                    }
                }
            }
            Section {
                NavigationLink(value: Sub.memory) {
                    HStack {
                        SettingName(title: Sub.memory.rawValue, detail: "What 2PixelPilot keeps about you and your earlier tasks.",
                                    symbol: "brain.head.profile", tile: Color(nsColor: .systemPurple))
                        Spacer()
                        Text(state.companion.memoryEnabled ? "On" : "Off").foregroundStyle(.secondary)
                    }
                }
                NavigationLink(value: Sub.appNotes) {
                    SettingName(title: Sub.appNotes.rawValue, detail: "Instructions the model follows in one app only.",
                                symbol: "note.text", tile: Color(nsColor: .systemOrange))
                }
            } header: { Text("What It Remembers") }
            Section {
                let granted = state.currentPermissions()
                permissionRow("Screen Recording", "See your screen, so it knows where to click.", granted.screenRecordingWorks,
                              symbol: "rectangle.inset.filled.badge.record", tile: Color(nsColor: .systemRed)) {
                    PermissionsModel.open("Privacy_ScreenCapture")
                }
                permissionRow(ControlPermission.name(), "Click and type for you.", granted.accessibility,
                              symbol: "accessibility", tile: Color(nsColor: .systemBlue)) {
                    PermissionsModel.open("Privacy_Accessibility")
                }
                if let note = ControlPermission.note() {
                    Text(note).font(.callout).foregroundStyle(.secondary)
                }
                if let stale = InputReadiness.staleGrantNote(granted) {
                    Text(stale).font(.callout).foregroundStyle(.secondary)
                }
                permissionRow("Microphone", "Hear you while you hold the talk keys.", mic.status == .authorized,
                              symbol: "mic.fill", tile: Color(nsColor: .systemOrange),
                              button: mic.status == .notDetermined ? "Allow…" : "Open Settings…") {
                    Task { await mic.resolve { PermissionsModel.open("Privacy_Microphone") } }
                }
                .disabled(mic.requesting)
                .onAppear { mic.refresh() }
                .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
                    mic.refresh()
                }
            } header: { Text("Permissions") }
        }
    }

    /// Running apps for the Private mode picker, keeping the saved one listed.
    static func appChoices(_ saved: String) -> [String] {
        var apps = AppState.shareableApps()
        if !saved.isEmpty, !apps.contains(saved) { apps.insert(saved, at: 0) }
        return apps
    }

    func permissionRow(_ name: String, _ why: String, _ ok: Bool, symbol: String, tile: Color,
                       button: String = "Open Settings…", action: @escaping () -> Void) -> some View {
        LabeledContent {
            if ok {
                Label("Allowed", systemImage: "checkmark.circle.fill").labelStyle(.titleAndIcon).foregroundStyle(P.landedText)
            } else {
                Button(button, action: action)
            }
        } label: {
            SettingName(title: name, detail: why, symbol: symbol, tile: tile)
        }
    }
}
