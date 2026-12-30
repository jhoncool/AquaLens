import AVFoundation
import CoreImage
import Vision

struct CutInfo: Decodable {
  let zones: ZoneGuide?
}

struct Actor: Codable, Equatable {
  let name: String
  let box: [Double]
  var palette, accent: String
  var confidence: Int
  var strength: Double

  static let palettes = ["natural", "silver", "amber", "olive", "red", "blue", "teal", "violet"]

  mutating func choosePalette(_ value: String) {
    guard Self.palettes.contains(value) else { return }
    palette = value
    accent = ["amber", "olive", "red"].contains(value)
      ? "warm" : ["teal", "blue", "violet"].contains(value) ? "cool" : "neutral"
    confidence = 100
  }

  var tint: CIVector {
    let weight = Double(confidence) / 100
    func hue(_ r: Double, _ g: Double, _ b: Double, _ saturation: Double = 1) -> CIVector {
      CIVector(x: weight * r, y: weight * g, z: weight * b, w: saturation)
    }
    switch palette {
    case "amber": return hue(0.019, 0.010, -0.009)
    case "olive": return hue(-0.009, 0.015, -0.008)
    case "red": return hue(0.033, -0.019, -0.004)
    case "teal": return hue(-0.008, 0.022, 0.005)
    case "blue": return hue(-0.008, -0.004, 0.025)
    case "violet": return hue(0.032, -0.010, 0.025)
    case "silver": return hue(0, 0, 0, 0.23)
    default: return hue(0, 0, 0)
    }
  }
}

// One measured color key. Coordinates are local to the owner's anchor box.
// 0 identifies the habitat. Other owners are 1-based indices into the final cast.
struct ColorPart: Codable, Equatable {
  let owner: Int
  let part, palette: String
  let rgb, box: [Double]
  let strength: Double

  static func valid(_ parts: [ColorPart]?, actors: Int, reef: [Double], habitat: String?) -> Bool {
    guard ["none", "reef", "wreck"].contains(habitat ?? "none") else { return false }
    if habitat == "none" && !reef.isEmpty { return false }
    if let habitat, habitat != "none" && reef.isEmpty { return false }
    guard let parts else { return true }
    guard parts.count <= 12, (0...3).contains(actors) else { return false }
    var counts = [Int](repeating: 0, count: actors + 1)
    for key in parts {
      guard counts.indices.contains(key.owner), counts[key.owner] < 3,
        key.rgb.count == 3, key.box.count == 4, key.box[0] < key.box[2], key.box[1] < key.box[3],
        (key.rgb + key.box + [key.strength]).allSatisfy({ (0...1).contains($0) }),
        Actor.palettes.contains(key.palette) || key.palette == "relief"
      else { return false }
      if key.owner == 0 {
        guard !reef.isEmpty, ["metal", "coral", "protect"].contains(key.part),
          key.part != "metal" || habitat == "wreck"
        else { return false }
      } else if !["body", "mark", "protect"].contains(key.part) {
        return false
      }
      counts[key.owner] += 1
    }
    return true
  }

  // The three channels are body/surface, protected markings and fine colored details.
  // Competing pins take the maximum. Overlap never multiplies saturation.
  static let kernel = CIColorKernel(
    source: """
      vec3 matchPin(vec3 p, vec2 uv, vec4 region, vec4 target) {
        if (target.w == 0.0) return vec3(0.0);
        vec2 pos = (uv-region.xy)/max(vec2(0.0001),region.zw-region.xy);
        float interior = smoothstep(0.0,0.22,min(min(pos.x,pos.y),min(1.0-pos.x,1.0-pos.y)));
        vec3 diff = p-target.rgb;
        float dy = dot(diff,vec3(0.2126,0.7152,0.0722));
        vec2 dc = vec2(diff.r-diff.g,diff.b-diff.g);
        float distance = dot(dc,dc)+0.21*dy*dy;
        float weight = (1.0-smoothstep(0.0010,0.018,distance))*interior;
        if (target.w < 0.0) return vec3(0.0,-target.w*weight,0.0);
        if (target.w > 1.0) return vec3(0.0,0.0,(target.w-1.0)*weight);
        return vec3(target.w*weight,0.0,0.0);
      }
      kernel vec4 parts(__sample p, vec2 dims, vec4 a, vec4 c0, vec4 b, vec4 c1,
                        vec4 c, vec4 c2) {
        vec2 uv = destCoord()/dims;
        uv.y = 1.0-uv.y;
        vec3 first = max(matchPin(p.rgb,uv,a,c0),matchPin(p.rgb,uv,b,c1));
        return vec4(max(first,matchPin(p.rgb,uv,c,c2)),1.0);
      }
      """)

