import Foundation
import PixelPilotClient
import PixelPilotCore
import Testing
@testable import PixelPilotApp

/// Live mode is its own switch beside Hands-free; off, nothing changes.

private final class LiveMic: MicrophoneStreaming {
    var onChunk: ((Data) -> Void)?
    var onLevel: ((Double) -> Void)?
    var deviceID: UInt32?
    var startError: Error?
    private(set) var starts = 0
    private(set) var stops = 0

    var fails = false
    func start() throws {
        if fails { throw NSError(domain: "mic", code: 1) }
        starts += 1
        if let startError { throw startError }
    }

    func stop() { stops += 1 }

    func emit(_ data: Data = Data([0, 0])) { onChunk?(data) }
}

private let suite = "io.github.tamanhansalia.pixelpilot.app.live-mode-tests"

/// The ChatGPT plan in Drive with a speech model on this Mac: where Hands-free is offered.
@MainActor
private func drive(_ mic: LiveMic, enabled: Bool = true, googleAccepted: Bool = true) -> AppState {
    KeychainStore.service = "io.github.tamanhansalia.pixelpilot.live-mode-tests"
    let store = UserDefaults(suiteName: suite)!
    store.removePersistentDomain(forName: suite)
    let s = AppState(store: store, mic: mic)
    s.keyIsSaved = { _ in false }
    s.chatgptSignIn = .chatgpt
    s.agentAccounts = [.codex: .signedIn, .claude: .missing, .antigravity: .missing]
    s.speechModel = "parakeet:v3"
    s.brainReportsVoiceLocal = true
    s.provider = ChatGPTPlan.providerName
    s.model = "gpt-6.1-terra"
    s.driveConsent = true
    s.mode = .drive
    s.captureMode = .screen
    s.voiceOn = false
    s.consent = Disclosure.Consent(accepted: Set(s.recipients(includeLive: false) + (googleAccepted ? ["Google"] : [])))
    s.startAudioWatch = { _ in { } }
    s.readPermissions = { .init(screenRecording: true, accessibility: true, microphone: .allowed) }
    s.recordReadiness = { _ in }
    var cfg = SessionConfig()
    cfg.mode = .drive
    cfg.driveConsent = true
    cfg.ownerToken = "local-test"
    let session = ClientSession(config: cfg)
    s.session = session
    s.wire(session)
    s.status = .connected
    s.setLiveModeEnabled(enabled)
    return s
}

private func reply(_ s: AppState, on: Bool, provider: String, error: String? = nil) throws {
    var d: [String: Any] = ["provider": provider, "on": on]
    d["error"] = error
    s.session?.events.liveState(try JSONDecoder().decode(LiveState.self, from: JSONSerialization.data(withJSONObject: d)))
}

@Suite(.serialized) @MainActor struct LiveModeTests {
    @Test func offItChangesNothing() {
        let mic = LiveMic()
        let s = drive(mic, enabled: false)
        #expect(!s.offersLiveMode && s.startsHandsFree)
        s.setLiveMode(true)  // no switch, no way in
        #expect(!s.live && !s.wantsLive && mic.starts == 0)
        #expect(!s.recipients(includeLive: true).contains("Google"))
        s.setLive(true)
        #expect(s.handsFree)
        #expect(!UserDefaults(suiteName: suite)!.bool(forKey: LiveMode.settingKey))
    }

    @Test func liveRunsBesideTheLocalSpeechModelAndSaysTheVoiceLeaves() throws {
        let mic = LiveMic()
        let s = drive(mic)
        #expect(!s.recipients(includeLive: true).contains("Google"))  // Hands-free: nothing new
        s.setLiveMode(true)
        #expect(s.live && !s.handsFree && s.liveModeActive && !s.usualLiveOn)
        #expect(mic.starts == 1)
        #expect(s.recipients(includeLive: true).contains("Google"))
        #expect(s.sendingText.contains("Google") && s.menuBarTitle.contains("Google"))
        #expect(s.liveVoice && s.session?.speakLive == true)  // it talks with Speak replies off
        try reply(s, on: true, provider: "gemini-live:gemini-live-1")
        #expect(s.liveRan)
        s.setLiveMode(false)
        #expect(!s.live && !s.liveMode.chosen && mic.stops == 1)
        #expect(!s.liveVoice && s.session?.speakLive == false)
        #expect(!s.sendingText.contains("Google"))
    }

