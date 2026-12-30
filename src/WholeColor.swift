import AVFoundation
import CoreImage

// One recipe per continuous take. Equations match resolve_agent/offline.py and
// mixer.lua. Feed the mixer the camera pixels and the CDL the corrected pixels.
struct WholeRecipe: Decodable {
  // Use the same transfer function as the Rec.709 AVVideoComposition.
  // The similarly named display ICC profile shifts midtones in movie proofs.
  static let videoSpace: CGColorSpace = {
    if #available(macOS 15, *), let space = CGColorSpace(name: CGColorSpace.coreMedia709) {
      return space
    }
    let tags = [
      kCVImageBufferColorPrimariesKey: kCVImageBufferColorPrimaries_ITU_R_709_2,
      kCVImageBufferTransferFunctionKey: kCVImageBufferTransferFunction_ITU_R_709_2,
      kCVImageBufferYCbCrMatrixKey: kCVImageBufferYCbCrMatrix_ITU_R_709_2,
    ] as CFDictionary
    return CVImageBufferCreateColorSpaceFromAttachments(tags)?.takeRetainedValue()
      ?? CGColorSpace(name: CGColorSpace.itur_709)!
  }()
  let start, end: Double
  let choice: String
  let mix: [Double]?
  let cdl: [Double]

  var valid: Bool {
    guard start >= 0, end > start, ["A", "B", "C", "E"].contains(choice),
      cdl.count == 5, cdl.prefix(3).allSatisfy({ (0.9...1.25).contains($0) }),
      (-0.14...0).contains(cdl[3]), (1...1.08).contains(cdl[4]) else { return false }
    if choice == "B" || choice == "C" {
      guard let mix, mix.count == 3, (-0.1...0.1).contains(mix[0]),
        (0...0.2).contains(mix[1]), (1...1.4).contains(mix[2]) else { return false }
    }
    return choice == "A" || Self.kernel != nil
  }

  private static let kernel = CIColorKernel(source: """
    kernel vec4 wholeMix(__sample src, __sample base, vec3 p, vec4 slope, float sat, float mode) {
      if (mode > 1.5) {
        vec3 c = clamp(base.rgb*slope.xyz+slope.w,0.0,1.0);
        float y = dot(c,vec3(0.2126,0.7152,0.0722));
        return vec4(clamp(y+(c-y)*sat,0.0,1.0),1.0);
      }
      float x = src.b-src.g-p.x;
      float y = (src.g-p.y)*p.z;
      float warm = max(0.0,-x);
      vec3 c = clamp(vec3(0.98*y-2.35*max(0.0,x)+0.88*warm+0.27*src.r,
                       y-0.24*max(0.0,x),0.94*y+1.49*x+0.031),0.0,1.0);
      if (mode < 0.5) { return vec4(c,1.0); }
      float t = clamp((-x-0.025)*10.5,0.0,1.0);
      float a = 0.80*t*t*(3.0-2.0*t)*clamp((src.g-0.09)*7.0,0.0,1.0)
        *clamp((0.94-src.g)*7.0,0.0,1.0)*clamp((0.28-src.r)*9.0,0.0,1.0)
        *clamp((src.g-src.b+0.008)*9.0,0.0,1.0)
        *clamp((0.49-src.b)*6.0+max(0.0,src.g-src.b-0.07)*6.0,0.0,1.0);
      c.r += min(0.063,0.28*warm)*clamp((1.0-c.r)*5.0,0.0,1.0);
      c.g = max(0.0,c.g-min(0.025,0.12*warm));
      return vec4(mix(base.rgb,c,a),1.0);
    }
    """)

  func apply(_ raw: CIImage, _ base: CIImage) -> CIImage {
    guard choice != "A", valid,
      let camera = raw.matchedFromWorkingSpace(to: Self.videoSpace),
      let corrected = base.matchedFromWorkingSpace(to: Self.videoSpace)
    else { return base }
    let p = choice == "E" ? [0, 0, 1] : mix!
    return Self.kernel?.apply(extent: raw.extent, arguments: [
      camera, corrected, CIVector(x: p[0], y: p[1], z: p[2]),
      CIVector(x: cdl[0], y: cdl[1], z: cdl[2], w: cdl[3]),
      cdl[4], choice == "B" ? 0.0 : choice == "C" ? 1.0 : 2.0,
    ])?.matchedToWorkingSpace(from: Self.videoSpace) ?? base
  }
}