  func region(_ track: CGRect) -> CIVector {
    CIVector(
      x: track.minX + track.width * box[0], y: track.minY + track.height * box[1],
      z: track.minX + track.width * box[2], w: track.minY + track.height * box[3])
  }

  static func mask(
    _ image: CIImage, _ keys: [ColorPart], _ track: CGRect?, _ blank: CIImage
  ) -> CIImage {
    guard let track, !keys.isEmpty else { return blank }
    let rect = image.extent
    let zero = CIVector(x: 0, y: 0, z: 0, w: 0)
    var args: [Any] = [image, CIVector(x: rect.width, y: rect.height)]
    for i in 0..<3 {
      guard i < keys.count else {
        args += [zero, zero]
        continue
      }
      let key = keys[i]
      let roi = key.region(track)
      let weight: Double
      switch key.part {
      case "protect": weight = -key.strength
      case "mark", "coral": weight = 1 + key.strength
      default: weight = key.strength
      }
      args += [roi, CIVector(x: key.rgb[0], y: key.rgb[1], z: key.rgb[2], w: weight)]
    }
    return kernel?.apply(extent: rect, arguments: args) ?? blank
  }
}

// Require the same residual blue on textured midtones and bright tips.
// The low-resolution map estimates local support only. Color is always
// corrected on the original pixel, with no gain in luminance.
enum ReefBalance {
  static let kernel = CIColorKernel(
    source: """
      kernel vec4 support(__sample p, __sample nearby) {
        float reliefWeight=smoothstep(0.006,0.033,dot(abs(p.rgb-nearby.rgb),vec3(0.21,0.72,0.07)));
        float blueBias=smoothstep(0.035,0.14,p.g-p.r)*smoothstep(-0.006,0.055,p.b-p.g);
        float mid=smoothstep(0.14,0.28,p.g)*(1.0-smoothstep(0.53,0.70,p.g));
        float lit=smoothstep(0.50,0.69,p.g)*(1.0-smoothstep(0.86,0.97,p.g));
        return vec4(reliefWeight*vec3(blueBias*mid,blueBias*lit,mid+lit),1.0);
      }
      """)

  static func map(_ image: CIImage) -> CIImage? {
    let rect = image.extent
    let k = min(1.0, 384 / max(rect.width, rect.height))
    let down = CGAffineTransform(scaleX: k, y: k)
    // Clamp before downsampling. Otherwise transparent border pixels can
    // look like bright texture, especially for fractional preview sizes.
    let small = image.clampedToExtent().transformed(by: down)
    let smooth = small.applyingGaussianBlur(sigma: 1.1)
    let samples = kernel?.apply(extent: rect.applying(down).integral, arguments: [small, smooth])
    return samples?.clampedToExtent().applyingGaussianBlur(sigma: 6.8)
      .transformed(by: CGAffineTransform(scaleX: 1 / k, y: 1 / k)).cropped(to: rect)
  }
}

struct ZoneGuide: Decodable {
  let focus: String
  let accent: String?
  let box, reef: [Double]
  let center, subjectPower, reefPower: Double
  var actors: [Actor]? = nil
  var habitat: String? = nil
  var layers: [ColorPart]? = nil
  var turtleLook: TurtleLook? = nil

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
  static let bridgeLimit = 0.66

  struct Sample {
    let at: Double
    let rect: CGRect?
    let reef: CGRect?
    let mask: CIImage?
    let contour: CGRect?
    let certainty, reefCertainty: Double
    var turtle: TurtleMatte?
  }

  private struct Outline {
    let mask: CIImage
    let bounds: CGRect
    let area: Double
  }

  let guide: ZoneGuide
  private let blueCast: Double
  let tracks: [[Sample]]
  var samples: [Sample] { tracks[0] }
  static let black = CIImage(color: .black).cropped(to: CGRect(x: 0, y: 0, width: 1, height: 1))