    @Test func theTwoNeverRunTogether() {
        let s = drive(LiveMic())
        s.setLive(true)
        #expect(s.handsFree)
        s.setLiveMode(true)
        #expect(s.live && !s.handsFree && s.liveModeActive)
        s.setLive(true)
        #expect(s.handsFree && !s.liveModeActive && s.usualLiveOn)
        s.setLive(false)
        #expect(!s.live && !s.handsFree)
    }

    @Test func googleIsAskedForFirstAndSayingNoLeavesHandsFreeAlone() {
        let mic = LiveMic()
        let s = drive(mic, googleAccepted: false)
        var shown = 0
        s.showDisclosure = { shown += 1 }
        s.setLiveMode(true)
        #expect(shown == 1 && !s.live && s.wantsLive && mic.starts == 0)
        #expect(s.shownRecipients.contains("Google") && !s.disclosureAccepted)
        s.setLive(true)  // not accepted; Hands-free instead
        #expect(shown == 1 && s.handsFree && !s.wantsLive && !s.needsDisclosure && s.disclosureAccepted)
        s.setLive(false)
        s.setLiveMode(true)
        s.setLiveMode(false)  // switched off again while it waits
        #expect(!s.wantsLive && !s.liveMode.chosen && s.disclosureAccepted)
        s.setLiveMode(true)
        s.acceptDisclosure()
        #expect(s.live && s.liveModeActive && !s.handsFree && mic.starts == 1)
    }

    @Test func voiceStaysOnThisMacAlwaysWins() {
        let mic = LiveMic()
        let s = drive(mic)
        s.voiceLocal = true
        s.setLiveMode(true)
        #expect(!s.live && !s.liveMode.chosen && mic.starts == 0)
        s.voiceLocal = false
        mic.fails = true
        s.setLiveMode(true)
        #expect(!s.live && !s.liveMode.chosen)
    }

    @Test func aFailureIsShownUnderLiveAndEndsOnlyLive() throws {
        let s = drive(LiveMic())
        s.setLiveMode(true)
        try reply(s, on: false, provider: "gemini-live:gemini-live-1", error: "Live needs a Gemini API key")
        #expect(!s.live && !s.liveMode.chosen && s.liveMode.usedLast && s.liveError?.contains("Gemini") == true)
        s.setLive(true)
        #expect(s.handsFree && s.liveError == nil && !s.liveMode.usedLast)
        s.setLive(false)
        s.setLiveMode(true)
        s.setLiveModeEnabled(false)  // the setting turns a running Live off too
        #expect(!s.live && !s.offersLiveMode)
    }

    // MARK: Picked under Speak replies

    private var gemini: ReplyVoice { .live(LiveProviders.appDefault) }

    @Test func geminiLiveIsAChoiceUnderSpeakReplies() {
        let mic = LiveMic()
        let s = drive(mic, enabled: false)
        s.voiceOn = true
        #expect(s.replyVoice == .engine(.system) && !s.talksLive)
        s.replyVoice = gemini
        #expect(s.replyVoice == gemini && s.talksLive && s.offersLiveMode)
        #expect(!s.live && mic.starts == 0)  // a pick alone opens no microphone
        #expect(s.voiceEngine == .system)  // the voice for typed requests is kept
        let store = UserDefaults(suiteName: suite)!
        #expect(store.bool(forKey: LiveMode.speaksKey) && AppState(store: store, mic: LiveMic()).replyVoice == gemini)
        s.replyVoice = .engine(.openai)
        #expect(!s.talksLive && s.voiceEngine == .openai && !store.bool(forKey: LiveMode.speaksKey))
        s.replyVoice = gemini
        s.setLiveModeEnabled(false)
        #expect(s.replyVoice == .engine(.openai) && !s.talksLive)
    }

