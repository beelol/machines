// vtsr: probe and (only when the model is already on disk) use macOS VideoToolbox ML
// super-resolution for texture upscaling.
//
//   VTSR_ALLOW_SYSTEM_ASSETS=1 vtsr probe        -> JSON report of support/limits/model status
//   VTSR_ALLOW_SYSTEM_ASSETS=1 vtsr upscale [--mode lowlatency|full] [--scale N] in.png out.png
//
// This tool never calls -[VTSuperResolutionScalerConfiguration
// downloadConfigurationModelWithCompletionHandler:], and `full` mode refuses to run (exit 3)
// unless configurationModelStatus == .ready.
//
// WARNING (observed 2026-11-15 on macOS 26.6.2): even without that call, running `probe`
// (creating VTSuperResolutionScalerConfiguration objects / reading their model status and the
// low-latency class properties) made macOS fetch the com_apple_MobileAsset_VideoEffect catalog
// and auto-download `isrnet_4x.mlmodelc` (~66 MB, purpose_auto) into /System/Library/AssetsV2
// within 12 seconds. So ANY call into these APIs may cause a system download. The tool therefore
// refuses to touch VideoToolbox unless VTSR_ALLOW_SYSTEM_ASSETS=1 is set (exit 4).

import CoreGraphics
import CoreMedia
import CoreVideo
import Foundation
import ImageIO
import UniformTypeIdentifiers
import VideoToolbox

// MARK: - helpers

func fail(_ msg: String, code: Int32 = 1) -> Never {
    FileHandle.standardError.write((msg + "\n").data(using: .utf8)!)
    exit(code)
}

func fourCC(_ v: OSType) -> String {
    let bytes = [UInt8((v >> 24) & 0xFF), UInt8((v >> 16) & 0xFF), UInt8((v >> 8) & 0xFF), UInt8(v & 0xFF)]
    if bytes.allSatisfy({ $0 >= 32 && $0 < 127 }) { return String(bytes: bytes, encoding: .ascii)! }
    return String(format: "0x%08X", v)
}

func statusName(_ s: VTSuperResolutionScalerConfiguration.ModelStatus) -> String {
    switch s {
    case .downloadRequired: return "downloadRequired"
    case .downloading: return "downloading"
    case .ready: return "ready"
    @unknown default: return "unknown(\(s.rawValue))"
    }
}

func jsonString(_ obj: Any) -> String {
    let data = try! JSONSerialization.data(withJSONObject: obj, options: [.prettyPrinted, .sortedKeys])
    return String(data: data, encoding: .utf8)!
}

// MARK: - probe

let probeSizes: [(Int, Int)] = [(8, 8), (32, 32), (64, 64), (128, 128), (256, 256), (640, 480), (1920, 1080)]

