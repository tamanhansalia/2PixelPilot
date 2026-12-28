import CoreGraphics
import Foundation
import Testing
@testable import PixelPilotClient
@testable import PixelPilotCore

/// Hands-free end to end, with sound: the real client and this Mac's voice,
/// the real brain with its on-device speech recognizer, over the real
/// WebSocket. A scripted planner that only talks stands in for the model, so
/// nothing is ever clicked or typed. The "microphone" hears a request (spoken
/// by `say`) and then the app's own reply, as from a loudspeaker.
///
/// Opt in (it needs parakeet:v3 downloaded; "loud" instead of 1 to hear it):
///
///   PIXELPILOT_E2E_VOICE=1 app/scripts/test.sh --filter HandsFreeEndToEndTests
@Suite(.serialized) struct HandsFreeEndToEndTests {
    static var enabled: Bool { ProcessInfo.processInfo.environment["PIXELPILOT_E2E_VOICE"] != nil && BrainProcessTests.hasVenv }

    /// Silent unless PIXELPILOT_E2E_VOICE=loud: the voice runs either way.
    static let volume: Float = ProcessInfo.processInfo.environment["PIXELPILOT_E2E_VOICE"] == "loud" ? 1 : 0

    /// The Mac's voice, with a record of what it said.
    final class HeardSpeech: SpeechEngine {
        let real = SystemSpeech()
        var name: String { real.name }
        var spoken: [String] = []
        var isSpeaking: Bool { real.isSpeaking }
        func speak(_ text: String) {
            spoken.append(text)
            guard let u = real.utterance(text) else { return }
            u.volume = HandsFreeEndToEndTests.volume
            real.play(u)
        }
        func stop() { real.stop() }
    }

    /// One reply per request, then `done`. Never an input line.
    static let brain = """
    import sys
    from pixelpilot.providers.fake import FakeProvider
    from pixelpilot.server.session import Session
    REPLIES = [
        'say "Welcome back. Which song do you want to hear?"\\ndone "Asked for the song."\\n',
        'answer "## Riptide\\\\n- It is by **Vance Joy**"\\ndone "Answered."\\n',
        'done "Opened YouTube."\\n',
        'say "This is a long reply that goes on and on, so that there is time to say stop before it ends."\\n',
    ]
    async def warm(self): return None
    Session.planner = lambda self, spec: FakeProvider("scripted", REPLIES.pop(0) if REPLIES else 'done "x"\\n')
    Session.warm_provider = warm
    Session.prime_planner = lambda self, *a, **k: None
    from pixelpilot.cli import main
    sys.exit(main())
    """

    /// `text` as 24 kHz PCM16, spoken by another voice than the app's.
    static func sound(_ text: String) throws -> Data {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("pp-voice-\(UUID().uuidString).wav")
        defer { try? FileManager.default.removeItem(at: url) }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/say")
        p.arguments = ["-v", "Samantha", "-o", url.path, "--file-format=WAVE", "--data-format=LEI16@24000", text]
        try p.run()
        p.waitUntilExit()
        let wav = try Data(contentsOf: url)
        let start = try #require(wav.range(of: Data("data".utf8))).upperBound + 4
        return wav.subdata(in: start..<wav.count - (wav.count - start) % 2)
    }

    func waitUntil(_ timeout: Double, _ cond: () -> Bool) async {
        let end = Date().addingTimeInterval(timeout)
        while !cond() && Date() < end { try? await Task.sleep(nanoseconds: 20_000_000) }
    }

