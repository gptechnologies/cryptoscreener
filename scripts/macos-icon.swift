import AppKit

// Fill the icon canvas with a centered crop, avoiding a padded white macOS tile.
let destination = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
guard let artwork = NSImage(contentsOfFile: CommandLine.arguments[2]) else {
    fatalError("Could not load the ChainIdeas shortcut PNG")
}
for size in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let pixels = size * scale
        let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: pixels,
            pixelsHigh: pixels, bitsPerSample: 8, samplesPerPixel: 4,
            hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
            bytesPerRow: 0, bitsPerPixel: 0)!
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bitmap)
        let factor = CGFloat(pixels) / 1024
        NSAffineTransform(transform: AffineTransform(scale: factor)).concat()

        NSGraphicsContext.current?.imageInterpolation = .high
        let artworkScale = 1024 / min(artwork.size.width, artwork.size.height)
        let width = artwork.size.width * artworkScale
        let height = artwork.size.height * artworkScale
        artwork.draw(in: NSRect(x: (1024 - width) / 2, y: (1024 - height) / 2,
                                width: width, height: height),
                     from: .zero, operation: .copy, fraction: 1)
        NSGraphicsContext.restoreGraphicsState()

        let suffix = scale == 2 ? "@2x" : ""
        let file = destination.appendingPathComponent("icon_\(size)x\(size)\(suffix).png")
        try bitmap.representation(using: .png, properties: [:])!.write(to: file)
    }
}