struct FullMap: Decodable {
  struct Window: Decodable {
    let start, span: Double
    let zones: ZoneGuide?
    var grade: Grade? = nil
    var hardStart: Bool? = nil
    var hardEnd: Bool? = nil

    func weight(_ time: Double, duration: Double) -> Double {
      let end = start + span
      guard time + 0.000001 >= start, time + 0.000001 < end else { return 0 }
      let ramp = min(0.64, span * 0.45)
      let up = hardStart == true || start < 0.001 ? 1 : (time - start) / ramp
      let down = hardEnd == true || duration - end < 0.001 ? 1 : (end - time) / ramp
      let t = min(1, max(0, min(up, down)))
      return t * t * (3 - 2 * t)
    }
  }
  let tracks: [Window]?
  let wholeTuning: WholeTuning?
  let zonesEnabled: Bool?
  let recipes: [WholeRecipe]?
  let reviewTimes: [Double]?
}

// AVFoundation can request frames out of order. Cache only nearby Vision
// tracks, including failed ones. Never retain every matte of a long recording.
final class FullColor: @unchecked Sendable {
  let asset: AVAsset
  let base: Grade
  let duration: Double
  let windows: [FullMap.Window]
  let recipes: [WholeRecipe]
  private let lock = NSLock()
  private var cache = [(index: Int, track: ZoneTrack?)]()

  init(_ asset: AVAsset, _ grade: Grade, _ map: FullMap) throws {
    let duration = asset.duration.seconds
    self.asset = asset
    self.duration = duration
    func tuned(_ grade: Grade) throws -> Grade {
      var result = grade
      if let t = map.wholeTuning {
        guard t.valid else { throw CocoaError(.fileReadCorruptFile) }
        result = t.apply(to: grade)
        result.detailMix = grade.detailMix ?? t.mix
      }
      if map.zonesEnabled == false { result.detailMix = nil; result.colonies = nil }
      result.stamp = nil
      guard Engine.shared.canRender(result) else { throw CocoaError(.fileReadCorruptFile) }
      return result
    }
    base = try tuned(grade)
    recipes = map.recipes ?? []
    guard (map.tracks?.count ?? 0) <= maxReelScenes * 2, recipes.count <= maxReelScenes,
      recipes.allSatisfy({ $0.valid && $0.end <= duration + 0.01 })
    else { throw CocoaError(.fileReadCorruptFile) }
    windows = try (map.tracks ?? []).map { item in
      var window = item
      let t = window.start, end = t + window.span
      guard t >= 0, window.span > 0, window.span <= 15.001, end <= duration + 0.01,
        (t...end).contains(window.zones?.center ?? t)
      else { throw CocoaError(.fileReadCorruptFile) }
      window.grade = try window.grade.map(tuned)
      return window
    }
  }

  private func track(_ index: Int, _ grade: Grade) -> ZoneTrack? {
    let w = windows[index]
    guard let guide = w.zones, grade.amount > 0 else { return nil }
    lock.lock()
    defer { lock.unlock() }
    if let hit = cache.first(where: { $0.index == index }) { return hit.track }
    let track = autoreleasepool { ZoneTrack(asset, w.start, w.span, grade, guide) }
    if cache.count >= 3 { cache.removeFirst() }
    cache.append((index, track))
    return track
  }

