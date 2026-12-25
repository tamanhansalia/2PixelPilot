#!/usr/bin/env swift
// Generate 2PixelPilot's macOS AppIcon.icns: the pointer mark on a charcoal tile.
// Usage: swift app/scripts/make_icon.swift [output.icns]
import AppKit
import CoreGraphics
import Foundation

let outPath = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "app/Resources/AppIcon.icns"

func color(_ hex: UInt32, alpha: CGFloat = 1.0) -> CGColor {
    CGColor(
        colorSpace: CGColorSpace(name: CGColorSpace.sRGB)!,
        components: [
            CGFloat((hex >> 16) & 0xFF) / 255.0,
            CGFloat((hex >> 8) & 0xFF) / 255.0,
            CGFloat(hex & 0xFF) / 255.0,
            alpha,
        ]
    )!
}

func drawIcon(size px: Int) -> NSBitmapImageRep {
    let s = CGFloat(px)
    let rep = NSBitmapImageRep(
        bitmapDataPlanes: nil,
        pixelsWide: px,
        pixelsHigh: px,
        bitsPerSample: 8,
        samplesPerPixel: 4,
        hasAlpha: true,
        isPlanar: false,
        colorSpaceName: .deviceRGB,
        bytesPerRow: 0,
        bitsPerPixel: 0
    )!
    rep.size = NSSize(width: s, height: s)

    NSGraphicsContext.saveGraphicsState()
    let ctx = NSGraphicsContext(bitmapImageRep: rep)!.cgContext
    let cs = CGColorSpace(name: CGColorSpace.sRGB)!

    // Flip to top-left origin so PilotShape coordinates match SwiftUI directly.
    ctx.translateBy(x: 0, y: s)
    ctx.scaleBy(x: 1, y: -1)

    // Standard macOS Big Sur+ icon inset (~9.7% margin, continuous-feel rounded rect).
    let inset = s * (100.0 / 1024.0)
    let box = CGRect(x: inset, y: inset, width: s - 2 * inset, height: s - 2 * inset)
    let radius = box.width * 0.225
    let squircle = CGPath(roundedRect: box, cornerWidth: radius, cornerHeight: radius, transform: nil)

    // A soft shadow under the tile, as macOS icons have.
    ctx.saveGState()
    ctx.setShadow(offset: CGSize(width: 0, height: -s * 0.012), blur: s * 0.028, color: color(0x000000, alpha: 0.28))
    ctx.addPath(squircle)
    ctx.setFillColor(color(0x1F1E1D))
    ctx.fillPath()
    ctx.restoreGState()

    // The pointer mark (PilotShape in BuddyViews.swift): corners in a 28 x 28
    // box with their radii, tip at (3, 3). It points at one ivory pixel.
    // The pixel and the pointer together are centred on the tile: measured on
    // the rendered icon, what shows of them is centred at 9.6 in the mark's units.
    let markSize = box.width * 0.60
    let k = markSize / 28.0
    let origin = CGPoint(x: box.midX - 9.6 * k, y: box.midY - 9.6 * k)
    func pt(_ x: CGFloat, _ y: CGFloat) -> CGPoint { CGPoint(x: origin.x + x * k, y: origin.y + y * k) }
    let corners: [(CGFloat, CGFloat, CGFloat)] = [(3, 3, 0.8), (25.5, 11.5, 2.6), (15.2, 15.2, 1.6), (11.5, 25.5, 2.6)]
    let mark = CGMutablePath()
    let last = corners[corners.count - 1]
    mark.move(to: pt((last.0 + corners[0].0) / 2, (last.1 + corners[0].1) / 2))
    for i in corners.indices {
        let here = corners[i], next = corners[(i + 1) % corners.count]
        mark.addArc(tangent1End: pt(here.0, here.1), tangent2End: pt(next.0, next.1), radius: here.2 * k)
    }
    mark.closeSubpath()

    // The pixel: a small ivory square just past the tip. The rounded tip shows
    // at about (4.5, 4.5); the pixel ends 0.6 before it.
    let px = 5.0 * k
    let pixel = CGRect(x: pt(3.9, 3.9).x - px, y: pt(3.9, 3.9).y - px, width: px, height: px)
    ctx.addPath(CGPath(roundedRect: pixel, cornerWidth: px * 0.18, cornerHeight: px * 0.18, transform: nil))
    ctx.setFillColor(color(0xFAF9F5))
    ctx.fillPath()

    ctx.addPath(mark)
    ctx.setFillColor(color(0xD97757))
    ctx.fillPath()

    _ = cs
    NSGraphicsContext.restoreGraphicsState()
    return rep
}

let fm = FileManager.default
let tmpDir = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("2PixelPilot-\(ProcessInfo.processInfo.processIdentifier).iconset")
try? fm.removeItem(at: tmpDir)
try fm.createDirectory(at: tmpDir, withIntermediateDirectories: true)

// iconset names: icon_<pt>x<pt>.png and the 2x variant with an "@2x" suffix.
let specs: [(String, Int)] = [16, 32, 128, 256, 512].flatMap { pt in
    [1, 2].map { scale in ("icon_\(pt)x\(pt)\(scale == 2 ? "@" + "2x" : "").png", pt * scale) }
}

for (name, px) in specs {
    let rep = drawIcon(size: px)
    let data = rep.representation(using: .png, properties: [:])!
    try data.write(to: tmpDir.appendingPathComponent(name))
}

let outURL = URL(fileURLWithPath: outPath)
try fm.createDirectory(at: outURL.deletingLastPathComponent(), withIntermediateDirectories: true)

let proc = Process()
proc.executableURL = URL(fileURLWithPath: "/usr/bin/iconutil")
proc.arguments = ["-c", "icns", tmpDir.path, "-o", outURL.path]
try proc.run()
proc.waitUntilExit()
guard proc.terminationStatus == 0 else {
    fputs("iconutil failed with status \(proc.terminationStatus)\n", stderr)
    exit(1)
}

// Keep a 512px preview copy only if PIXELPILOT_ICON_PREVIEW is set.
if let preview = ProcessInfo.processInfo.environment["PIXELPILOT_ICON_PREVIEW"], !preview.isEmpty {
    try? fm.removeItem(atPath: preview)
    try fm.copyItem(at: tmpDir.appendingPathComponent("icon_512x512.png"), to: URL(fileURLWithPath: preview))
}

try? fm.removeItem(at: tmpDir)
print("wrote \(outURL.path)")
