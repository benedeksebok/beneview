// Background of the DMG window: app name, install hint and an arrow from the app to Applications.
// Usage: make_dmg_background <output folder> <name> <subtitle>   (writes background.png and background@2x.png)
// The window is 660 × 400 points; the icons sit at (165, 180) and (495, 180), counted from the top left.
import AppKit

let out = URL(fileURLWithPath: CommandLine.arguments[1])
let name = CommandLine.arguments[2], subtitle = CommandLine.arguments[3]
try FileManager.default.createDirectory(at: out, withIntermediateDirectories: true)
let width: CGFloat = 660, height: CGFloat = 400

func draw(scale: CGFloat) -> Data {
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(width * scale), pixelsHigh: Int(height * scale),
                               bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                               colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    rep.size = NSSize(width: width, height: height)
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    // Drawing uses a bottom-left origin; `top(y)` converts from the top-left coordinates Finder uses.
    func top(_ y: CGFloat) -> CGFloat { height - y }

    // Light background: Finder draws the icon labels in dark text, so they stay readable.
    NSGradient(starting: NSColor(srgbRed: 0.98, green: 0.985, blue: 1, alpha: 1),
               ending: NSColor(srgbRed: 0.90, green: 0.925, blue: 0.965, alpha: 1))!
        .draw(in: NSRect(x: 0, y: 0, width: width, height: height), angle: -90)
    NSGradient(starting: NSColor(srgbRed: 0.18, green: 0.48, blue: 1, alpha: 0.10), ending: .clear)!
        .draw(fromCenter: NSPoint(x: width / 2, y: top(180)), radius: 0, toCenter: NSPoint(x: width / 2, y: top(180)), radius: 320, options: [])

    // A rounded white card behind each icon, with a soft shadow.
    for x in [165.0, 495.0] as [CGFloat] {
        let zone = NSBezierPath(roundedRect: NSRect(x: x - 82, y: top(276), width: 164, height: 176), xRadius: 22, yRadius: 22)
        NSGraphicsContext.saveGraphicsState()
        let shadow = NSShadow()
        shadow.shadowColor = NSColor(srgbRed: 0.10, green: 0.20, blue: 0.45, alpha: 0.14)
        shadow.shadowBlurRadius = 16
        shadow.shadowOffset = NSSize(width: 0, height: -4)
        shadow.set()
        NSColor(white: 1, alpha: 0.92).setFill()
        zone.fill()
        NSGraphicsContext.restoreGraphicsState()
        NSColor(srgbRed: 0.10, green: 0.20, blue: 0.45, alpha: 0.10).setStroke()
        zone.lineWidth = 1
        zone.stroke()
    }

    // Arrow from the app to Applications.
    let blue = NSColor(srgbRed: 0.15, green: 0.42, blue: 0.95, alpha: 1)
    let y = top(176)
    let shaft = NSBezierPath()
    shaft.move(to: NSPoint(x: 264, y: y))
    shaft.line(to: NSPoint(x: 382, y: y))
    shaft.lineWidth = 6
    shaft.lineCapStyle = .round
    let dash: [CGFloat] = [0.1, 14]
    shaft.setLineDash(dash, count: 2, phase: 0)
    blue.withAlphaComponent(0.7).setStroke()
    shaft.stroke()
    let head = NSBezierPath()
    head.move(to: NSPoint(x: 380, y: y + 15))
    head.line(to: NSPoint(x: 398, y: y))
    head.line(to: NSPoint(x: 380, y: y - 15))
    head.lineWidth = 6
    head.lineCapStyle = .round
    head.lineJoinStyle = .round
    blue.setStroke()
    head.stroke()

    func text(_ string: String, size: CGFloat, weight: NSFont.Weight, color: NSColor, centerY: CGFloat, kern: CGFloat = 0) {
        let style = NSMutableParagraphStyle()
        style.alignment = .center
        let attributed = NSAttributedString(string: string, attributes: [
            .font: NSFont.systemFont(ofSize: size, weight: weight), .foregroundColor: color,
            .paragraphStyle: style, .kern: kern,
        ])
        let h = attributed.size().height
        attributed.draw(in: NSRect(x: 0, y: top(centerY) - h / 2, width: width, height: h))
    }
    text(name, size: 28, weight: .bold, color: NSColor(srgbRed: 0.11, green: 0.12, blue: 0.15, alpha: 1), centerY: 40, kern: 0.5)
    text(subtitle.uppercased(), size: 10.5, weight: .semibold, color: blue, centerY: 70, kern: 2)
    // Keep everything important above y = 340: Finder's tab bar can take the bottom of the window.
    text("Drag \(name) onto the Applications folder to install it.", size: 13, weight: .regular,
         color: NSColor(srgbRed: 0.30, green: 0.33, blue: 0.40, alpha: 1), centerY: 310)

    NSGraphicsContext.current = nil
    return rep.representation(using: .png, properties: [:])!
}

try draw(scale: 1).write(to: out.appendingPathComponent("background.png"))
try draw(scale: 2).write(to: out.appendingPathComponent("background@2x.png"))