func probe() -> [String: Any] {
    var report: [String: Any] = [:]
    let pi = ProcessInfo.processInfo
    report["os"] = pi.operatingSystemVersionString

    // Full (video/image) super-resolution scaler: has an explicit model-status API.
    var full: [String: Any] = [:]
    full["isSupported"] = VTSuperResolutionScalerConfiguration.isSupported
    if VTSuperResolutionScalerConfiguration.isSupported {
        full["supportedScaleFactors"] = VTSuperResolutionScalerConfiguration.supportedScaleFactors
        full["supportedRevisions"] = Array(VTSuperResolutionScalerConfiguration.supportedRevisions)
        full["defaultRevision"] = VTSuperResolutionScalerConfiguration.defaultRevision.rawValue
        full["documentedMaxInput"] = "image input: max 1920x1920 (header VTFrameProcessor_SuperResolutionScaler.h)"
        var configs: [[String: Any]] = []
        for (w, h) in probeSizes {
            for s in VTSuperResolutionScalerConfiguration.supportedScaleFactors {
                var entry: [String: Any] = ["width": w, "height": h, "scale": s]
                if let cfg = VTSuperResolutionScalerConfiguration(
                    frameWidth: w, frameHeight: h, scaleFactor: s, inputType: .image,
                    usePrecomputedFlow: false, qualityPrioritization: .normal,
                    revision: VTSuperResolutionScalerConfiguration.defaultRevision) {
                    // Reading status is passive; download is never requested here.
                    entry["modelStatus"] = statusName(cfg.configurationModelStatus)
                    entry["modelPercentageAvailable"] = cfg.configurationModelPercentageAvailable
                    entry["pixelFormats"] = cfg.supportedPixelFormats.map(fourCC)
                } else {
                    entry["config"] = "nil (dimensions/scale out of range)"
                }
                configs.append(entry)
            }
        }
        full["configs"] = configs
    }
    report["superResolutionScaler"] = full

    // Low-latency scaler: no download API exists; models are part of the OS.
    var ll: [String: Any] = [:]
    ll["isSupported"] = VTLowLatencySuperResolutionScalerConfiguration.isSupported
    if VTLowLatencySuperResolutionScalerConfiguration.isSupported {
        let mn = VTLowLatencySuperResolutionScalerConfiguration.minimumDimensions
        let mx = VTLowLatencySuperResolutionScalerConfiguration.maximumDimensions
        ll["minimumDimensions"] = mn.map { [Int($0.width), Int($0.height)] } ?? "nil"
        ll["maximumDimensions"] = mx.map { [Int($0.width), Int($0.height)] } ?? "nil"
        var per: [[String: Any]] = []
        for (w, h) in probeSizes {
            let f = VTLowLatencySuperResolutionScalerConfiguration.supportedScaleFactors(frameWidth: w, frameHeight: h)
            var e: [String: Any] = ["width": w, "height": h, "scaleFactors": f]
            if let s = f.first {
                let cfg = VTLowLatencySuperResolutionScalerConfiguration(frameWidth: w, frameHeight: h, scaleFactor: s)
                e["pixelFormats"] = cfg.supportedPixelFormats.map(fourCC)
            }
            per.append(e)
        }
        ll["bySize"] = per
    }
    report["lowLatencySuperResolutionScaler"] = ll
    return report
}

// MARK: - image I/O

func loadImage(_ path: String) -> CGImage {
    guard let src = CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil),
          let img = CGImageSourceCreateImageAtIndex(src, 0, nil) else { fail("cannot read \(path)") }
    return img
}

func writePNG(_ img: CGImage, _ path: String) {
    guard let dst = CGImageDestinationCreateWithURL(URL(fileURLWithPath: path) as CFURL,
                                                    UTType.png.identifier as CFString, 1, nil) else {
        fail("cannot create \(path)")
    }
    CGImageDestinationAddImage(dst, img, nil)
    if !CGImageDestinationFinalize(dst) { fail("cannot write \(path)") }
}

func makeBuffer(_ w: Int, _ h: Int, _ format: OSType, _ extra: [String: Any]) -> CVPixelBuffer {
    var attrs = extra
    attrs[kCVPixelBufferIOSurfacePropertiesKey as String] = [String: Any]()
    attrs[kCVPixelBufferWidthKey as String] = w
    attrs[kCVPixelBufferHeightKey as String] = h
    attrs[kCVPixelBufferPixelFormatTypeKey as String] = format
    var pb: CVPixelBuffer?
    let r = CVPixelBufferCreate(nil, w, h, format, attrs as CFDictionary, &pb)
    guard r == kCVReturnSuccess, let out = pb else { fail("CVPixelBufferCreate \(fourCC(format)) failed: \(r)") }
    return out
}

/// Draw `img` into a BGRA buffer of size (w, h), replicating edge pixels into any padding.
func bgraBuffer(from img: CGImage, width w: Int, height h: Int) -> CVPixelBuffer {
    let pb = makeBuffer(w, h, kCVPixelFormatType_32BGRA, [:])
    CVPixelBufferLockBaseAddress(pb, [])
    defer { CVPixelBufferUnlockBaseAddress(pb, []) }
    let base = CVPixelBufferGetBaseAddress(pb)!
    let bpr = CVPixelBufferGetBytesPerRow(pb)
    let iw = img.width, ih = img.height
    let cs = CGColorSpace(name: CGColorSpace.sRGB)!
    let ctx = CGContext(data: base, width: w, height: h, bitsPerComponent: 8, bytesPerRow: bpr, space: cs,
                        bitmapInfo: CGImageAlphaInfo.premultipliedFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue)!
    // CoreGraphics origin is bottom-left: place the image at the top-left of the buffer.
    ctx.draw(img, in: CGRect(x: 0, y: h - ih, width: iw, height: ih))
    let p = base.assumingMemoryBound(to: UInt32.self)
    let stride = bpr / 4
    for y in 0..<ih where iw < w {
        let edge = p[y * stride + iw - 1]
        for x in iw..<w { p[y * stride + x] = edge }
    }
    if ih < h {
        for y in ih..<h { memcpy(p + y * stride, p + (ih - 1) * stride, w * 4) }
    }
    return pb
}