    /// Without a pick Live follows the key that is saved; the list never does.
    @Test func pickingGeminiLiveMeansGeminiWithOnlyAnOpenAIKey() {
        let s = drive(LiveMic())
        s.voiceOn = true
        s.keyIsSaved = { $0 == "OPENAI_API_KEY" }
        #expect(s.liveSpec == LiveProviders.openAIRealtime)
        s.replyVoice = gemini
        #expect(s.liveSpec == LiveProviders.appDefault && s.replyVoice == gemini && s.liveVoiceName == "Gemini Live")
        #expect(s.liveVoiceNote.contains("needs a Gemini key"))
        s.keyIsSaved = { $0 == "GEMINI_API_KEY" }
        #expect(s.liveVoiceNote.contains("Google"))
        s.replyVoice = .live(LiveProviders.openAIRealtime)
        #expect(s.liveSpec == LiveProviders.openAIRealtime && s.replyVoice != gemini)
    }

    @Test func thePillsMicStartsTheVoiceThatWasPicked() {
        let mic = LiveMic()
        let s = drive(mic)
        let pill = PopoverView(state: s, compact: true)
        pill.perform(.talk)
        #expect(s.handsFree)  // not picked: as before
        pill.perform(.stopListening)
        s.voiceOn = true
        s.replyVoice = gemini
        pill.perform(.talk)
        #expect(s.liveModeActive && !s.handsFree && mic.starts == 1)
        let stops = mic.stops
        pill.perform(.stopListening)
        #expect(!s.live && !s.liveMode.chosen && mic.stops == stops + 1)
        s.voiceOn = false  // Speak replies off: the pick waits
        pill.perform(.talk)
        #expect(s.handsFree)
    }

    @Test func pickingAnotherVoiceEndsLive() {
        let s = drive(LiveMic())
        s.voiceOn = true
        s.replyVoice = gemini
        s.talkLive()
        #expect(s.liveModeActive)
        s.replyVoice = .engine(.system)
        #expect(!s.live && !s.liveMode.chosen)
    }

    @Test func talkingStillWorksWhenLiveDoesNotStart() throws {
        let s = drive(LiveMic())
        s.voiceOn = true
        s.replyVoice = gemini
        let pill = PopoverView(state: s, compact: true)
        pill.perform(.talk)
        try reply(s, on: false, provider: "gemini-live:gemini-live-1", error: "Live needs a Gemini API key")
        #expect(!s.live && !s.talksLive && s.afterLiveFailed != nil)
        pill.perform(.talk)
        #expect(s.handsFree)
        pill.perform(.stopListening)
        #expect(s.talksLive && s.afterLiveFailed == nil)  // and Live is tried again after that
        // One that ran and then closed did work: the next click starts it again.
        pill.perform(.talk)
        try reply(s, on: true, provider: "gemini-live:gemini-live-1")
        try reply(s, on: false, provider: "gemini-live:gemini-live-1", error: "The session ended")
        #expect(!s.live && s.liveError != nil && s.talksLive)
    }

    @Test func aVoiceKeptOnThisMacNeverGoesToLive() {
        let mic = LiveMic()
        let s = drive(mic)
        s.voiceOn = true
        s.replyVoice = gemini
        s.voiceLocal = true
        #expect(!s.talksLive)
        PopoverView(state: s, compact: true).perform(.talk)
        #expect(s.handsFree && !s.liveModeActive && mic.starts == 0)
    }

    @Test func aDockClickStartsLiveOnlyWhenPicked() {
        let mic = LiveMic()
        let s = drive(mic)
        let bar = CommandBarController(state: s, openSettings: {}, openHistory: {})
        bar.moves = { false }
        var keyboard: [Bool] = []
        bar.order = { _, taking in keyboard.append(taking) }
        s.voiceOn = true
        s.replyVoice = gemini
        bar.openFromDock(listen: false)  // the app being opened
        #expect(!s.live && !s.wantsLive && mic.starts == 0)
        bar.openFromDock()
        #expect(s.liveModeActive && mic.starts == 1 && keyboard.last == false)
        bar.close()
        #expect(!s.live && mic.stops == 1)
        s.replyVoice = .engine(.system)
        bar.openFromDock()
        #expect(s.handsFree && !s.liveModeActive)
        bar.close()
    }
}
