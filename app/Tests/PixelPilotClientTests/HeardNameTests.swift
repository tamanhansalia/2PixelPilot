import Foundation
import Testing
@testable import PixelPilotClient
@testable import PixelPilotCore

/// `open` with a name as speech recognition wrote it.
@Suite struct HeardNameTests {
    private func app(_ names: String..., atHand: Bool = false) -> AppNameMatch.App {
        .init(path: "/Applications/\(names[0]).app", names: names, familiar: atHand)
    }

    private var mac: [AppNameMatch.App] {
        [app("ChatGPT"), app("Claude", atHand: true), app("Clock"), app("Grok Bot", atHand: true), app("OBS", "OBS Studio", atHand: true),
         app("Antigravity"), app("Antigravity IDE"), app("Google Chrome", "Chrome", atHand: true), app("Chrome Remote Desktop"),
         app("Meld Studio"), app("VoiceStudio"), app("Mail"), app("Maps"), app("Notes"), app("Photos"), app("Photo Booth"),
         app("System Settings"), app("Calculator"), app("Calendar"), app("Chess"), app("Siri"), app("Siri AI"),
         app("Roblox"), app("RobloxStudio", "Roblox Studio"), app("TextEdit"), app("2PixelApp")]
    }

    @Test(arguments: [
        ("chat GPT", "ChatGPT"), ("Chat G P T", "ChatGPT"), ("chatgpt", "ChatGPT"), ("Cloud", "Claude"), ("Clawed", "Claude"),
        ("Grogboat", "Grok Bot"), ("Grokboat", "Grok Bot"), ("Groke Bot", "Grok Bot"), ("Grogbot", "Grok Bot"), ("Gropbot", "Grok Bot"),
        ("obs studio", "OBS"), ("ante gravity", "Antigravity"), ("Antigravity IDE", "Antigravity IDE"), ("google crome", "Google Chrome"),
        ("text edit", "TextEdit"), ("calculater", "Calculator"), ("system setting", "System Settings"), ("two pixel app", "2PixelApp"),
        ("roblox studio", "RobloxStudio"),
    ])
    func aMisheardNameFindsItsApp(said: String, name: String) {
        let hit = AppNameMatch.find(said, in: mac)
        #expect(hit.near.first?.names[0] == name && hit.sure, "\(said): \(hit.near.map { $0.names[0] }) \(hit.sure)")
    }

    /// Not on this Mac, or fits several: nothing opens by itself.
    @Test(arguments: ["Slack", "Spotify", "Notion", "Photoshop", "Cheese", "Chase", "Studio", "Photo", "YouTube", "WhatsApp", "Gmail",
                      "a", "the menu", "invoice from yesterday", "Discord", "Figma", "Obsidian", "Cursor", "Signal", ""])
    func anotherNameNeverOpensAnApp(said: String) {
        let hit = AppNameMatch.find(said, in: mac)
        #expect(!hit.sure, "\(said) would open \(hit.near.first?.names[0] ?? "")")
    }

    /// "Open file" opened Bluetooth File Exchange.
    @Test func aSmallPartOfALongNameIsAGuessUnlessItIsAtHand() {
        #expect(!AppNameMatch.find("file", in: [app("Bluetooth File Exchange")]).sure)
        #expect(AppNameMatch.find("file", in: [app("Bluetooth File Exchange", atHand: true)]).sure)
        #expect(AppNameMatch.find("Word", in: [app("Microsoft Word")]).sure)
        #expect(AppNameMatch.find("settings", in: mac).sure)
    }

    /// What the brain is told, once per session: plain names, no paths.
    @Test func theAppsAtHandAreNames() {
        let names = ApplicationNames.namesAtHand()
        #expect(names.count <= 80 && Set(names).count == names.count)
        #expect(names.allSatisfy { !$0.contains("/") && !$0.hasSuffix(".app") && !$0.isEmpty })
    }

