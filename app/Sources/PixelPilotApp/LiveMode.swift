import PixelPilotClient
import PixelPilotCore
import SwiftUI

/// Live mode as a feature of its own, next to Hands-free: a realtime cloud
/// voice (Gemini Live or OpenAI Realtime) you can talk over.
///
/// Hands-free and spoken replies do not depend on anything here. With the
/// setting off, `chosen` is never true and every hook reads as if this file
/// were not there. To take the feature out: delete this file and its tests,
/// then the lines that name `liveMode`, `LiveModeRow`, `LiveModeSection`,
/// `replyVoice`, `picksLive`, `talksLive` and `afterLiveFailed`.
struct LiveMode: Equatable {
    static let settingKey = "liveModeEnabled"
    /// Settings > Voice > Live Mode: offer it beside Hands-free. Off until turned on.
    var enabled = false
    static let speaksKey = "liveSpeaksReplies"
    /// Picked under Speak replies: the pill's mic and a Dock click start Live.
    var speaks = false
    /// The live session that runs, or waits for consent, is this one, not Hands-free.
    var chosen = false
    /// The last switch turned on was this one, so `liveError` is about it.
    var usedLast = false
}

/// What Speak replies offers: a voice that reads the written answers, or Live,
/// which hears and answers in one (its model, `LiveProviders.choices`). The
/// engine keeps its own setting.
enum ReplyVoice: Hashable {
    case engine(SpeechSettings.Engine)
    case live(String)
}

extension AppState {
    /// Live has its own switch: only where Hands-free took the place of the usual one.
    var offersLiveMode: Bool { liveMode.enabled && offersHandsFree }

    /// The usual switch starts Hands-free, not a cloud session.
    var startsHandsFree: Bool { offersHandsFree && !liveMode.chosen }

    /// Live mode is on, or waits for the user to accept its company.
    var liveModeActive: Bool { liveMode.chosen && (live || wantsLive) }

    /// What the usual switch (Hands-free, or Live without this feature) shows.
    var usualLiveOn: Bool { live && !(offersLiveMode && liveMode.chosen) }

    /// Live streams the microphone, so a voice kept on this Mac rules it out.
    /// Turning on Live mode is the user's word that this session's voice may
    /// go to its model although a downloaded speech model writes down the talk
    /// keys. "Voice stays on this Mac" is never overruled.
    var liveKeptOut: Bool {
        if liveMode.chosen { return voiceLocal || (speechModel.isEmpty && voiceStaysLocal) }
        return voiceKeptLocal || voiceStaysLocal
    }

    func setLiveModeEnabled(_ on: Bool) {
        guard on != liveMode.enabled else { return }
        if !on {
            setLiveMode(false)
            setSpeaksLive(false)
        }
        liveMode.enabled = on
        defaults.set(on, forKey: LiveMode.settingKey)
        liveError = nil
    }

    func setLiveMode(_ on: Bool) {
        guard on else {
            guard liveMode.chosen else { return }
            switchLive(false)
            leaveLiveMode()
            return
        }
        guard offersLiveMode, !liveModeActive else { return }
        if live { endLive(notify: true) }  // Hands-free and Live never run together
        liveMode.chosen = true
        liveMode.usedLast = true
        session?.speakLive = liveVoice
        switchLive(true)
        if !live && !wantsLive { leaveLiveMode() }  // refused, or no microphone
    }

    /// Live mode ended: everything reads as Hands-free again.
    func leaveLiveMode() {
        guard liveMode.chosen else { return }
        liveMode.chosen = false
        wantsLive = false
        if needsDisclosure && disclosureAccepted { needsDisclosure = false }  // it was asked for Live only
        session?.speakLive = liveVoice
    }

    // MARK: Picked under Speak replies

    var replyVoice: ReplyVoice {
        get { liveMode.speaks ? .live(liveChoice.spec) : .engine(voiceEngine) }
        set {
            switch newValue {
            case .live(let spec):
                let changed = spec != liveSpec
                if changed { setLiveMode(false) }
                setLiveModeEnabled(true)
                setSpeaksLive(true)
                liveProvider = spec  // a pick: no longer by which key is saved
                if changed { brainSettingsChanged() }  // the brain gets that model's key
            case .engine(let engine):
                setLiveMode(false)
                setSpeaksLive(false)
                voiceEngine = engine
            }
        }
    }

