import AVFoundation
import AppKit
import CoreImage

// Both layers use the same path. Core Image's y axis points up.
private struct CameraPath: Decodable, Sendable {
  let zoom: Double
  let offsets: [[Double]]

  var valid: Bool {
    (1...1.045).contains(zoom) && (2...450).contains(offsets.count)
      && offsets.allSatisfy { $0.count == 3 && $0.allSatisfy { abs($0) <= 0.03 } }
  }

  func apply(_ frame: CIImage, seconds: Double) -> CIImage {
    let rect = frame.extent
    guard seconds.isFinite else { return frame }
    let pos = min(Double(offsets.count - 1), max(0, seconds * 30))
    let i = Int(pos)
    let current = offsets[i], next = offsets[min(i + 1, offsets.count - 1)]
    func offset(_ k: Int) -> Double {
      current[k] + (next[k] - current[k]) * (pos - Double(i))
    }
    let dx = rect.width * offset(0), dy = -rect.height * offset(1)
    let angle = -offset(2)
    let transform = CGAffineTransform(translationX: rect.midX + dx, y: rect.midY + dy)
      .rotated(by: angle).scaledBy(x: zoom, y: zoom)
      .translatedBy(x: -rect.midX, y: -rect.midY)
    return frame.clampedToExtent().transformed(by: transform).cropped(to: rect)
  }
}

private struct CameraOptions: Decodable {
  let cameraPath: CameraPath?
}

@main struct Trim {
  static func main() throws {
    let args = CommandLine.arguments
    if args.count == 3 && args[1] == "--close-resolve" {
      // The MCP bridge has just verified project UUID, timeline, render state and SaveProject.
      // Send a normal Quit request to that process only. Never dismiss a dialog or force quit.
      guard let pid = pid_t(args[2]), pid > 0,
        let app = NSRunningApplication(processIdentifier: pid),
        app.bundleIdentifier == "com.blackmagic-design.DaVinciResolve",
        !app.isActive, app.terminate()
      else { exit(1) }
      let deadline = Date().addingTimeInterval(30)
      while !app.isTerminated && Date() < deadline {
        RunLoop.current.run(until: Date().addingTimeInterval(0.15))
      }
      guard app.isTerminated else { exit(1) }
      return
    }
    if args.count == 3 && (args[1] == "--track-times" || args[1] == "--audio-edits") {
      let asset = AVURLAsset(url: URL(fileURLWithPath: args[2]), options: [
        AVURLAssetPreferPreciseDurationAndTimingKey: true
      ])
      if args[1] == "--audio-edits" {
        // QuickTime can skip an AAC encoder's priming samples implicitly. MP4
        // needs an explicit edit. Only copy the offset of an unscaled segment.
        let offsets: [Double?] = asset.tracks(withMediaType: .audio).map { track in
          let segments = track.segments.filter { !$0.isEmpty }
          guard segments.count == 1, let mapping = segments.first?.timeMapping,
            mapping.source.duration == mapping.target.duration,
            mapping.target.start == .zero,
            let format = track.formatDescriptions.first,
            CMFormatDescriptionGetMediaSubType(format as! CMAudioFormatDescription) == kAudioFormatMPEG4AAC
          else { return nil }
          let seconds = mapping.source.start.seconds
          return seconds.isFinite && seconds >= 0 ? seconds : nil
        }
        FileHandle.standardOutput.write(try JSONEncoder().encode(offsets))
        return
      }
      guard let video = asset.tracks(withMediaType: .video).first else { exit(2) }
      // The last packet duration can refer to decoding order in VFR files with B-frames.
      let tracks = [video] + asset.tracks(withMediaType: .audio)
      let spans = tracks.map { [$0.timeRange.start.seconds, $0.timeRange.end.seconds] }
      FileHandle.standardOutput.write(try JSONEncoder().encode(spans))
      return
    }
    if args.count == 3 && args[1] == "--proof" {
      try Proof.render(in: URL(fileURLWithPath: args[2], isDirectory: true))
      return
    }
    if args.count == 4 && args[1] == "--full-proofs" {
      let asset = AVURLAsset(url: URL(fileURLWithPath: args[2]))
      let data = FileHandle.standardInput.readDataToEndOfFile()
      let (local, map) = try fullColor(asset, data)
      guard let input = asset.tracks(withMediaType: .video).first else { exit(2) }
      try local.proofs(URL(fileURLWithPath: args[3], isDirectory: true), times: map.reviewTimes ?? [],
                       clock: timestamps(asset, input).map(\.seconds), trackID: input.trackID)
      return
    }
    if args.count == 6 && args[1] == "--conform" {
      try conform(original: args[2], frames: args[3], output: args[4], hevc: args[5] == "hevc")
      return
    }
    if args.count == 5 && ["--full","--full-prores"].contains(args[1]) {
      try fullVideo(args[2], args[3], hevc: args[4] == "hevc", proRes: args[1] == "--full-prores")
      return
    }
    guard args.count == 6 else { exit(2) }
    let asset = AVURLAsset(url: URL(fileURLWithPath: args[1]))
    let payload = args[5] == "-" ? FileHandle.standardInput.readDataToEndOfFile() : Data(args[5].utf8)
    var options = try JSONDecoder().decode(Grade.self, from: payload)
    let stamp = options.stamp
    options.stamp = nil
    let grade = options
    let data = try JSONDecoder().decode(CutInfo.self, from: payload)
    let camera = try JSONDecoder().decode(CameraOptions.self, from: payload).cameraPath
    guard camera?.valid != false else { exit(2) }
    let start = Double(args[3])!
    let span = Double(args[4])!
    guard Engine.shared.canRender(grade),
      let session = AVAssetExportSession(
        asset: asset, presetName: AVAssetExportPresetAppleProRes422LPCM)
    else { exit(2) }
    session.outputURL = URL(fileURLWithPath: args[2])
    session.outputFileType = .mov
    session.timeRange = CMTimeRange(
      start: CMTime(seconds: start, preferredTimescale: 60000),
      duration: CMTime(seconds: span, preferredTimescale: 60000))
    let layer = data.zones.flatMap { ZoneTrack(asset, start, span, grade, $0) }
    session.videoComposition = Engine.shared.composition(
      asset,
      local: { image, time in
        let frame = Engine.shared.hideStamp(layer?.apply(image, time) ?? image, stamp)
        return camera?.apply(frame, seconds: time - start) ?? frame
      }
    ) { (grade, 0) }
    let done = DispatchSemaphore(value: 0)
    session.exportAsynchronously { done.signal() }
    done.wait()
    if session.status != .completed { exit(1) }
  }