  // Запрос Vision использует координаты от нижнего левого угла. Все области
  // ZoneGuide и Sample храним в системе миниатюры от верхнего левого угла.
  private final class Follower {
    private(set) var seed: CGRect
    var rect: CGRect
    var certainty = 1.0
    private var sequence = VNSequenceRequestHandler()
    private var tracker: VNTrackObjectRequest?

    init?(_ box: CGRect?) {
      guard let box else { return nil }
      seed = box
      rect = box
    }
    func anchor(_ bounds: CGRect) {
      seed = bounds
      rect = bounds
      sequence = VNSequenceRequestHandler()
      tracker = nil
      certainty = 1
    }
    private func flip(_ box: CGRect) -> CGRect {
      CGRect(x: box.minX, y: 1 - box.maxY, width: box.width, height: box.height)
    }
    func update(_ image: CGImage) {
      let request =
        tracker
        ?? VNTrackObjectRequest(
          detectedObjectObservation: VNDetectedObjectObservation(boundingBox: flip(rect)))
      request.trackingLevel = .accurate
      let ok = (try? sequence.perform([request], on: image)) != nil
      if ok, let hit = request.results?.first as? VNDetectedObjectObservation,
        hit.confidence >= 0.35
      {
        let next = flip(hit.boundingBox).intersection(CGRect(x: 0, y: 0, width: 1, height: 1))
        if !next.isNull && next.width > seed.width * 0.35 && next.height > seed.height * 0.35
          && next.width < seed.width * 2.5 && next.height < seed.height * 2.5
          && abs(next.midX - rect.midX) < 0.25 && abs(next.midY - rect.midY) < 0.3
        {
          rect = next
          request.inputObservation = hit
          tracker = request
          certainty = min(1.0, certainty + 0.18)
          return
        }
      }
      tracker = nil
      sequence = VNSequenceRequestHandler()
      certainty *= 0.68
    }
  }

