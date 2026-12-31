import AVFoundation
import Foundation
import Testing
@testable import PixelPilotClient

/// PCM16 that rises by `step` each frame, so every rendered frame shows which
/// buffer it came from and where in it.
private func ramp(from first: Int16, step: Int16, frames: Int) -> [Int16] {
    (0..<frames).map { first + Int16($0) * step }
}

private func data(_ samples: [Int16]) -> Data {
    samples.map(\.littleEndian).withUnsafeBytes { Data($0) }
}

private func offlinePlayer() throws -> VoicePlayer {
    let player = VoicePlayer()
    try player.engine.enableManualRenderingMode(.offline, format: player.format, maximumFrameCount: 256)
    return player
}

private func render(_ player: VoicePlayer, _ frames: AVAudioFrameCount) throws -> [Float] {
    try #require(player.engine.isRunning)
    let output = try #require(AVAudioPCMBuffer(pcmFormat: player.format, frameCapacity: frames))
    #expect(try player.engine.renderOffline(frames, to: output) == .success)
    let samples = try #require(output.floatChannelData).pointee
    return Array(UnsafeBufferPointer(start: samples, count: Int(output.frameLength)))
}

private func matches(_ rendered: [Float], _ expected: [Int16]) -> Bool {
    rendered.count == expected.count && zip(rendered, expected).allSatisfy { abs($0 - Float($1) / 32768) < 0.0001 }
}

@Test func cancellingAnUnusedPlayerNeverOpensAnAudioNode() {
    let player = VoicePlayer()
    player.play(Data())
    player.flush()
    player.stop()
    #expect(player.playerNode == nil)
    #expect(!player.isPlaying)
}

@Test func voicePlayerPlaysOnlyNewAudioAfterAFlushOrStop() throws {
    let player = try offlinePlayer()
    defer { player.stop() }
    let old = ramp(from: 1_000, step: 20, frames: 256)
    let new = ramp(from: -1_000, step: -30, frames: 256)
    for interrupt in [{ player.flush() }, { player.stop() }] {
        player.play(data(old))
        // Only part of the first buffer: its rest must not come back.
        let started = try render(player, 100)
        #expect(matches(started, Array(old.prefix(100))))
        interrupt()
        player.play(data(new))
        let resumed = try render(player, 256)
        #expect(matches(resumed, new))
        player.flush()
    }
}

/// Two lines can reach a new player at once (stop, then speak again): the
/// second must not schedule on a node that is attached but not yet connected.
@Test func voicePlayerSetsUpOnceWhenPlaybackStartsConcurrently() throws {
    let samples = ramp(from: 1_000, step: 20, frames: 256)
    let pcm = data(samples)
    for _ in 0..<50 {
        let player = try offlinePlayer()
        DispatchQueue.concurrentPerform(iterations: 4) { i in
            if i == 3 { player.flush() } else { player.play(pcm) }
        }
        player.flush()
        player.play(pcm)
        let rendered = try render(player, 256)
        #expect(matches(rendered, samples))
        player.stop()
    }
}

/// The headphones switched while a reply was playing: macOS stops the engine
/// and posts a configuration change. Every buffer that had not finished plays,
/// in order, though no new audio arrives. Before, the reply ended there.
@Test func voicePlayerFinishesTheReplyAfterTheSoundDeviceChanges() async throws {
    let player = try offlinePlayer()
    defer { player.stop() }
    let parts = [1_000, 5_000, 9_000].map { ramp(from: Int16($0), step: 5, frames: 256) }
    parts.forEach { player.play(data($0)) }
    let started = try render(player, 100)
    #expect(matches(started, Array(parts[0].prefix(100))))
    player.engine.stop()
    NotificationCenter.default.post(name: .AVAudioEngineConfigurationChange, object: player.engine)
    for _ in 0..<100 where !player.engine.isRunning { try await Task.sleep(nanoseconds: 10_000_000) }
    var rest: [Float] = []
    for _ in 0..<3 { rest += try render(player, 256) }
    #expect(matches(rest, parts.flatMap { $0 }))
}

/// The user talked over the reply just before the device changed: it stays dropped.
@Test func aFlushedReplyDoesNotComeBackWhenTheSoundDeviceChanges() async throws {
    let player = try offlinePlayer()
    defer { player.stop() }
    player.play(data(ramp(from: 1_000, step: 20, frames: 256)))
    _ = try render(player, 100)
    player.flush()
    player.engine.stop()
    NotificationCenter.default.post(name: .AVAudioEngineConfigurationChange, object: player.engine)
    try await Task.sleep(nanoseconds: 200_000_000)
    #expect(!player.engine.isRunning)
}