  private static func fullColor(_ asset: AVAsset, _ data: Data) throws -> (FullColor, FullMap) {
    let grade = try JSONDecoder().decode(Grade.self, from: data)
    let map = try JSONDecoder().decode(FullMap.self, from: data)
    return (try FullColor(asset, grade, map), map)
  }

  // Один непрерывный экспорт по временным меткам исходной видеодорожки.
  private static func fullVideo(_ path: String, _ dest: String, hevc: Bool, proRes: Bool) throws {
    let asset = AVURLAsset(url: URL(fileURLWithPath: path))
    let data = FileHandle.standardInput.readDataToEndOfFile()
    let (local, _) = try fullColor(asset, data)
    let url = URL(fileURLWithPath: dest)
    guard let input = asset.tracks(withMediaType: .video).first else { exit(2) }
    let session: AVAssetExportSession
    if proRes {
      guard let pro = AVAssetExportSession(asset: asset, presetName: AVAssetExportPresetAppleProRes422LPCM)
      else { exit(2) }
      pro.outputURL = url
      pro.outputFileType = .mov
      pro.videoComposition = Engine.shared.composition(asset, local: local.render) { (Grade(amount: 0), 0) }
      session = pro
    } else {
      session = try exportSession(asset, Grade(amount: 0), url, hevc: hevc, local: local.render)
    }
    guard let composition = session.videoComposition?.mutableCopy() as? AVMutableVideoComposition
    else { exit(2) }
    composition.sourceTrackIDForFrameTiming = input.trackID
    session.videoComposition = composition
    let done = DispatchSemaphore(value: 0)
    session.exportAsynchronously { done.signal() }
    var last = -1
    while done.wait(timeout: .now() + 0.5) == .timedOut {
      let percent = Int(session.progress * 100)
      if percent != last {
        let line = "Только цвет · Экспорт \(percent)%\n"
        FileHandle.standardOutput.write(Data(line.utf8))
        last = percent
      }
    }
    func dimensions(_ track: AVAssetTrack) -> CGSize {
      let size = track.naturalSize.applying(track.preferredTransform)
      return CGSize(width: abs(size.width).rounded(), height: abs(size.height).rounded())
    }
    let result = AVURLAsset(url: url)
    guard session.status == .completed,
      let rendered = result.tracks(withMediaType: .video).first,
      dimensions(input) == dimensions(rendered)
    else { exit(1) }
    // При переменной частоте размер последнего интервала в контейнере бывает
    // неточным. Если длины разошлись, сверяем время показа всех кадров без декодирования.
    let drift = abs(rendered.timeRange.duration.seconds - input.timeRange.duration.seconds)
    if proRes || drift > 0.002 {
      let before = try timestamps(asset, input).map(\.seconds)
      let after = try timestamps(result, rendered).map(\.seconds)
      let lastGap = max(
        input.minFrameDuration.seconds, (before.last ?? 0) - (before.dropLast().last ?? 0))
      guard !before.isEmpty, before.count == after.count,
        drift <= min(0.5, lastGap + 0.002),
        zip(before, after).allSatisfy({ abs($0 - $1) < 0.002 })
      else { exit(1) }
    }
  }