  init?(
    _ asset: AVAsset, _ start: Double, _ span: Double, _ grade: Grade, _ g: ZoneGuide,
    previewTurtle: Bool = false
  ) {
    let box = g.subjectPower > 0 || g.reefPower > 0 ? g.rect(g.box) : nil
    let reef = g.reefPower > 0 ? g.rect(g.reef) : nil
    guard Self.kernel != nil, box != nil || reef != nil, span > 0,
      ColorPart.valid(g.layers, actors: g.actors?.count ?? 0, reef: g.reef, habitat: g.habitat)
    else { return nil }
    guide = g
    let light = grade.resolved(at: g.center).light
    blueCast =
      min(1, max(0, ((light?.blue ?? 0) - 0.08) / 0.25))
      * (1 - (light?.poolOfLight ?? 0))
    let gen = AVAssetImageGenerator(asset: asset)
    gen.appliesPreferredTrackTransform = true
    gen.maximumSize = CGSize(width: 704, height: 704)
    gen.requestedTimeToleranceBefore = CMTime(value: 1, timescale: 30)
    gen.requestedTimeToleranceAfter = gen.requestedTimeToleranceBefore
    let step = g.focus == "single" ? 0.20 : 0.35
    let last = start + max(0, span - 1.0 / 30)
    let anchor = min(last, max(start, g.center))
    // Один декодер и один запрос сегментации на момент для всех участников.
    let extra = g.focus == "single" ? Array((g.actors ?? []).dropFirst().prefix(2)) : []
    let boxes = [box] + extra.map { g.rect($0.box) }
    let separateShell =
      g.focus == "single" && boxes.count == 1
      && (previewTurtle || (g.turtleLook != nil && grade.amount > 0 && g.subjectPower > 0))
    var turtleFrames = [Double: CGImage]()
    var values = Array(repeating: [Sample](), count: boxes.count)
    // Начинаем с размеченного кадра и независимо отслеживаем в обе стороны.
    for direction in [1.0, -1.0] {
      let animals = boxes.map(Follower.init)
      let bottom = Follower(reef)
      let distance = direction > 0 ? last - anchor : anchor - start
      let count = max(0, Int(ceil(distance / step)))
      var previous = [CGRect?](repeating: nil, count: boxes.count)
      var lastHit = [Double](repeating: anchor, count: boxes.count)
      for i in 0...count {
        if Task.isCancelled { return nil }
        let t = anchor + direction * min(Double(i) * step, distance)
        autoreleasepool {
          var actual = CMTime.zero
          guard
            let frame = try? gen.copyCGImage(
              at: CMTime(seconds: t, preferredTimescale: 60000), actualTime: &actual)
          else { return }
          let at = actual.seconds.isFinite ? actual.seconds : t
          let ci = CIImage(cgImage: frame)
          let engine = Engine.shared
          let input = engine.filter(ci, grade.resolved(at: at))
          guard
            let rgb = engine.context.createCGImage(
              input, from: ci.extent, format: .RGBA8, colorSpace: engine.space)
          else { return }
          bottom?.update(rgb)
          if i == 0 && direction < 0 {
            for j in animals.indices {
              animals[j]?.update(rgb)
              previous[j] = values[j].first?.contour
              if let bounds = previous[j] { animals[j]?.anchor(bounds) }
            }
            return
          }
          let foreground = g.focus == "single" && box != nil ? Foreground(rgb) : nil
          var used = Set<Int>()
          for j in animals.indices {
            let animal = animals[j]
            animal?.update(rgb)
            var outline: Outline?
            if let foreground, let animal {
              if abs(at - lastHit[j]) > 0.65 { previous[j] = nil }
              outline = Self.foreground(
                foreground, animal.rect, previous[j], &used,
                allowIsolated: animals.count == 1)
              if let outline {
                if i == 0 { animal.anchor(outline.bounds) }
                previous[j] = outline.bounds
                lastHit[j] = at
                animal.certainty = min(1, animal.certainty + 0.5)
              }
            }
            let turtle =
              separateShell
              ? outline.flatMap {
                TurtleMatte($0.mask, area: $0.area, frame: CIImage(cgImage: rgb))
              } : nil
            if turtle != nil {
              let half = ci.transformed(by: CGAffineTransform(scaleX: 0.5, y: 0.5))
              turtleFrames[at] = engine.context.createCGImage(
                half, from: half.extent.integral, format: .RGBA8, colorSpace: engine.space)
            }
            values[j].append(
              Sample(
                at: at, rect: animal?.rect, reef: bottom?.rect, mask: outline?.mask,
                contour: outline?.bounds, certainty: animal?.certainty ?? 0,
                reefCertainty: bottom?.certainty ?? 0, turtle: turtle))
          }
        }
      }
    }
    guard !values[0].isEmpty else { return nil }
    for j in values.indices { values[j].sort { $0.at < $1.at } }
    if let first = turtleFrames.values.first {
      gen.maximumSize = CGSize(width: first.width, height: first.height)
      gen.requestedTimeToleranceBefore = .zero
      gen.requestedTimeToleranceAfter = .zero
      TurtleMatte.stabilize(&values[0], frames: turtleFrames) { seconds in
        var actual = CMTime.zero
        let t = CMTime(seconds: seconds, preferredTimescale: 60000)
        guard let frame = try? gen.copyCGImage(at: t, actualTime: &actual) else { return nil }
        return (actual.seconds, frame)
      }
      if Task.isCancelled { return nil }
    }
    tracks = values
  }

  private struct Foreground {
    let handler: VNImageRequestHandler
    let observation: VNInstanceMaskObservation
    init?(_ image: CGImage) {
      let request = VNGenerateForegroundInstanceMaskRequest()
      handler = VNImageRequestHandler(cgImage: image)
      guard (try? handler.perform([request])) != nil, let first = request.results?.first
      else { return nil }
      observation = first
    }
  }