func cgImage(from pb: CVPixelBuffer, cropWidth cw: Int, cropHeight ch: Int) -> CGImage {
    CVPixelBufferLockBaseAddress(pb, .readOnly)
    defer { CVPixelBufferUnlockBaseAddress(pb, .readOnly) }
    let base = CVPixelBufferGetBaseAddress(pb)!
    let bpr = CVPixelBufferGetBytesPerRow(pb)
    let cs = CGColorSpace(name: CGColorSpace.sRGB)!
    let ctx = CGContext(data: base, width: CVPixelBufferGetWidth(pb), height: CVPixelBufferGetHeight(pb),
                        bitsPerComponent: 8, bytesPerRow: bpr, space: cs,
                        bitmapInfo: CGImageAlphaInfo.noneSkipFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue)!
    let full = ctx.makeImage()!
    return full.cropping(to: CGRect(x: 0, y: 0, width: cw, height: ch))!
}

func transfer(_ src: CVPixelBuffer, to format: OSType, attrs: [String: Any]) -> CVPixelBuffer {
    if CVPixelBufferGetPixelFormatType(src) == format { return src }
    let dst = makeBuffer(CVPixelBufferGetWidth(src), CVPixelBufferGetHeight(src), format, attrs)
    var session: VTPixelTransferSession?
    guard VTPixelTransferSessionCreate(allocator: nil, pixelTransferSessionOut: &session) == noErr,
          let s = session else { fail("VTPixelTransferSessionCreate failed") }
    let r = VTPixelTransferSessionTransferImage(s, from: src, to: dst)
    if r != noErr { fail("pixel transfer to \(fourCC(format)) failed: \(r)") }
    VTPixelTransferSessionInvalidate(s)
    return dst
}

func pickFormat(_ formats: [OSType]) -> OSType {
    if formats.contains(kCVPixelFormatType_32BGRA) { return kCVPixelFormatType_32BGRA }
    guard let f = formats.first else { fail("processor reports no supported pixel formats") }
    return f
}

// MARK: - upscale

func runProcessor(_ config: any VTFrameProcessorConfiguration, makeParams: (VTFrameProcessorFrame, VTFrameProcessorFrame) -> (any VTFrameProcessorParameters)?,
                  source: CVPixelBuffer, dest: CVPixelBuffer) {
    let proc = VTFrameProcessor()
    do { try proc.startSession(configuration: config) } catch { fail("startSession failed: \(error)") }
    let t = CMTime(value: 0, timescale: 30)
    guard let sf = VTFrameProcessorFrame(buffer: source, presentationTimeStamp: t),
          let df = VTFrameProcessorFrame(buffer: dest, presentationTimeStamp: t),
          let params = makeParams(sf, df) else { fail("could not create frames/parameters") }
    let sem = DispatchSemaphore(value: 0)
    nonisolated(unsafe) var err: Error?
    proc.process(parameters: params) { _, e in err = e; sem.signal() }
    sem.wait()
    proc.endSession()
    if let e = err { fail("process failed: \(e)") }
}