  // Fusion's timeline uses a frame counter. Restore *each* source PTS,
  // including the final interval, before remuxing the untouched sound.
  private static func conform(original: String, frames: String, output: String, hevc: Bool) throws {
    let asset = AVURLAsset(url: URL(fileURLWithPath: original))
    let movie = AVURLAsset(url: URL(fileURLWithPath: frames))
    guard let source = asset.tracks(withMediaType: .video).first,
      let graded = movie.tracks(withMediaType: .video).first else { exit(2) }
    let size = source.naturalSize.applying(source.preferredTransform)
    let width = Int(abs(size.width).rounded()), height = Int(abs(size.height).rounded())
    guard graded.naturalSize == CGSize(width: width, height: height) else { exit(2) }
    let clock = try timestamps(asset, source)
    let reader = try AVAssetReader(asset: movie)
    let pixels = AVAssetReaderTrackOutput(track: graded, outputSettings: [
      kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange
    ])
    pixels.alwaysCopiesSampleData = false
    reader.add(pixels)
    let writer = try AVAssetWriter(url: URL(fileURLWithPath: output), fileType: .mp4)
    let input = AVAssetWriterInput(mediaType: .video, outputSettings: [
      AVVideoCodecKey: hevc ? AVVideoCodecType.hevc : AVVideoCodecType.h264,
      AVVideoWidthKey: width, AVVideoHeightKey: height,
      AVVideoColorPropertiesKey: [AVVideoColorPrimariesKey: AVVideoColorPrimaries_ITU_R_709_2,
        AVVideoTransferFunctionKey: AVVideoTransferFunction_ITU_R_709_2,
        AVVideoYCbCrMatrixKey: AVVideoYCbCrMatrix_ITU_R_709_2],
      AVVideoCompressionPropertiesKey: [
        AVVideoAverageBitRateKey: max(2_000_000, Int(Double(width*height)*Double(max(24,source.nominalFrameRate))*0.23)),
        AVVideoAllowFrameReorderingKey: false]
    ])
    // Reuse the track's own timebase. Converting seconds by truncation at
    // 60 kHz previously moved some frames one tick earlier.
    let scale = source.naturalTimeScale
    guard scale > 0 else { throw CocoaError(.fileReadCorruptFile) }
    input.mediaTimeScale = scale
    writer.movieTimeScale = scale
    let buffers = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: input, sourcePixelBufferAttributes: nil)
    writer.add(input)
    guard !clock.isEmpty, reader.startReading(), writer.startWriting() else { exit(2) }
    writer.startSession(atSourceTime: .zero)
    for (index, time) in clock.enumerated() {
      let until = Date().addingTimeInterval(90)
      while !input.isReadyForMoreMediaData {
        guard writer.status == .writing, Date() < until else { exit(1) }
        Thread.sleep(forTimeInterval: 0.002)
      }
      try autoreleasepool {
        guard let sample = pixels.copyNextSampleBuffer(),
          abs(sample.presentationTimeStamp.seconds - Double(index)/30) < 0.002,
          let image = sample.imageBuffer,
          buffers.append(image, withPresentationTime: time.convertScale(scale, method: .roundHalfAwayFromZero))
        else { throw CocoaError(.fileReadCorruptFile) }
      }
    }
    guard pixels.copyNextSampleBuffer() == nil, reader.status == .completed else { exit(1) }
    writer.endSession(atSourceTime: source.timeRange.end)
    input.markAsFinished()
    let done = DispatchSemaphore(value: 0)
    writer.finishWriting { done.signal() }
    done.wait()
    guard writer.status == .completed else { exit(1) }
  }

  private static func timestamps(_ asset: AVAsset, _ track: AVAssetTrack) throws -> [CMTime] {
    let reader = try AVAssetReader(asset: asset)
    let output = AVAssetReaderTrackOutput(track: track, outputSettings: nil)
    output.alwaysCopiesSampleData = false
    guard reader.canAdd(output) else { throw CocoaError(.fileReadUnknown) }
    reader.add(output)
    guard reader.startReading() else { throw CocoaError(.fileReadUnknown) }
    var times = [CMTime]()
    while let buffer = output.copyNextSampleBuffer() {
      // Учитываем сдвиг монтажной таблицы MP4, в том числе задержку кодека.
      let origin = CMSampleBufferGetOutputPresentationTimeStamp(buffer)
      let offset = origin - CMSampleBufferGetPresentationTimeStamp(buffer)
      for i in 0..<buffer.numSamples {
        let time = try buffer.sampleTimingInfo(at: i).presentationTimeStamp + offset
        guard time.isNumeric else { throw CocoaError(.fileReadCorruptFile) }
        times.append(time)
      }
    }
    guard reader.status == .completed else { throw CocoaError(.fileReadUnknown) }
    // При наличии B-кадров декодирование и показ идут в разном порядке.
    return times.sorted()
  }
}
