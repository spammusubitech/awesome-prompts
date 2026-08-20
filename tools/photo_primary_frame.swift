#!/usr/bin/env swift

import CoreGraphics
import Foundation
import ImageIO
import UniformTypeIdentifiers

struct Job: Decodable {
    let source: String
    let destination: String
}

func fail(_ message: String, code: String = "error", exitCode: Int32 = 1) -> Never {
    let payload: [String: Any] = [
        "ok": false,
        "tool": "photo_primary_frame",
        "error": ["code": code, "message": message],
    ]
    let data = try! JSONSerialization.data(withJSONObject: payload, options: [.prettyPrinted, .sortedKeys])
    FileHandle.standardOutput.write(data)
    FileHandle.standardOutput.write(Data("\n".utf8))
    exit(exitCode)
}

func option(_ name: String, in arguments: [String]) -> String? {
    guard let index = arguments.firstIndex(of: name), index + 1 < arguments.count else {
        return nil
    }
    return arguments[index + 1]
}

let arguments = Array(CommandLine.arguments.dropFirst())
guard let manifestValue = option("--manifest", in: arguments) else {
    fail("Pass --manifest with a JSON array of source/destination jobs.", code: "bad_input", exitCode: 2)
}
let maxPixelSize = Int(option("--max-pixel-size", in: arguments) ?? "2048") ?? 2048
let quality = Double(option("--quality", in: arguments) ?? "0.94") ?? 0.94
let workers = Int(option("--workers", in: arguments) ?? "4") ?? 4
guard maxPixelSize >= 1080, quality > 0, quality <= 1 else {
    fail("Use --max-pixel-size >= 1080 and --quality between 0 and 1.", code: "bad_input", exitCode: 2)
}

let manifestURL = URL(fileURLWithPath: manifestValue).standardizedFileURL
let jobs: [Job]
do {
    jobs = try JSONDecoder().decode([Job].self, from: Data(contentsOf: manifestURL))
} catch {
    fail("Could not read conversion manifest: \(error)", code: "bad_input")
}

var converted = 0
let lock = NSLock()
let queue = OperationQueue()
queue.maxConcurrentOperationCount = max(1, workers)
for job in jobs {
    queue.addOperation {
      autoreleasepool {
        let sourceURL = URL(fileURLWithPath: job.source).standardizedFileURL
        let destinationURL = URL(fileURLWithPath: job.destination).standardizedFileURL
        guard let source = CGImageSourceCreateWithURL(sourceURL as CFURL, nil) else {
            fail("ImageIO could not open \(sourceURL.path)", code: "decode_failed")
        }
        let options: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceThumbnailMaxPixelSize: maxPixelSize,
            kCGImageSourceShouldCacheImmediately: true,
        ]
        guard let image = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary) else {
            fail("ImageIO could not decode the primary frame of \(sourceURL.path)", code: "decode_failed")
        }
        guard min(image.width, image.height) >= 1000 else {
            fail("Decoded image is unexpectedly small: \(image.width)x\(image.height) for \(sourceURL.path)", code: "decode_failed")
        }
        do {
            try FileManager.default.createDirectory(
                at: destinationURL.deletingLastPathComponent(),
                withIntermediateDirectories: true
            )
        } catch {
            fail("Could not create destination directory: \(error)", code: "write_failed")
        }
        guard let destination = CGImageDestinationCreateWithURL(
            destinationURL as CFURL,
            UTType.jpeg.identifier as CFString,
            1,
            nil
        ) else {
            fail("Could not create JPEG destination: \(destinationURL.path)", code: "write_failed")
        }
        CGImageDestinationAddImage(
            destination,
            image,
            [kCGImageDestinationLossyCompressionQuality: quality] as CFDictionary
        )
        guard CGImageDestinationFinalize(destination) else {
            fail("Could not finalize JPEG: \(destinationURL.path)", code: "write_failed")
        }
        lock.lock()
        converted += 1
        let current = converted
        lock.unlock()
        if current % 25 == 0 || current == jobs.count {
            FileHandle.standardError.write(Data("Converted \(current)/\(jobs.count) primary frames\n".utf8))
        }
      }
    }
}
queue.waitUntilAllOperationsAreFinished()

let envelope: [String: Any] = [
    "ok": true,
    "tool": "photo_primary_frame",
    "data": [
        "converted": converted,
        "max_pixel_size": maxPixelSize,
        "quality": quality,
        "workers": max(1, workers),
    ],
]
let envelopeData = try! JSONSerialization.data(withJSONObject: envelope, options: [.prettyPrinted, .sortedKeys])
FileHandle.standardOutput.write(envelopeData)
FileHandle.standardOutput.write(Data("\n".utf8))
