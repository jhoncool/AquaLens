import AVFoundation
import AppKit

@main struct Trim {
  static func main() throws {
    let args = CommandLine.arguments
    let asset = AVURLAsset(url: URL(fileURLWithPath: args[1]))
    let grade = try JSONDecoder().decode(Grade.self, from: Data(args[5].utf8))
    guard Engine.shared.kernel != nil,
      let session = AVAssetExportSession(asset: asset, presetName: AVAssetExportPreset1920x1080)
    else { exit(2) }
    session.outputURL = URL(fileURLWithPath: args[2])
    session.outputFileType = .mp4
    session.timeRange = CMTimeRange(
      start: CMTime(seconds: Double(args[3])!, preferredTimescale: 60000),
      duration: CMTime(seconds: Double(args[4])!, preferredTimescale: 60000))
    session.videoComposition = Engine.shared.composition(asset) { (grade, 0) }
    let done = DispatchSemaphore(value: 0)
    session.exportAsynchronously { done.signal() }
    done.wait()
    if session.status != .completed { exit(1) }
  }
}
