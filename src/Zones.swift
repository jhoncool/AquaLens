import AVFoundation
import CoreImage
import Vision

struct CutInfo: Decodable {
  let zones: ZoneGuide?
}

struct ZoneGuide: Decodable {
  let focus: String
  let box, reef: [Double]
  let center, subjectPower, reefPower: Double

  func rect(_ v: [Double]) -> CGRect? {
    guard v.count == 4, v.allSatisfy({ (0...1).contains($0) }),
      v[2] > v[0], v[3] > v[1]
    else { return nil }
    return CGRect(x: v[0], y: v[1], width: v[2] - v[0], height: v[3] - v[1])
  }
}

// Координаты модели отсчитываются от верхнего левого угла. Для одиночного
// объекта они служат подсказкой при выборе маски, а не границей фильтра.
final class ZoneTrack: @unchecked Sendable {
  let guide: ZoneGuide
  let masks: [CIImage]
  let start: Double
  let step: Double
  static let black = CIImage(color: .black).cropped(to: CGRect(x: 0, y: 0, width: 1, height: 1))

  init?(_ asset: AVAsset, _ start: Double, _ span: Double, _ grade: Grade, _ g: ZoneGuide) {
    guard Self.kernel != nil,
      (g.subjectPower > 0 && g.rect(g.box) != nil) || (g.reefPower > 0 && g.rect(g.reef) != nil)
    else { return nil }
    guide = g
    self.start = start
    step = 0.25
    var values: [CIImage] = []
    if let area = g.rect(g.box), g.subjectPower > 0 && g.focus == "single" {
      let gen = AVAssetImageGenerator(asset: asset)
      gen.appliesPreferredTrackTransform = true
      gen.maximumSize = CGSize(width: 640, height: 640)
      gen.requestedTimeToleranceBefore = CMTime(value: 1, timescale: 20)
      gen.requestedTimeToleranceAfter = gen.requestedTimeToleranceBefore
      let count = max(1, Int(ceil(span / step)))
      for i in 0...count {
        let t = start + min(Double(i) * step, max(0, span - 0.04))
        let mask: CIImage? = autoreleasepool {
          guard
            let frame = try? gen.copyCGImage(
              at: CMTime(seconds: t, preferredTimescale: 60000), actualTime: nil)
          else { return nil }
          let ci = CIImage(cgImage: frame)
          let engine = Engine.shared
          guard
            let rgb = engine.context.createCGImage(
              engine.filter(ci, grade), from: ci.extent, format: .RGBA8, colorSpace: engine.space)
          else { return nil }
          return Self.foreground(rgb, area)
        }
        values.append(mask ?? Self.black)
      }
    }
    masks = values
  }

  static func foreground(_ rgb: CGImage, _ box: CGRect) -> CIImage? {
    let req = VNGenerateForegroundInstanceMaskRequest()
    let handler = VNImageRequestHandler(cgImage: rgb)
    guard (try? handler.perform([req])) != nil, let obs = req.results?.first else { return nil }
    let buf = obs.instanceMask
    guard CVPixelBufferGetPixelFormatType(buf) == kCVPixelFormatType_OneComponent8 else {
      return nil
    }
    CVPixelBufferLockBaseAddress(buf, .readOnly)
    defer { CVPixelBufferUnlockBaseAddress(buf, .readOnly) }
    guard let bytes = CVPixelBufferGetBaseAddress(buf)?.assumingMemoryBound(to: UInt8.self) else {
      return nil
    }
    let w = CVPixelBufferGetWidth(buf)
    let h = CVPixelBufferGetHeight(buf)
    let stride = CVPixelBufferGetBytesPerRow(buf)
    var size = [Int](repeating: 0, count: 256)
    var inside = size
    let xmin = Int(box.minX * Double(w))
    let xmax = Int(box.maxX * Double(w))
    let ymin = Int(box.minY * Double(h))
    let ymax = Int(box.maxY * Double(h))
    for y in 0..<h {
      for x in 0..<w {
        let id = Int(bytes[y * stride + x])
        if id == 0 { continue }
        size[id] += 1
        if x >= xmin && x < xmax && y >= ymin && y < ymax { inside[id] += 1 }
      }
    }
    var best = 0
    var score = 0.0
    for id in obs.allInstances where id > 0 && id < 256 && size[id] > 0 {
      let overlap =
        Double(inside[id]) / Double(max(1, size[id] + (xmax - xmin) * (ymax - ymin) - inside[id]))
      if overlap > score {
        score = overlap
        best = id
      }
    }
    guard score > 0.045,
      let mask = try? obs.generateScaledMaskForImage(
        forInstances: IndexSet(integer: best), from: handler)
    else { return nil }
    let ci = CIImage(cvPixelBuffer: mask, options: [.colorSpace: NSNull()])
    return ci.clampedToExtent().applyingGaussianBlur(sigma: 3.8).cropped(to: ci.extent)
  }