    @Test func whatTheUserHasAtHandWins() {
        let two = [app("Meld Studio"), app("OBS Studio", atHand: true)]
        #expect(!AppNameMatch.find("studio", in: two).sure)
        #expect(AppNameMatch.find("Cloud", in: [app("Claude", atHand: true), app("Clowd")]).near.first?.names[0] == "Clowd")
        #expect(AppNameMatch.find("grokbot", in: [app("Grok Bot"), app("Groc Bot", atHand: true)]).near.first?.names[0] == "Grok Bot")
    }

    // MARK: - reading the names on this Mac

    private func tempDir() throws -> URL {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    private func write(_ file: String, name: String? = nil, in dir: URL) throws -> URL {
        let url = dir.appendingPathComponent("\(file).app")
        let contents = url.appendingPathComponent("Contents")
        try FileManager.default.createDirectory(at: contents, withIntermediateDirectories: true)
        try PropertyListSerialization.data(fromPropertyList: ["CFBundleIdentifier": "example.\(UUID().uuidString)", "CFBundleName": name ?? file],
                                           format: .xml, options: 0).write(to: contents.appendingPathComponent("Info.plist"))
        return url
    }

    @Test func theCatalogHasSubfoldersAndTheDock() throws {
        let apps = try tempDir(), elsewhere = try tempDir()
        defer { [apps, elsewhere].forEach { try? FileManager.default.removeItem(at: $0) } }
        _ = try write("Alpha", name: "Alpha Writer", in: apps)
        _ = try write("Web Mail", in: apps.appendingPathComponent("Chrome Apps.localized"))
        let docked = try write("Portable", in: elsewhere)
        let gone = elsewhere.appendingPathComponent("Deleted.app")
        let list = ApplicationNames.catalog(directories: [apps.path], also: [docked, gone])
        #expect(Set(list.map { $0.names[0] }) == ["Alpha", "Web Mail", "Portable"])
        #expect(list.first { $0.names[0] == "Alpha" }?.names == ["Alpha", "Alpha Writer"])
        #expect(list.filter(\.familiar).map { $0.names[0] } == ["Portable"])
        #expect(ApplicationNames.inCatalog("web mail", apps: list) != nil)
        #expect(ApplicationNames.inCatalog("mail", apps: list) == nil)
    }

    // MARK: - what the brain is told

    private func executor(_ mode: InputMode = .drive, target: String? = nil) -> (Executor, () -> Int) {
        let ex = Executor(mode: mode, targetApp: target, poster: RecordingPoster())
        ex.resolveOpen = { _ in nil }
        ex.soundsLike = { [mac] in AppNameMatch.find($0, in: mac) }
        var opened = 0
        ex.performOpen = { _, _ in opened += 1; return nil }
        return (ex, { opened })
    }

    @Test func nothingOpensAndTheNearNamesAreReported() {
        let (ex, opened) = executor()
        let out = ex.open("Grogboat")
        #expect(!out.ok && out.error == "open_not_found")
        #expect(out.observed["near"]?.split(separator: "\n").first == "Grok Bot")
        #expect(out.observed["near_sure"] == "true")
        #expect(opened() == 0)
    }

    @Test func noNearNameNoReport() {
        #expect(executor().0.open("Xylophone Zebra").observed.isEmpty)
    }

    /// A session limited to one app says nothing about the others.
    @Test func aSharedAppSessionNamesNoOtherApp() {
        let out = executor(target: "Notes").0.open("Grogboat")
        #expect(out.error == "open_not_found" && out.observed.isEmpty)
    }

    /// The real names come from this Mac, quickly enough for a spoken command.
    @Test func thisMacsAppsAreReadQuickly() {
        let t = Date()
        let apps = ApplicationNames.catalog()
        let took = Date().timeIntervalSince(t)
        print("catalog: \(apps.count) apps in \(Int(took * 1000)) ms, \(apps.filter(\.familiar).count) at hand")
        #expect(apps.contains { $0.names.contains("Calculator") })
        #expect(took < 2)
    }
}
