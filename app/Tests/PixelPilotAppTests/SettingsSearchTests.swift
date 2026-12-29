import Testing
@testable import PixelPilotApp

/// The Settings sidebar's search: a setting is found by its own name or by
/// its page's name, and an empty field shows the pages again.
@Test func settingsSearchFindsASettingAndItsPage() {
    #expect(SettingsSearch.hits("") == nil)
    #expect(SettingsSearch.hits("   ") == nil)

    let mic = SettingsSearch.hits("microphone") ?? []
    #expect(Set(mic.map(\.pane)) == [.voice, .privacy])

    // A page's name finds everything on it.
    let voice = SettingsSearch.hits("voice") ?? []
    #expect(voice.contains { $0.title == "Language" && $0.pane == .voice })

    // What moved to a page of its own opens that page.
    let memory = SettingsSearch.hits("remember me") ?? []
    #expect(memory.map(\.sub) == [.memory])
    #expect(memory.first?.place == "Privacy & Safety > Memory")

    #expect(SettingsSearch.hits("no such setting anywhere") == [])
    #expect(SettingsSearch.hits("auto-approve")?.first?.pane == .privacy)
    #expect(SettingsSearch.hits("countdown")?.first?.title == "Auto-approve after countdown")
}

@Test func everySettingsPageCanBeSearched() {
    for pane in SettingsView.Pane.allCases {
        #expect(SettingsSearch.index.contains { $0.pane == pane && $0.sub == nil })
    }
    // Rows are told apart by id in the result list.
    #expect(Set(SettingsSearch.index.map(\.id)).count == SettingsSearch.index.count)
}
