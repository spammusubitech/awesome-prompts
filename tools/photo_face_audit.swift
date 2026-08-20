#!/usr/bin/env swift

import CoreGraphics
import Foundation
import ImageIO
import Vision

struct AuditResult {
    let path: String
    let faces: [[String: Any]]
    let error: String?
}

func fail(_ message: String, code: String = "error", exitCode: Int32 = 1) -> Never {
    let payload: [String: Any] = [
        "ok": false,
        "tool": "photo_face_audit",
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

func thumbnail(from url: URL, maxPixelSize: Int) -> CGImage? {
    guard let source = CGImageSourceCreateWithURL(url as CFURL, nil) else {
        return nil
    }
    let options: [CFString: Any] = [
        kCGImageSourceCreateThumbnailFromImageAlways: true,
        kCGImageSourceCreateThumbnailWithTransform: true,
        kCGImageSourceThumbnailMaxPixelSize: maxPixelSize,
        kCGImageSourceShouldCacheImmediately: true,
    ]
    return CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary)
}

let arguments = Array(CommandLine.arguments.dropFirst())
guard let inputValue = option("--in-dir", in: arguments) else {
    fail("Pass --in-dir.", code: "bad_input", exitCode: 2)
}
guard let outputValue = option("--out", in: arguments) else {
    fail("Pass --out so the per-file audit remains reviewable.", code: "bad_input", exitCode: 2)
}
let workers = Int(option("--workers", in: arguments) ?? "4") ?? 4
let maxPixelSize = Int(option("--max-pixel-size", in: arguments) ?? "1024") ?? 1024
let inputURL = URL(fileURLWithPath: inputValue).standardizedFileURL
let outputURL = URL(fileURLWithPath: outputValue).standardizedFileURL

var isDirectory: ObjCBool = false
guard FileManager.default.fileExists(atPath: inputURL.path, isDirectory: &isDirectory), isDirectory.boolValue else {
    fail("Input directory not found: \(inputURL.path)", code: "not_found")
}

let allowed = Set(["heic", "heif", "jpg", "jpeg", "png", "webp"])
guard let enumerator = FileManager.default.enumerator(
    at: inputURL,
    includingPropertiesForKeys: [.isRegularFileKey],
    options: [.skipsHiddenFiles]
) else {
    fail("Could not enumerate: \(inputURL.path)")
}

var files: [URL] = []
for case let url as URL in enumerator {
    if allowed.contains(url.pathExtension.lowercased()) {
        files.append(url)
    }
}
files.sort { $0.path.localizedStandardCompare($1.path) == .orderedAscending }

let lock = NSLock()
var results: [AuditResult] = []
var completed = 0
let queue = OperationQueue()
queue.maxConcurrentOperationCount = max(1, workers)

for url in files {
    queue.addOperation {
        autoreleasepool {
            var faces: [[String: Any]] = []
            var errorMessage: String?
            if let image = thumbnail(from: url, maxPixelSize: maxPixelSize) {
                let request = VNDetectFaceRectanglesRequest()
                // CLI/sandboxed runs cannot reliably initialize the Neural Engine
                // model bundle. CPU mode is slower but deterministic and works on
                // private local files without granting Photos-library access.
                request.usesCPUOnly = true
                let handler = VNImageRequestHandler(cgImage: image, orientation: .up, options: [:])
                do {
                    try handler.perform([request])
                    faces = (request.results ?? []).map { observation in
                        let box = observation.boundingBox
                        return [
                            "confidence": Double(observation.confidence),
                            "x": Double(box.origin.x),
                            "y": Double(box.origin.y),
                            "width": Double(box.size.width),
                            "height": Double(box.size.height),
                        ]
                    }
                } catch {
                    errorMessage = String(describing: error)
                }
            } else {
                errorMessage = "ImageIO could not decode the image"
            }

            lock.lock()
            results.append(AuditResult(path: url.path, faces: faces, error: errorMessage))
            completed += 1
            if completed % 100 == 0 || completed == files.count {
                FileHandle.standardError.write(Data("Audited \(completed)/\(files.count)\n".utf8))
            }
            lock.unlock()
        }
    }
}
queue.waitUntilAllOperationsAreFinished()
results.sort { $0.path.localizedStandardCompare($1.path) == .orderedAscending }

let rows: [[String: Any]] = results.map { result in
    var row: [String: Any] = [
        "path": result.path,
        "face_count": result.faces.count,
        "faces": result.faces,
    ]
    if let error = result.error {
        row["error"] = error
    }
    return row
}
let faceDetected = results.filter { !$0.faces.isEmpty }.count
let failed = results.filter { $0.error != nil }.count
let report: [String: Any] = [
    "generated_at": ISO8601DateFormatter().string(from: Date()),
    "input_dir": inputURL.path,
    "max_pixel_size": maxPixelSize,
    "files": files.count,
    "face_detected": faceDetected,
    "clear": files.count - faceDetected - failed,
    "failed": failed,
    "results": rows,
]

do {
    try FileManager.default.createDirectory(
        at: outputURL.deletingLastPathComponent(),
        withIntermediateDirectories: true
    )
    let reportData = try JSONSerialization.data(withJSONObject: report, options: [.prettyPrinted, .sortedKeys])
    try reportData.write(to: outputURL, options: .atomic)
    let envelope: [String: Any] = [
        "ok": true,
        "tool": "photo_face_audit",
        "data": [
            "input_dir": inputURL.path,
            "report": outputURL.path,
            "files": files.count,
            "face_detected": faceDetected,
            "clear": files.count - faceDetected - failed,
            "failed": failed,
        ],
    ]
    let envelopeData = try JSONSerialization.data(withJSONObject: envelope, options: [.prettyPrinted, .sortedKeys])
    FileHandle.standardOutput.write(envelopeData)
    FileHandle.standardOutput.write(Data("\n".utf8))
} catch {
    fail("Could not write face-audit report: \(error)")
}
