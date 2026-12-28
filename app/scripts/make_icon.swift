#!/usr/bin/env swift
// Generate 2PixelPilot's macOS AppIcon.icns: two steel and black-green
// pointers in formation on a dark green tile.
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

    // Apple's Mac icon grid: a 824-point tile with 100 points around it, in 1024.
    let u = s / 1024
    let box = CGRect(x: 100 * u, y: 100 * u, width: 824 * u, height: 824 * u)
    let tile = CGPath(roundedRect: box, cornerWidth: 190 * u, cornerHeight: 190 * u, transform: nil)
    func gradient(_ a: UInt32, _ b: UInt32, from p: CGPoint, to q: CGPoint, in path: CGPath) {
        ctx.saveGState()
        ctx.addPath(path)
        ctx.clip()
        ctx.drawLinearGradient(CGGradient(colorsSpace: cs, colors: [color(a), color(b)] as CFArray, locations: [0, 1])!,
                               start: p, end: q, options: [.drawsBeforeStartLocation, .drawsAfterEndLocation])
        ctx.restoreGState()
    }

    // A soft shadow under the tile, as macOS icons have.
    ctx.saveGState()
    ctx.setShadow(offset: CGSize(width: 0, height: -s * 0.012), blur: s * 0.028, color: color(0x000000, alpha: 0.28))
    ctx.addPath(tile)
    ctx.setFillColor(color(0x0B3A22))
    ctx.fillPath()
    ctx.restoreGState()
    gradient(0x24744A, 0x0B3A22, from: CGPoint(x: 0, y: box.minY), to: CGPoint(x: 0, y: box.maxY), in: tile)

    // The pointer (PilotShape in BuddyViews.swift): corners in a 28 x 28 box
    // with their radii, 19 icon points a unit. PilotLogo draws the same logo.
    let corners: [(CGFloat, CGFloat, CGFloat)] = [(3, 3, 0.9), (26, 12.6, 1.5), (13.4, 13.4, 1.2), (12.6, 26, 1.5)]
    func pointer(_ ox: CGFloat, _ oy: CGFloat) -> CGPath {
        func pt(_ x: CGFloat, _ y: CGFloat) -> CGPoint { CGPoint(x: (ox + x * 19) * u, y: (oy + y * 19) * u) }
        let path = CGMutablePath()
        for i in corners.indices {
            let (x, y, r) = corners[i]
            let last = corners[(i + corners.count - 1) % corners.count], next = corners[(i + 1) % corners.count]
            let a = CGVector(dx: last.0 - x, dy: last.1 - y), b = CGVector(dx: next.0 - x, dy: next.1 - y)
            let la = hypot(a.dx, a.dy), lb = hypot(b.dx, b.dy)
            let t = r / tan(acos((a.dx * b.dx + a.dy * b.dy) / (la * lb)) / 2)
            let into = pt(x + a.dx / la * t, y + a.dy / la * t)
            if i == 0 { path.move(to: into) } else { path.addLine(to: into) }
            path.addQuadCurve(to: pt(x + b.dx / lb * t, y + b.dy / lb * t), control: pt(x, y))
        }
        path.closeSubpath()
        return path
    }
    func at(_ x: CGFloat, _ y: CGFloat) -> CGPoint { CGPoint(x: x * u, y: y * u) }

    // The one that works for you, behind; then yours, in steel.
    gradient(0x062012, 0x04170D, from: at(410, 384), to: at(710, 684), in: pointer(352, 326))
    let front = pointer(176, 196)
    ctx.addPath(front)
    ctx.setStrokeColor(color(0x175A37))
    ctx.setLineWidth(30 * u)
    ctx.setLineJoin(.round)
    ctx.strokePath()
    gradient(0xFFFFFF, 0xB9C5C1, from: at(236, 256), to: at(536, 556), in: front)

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