  private static func foreground(
    _ frame: Foreground, _ box: CGRect, _ previous: CGRect?,
    _ used: inout Set<Int>, allowIsolated: Bool
  ) -> Outline? {
    let obs = frame.observation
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
    var minX = [Int](repeating: w, count: 256)
    var minY = [Int](repeating: h, count: 256)
    var maxX = size
    var maxY = size
    let xmin = Int(box.minX * Double(w))
    let xmax = Int(box.maxX * Double(w))
    let ymin = Int(box.minY * Double(h))
    let ymax = Int(box.maxY * Double(h))
    for y in 0..<h {
      for x in 0..<w {
        let id = Int(bytes[y * stride + x])
        if id == 0 { continue }
        size[id] += 1
        minX[id] = min(minX[id], x)
        minY[id] = min(minY[id], y)
        maxX[id] = max(maxX[id], x + 1)
        maxY[id] = max(maxY[id], y + 1)
        if x >= xmin && x < xmax && y >= ymin && y < ymax { inside[id] += 1 }
      }
    }
    // У крупного животного рамка модели иногда охватывает только голову.
    // Проверяем как покрытие этой рамки, так и согласие с предыдущим силуэтом.
    // Для маленькой рыбы отсеиваем маски, захватившие целиком окружающий риф.
    var best = 0
    var bestBounds = CGRect.zero
    var score = 0.0
    let boxSize = max(1, (xmax - xmin) * (ymax - ymin))
    let small = Double(boxSize) / Double(w * h) < 0.15
    for id in obs.allInstances where !used.contains(id) && id > 0 && id < 256 && size[id] > 0 {
      let bounds = CGRect(
        x: Double(minX[id]) / Double(w), y: Double(minY[id]) / Double(h),
        width: Double(maxX[id] - minX[id]) / Double(w),
        height: Double(maxY[id] - minY[id]) / Double(h))
      let overlap = Double(inside[id]) / Double(max(1, size[id] + boxSize - inside[id]))
      let covers = Double(inside[id]) / Double(boxSize)
      let insideRatio = Double(inside[id]) / Double(size[id])
      var continuity = 0.0
      if let previous {
        let common = previous.intersection(bounds)
        let area = common.isNull ? 0 : common.width * common.height
        continuity =
          area
          / max(0.00001, previous.width * previous.height + bounds.width * bounds.height - area)
      }
      let area = Double(size[id]) / Double(w * h)
      let near = hypot(bounds.midX - box.midX, bounds.midY - box.midY)
      // Для одной хорошо различимой фигуры допускаем ошибку разметки агента.
      // На малой области такое послабление часто выбирает целый риф вместо рыбы.
      let isolated =
        allowIsolated && !small && obs.allInstances.count == 1 && area > 0.035 && area < 0.42
        && near < 0.50
        && bounds.width < 0.88 && bounds.height < 0.96
      let fits =
        Double(size[id]) <= (small ? 1.5 : 4) * Double(boxSize)
        && insideRatio > (small ? 0.36 : 0.10) && overlap > 0.052 && covers > 0.055
      guard area < 0.86, fits || continuity > 0.46 || isolated else { continue }
      let match = overlap + 0.62 * continuity + 0.14 * covers + (isolated ? 0.055 : 0)
      if match > score {
        score = match
        best = id
        bestBounds = bounds
      }
    }
    guard best > 0,
      let mask = try? obs.generateScaledMaskForImage(
        forInstances: IndexSet(integer: best), from: frame.handler)
    else { return nil }
    used.insert(best)
    let ci = CIImage(cvPixelBuffer: mask, options: [.colorSpace: NSNull()])
    return Outline(
      mask: ci.clampedToExtent().applyingGaussianBlur(sigma: 1.65).cropped(to: ci.extent),
      bounds: bestBounds, area: Double(size[best]) / Double(w * h))
  }

