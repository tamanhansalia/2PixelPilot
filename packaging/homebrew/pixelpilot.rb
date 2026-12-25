# Homebrew cask template, filled at release: the Release workflow sets `version`
# and `sha256` (the SHA-256 of 2PixelPilot-macOS.dmg as listed in SHA256SUMS) and
# attaches the filled pixelpilot.rb to the release. The zero placeholder below
# never matches a real download, so an unfilled cask fails closed.
cask "pixelpilot" do
  version "0.0.0"
  sha256 "0000000000000000000000000000000000000000000000000000000000000000"

  url "https://github.com/tamanhansalia/2PixelPilot/releases/download/v#{version}/2PixelPilot-macOS.dmg",
      verified: "github.com/tamanhansalia/2PixelPilot/"
  name "2PixelPilot"
  desc "Open-source voice and screen agent that clicks and types in your apps"
  homepage "https://github.com/tamanhansalia/2PixelPilot/"

  livecheck do
    url :url
    strategy :github_latest
  end

  depends_on arch: :arm64
  depends_on macos: ">= :sonoma"

  app "2PixelPilot.app"

  zap trash: [
    "~/.config/pixelpilot",
    "~/.pixelpilot",
    "~/Library/Application Support/2PixelPilot",
    "~/Library/Logs/2PixelPilot",
    "~/Library/Preferences/io.github.tamanhansalia.pixelpilot.app.plist",
  ]

  caveats <<~EOS
    2PixelPilot is not notarized yet. The first time you open it, macOS blocks it:
    open System Settings > Privacy & Security and click Open Anyway.
  EOS
end