    private func setSpeaksLive(_ on: Bool) {
        guard on != liveMode.speaks else { return }
        liveMode.speaks = on
        defaults.set(on, forKey: LiveMode.speaksKey)
        liveError = nil
    }

    var picksLive: Bool { liveMode.speaks && voiceOn }

    /// The pill's mic and a Dock click start Live. Not while the voice must
    /// stay on this Mac, and not right after Live failed to start: then they
    /// do what they do without this feature, so talking always works.
    var talksLive: Bool {
        guard picksLive, !liveDidNotStart else { return false }
        return offersHandsFree ? !(voiceLocal || (speechModel.isEmpty && voiceStaysLocal)) : !liveKeptOut
    }

    private var liveDidNotStart: Bool { liveError != nil && !liveRan && (liveMode.usedLast || !offersHandsFree) }

    func talkLive() {
        guard !live else { return }
        if offersLiveMode { setLiveMode(true) } else { setLive(true) }
    }

    /// Said with the reason Live did not start: what the mic does instead.
    var afterLiveFailed: String? {
        picksLive && offersHandsFree && liveDidNotStart ? "The mic starts Hands-free for now." : nil
    }

    var liveChoice: (spec: String, name: String, company: String, keyAccount: String) {
        LiveProviders.choices.first { $0.spec == liveSpec } ?? LiveProviders.choices[0]
    }

    var liveVoiceName: String { liveChoice.name }

    var liveVoiceNote: String {
        let choice = liveChoice
        if voiceLocal { return "“Use a speech server on this Mac” is on above, so your voice stays here and \(liveVoiceName) stays off." }
        if !keyIsSaved(choice.keyAccount) { return "\(liveVoiceName) needs a \(choice.company) key. Add one above, then click the mic and talk." }
        return "Click the pill’s mic, or 2PixelPilot in the Dock, and just talk. It answers in real time and you can talk over it. Your voice and screen go to \(liveModeCompany) while it is on, which may charge for it. Answers to what you type are read by \(voiceEngine == .system ? "this Mac" : "the OpenAI voice")."
    }

    var liveModeCompany: String {
        LiveProviders.choices.first { $0.spec == liveSpec }?.company == "OpenAI" ? "OpenAI" : "Google"
    }

    var liveModeHint: String {
        if liveMode.chosen && wantsLive { return "Waiting for your OK to share with \(liveModeCompany)." }
        if liveMode.chosen && live { return liveRan ? "Listening. Just talk; you can talk over it." : "Starting…" }
        return "Talk back and forth in real time. Your voice and screen go to \(liveModeCompany)."
    }
}

/// The Live switch under Hands-free.
struct LiveModeRow: View {
    @ObservedObject var state: AppState

    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            VStack(alignment: .leading, spacing: 2) {
                Text("Live")
                if !state.live, state.liveMode.usedLast, let error = state.liveError {
                    Text(error).font(.caption).foregroundStyle(P.cutaway)
                        .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                } else {
                    Text(state.liveModeHint).font(.caption).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            Spacer()
            Toggle("Live mode", isOn: Binding(get: { state.liveModeActive }, set: { state.setLiveMode($0) }))
                .toggleStyle(.switch).controlSize(.small).labelsHidden()
        }
    }
}

/// Settings > Voice > Live Mode, while Hands-free has the usual switch.
/// `details`: the voice and its key, shown once it is on.
struct LiveModeSection<Details: View>: View {
    @ObservedObject var state: AppState
    @ViewBuilder var details: Details

    var body: some View {
        Section {
            Toggle(isOn: Binding(get: { state.liveMode.enabled }, set: { state.setLiveModeEnabled($0) })) {
                Text("Live mode")
                Text("Adds a Live switch under Hands-free. Hands-free and spoken replies stay as they are.")
            }
            if state.liveMode.enabled { details }
        } header: {
            Text("Live Mode")
        } footer: {
            Text("A real-time voice you can talk over. While Live is on, your voice and screen stream to \(state.liveModeCompany), which may charge for it. It needs its own API key and always speaks its replies.")
        }
    }
}