  static let kernel = CIColorKernel(
    source: """
      kernel vec4 ocean(__sample p, __sample local, __sample broad, __sample left, __sample right,
          vec4 roi, vec4 coral, vec2 dims, float fraction, float validity, float single,
          float strength, float reefPower, float accent, float mini, vec4 tint, __sample under,
          float neutralRecovery, __sample detailKeys, __sample terrainKeys, float wreck,
          __sample reefCast) {
        vec2 uv=destCoord()/dims;
        uv.y=1.0-uv.y;
        vec2 sd=min(uv-roi.xy,roi.zw-uv);
        vec2 rd=min(uv-coral.xy,coral.zw-uv);
        float group=smoothstep(-0.045,0.055,min(sd.x,sd.y));
        float bottom=smoothstep(-0.09,0.080,min(rd.x,rd.y));
        float y=dot(p.rgb,vec3(0.2126,0.7152,0.0722));
        float fine = y-dot(local.rgb,vec3(0.2126,0.7152,0.0722));
        float edge=clamp(fine,-0.032,0.032);
        float textureWeight=smoothstep(0.006,0.038,abs(fine));
        float deepBlue=smoothstep(0.075,0.27,p.b-p.r);
        float visible=smoothstep(0.055,0.22,y)*(1.0-smoothstep(0.73,0.965,y));
        float approximate=group*(0.12+0.88*textureWeight)*(1.0-0.98*deepBlue);
        float selected=smoothstep(0.24,0.90,mix(left.r,right.r,fraction));
        // При неуверенном контуре маленькой рыбы поддерживаем видимые жёлтые детали.
        float gold=smoothstep(0.095,0.26,min(local.r,local.g)-local.b)
                  *(1.0-smoothstep(0.07,0.22,local.r-local.g));
        float close=smoothstep(-0.26,0.025,min(sd.x,sd.y));
        float fallback=max(0.28*approximate,mini*max(accent,0.0)*gold*close*0.78);
        float accentKey=max(detailKeys.r,detailKeys.b);
        float weak=group*accentKey*(1.0-deepBlue*(1.0-0.72*textureWeight));
        float mask=mix(max(approximate,0.70*weak),
                       selected+(1.0-validity)*max(fallback,0.48*weak),single);
        float subject=clamp(mask*strength,0.0,1.0);
        float reef=bottom*(1.0-clamp(mask,0.0,1.0))*reefPower;
        vec3 chroma=p.rgb-vec3(y);
        float sat=max(max(p.r,p.g),p.b)-min(min(p.r,p.g),p.b);
        float room=1.0-smoothstep(0.13,0.53,sat);
        // A warm body need not have warm fins. Local hue must agree with the
        // proposed accent. Pale bars and dark seams keep their own tone.
        float warmEvidence=smoothstep(0.002,0.108,max(p.r,p.g)-p.b);
        float coolEvidence=smoothstep(0.012,0.15,p.b-min(p.r,p.g));
        float warm=max(0.0,accent)*warmEvidence
                   *(1.0-0.55*smoothstep(0.095,0.32,broad.r-broad.b));
        float cool=max(0.0,-accent)*coolEvidence;
        vec3 hue=warm*vec3(0.050,0.020,-0.052) + cool*vec3(-0.016,0.004,0.020);
        float separation=clamp((y-0.42)*0.12,-0.026,0.026);
        vec3 shape=chroma*0.55*room*tint.w + hue*room + vec3(0.008+separation+edge*0.43);
        shape+=tint.rgb*room*(warm+cool)*smoothstep(0.02,0.16,sat);
        shape+=mini*gold*max(accent,0.0)*vec3(0.13,-0.022,0.0);
        // Keep bright, pale markings from turning cyan when the red channel is lost.
        float pale=smoothstep(0.46,0.82,y)*smoothstep(0.03,0.24,p.b-p.r);
        shape-=pale*chroma*0.86*max(accent,0.0)*(1.0-detailKeys.b);
        // Neutral foreground objects share the cast of the surrounding water.
        // Reduce that cast on the tracked subject, not across its bounding box.
        float sharedTint = smoothstep(0.04,0.30,p.b-p.r)*smoothstep(0.0,0.14,p.b-p.g);
        float restore=neutralRecovery*sharedTint*single*(1.0-detailKeys.b);
        shape=mix(shape,vec3(0.029+edge*0.35)-0.67*chroma,restore);
        float keyGain=(0.64*detailKeys.r+0.93*detailKeys.b)*(1.0-0.75*restore);
        shape+=room*chroma*min(0.94,keyGain)+vec3(0.50*edge*accentKey);
        shape=mix(shape,-0.52*chroma*pale,detailKeys.g);
        vec3 change=subject*shape;
        // Separate living pigment from pale tips, flat water and unlit cavities.
        float pigment=smoothstep(0.015,0.10,sat)*(1.0-smoothstep(0.55,0.82,sat));
        float tips=smoothstep(0.53,0.81,y)*(1.0-smoothstep(0.08,0.26,sat));
        float sceneKey=max(terrainKeys.r,terrainKeys.b);
        float surface=max((1.0-deepBlue)*(0.23+0.77*textureWeight),
                          sceneKey*(1.0-deepBlue*(0.94-0.74*textureWeight)));
        float sharedFraction=(reefCast.r+reefCast.g)/max(0.001,reefCast.b);
        float density=smoothstep(0.035,0.165,reefCast.r)*smoothstep(0.018,0.11,reefCast.g);
        float sharedBlue=density*smoothstep(0.39,0.78,sharedFraction)
                  *smoothstep(-0.02,0.105,p.g-p.r)*smoothstep(-0.10,0.04,p.b-p.g)
                  *(1.0-smoothstep(0.23,0.46,p.b-p.g));
        float life=room*pigment*(1.0-tips)*(1.0-sharedBlue);
        vec3 coralBoost=chroma*life*(0.91+1.12*terrainKeys.b)
                       +vec3(0.014,0.004,-0.011)*warmEvidence*life+vec3(edge*0.54);
        float relief=clamp((y-0.46)*0.38,-0.068,0.055)+edge*0.72;
        vec3 metal=vec3(relief*(0.88+0.64*terrainKeys.r))-chroma*0.10;
        vec3 surfaceBoost=mix(coralBoost,metal,wreck*(1.0-terrainKeys.b));
        vec3 residual=vec3(clamp(p.g-p.r,0.0,0.31),0.0,-clamp(p.b-p.g,0.0,0.19));
        residual-=dot(residual,vec3(0.2126,0.7152,0.0722));
        change+=reef*(1.0-terrainKeys.g)*(surface*surfaceBoost+1.13*sharedBlue*residual);
        // All actors are graded from the same base. Do not stack their tints on overlap.
        float coverage=clamp(mask*min(1.0,strength*4.0),0.0,1.0);
        return vec4(clamp(mix(under.rgb,p.rgb,coverage)+visible*change,0.0,1.0),p.a);
      }
      """)