  static func blend(_ lower: CIImage, _ upper: CIImage, _ weight: Double) -> CIImage {
    if weight >= 1 { return upper }
    if weight <= 0 { return lower }
    return lower.applyingFilter("CIDissolveTransition", parameters: [
      kCIInputTargetImageKey: upper, kCIInputTimeKey: weight,
    ]).cropped(to: lower.extent)
  }

  func render(_ raw: CIImage, _ time: Double) -> CIImage {
    let active = windows.indices.compactMap { index -> (Int, Double)? in
      let weight = windows[index].weight(time, duration: duration)
      return weight > 0 ? (index, weight) : nil
    }
    var total = max(0.0, 1.0 - active.reduce(0.0) { $0 + $1.1 })
    let engine = Engine.shared
    var result = total > 0 ? engine.filter(raw, base.resolved(at: time)) : raw
    for (index, weight) in active {
      let g = windows[index].grade ?? base
      let image = engine.filter(raw, g.resolved(at: time))
      let candidate = track(index, g)?.apply(image, time) ?? image
      result = Self.blend(result, candidate, weight / (total + weight))
      total += weight
    }
    let recipe = recipes.first { $0.start <= time + 0.000001 && time + 0.000001 < $0.end }
    return recipe?.apply(raw, result) ?? result
  }

  // Review stills are generated by the full-resolution renderer. The proof
  // timeline's 30 fps is never used as a time base for the exported movie.
  func proofs(_ folder: URL, times: [Double], clock: [Double], trackID: CMPersistentTrackID) throws {
    guard !times.isEmpty, times.count <= 3 * maxReelScenes, !clock.isEmpty
    else { throw CocoaError(.fileReadCorruptFile) }
    let source = AVAssetImageGenerator(asset: asset)
    let engine = Engine.shared
    // A bare image generator can assign a different profile to untagged SD
    // footage. Decode through the export composition, including its orientation.
    guard let composition = engine.composition(asset, state: { (Grade(amount: 0), 0) })
      .mutableCopy() as? AVMutableVideoComposition else { throw CocoaError(.fileReadUnknown) }
    composition.sourceTrackIDForFrameTiming = trackID
    source.videoComposition = composition
    source.requestedTimeToleranceBefore = .zero
    source.requestedTimeToleranceAfter = .zero
    var timestamps = [Double]()
    for (i, time) in times.enumerated() {
      try autoreleasepool {
        guard time >= 0, time < duration else { throw CocoaError(.fileReadCorruptFile) }
        // With a composition the generator reports the requested time. Map
        // it back to the displayed sample for the tracker and final VFR check.
        var lo = 0, hi = clock.count
        while lo < hi {
          let mid = (lo+hi)/2
          if clock[mid] <= time + 0.000001 { lo = mid+1 } else { hi = mid }
        }
        let index = max(0,lo-1)
        let pts = clock[index]
        // Scene detection prints rounded timestamps. At an exact edit a
        // sub-microsecond difference could otherwise decode the preceding
        // frame while reporting the new frame's PTS. Seek inside the sample,
        // using the actual next presentation time even for variable rates.
        let end = index + 1 < clock.count ? clock[index + 1] : duration
        let seek = pts + max(0, end - pts) * 0.25
        let frame = try source.copyCGImage(
          at: CMTime(seconds: seek, preferredTimescale: 60000000), actualTime: nil)
        let raw = CIImage(cgImage: frame)
        timestamps.append(pts)
        for (layer, image) in [("raw", raw), ("base", render(raw, pts))] {
          let scale = min(1, 1920 / max(image.extent.width, image.extent.height))
          let still = image.transformed(by: CGAffineTransform(scaleX: scale, y: scale))
          try engine.context.writePNGRepresentation(of: still,
            to: folder.appendingPathComponent("\(layer)-\(i).png"),
            format: .RGBA8, colorSpace: WholeRecipe.videoSpace)
        }
      }
    }
    try JSONEncoder().encode(timestamps).write(to: folder.appendingPathComponent("times.json"))
  }
}