func upscale(mode: String, scale: Int, input: String, output: String) {
    let img = loadImage(input)
    let iw = img.width, ih = img.height
    switch mode {
    case "lowlatency":
        guard VTLowLatencySuperResolutionScalerConfiguration.isSupported else { fail("low-latency SR not supported", code: 2) }
        guard let mn = VTLowLatencySuperResolutionScalerConfiguration.minimumDimensions,
              let mx = VTLowLatencySuperResolutionScalerConfiguration.maximumDimensions else {
            fail("low-latency SR reports no dimension limits", code: 2)
        }
        let w = max(iw, Int(mn.width)), h = max(ih, Int(mn.height))
        if w > Int(mx.width) || h > Int(mx.height) { fail("input \(iw)x\(ih) above maximum \(mx.width)x\(mx.height)", code: 2) }
        let factors = VTLowLatencySuperResolutionScalerConfiguration.supportedScaleFactors(frameWidth: w, frameHeight: h)
        guard factors.contains(where: { abs($0 - Float(scale)) < 0.01 }) else {
            fail("scale \(scale) unsupported for \(w)x\(h); supported: \(factors)", code: 2)
        }
        let cfg = VTLowLatencySuperResolutionScalerConfiguration(frameWidth: w, frameHeight: h, scaleFactor: Float(scale))
        let fmt = pickFormat(cfg.supportedPixelFormats)
        let src = transfer(bgraBuffer(from: img, width: w, height: h), to: fmt, attrs: cfg.sourcePixelBufferAttributes)
        let dst = makeBuffer(w * scale, h * scale, fmt, cfg.destinationPixelBufferAttributes)
        runProcessor(cfg, makeParams: { VTLowLatencySuperResolutionScalerParameters(sourceFrame: $0, destinationFrame: $1) },
                     source: src, dest: dst)
        let out = transfer(dst, to: kCVPixelFormatType_32BGRA, attrs: [:])
        writePNG(cgImage(from: out, cropWidth: iw * scale, cropHeight: ih * scale), output)
    case "full":
        guard VTSuperResolutionScalerConfiguration.isSupported else { fail("super-resolution scaler not supported", code: 2) }
        guard let cfg = VTSuperResolutionScalerConfiguration(
            frameWidth: iw, frameHeight: ih, scaleFactor: scale, inputType: .image, usePrecomputedFlow: false,
            qualityPrioritization: .normal, revision: VTSuperResolutionScalerConfiguration.defaultRevision) else {
            fail("no configuration for \(iw)x\(ih) x\(scale)", code: 2)
        }
        let status = cfg.configurationModelStatus
        guard status == .ready else {
            // Deliberately stop: never call downloadConfigurationModel(completionHandler:).
            fail("model status is \(statusName(status)); refusing to continue (no downloads allowed)", code: 3)
        }
        let fmt = pickFormat(cfg.supportedPixelFormats)
        let src = transfer(bgraBuffer(from: img, width: iw, height: ih), to: fmt, attrs: cfg.sourcePixelBufferAttributes)
        let dst = makeBuffer(iw * scale, ih * scale, fmt, cfg.destinationPixelBufferAttributes)
        runProcessor(cfg, makeParams: {
            VTSuperResolutionScalerParameters(sourceFrame: $0, previousFrame: nil, previousOutputFrame: nil,
                                              opticalFlow: nil, submissionMode: .random, destinationFrame: $1)
        }, source: src, dest: dst)
        let out = transfer(dst, to: kCVPixelFormatType_32BGRA, attrs: [:])
        writePNG(cgImage(from: out, cropWidth: iw * scale, cropHeight: ih * scale), output)
    default:
        fail("unknown mode \(mode)")
    }
}

// MARK: - main

var args = Array(CommandLine.arguments.dropFirst())
guard let cmd = args.first else { fail("usage: vtsr probe | vtsr upscale [--mode lowlatency|full] [--scale N] in.png out.png") }
args.removeFirst()
if ProcessInfo.processInfo.environment["VTSR_ALLOW_SYSTEM_ASSETS"] != "1" {
    fail("""
        refusing to call VideoToolbox super-resolution APIs: on macOS 26 they can make the OS \
        auto-download an ML model asset (~66 MB, com_apple_MobileAsset_VideoEffect). \
        Set VTSR_ALLOW_SYSTEM_ASSETS=1 only with the owner's approval.
        """, code: 4)
}
switch cmd {
case "probe":
    print(jsonString(probe()))
case "upscale":
    var mode = "lowlatency", scale = 2
    var pos: [String] = []
    var i = 0
    while i < args.count {
        switch args[i] {
        case "--mode": mode = args[i + 1]; i += 2
        case "--scale": scale = Int(args[i + 1]) ?? 2; i += 2
        default: pos.append(args[i]); i += 1
        }
    }
    guard pos.count == 2 else { fail("upscale needs input and output paths") }
    upscale(mode: mode, scale: scale, input: pos[0], output: pos[1])
default:
    fail("unknown command \(cmd)")
}