  func apply(
    _ image: CIImage, _ time: Double, subject: Double? = nil,
    reef: Double? = nil, tone: String? = nil, actors: [Actor]? = nil,
    turtleLook: TurtleLook? = nil, showTurtleMask: Bool = false
  ) -> CIImage {
    let cast = actors ?? guide.actors ?? []
    var result = image
    for j in tracks.indices.reversed() {
      let actor = cast.indices.contains(j) ? cast[j] : nil
      let power = (subject ?? guide.subjectPower) * (actor?.strength ?? 1)
      let bottom = j == tracks.count - 1 ? (reef ?? guide.reefPower) : 0
      let accent = j == 0 ? (tone ?? actor?.accent ?? guide.accent) : actor?.accent
      if power > 0 || bottom > 0 {
        result = layer(
          image, time, result, j, power, bottom, accent, actor,
          turtleLook ?? guide.turtleLook, showTurtleMask)
      }
    }
    return result
  }

  private func layer(
    _ image: CIImage, _ time: Double, _ under: CIImage,
    _ track: Int, _ subject: Double, _ reef: Double,
    _ hue: String?, _ actor: Actor?, _ turtleLook: TurtleLook?, _ showTurtleMask: Bool
  ) -> CIImage {
    let samples = tracks[track]
    let rect = image.extent
    let index = samples.firstIndex { $0.at >= time } ?? samples.count - 1
    let a = samples[max(0, index - 1)]
    let b = samples[index]
    let f = b.at > a.at ? min(1, max(0, (time - a.at) / (b.at - a.at))) : 0
    func lerp(_ left: CGRect?, _ right: CGRect?) -> CGRect? {
      guard let x = left, let y = right else { return left ?? right }
      return CGRect(
        x: x.minX + (y.minX - x.minX) * f, y: x.minY + (y.minY - x.minY) * f,
        width: x.width + (y.width - x.width) * f, height: x.height + (y.height - x.height) * f)
    }
    let focus = lerp(a.rect, b.rect)
    // При коротком сбое между двумя уверенными масками продолжаем их движение.
    // Для длинного пропуска плавно ослабляем эффект, вместо замороженного силуэта.
    func neighbors(_ usable: (Sample) -> Bool) -> (Sample, Sample, Double) {
      guard guide.focus == "single", !usable(a) || !usable(b),
        let prev = samples.last(where: { $0.at <= time && usable($0) }),
        let next = samples.first(where: { $0.at >= time && usable($0) }),
        next.at - prev.at < Self.bridgeLimit
      else { return (a, b, f) }
      let distance = next.at - prev.at
      return (prev, next, distance > 0 ? (time - prev.at) / distance : 0)
    }
    let (lhs, rhs, fraction) = neighbors { $0.mask != nil }
    func fit(_ point: Sample, _ other: Sample, _ distance: Double) -> CIImage {
      guard let m = point.mask else { return Self.black.clampedToExtent().cropped(to: rect) }
      let origin = point.contour ?? point.rect
      let target = other.contour ?? origin
      let dx = ((target?.midX ?? 0) - (origin?.midX ?? 0)) * distance * rect.width
      let dy = ((origin?.midY ?? 0) - (target?.midY ?? 0)) * distance * rect.height
      return m.transformed(
        by: CGAffineTransform(
          scaleX: rect.width / m.extent.width,
          y: rect.height / m.extent.height)
      )
      .transformed(by: CGAffineTransform(translationX: dx, y: dy))
    }
    func vector(_ r: CGRect?) -> CIVector {
      guard let r else { return CIVector(x: -2, y: -2, z: -1, w: -1) }
      return CIVector(x: r.minX, y: r.minY, z: r.maxX, w: r.maxY)
    }
    let cl = image.clampedToExtent()
    let scale = max(rect.width, rect.height) / 960
    let confidence = a.certainty * (1 - f) + b.certainty * f
    let valid = (lhs.mask == nil ? 0.0 : 1 - fraction) + (rhs.mask == nil ? 0.0 : fraction)
    let accent = hue == "warm" ? 1.0 : hue == "cool" ? -1.0 : 0.0
    let small = guide.rect(actor?.box ?? guide.box).map { $0.width * $0.height < 0.15 } ?? false
    let neutral = actor?.palette == "silver" ? 0.85 : (actor?.palette == "natural" ? 0.57 : 0)
    let blank = Self.black.clampedToExtent().cropped(to: rect)
    let terrain = lerp(a.reef, b.reef)
    let certainty = a.reefCertainty * (1 - f) + b.reefCertainty * f
    let parts = guide.layers ?? []
    let animal =
      subject > 0
      ? ColorPart.mask(
        image, parts.filter { $0.owner == track + 1 }, focus, blank) : blank
    let habitat =
      reef > 0
      ? ColorPart.mask(
        image, parts.filter { $0.owner == 0 }, terrain, blank) : blank
    let hasCoral =
      reef > 0 && guide.habitat == "reef"
      && parts.contains { $0.owner == 0 && $0.part == "coral" }
    let balance = hasCoral ? ReefBalance.map(image) ?? blank : blank
    var matte: TurtleMatte.Coverage?
    if turtleLook != nil, subject > 0 {
      let (first, last, progress) = neighbors { $0.turtle != nil }
      matte = TurtleMatte.interpolate(first.turtle, last.turtle, progress, in: rect)
    }
    func subjectMask(_ point: Sample, _ other: Sample, _ distance: Double) -> CIImage {
      guard let matte else { return fit(point, other, distance) }
      return matte.subjectMask(or: fit(point, other, distance))
    }
    let args: [Any] = [
      image, cl.applyingGaussianBlur(sigma: max(0.65, scale * 0.88)).cropped(to: rect),
      cl.applyingGaussianBlur(sigma: max(1.25, scale * 2.6)).cropped(to: rect),
      subjectMask(lhs, rhs, fraction),
      subjectMask(rhs, lhs, 1 - fraction),
      vector(focus), vector(terrain), CIVector(x: rect.width, y: rect.height),
      fraction, valid, guide.focus == "single" ? 1.0 : 0.0,
      subject * confidence, reef * certainty, accent, small ? 1.0 : 0.0,
      actor?.tint ?? CIVector(x: 0, y: 0, z: 0, w: 1), under, blueCast * neutral,
      animal, habitat, guide.habitat == "wreck" ? 1.0 : 0.0, balance,
    ]
    let base = Self.kernel?.apply(extent: rect, arguments: args) ?? under
    guard let turtleLook, let matte else { return base }
    return turtleLook.apply(
      base, matte: matte, power: subject * confidence, showMask: showTurtleMask)
  }
}