  static let kernel = CIColorKernel(
    source: """
      kernel vec4 ocean(__sample p, __sample local, __sample broad, __sample left, __sample right,
          vec4 roi, vec4 coral, vec2 dims, float fraction, float single, float strength, float reefPower) {
        vec2 uv=destCoord()/dims;
        uv.y=1.0-uv.y;
        vec2 sd=min(uv-roi.xy,roi.zw-uv);
        vec2 rd=min(uv-coral.xy,coral.zw-uv);
        float group=smoothstep(-0.09,0.065,min(sd.x,sd.y));
        float bottom=smoothstep(-0.14,0.075,min(rd.x,rd.y));
        float y=dot(p.rgb,vec3(0.2126,0.7152,0.0722));
        float bg=dot(broad.rgb,vec3(0.2126,0.7152,0.0722));
        float edge=clamp(y-bg,-0.085,0.085);
        float textureWeight=smoothstep(0.003,0.040,abs(local.g-broad.g)+abs(edge)*0.5);
        float deepBlue=smoothstep(0.08,0.38,broad.b-broad.r);
        float visible=smoothstep(0.04,0.23,y)*(1.0-smoothstep(0.78,0.99,y));
        float mask=mix(group*(0.20+0.80*textureWeight)*(1.0-0.95*deepBlue),mix(left.r,right.r,fraction),single);
        float subject=mask*strength;
        float reef=bottom*(1.0-mask)*(1.0-deepBlue)*(0.35+0.65*textureWeight)*reefPower;
        vec3 chroma=p.rgb-vec3(y);
        vec3 change=subject*(chroma*0.22+vec3(0.066,0.033,0.009)+vec3(edge*0.40));
        change+=reef*(chroma*0.46+vec3(0.028,0.009,-0.012)+vec3(edge*0.52));
        return vec4(clamp(p.rgb+visible*change,0.0,1.0),p.a);
      }
      """)

  func apply(_ image: CIImage, _ time: Double) -> CIImage {
    let rect = image.extent
    let pos = max(0, min(Double(max(0, masks.count - 1)), (time - start) / step))
    let i = Int(pos)
    func fit(_ index: Int) -> CIImage {
      let m = masks.isEmpty ? Self.black : masks[min(index, masks.count - 1)]
      return m.transformed(
        by: CGAffineTransform(scaleX: rect.width / m.extent.width, y: rect.height / m.extent.height)
      )
    }
    func vector(_ values: [Double]) -> CIVector {
      guard let r = guide.rect(values) else { return CIVector(x: -2, y: -2, z: -1, w: -1) }
      return CIVector(x: r.minX, y: r.minY, z: r.maxX, w: r.maxY)
    }
    let cl = image.clampedToExtent()
    let scale = max(rect.width, rect.height) / 960
    let args: [Any] = [
      image, cl.applyingGaussianBlur(sigma: scale * 1.6).cropped(to: rect),
      cl.applyingGaussianBlur(sigma: scale * 6).cropped(to: rect), fit(i), fit(i + 1),
      vector(guide.box), vector(guide.reef), CIVector(x: rect.width, y: rect.height),
      pos - Double(i), guide.focus == "single" ? 1.0 : 0.0, guide.subjectPower, guide.reefPower,
    ]
    return Self.kernel?.apply(extent: rect, arguments: args) ?? image
  }
}