    @MainActor @Test(.enabled(if: HandsFreeEndToEndTests.enabled)) func repliesAreHeardAndNeverObeyed() async throws {
        let port = BrainProcessTests().freePort(), token = BrainLaunch.newOwnerToken()
        let p = Process()
        p.executableURL = URL(fileURLWithPath: BrainProcessTests.venvPython)
        p.arguments = ["-c", Self.brain, "serve", "--host", "127.0.0.1", "--port", String(port),
                       "--app-provider", "chatgpt:gpt-6.1-terra", "--stt", "parakeet:v3", "--stt-language", "en"]
        var env = ProcessInfo.processInfo.environment.filter { !$0.key.hasSuffix("_API_KEY") }
        env["PYTHONPATH"] = BrainProcessTests.root + "/src"
        env["PIXELPILOT_OWNER_TOKEN"] = token
        p.environment = env
        try p.run()
        defer { p.terminate() }
        await waitUntil(30) { BrainProcess.listening(host: "127.0.0.1", port: port) }

        var cfg = SessionConfig()
        cfg.brainURL = URL(string: "ws://127.0.0.1:\(port)/v1/session")!
        cfg.ownerToken = token
        cfg.mode = .drive
        cfg.driveConsent = true
        cfg.captureEnabled = false
        cfg.interruptOnUserInput = false  // someone may be using this Mac
        let s = ClientSession(config: cfg, overlay: OverlayController())  // never shown; the brain sends answer cards only to a client with one
        s.makeTap = { InputTapStartTests.tap($0, enabled: true) }  // needs no permission, hears nothing
        let voice = HeardSpeech()
        s.speaker = voice
        var connected = false, heard: [String] = [], lines: [String] = []
        s.events.connected = { _ in connected = true }
        s.events.liveTranscript = { if $0.role == "user", $0.final == true { heard.append($0.text) } }
        s.events.commandDone = { c, _ in lines.append(c.line) }
        s.start()
        defer { s.close() }
        await waitUntil(10) { connected }
        s.startLive(provider: ClientSession.handsFreeProvider)
        await waitUntil(10) { s.live != nil }
        #expect(s.live?.replies_aloud == true)
        let display = DisplayGeometry(id: CGMainDisplayID(), x: 0, y: 0, widthPt: 64, heightPt: 48, scale: 1)
        let jpeg = try GuideEndToEndTests().jpeg(width: 64, height: 48)

        // The microphone: one 40 ms chunk every 40 ms, whatever is in the room.
        var room = Data(), seq: UInt32 = 0
        let mic = Timer(timeInterval: 0.04, repeats: true) { _ in
            var chunk = Data(room.prefix(1_920))
            room.removeFirst(chunk.count)
            chunk.append(Data(count: 1_920 - chunk.count))
            seq += 1
            s.sendHandsFreeAudio(chunk, seq: seq)
            if seq % 10 == 1 {
                s.sendFrame(CapturedFrame(jpeg: jpeg, seq: seq, ts: s.clock.now(), width: 64, height: 48, display: display,
                                          changedRect: [0, 0, 64, 48], cropped: false, windows: 1))
            }
        }
        RunLoop.main.add(mic, forMode: .common)
        defer { mic.invalidate() }

        /// Ask, then let the microphone hear the reply while it is spoken.
        func ask(_ request: String, reply: String, echo: Bool = true) async throws {
            let own = echo ? try Self.sound(reply) : Data()
            room = try Self.sound(request)
            await waitUntil(20) { voice.spoken.last == reply && voice.isSpeaking }
            #expect(voice.spoken.last == reply && voice.isSpeaking, "\(request) -> \(voice.spoken), heard \(heard)")
            #expect(s.replyingAloud)
            room = own
        }
        let first = "Welcome back. Which song do you want to hear?"
        try await ask("Hello, are you ready to play a song?", reply: first)
        await waitUntil(20) { !s.replyingAloud }
        try await Task.sleep(nanoseconds: 400_000_000)  // a person answers a moment later
        try await ask("Who sings the song Riptide?", reply: "Riptide. It is by Vance Joy.")
        await waitUntil(20) { !s.replyingAloud }
        try await Task.sleep(nanoseconds: 400_000_000)
        try await ask("Please open the YouTube website for me.", reply: "Opened YouTube.")
        await waitUntil(20) { !s.replyingAloud }
        try await Task.sleep(nanoseconds: 1_500_000_000)
        #expect(heard.count == 3, "only the three requests: \(heard)")
        #expect(voice.spoken.count == 3, "\(voice.spoken)")

        // "Stop" over a long reply: silent at once, and hands-free is off.
        try await ask("Tell me a long story about the weather.", reply:
            "This is a long reply that goes on and on, so that there is time to say stop before it ends.", echo: false)
        room = try Self.sound("Stop.")
        await waitUntil(6) { !voice.isSpeaking && s.live == nil }
        #expect(!voice.isSpeaking && s.live == nil && !s.replyingAloud)
        #expect(s.executor.postedCount == 0)  // it only talked
        #expect(lines.allSatisfy { $0.hasPrefix("say") || $0.hasPrefix("answer") || $0.hasPrefix("done") }, "\(lines)")
        print("heard:", heard, "spoken:", voice.spoken)
    }
}
