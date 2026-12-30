import AVFoundation
import AppKit
import CoreImage

// Один предел для сохранённых сцен и пакета проб при проверке черновика.
let maxReelScenes = 60

// Независимые признаки освещения, а не взаимоисключающие профили.
struct SceneLight: Equatable, Codable {
  let green, dim, spot, haze: Double
  // В старых планах нет замера синего. Их исходную обработку сохраняем.
  var blue: Double? = nil
  static let clear = SceneLight(green: 0, dim: 0, spot: 0, haze: 0)
  var valid: Bool {
    [green, dim, spot, haze, blue ?? 0].allSatisfy { (0...1).contains($0) }
  }
  // Доля локального света на тёмном фоне. Даже у яркого фонаря spot
  // часто не выше 0.3, когда рядом видны дно и освещённый объект.
  var poolOfLight: Double {
    guard blue != nil else { return 0 }
    let t = min(1, max(0, (spot - 0.08) / 0.22))
    return t * t * (3 - 2 * t)
  }
  var vector: CIVector { CIVector(x: green, y: dim, z: spot, w: haze) }
}

// Контуры заданы долями исходного кадра от левого верхнего угла.
// При выходе за край часть контура остаётся за пределами изображения.
struct CoralPatch: Equatable, Codable {
  let id: Int
  let outline: [Double]
  let strength: Double

  var valid: Bool {
    id >= 0 && (0...1).contains(strength) && (6...64).contains(outline.count)
      && outline.count.isMultiple(of: 2) && outline.allSatisfy { (-0.5...1.5).contains($0) }
  }

  static func interpolate(_ left: [Self]?, _ right: [Self]?, _ t: Double) -> [Self]? {
    let a = left ?? [], b = right ?? []
    guard !a.isEmpty || !b.isEmpty else { return nil }
    if t <= 0 { return left }
    if t >= 1 { return right }
    // Never animate a mask across unrelated colonies or an occlusion.
    var result: [Self] = []
    for l in a {
      if let r = b.first(where: { $0.id == l.id && $0.outline.count == l.outline.count }) {
        let path = zip(l.outline, r.outline).map { $0 + ($1 - $0) * t }
        result.append(Self(id: l.id, outline: path, strength: l.strength + (r.strength - l.strength) * t))
      } else {
        result.append(Self(id: l.id, outline: l.outline, strength: l.strength * (1 - t)))
      }
    }
    for r in b where !a.contains(where: { $0.id == r.id && $0.outline.count == r.outline.count }) {
      result.append(Self(id: r.id, outline: r.outline, strength: r.strength * t))
    }
    return result
  }
}

// The path belongs to one source and uses its original timeline. Gaps outside
// the verified interval never freeze an accent on unrelated scenery.
struct ColonyKey: Codable, Equatable {
  var at, x, y, w, h: Double
  // Normalized corners, in groups of four. Exclude moving foreground
  // independently of the fish colour controls and of the chosen tint.
  var exclusions: [UInt8]? = nil
  var valid: Bool {
    at >= 0 && (-0.5...1.5).contains(x) && (-0.5...1.5).contains(y)
      && w > 0 && h > 0 && w <= 2.25 && h <= 2.25
      && (exclusions?.count ?? 0) <= 64 && (exclusions?.count ?? 0).isMultiple(of: 4)
  }
}

struct ColonyContour: Codable, Equatable {
  let points: [Double]
  let light, blue, red: Double
  var atStart: Bool = false
  var atEnd: Bool = false
  var valid: Bool {
    (6...64).contains(points.count) && points.count.isMultiple(of: 2)
      && points.allSatisfy { (0...1).contains($0) }
      && (0...1).contains(light) && (-1...1).contains(blue) && (0...1).contains(red)
  }

  func outline(_ box: ColonyKey) -> [Double] {
    points.enumerated().map { i, value in
      let p = i.isMultiple(of: 2) ? box.x + (value - 0.5) * box.w : box.y + (value - 0.5) * box.h
      return max(-0.5, min(1.5, p))
    }
  }
}

struct Colony: Codable, Equatable, Identifiable {
  enum Tint: String, Codable, CaseIterable {
    case cream, coral, amber, lemon, lime, mint, blue, violet, rose
    var rgb: (Double, Double, Double) {
      switch self {
      case .cream: return (1, 0.84, 0.58)
      case .coral: return (1, 0.31, 0.12)
      case .amber: return (1, 0.59, 0.07)
      case .lemon: return (1, 0.91, 0.11)
      case .lime: return (0.56, 0.87, 0.13)
      case .mint: return (0.12, 0.88, 0.61)
      case .blue: return (0.22, 0.54, 1)
      case .violet: return (0.65, 0.32, 1)
      case .rose: return (1, 0.32, 0.62)
      }
    }
  }
  static let limit = 8
  var id = UUID()
  var tint: Tint = .cream
  var strength = 0.60
  var anchor: Double
  var path: [ColonyKey]
  var contour: ColonyContour? = nil

  var valid: Bool {
    guard contour?.valid != false, (0...1).contains(strength), (1...160).contains(path.count),
      path.allSatisfy(\.valid), path.contains(where: { $0.at == anchor })
    else { return false }
    return zip(path, path.dropFirst()).allSatisfy { $1.at > $0.at && $1.at - $0.at < 0.5 }
  }

  func position(at time: Double) -> ColonyKey? {
    guard let first = path.first, let last = path.last else { return nil }
    let lead = contour?.atStart == true ? 1.0/6 : (path.count == 1 ? 0.14 : 0)
    let tail = contour?.atEnd == true ? 1.0/6 : (path.count == 1 ? 0.14 : 0)
    guard time >= first.at - lead, time <= last.at + tail else { return nil }
    guard let i = path.firstIndex(where: { $0.at >= time }) else { return last }
    if i == 0 { return first }
    let a = path[i-1], b = path[i], t = (time - a.at) / (b.at - a.at)
    func blend(_ x: Double, _ y: Double) -> Double { x + t * (y - x) }
    return ColonyKey(at: time, x: blend(a.x,b.x), y: blend(a.y,b.y),
                     w: blend(a.w,b.w), h: blend(a.h,b.h))
  }

  func outline(at time: Double) -> [Double]? {
    guard let p = position(at: time) else { return nil }
    if let contour { return contour.outline(p) }
    // Selections saved before contour tracing only contain a moving box.
    var result: [Double] = []
    for i in 0..<24 {
      let angle = Double(i) * .pi / 12
      result += [p.x + 0.5*p.w*cos(angle), p.y + 0.5*p.h*sin(angle)]
    }
    return result
  }

  func occlusions(at time: Double) -> [(CGRect, Double)] {
    var areas: [(CGRect, Double)] = []
    for key in path where abs(key.at - time) < 0.18 {
      guard let limits = key.exclusions, limits.count.isMultiple(of: 4) else { continue }
      let t = min(1, (0.18 - abs(key.at - time)) / 0.115)
      for i in stride(from: 0, to: limits.count, by: 4) {
        let x = Double(limits[i])/255, y = Double(limits[i+1])/255
        let w = Double(limits[i+2])/255 - x, h = Double(limits[i+3])/255 - y
        guard w > 0, h > 0 else { continue }
        let box = CGRect(x: x, y: y, width: w, height: h)
        areas.append((box.insetBy(dx: -0.28*w - 0.008, dy: -0.28*h - 0.014), t*t*(3 - 2*t)))
      }
    }
    return areas
  }

  // Selecting the same canopy again edits its existing palette. Compare the
  // actual silhouettes, since boxes of separate neighbours can overlap.
  func overlaps(_ other: Colony) -> Bool {
    guard let a = path.first, let b = other.path.first, let c = path.last, let d = other.path.last,
          max(a.at, b.at) <= min(c.at, d.at) else { return false }
    let time = min(max(other.anchor, a.at), c.at)
    func shape(_ layer: Colony) -> CGPath {
      let path = CGMutablePath()
      if let coords = layer.outline(at: time) {
        path.addLines(between: stride(from: 0, to: coords.count, by: 2).map {
          CGPoint(x: coords[$0], y: coords[$0+1])
        })
        path.closeSubpath()
      }
      return path
    }
    let lhs = shape(self), rhs = shape(other)
    let r1 = lhs.boundingBox, r2 = rhs.boundingBox
    guard r1.intersects(r2) else { return false }
    let small = r1.width*r1.height < r2.width*r2.height ? r1 : r2
    var either = 0, both = 0
    for row in 0..<24 {
      for col in 0..<24 {
        let p = CGPoint(x: small.minX + (Double(col)+0.5)*small.width/24,
                        y: small.minY + (Double(row)+0.5)*small.height/24)
        let one = lhs.contains(p), two = rhs.contains(p)
        if one || two { either += 1 }
        if one && two { both += 1 }
      }
    }
    return both > max(4, either/2)
  }

  func weight(at time: Double) -> Double {
    guard let first = path.first, let last = path.last else { return 0 }
    let start = contour?.atStart == true || first.at < 0.18 ? 1 :
      (time - first.at + 0.14) / min(0.40, anchor - first.at + 0.14)
    let end = contour?.atEnd == true ? 1 :
      (last.at - time + 0.14) / min(0.40, last.at - anchor + 0.14)
    let t = max(0, min(1, start, end))
    return strength * t * t * (3 - 2 * t)
  }
}

struct WholeTuning: Codable, Equatable {
  var amount = 1.0
  var warmth = 0.0
  var contrast = 0.0
  var reef = 0.40
  var fauna = 0.85
  var mix = DetailMix()

  var valid: Bool {
    mix.valid && [amount, reef, fauna].allSatisfy { (0...1).contains($0) }
      && abs(warmth) <= 0.5 && abs(contrast) <= 0.5
  }

  func apply(to original: Grade) -> Grade {
    var grade = original
    grade.amount *= amount
    grade.warmth = min(1, max(-1, grade.warmth + warmth))
    grade.contrast = min(1, max(0, grade.contrast + contrast))
    grade.detailMix = mix
    if grade.reefLook != nil {
      grade.reefPower = reef
      grade.faunaPower = fauna
    }
    return grade
  }
}

// Nil in older plans. These controls affect only the additional detail pass.
struct DetailMix: Codable, Equatable {
  var fish = 0.80
  var distant = 0.45
  var fins = 0.65
  var spots = 0.75
  var body = 0.50
  var bars = 0.55
  var water = 0.0
  var tints: [String: Colony.Tint]? = nil

  static let off = Self(fish: 0, distant: 0, fins: 0, spots: 0, body: 0, bars: 0, water: 0)
  var valid: Bool {
    [fish, distant, fins, spots, body, bars, water].allSatisfy { (0...1).contains($0) }
      && (tints ?? [:]).keys.allSatisfy { name in DetailChannel.allCases.contains { $0.name == name } }
  }
  subscript(_ channel: DetailChannel) -> Colony.Tint? {
    get { tints?[channel.name] }
    set {
      var values = tints ?? [:]
      values[channel.name] = newValue
      tints = values.isEmpty ? nil : values
    }
  }
  func color(_ channel: DetailChannel) -> CIVector {
    guard let rgb = self[channel]?.rgb else { return CIVector(x: 0, y: 0, z: 0, w: 0) }
    return CIVector(x: rgb.0, y: rgb.1, z: rgb.2, w: 1)
  }
}

enum DetailChannel: Int, CaseIterable {
  case fish, distant, fins, spots, body, bars, water
  var name: String { String(describing: self) }

  var key: WritableKeyPath<DetailMix, Double> {
    switch self {
    case .fish: return \.fish
    case .distant: return \.distant
    case .fins: return \.fins
    case .spots: return \.spots
    case .body: return \.body
    case .bars: return \.bars
    case .water: return \.water
    }
  }
}

// A search ellipse is not the final mask. Recheck the signal on each frame.
struct DetailRegion: Codable, Equatable {
  enum Kind: String, Codable { case fish, pattern }
  let id: Int
  let kind: Kind
  var x, y, w, h, strength: Double

  static func valid(_ regions: [Self]?) -> Bool {
    guard let regions else { return true }
    return regions.count <= 16 && Set(regions.map(\.id)).count == regions.count
      && regions.allSatisfy {
        $0.id >= 0 && $0.w > 0 && $0.h > 0 && $0.w <= 1.5 && $0.h <= 1.5
          && (0...1).contains($0.x) && (0...1).contains($0.y) && (0...1).contains($0.strength)
      }
  }

  static func interpolate(_ left: [Self]?, _ right: [Self]?, _ t: Double) -> [Self]? {
    if t <= 0 || (left == nil && right == nil) { return left }
    if t >= 1 { return right }
    let a = left ?? [], b = right ?? []
    var result = a.map { l in
      var p = l
      if let r = b.first(where: { $0.id == l.id && $0.kind == l.kind }) {
        p.x += (r.x - l.x) * t
        p.y += (r.y - l.y) * t
        p.w += (r.w - l.w) * t
        p.h += (r.h - l.h) * t
        p.strength += (r.strength - l.strength) * t
      } else {
        p.strength *= 1 - t
      }
      return p
    }
    for r in b where !a.contains(where: { $0.id == r.id && $0.kind == r.kind }) {
      var p = r
      p.strength *= t
      result.append(p)
    }
    return result
  }
}

// Времена принадлежат исходному asset. Одинаковый результат при перемотке и экспорте.
struct GradeKey: Equatable, Codable {
  let at, scale, warmth, water, contrast, detail, exposure: Double
  let cut: Bool
  var light: SceneLight? = nil
  var corals: [CoralPatch]? = nil
  var accents: [DetailRegion]? = nil
}

struct Grade: Equatable, Codable {
  var stamp: String? = nil
  enum ReefLook: String, Codable { case reefSoft, reefVivid }
  var reefLook: ReefLook? = nil
  var reefPower: Double? = nil
  var faunaPower: Double? = nil
  // Same vivid reef pass for both full recordings and edited clips.
  var vividFilm: Bool? = nil
  var amount: Double = 1
  var warmth: Double = 0
  var water: Double = 0
  var contrast: Double = 0.72
  var detail: Double = 0.4
  var exposure: Double = 0
  var curve: [GradeKey]? = nil
  var light: SceneLight? = nil
  var corals: [CoralPatch]? = nil
  var accents: [DetailRegion]? = nil

  var detailMix: DetailMix? = nil
  var colonies: [Colony]? = nil
  var sampleTime: Double? = nil
  var fixedLighting: Bool? = nil

  func resolved(at time: Double) -> Grade {
    var g = self
    if colonies != nil { g.sampleTime = time }
    guard time.isFinite, amount > 0, let keys = curve, !keys.isEmpty else { return g }
    var low = 0
    var high = keys.count
    while low < high {
      let middle = (low + high) / 2
      if keys[middle].at <= time { low = middle + 1 } else { high = middle }
    }
    let a = keys[max(0, low - 1)]
    let b = keys[min(low, keys.count - 1)]
    let t = b.cut || b.at <= a.at ? 0 : min(1, max(0, (time - a.at) / (b.at - a.at)))
    func blend(_ x: Double, _ y: Double) -> Double { x + (y - x) * t }
    g.curve = nil
    if detailMix != nil || colonies != nil { g.accents = DetailRegion.interpolate(a.accents, b.accents, t) }
    if fixedLighting == true { return g }
    if reefLook == .reefVivid {
      g.corals = CoralPatch.interpolate(a.corals, b.corals, t)
    }
    if let l = a.light, let r = b.light {
      g.light = SceneLight(
        green: blend(l.green, r.green), dim: blend(l.dim, r.dim),
        spot: blend(l.spot, r.spot), haze: blend(l.haze, r.haze),
        blue: l.blue.map { blend($0, r.blue ?? $0) })
    }
    g.amount = min(1, max(0, amount * blend(a.scale, b.scale)))
    g.warmth = min(1, max(-1, warmth + blend(a.warmth, b.warmth)))
    g.water = min(1, max(-1, water + blend(a.water, b.water)))
    g.contrast = min(1, max(0, contrast + blend(a.contrast, b.contrast)))
    g.detail = min(1, max(0, detail + blend(a.detail, b.detail)))
    g.exposure = min(1, max(-1, exposure + blend(a.exposure, b.exposure)))
    return g
  }

  static let dive = Grade(amount: 0.94, warmth: 0.23, water: 0.12, contrast: 0.78, detail: 0.32)
  static let free = Grade(amount: 0.74, contrast: 0.52, detail: 0.32)
  static let snorkel = Grade(amount: 0.42, contrast: 0.34, detail: 0.20)
}

final class Engine: @unchecked Sendable {
  static let shared = Engine()
  let space = CGColorSpace(name: CGColorSpace.sRGB)!
  let context: CIContext
  private init() {
    context = CIContext(options: [.workingColorSpace: space, .cacheIntermediates: false])
  }
  func canRender(_ grade: Grade) -> Bool {
    guard kernel != nil, grade.detailMix?.valid != false else { return false }
    if let mix = grade.detailMix, mix != .off, Self.detailKernel == nil { return false }
    guard let layers = grade.colonies, !layers.isEmpty else { return true }
    return Self.colonyKernel != nil && Self.reefSupport != nil && Self.flankKernel != nil
      && layers.count <= Colony.limit && layers.allSatisfy(\.valid)
  }
  let kernel = CIColorKernel(
    source: """
      // Some action cameras sharpen a thin bright ridge into the water
      // side of a silhouette. A green overshoot also biases the estimate
      // of red. Compare both sides before inferring the missing channel.
      vec4 waterRim(vec3 pixel, vec3 a, vec3 b) {
          vec3 high = mix(a,b,step(a.g,b.g));
          float jump = abs(a.g-b.g);
          float spike = pixel.g-high.g;
          float halo = spike + 0.3*clamp(high.b-pixel.b+spike,0.0,0.10);
          float ridge = smoothstep(0.068,0.20,jump)*smoothstep(0.006,0.046,halo);
          float sameSide = (1.0-smoothstep(0.092,0.19,abs(spike)))
                         * (1.0-smoothstep(0.065,0.17,abs(pixel.b-high.b)));
          float cool = smoothstep(0.026,0.118,high.b-high.g)
                     * (1.0-smoothstep(0.065,0.19,max(pixel.r,high.r)));
          return vec4(high,0.76*ridge*sameSide*cool);
      }
      kernel vec4 aqua(__sample inputPixel, __sample avg, __sample wide,
          __sample west, __sample east, __sample north, __sample south, float amount, float warmth, float water, float contrast, float detail, float exposure, float split, float width, vec4 light, float castBlue, float poolOfLight) {
          if (destCoord().x < width*split) return inputPixel;
          vec4 xRim = waterRim(inputPixel.rgb,west.rgb,east.rgb);
          vec4 yRim = waterRim(inputPixel.rgb,north.rgb,south.rgb);
          // Blend evidence continuously at diagonal edges and never add two gains.
          vec3 reference = (xRim.rgb*xRim.w+yRim.rgb*yRim.w)/max(0.0001,xRim.w+yRim.w);
          float weight = max(xRim.w,yRim.w);
          vec4 p = vec4(mix(inputPixel.rgb,reference,weight),inputPixel.a);
          // Restrict the colour estimate to the same side of a silhouette.
          // A distant edge in the broad blur must not turn water into pale sand.
          float delta = p.g-avg.g;
          float boundary = smoothstep(0.008,0.044,abs(delta)+0.45*abs(p.b-avg.b));
          vec3 nearRGB = mix(avg.rgb,p.rgb,boundary);
          float g = max(nearRGB.g,0.07);
          float deficit = clamp(1.0-nearRGB.r/g,0.0,1.0);
          float chroma = (nearRGB.b-nearRGB.g)/max(g,0.30);
          float fine = smoothstep(0.006,0.045,abs(delta));
          float smoothWater = 1.0-fine*(1.0-0.85*boundary);
          float waterMask = smoothstep(0.025,0.26,chroma);
          float near = 1.0-waterMask;
          float clear = smoothstep(0.68,0.99,deficit);
          float surface = smoothstep(0.32,0.94,deficit);
          float haze = contrast * (0.55+0.45*surface);
          float edge = clamp(delta,-0.025,0.025)*detail*0.62;
          float toe = smoothstep(0.055,0.36,p.g);
          float relief = (p.g-0.70)*0.43*haze-0.035*haze;
          float lift = max(relief,0.0) + min(relief,0.0)*toe
              + edge*(0.18+0.82*toe) + exposure*0.24*(0.30+0.70*toe);
          float y = p.g + lift;
          float redRatio = clamp(0.995 - 1.54*chroma + warmth*0.28,0.12,1.30);
          float r = mix(p.r + (p.g-nearRGB.r)*min(1.0,deficit*1.5)*0.88, redRatio*p.g,clear);
          r = mix(p.r,r,0.25+0.75*near);
          float b = p.b + (nearRGB.b-nearRGB.g)*0.46*surface - (0.052+warmth*0.13)*near*g*surface;
          float blue = water + 0.40*surface;
          b += blue*g*(1.0-near)*0.17;
          float green = p.g - g*surface*(0.046+0.11*blue*(1.0-near));
          vec3 c = vec3(r,green,b) + vec3(lift);
          c.r = mix(c.r, y*clamp(0.86-2.55*chroma,0.02,0.72),clear*(1.0-near)*0.68);
          float highlight = smoothstep(0.77,0.97,p.g)*clear*(1.0-smoothstep(0.14,0.30,chroma));
          c = mix(c,vec3(y*1.01,y*0.97,y*0.95),0.70*highlight);
          c += vec3(0.08,-0.012,-0.08)*warmth*g*(1.0-surface);
          c = mix(c,vec3(0.91)+0.09*(1.0-exp(-max(c-vec3(0.91),vec3(0.0))*11.11)),step(vec3(0.91),c));
          float guardWater = smoothWater*smoothstep(0.065,0.25,chroma)*(1.0-smoothstep(0.64,0.88,p.g));
          c.r = mix(c.r, min(c.r,c.g*0.67),guardWater);
          // Soften electric cyan on bright textured sand without whitening open water.
          float glint = clear*(1.0-smoothWater)*smoothstep(0.58,0.81,p.g)
                         *smoothstep(0.05,0.18,chroma)*(1.0-smoothstep(0.27,0.46,chroma));
          float luma = dot(c,vec3(0.2126,0.7152,0.0722));
          c = mix(c,vec3(luma),0.43*glint);
          c = max(c,p.rgb*vec3(0.20,0.30,0.28));
          // In green water, separate a broad cast from detail on plants and coral.
          float greenCast = light.x * smoothstep(0.035,0.22,(nearRGB.g-nearRGB.b)/max(0.16,nearRGB.g))
                            * smoothstep(0.12,0.6,deficit);
          vec3 balanced = vec3(mix(p.r,p.g*0.72,deficit*0.66), p.g*0.90,
                               mix(p.b,p.g*0.88,0.62)) + vec3(0.55*lift);
          c = mix(c,balanced,greenCast*(0.58+0.38*smoothWater));
          // Do not stretch the noise floor at night, or turn a lit subject red.
          float originalY=dot(p.rgb,vec3(0.2126,0.7152,0.0722));
          float shadow=light.y*(1.0-smoothstep(0.035,0.25,originalY));
          float beam=light.z*smoothstep(0.25,0.83,originalY)
                    *(1.0-0.70*smoothstep(0.38,0.92,deficit));
          float preserve=max(shadow,beam);
          // Use the measured blue cast to estimate a conservative red component
          // when red has hit the noise floor. Keep the open water blue.
          if (castBlue >= 0.0) {
            vec3 lampGrade = c;
            float cold = smoothstep(0.085,0.255,castBlue);
            float deep = smoothstep(0.22,0.43,castBlue);
            float residual = chroma - 0.60*castBlue;
            float openSea = smoothstep(-0.035,0.22,residual)
                            *(0.80+0.20*smoothWater);
            float redScale = clamp(0.975+warmth*0.13-1.24*residual-0.51*openSea,0.16,1.12);
            float estimate = mix(p.r,p.g*redScale,smoothstep(0.20,0.88,deficit));
            float cyan = p.b-g*castBlue*(0.68-0.31*openSea);
            float mid = smoothstep(0.045,0.24,originalY)*(1.0-smoothstep(0.54,0.88,originalY));
            float tone = clamp((p.g-0.49)*0.19*contrast,-0.025,0.050)
                         + exposure*0.19 + edge*0.75 + 0.022*mid;
            vec3 recovered = vec3(estimate,p.g,cyan)+vec3(tone*toe);
            float mixBlue = cold*smoothstep(0.20,0.80,deficit)*(1.0-beam)
                            *(1.0-0.17*openSea*(1.0-deep));
            c = mix(c,recovered,mixBlue);
            // A close textured surface can share the water cast even at a modest B/G ratio.
            // Preserve open water, black silhouettes and distinctly blue markings.
            float textured = (1.0-smoothWater)*(1.0-0.70*openSea);
            float mildBlue = smoothstep(0.085,0.16,castBlue)*(1.0-smoothstep(0.23,0.40,castBlue));
            float sharedTint = mildBlue*clear*smoothstep(0.065,0.19,chroma)
                           *(1.0-smoothstep(0.27,0.51,chroma))*(1.0-preserve);
            float k = sharedTint*(0.27+0.36*textured)*smoothstep(0.08,0.29,p.g);
            vec3 mineral = vec3(p.g*(0.98+0.14*warmth),p.g,p.g*0.97)+vec3(tone*toe);
            c = mix(c,mineral,0.85*k);
            // Lift dark midtones while protecting black levels and lamps.
            float target = originalY + mid*(0.012+0.028*cold+0.015*light.z);
            float missing = clamp(target-dot(c,vec3(0.2126,0.7152,0.0722)),0.0,0.16);
            c += vec3(missing*mid*surface*(1.0-preserve)*(0.52+0.37*cold));
            // Reconstruction can add a lot of luma to pale sand under blue water.
            // Roll off only the added light, retaining texture, hue and dark subjects.
            float lit = deep * clear * smoothstep(0.34,0.64,p.g) * (1.0-preserve);
            float newY = dot(c,vec3(0.2126,0.7152,0.0722));
            float gain = max(0.0,newY-originalY);
            float excess = gain - gain/(1.0+40.0*gain);
            c *= 1.0 - lit*excess/max(0.01,newY);
            // Directional lighting is intentional. Do not fill in the blue
            // shadows around the light or undo the contrast of the beam.
            float veil = smoothstep(0.075,0.19,chroma)*clear*mildBlue*(1.0-preserve);
            c = mix(c, p.rgb, 0.14*veil);
            c = mix(c,lampGrade,poolOfLight);
          }
          // Limit fine contrast in fog. A small broad adjustment preserves detail.
          float reliefBroad=clamp(avg.g-wide.g,-0.012,0.012)*fine*(1.0-boundary);
          c+=light.w*(0.50+0.50*toe)*vec3(0.66*reliefBroad);
          return vec4(clamp(mix(inputPixel.rgb,c,amount*(1.0-0.94*preserve)),0.0,1.0),p.a);
      }
      """)
  func hideStamp(_ image: CIImage, _ mode: String?) -> CIImage {
    let rect = image.extent
    if mode == "crop" {
      // У SJCAM штамп занимает нижние 4,3 %. В Core Image ось Y направлена вверх.
      let window = CGRect(
        x: rect.minX + rect.width * 0.025, y: rect.minY + rect.height * 0.05,
        width: rect.width * 0.95, height: rect.height * 0.95)
      return image.cropped(to: window).clampedToExtent()
        .transformed(by: CGAffineTransform(translationX: -window.minX, y: -window.minY))
        .transformed(by: CGAffineTransform(scaleX: 1 / 0.95, y: 1 / 0.95))
        .transformed(by: CGAffineTransform(translationX: rect.minX, y: rect.minY)).cropped(to: rect)
    }
    guard mode == "blur" else { return image }
    let area = CGRect(
      x: rect.minX + rect.width * 0.705, y: rect.minY - rect.height * 0.012,
      width: rect.width * 0.295, height: rect.height * 0.063)
    let mask = CIImage(color: .white).cropped(to: area).composited(over: CIImage(color: .black))
      .applyingGaussianBlur(sigma: rect.height * 0.003).cropped(to: rect)
    let blurred = image.clampedToExtent().applyingGaussianBlur(sigma: rect.height * 0.013)
      .cropped(to: rect)
    return blurred.applyingFilter(
      "CIBlendWithMask",
      parameters: [kCIInputBackgroundImageKey: image, kCIInputMaskImageKey: mask])
  }

  // Sample original RGB, before red recovery. Each cell stores fractions of
  // pixels that strongly favour one pigment over the local water cast.
  private static let votes = CIColorKernel(source: """
    kernel vec4 votes(__sample p, float castBlue) {
      float red = smoothstep(0.048,0.155,p.r-max(p.g,p.b))
                 *(1.0-smoothstep(0.045,0.18,p.g-p.b));
      float lime = smoothstep(0.062,0.156,p.g-max(p.r,p.b))
                  *smoothstep(0.14,0.29,(p.g-p.b)/max(p.g,0.2));
      float blue = smoothstep(0.14,0.26,p.b-max(p.r,p.g))
                  *smoothstep(0.33,0.56,(p.b-p.g)/max(p.g,0.22)-castBlue);
      return vec4(red,lime,blue,1.0);
    }
    """)

  // Connected components on a small grid. Keep adjacent colours separate
  // but let a single outlier surrounded on three sides follow its neighbours.
  static func regionMap(_ votes: [UInt8], width: Int) -> [UInt8] {
    let count = votes.count / 4
    precondition(width > 0 && votes.count % (width * 4) == 0)
    func neighbours(_ i: Int, _ visit: (Int) -> Void) {
      if i % width > 0 { visit(i - 1) }
      if i % width < width - 1 { visit(i + 1) }
      if i >= width { visit(i - width) }
      if i + width < count { visit(i + width) }
    }
    var map = [UInt8](repeating: 0, count: votes.count)
    var labels = [Int](repeating: -1, count: count)
    for i in 0..<count {
      let start = 4 * i
      map[start + 3] = 255
      let strongest = max(votes[start], votes[start + 1], votes[start + 2])
      if strongest >= 35 {
        labels[i] = strongest == votes[start] ? 0 : (strongest == votes[start + 1] ? 1 : 2)
      }
    }
    var remaining = labels
    for i in 0..<count where labels[i] >= 0 {
      var adjacent = [0, 0, 0]
      neighbours(i) { j in
        if labels[j] >= 0 { adjacent[labels[j]] += 1 }
      }
      if let majority = adjacent.firstIndex(where: { $0 >= 3 }) { remaining[i] = majority }
    }
    for seed in 0..<count where remaining[seed] >= 0 {
      let winner = remaining[seed]
      var cells = [seed], total = [0, 0, 0], k = 0
      remaining[seed] = -1
      while k < cells.count {
        let i = cells[k]
        k += 1
        for c in 0..<3 { total[c] += Int(votes[4 * i + c]) }
        neighbours(i) { j in
          if remaining[j] == winner {
            remaining[j] = -1
            cells.append(j)
          }
        }
      }
      guard cells.count >= 4 else { continue }
      let fraction = Double(total[winner]) / Double(255 * cells.count)
      let purity = Double(total[winner]) / Double(total.reduce(0, +))
      // Require more original red than green or blue before boosting it.
      let floor = winner == 0 ? 0.48 : 0.34
      let confidence = min(1, max(0, (fraction - floor) / 0.24))
        * min(1, max(0, (purity - 0.70) / 0.22)) * min(1, Double(cells.count - 3) / 5)
      guard confidence > 0 else { continue }
      for i in cells { map[4 * i + winner] = UInt8((255 * confidence).rounded()) }
    }
    return map
  }

  private func regions(_ source: CIImage, blue: Double) -> CIImage? {
    let rect = source.extent
    let scale = 64 / max(rect.width, rect.height)
    let w = max(1, Int((rect.width * scale).rounded()))
    let h = max(1, Int((rect.height * scale).rounded()))
    let grid = CGRect(x: 0, y: 0, width: w, height: h)
    let down = CGAffineTransform(translationX: -rect.minX, y: -rect.minY)
      .concatenating(CGAffineTransform(scaleX: grid.width / rect.width, y: grid.height / rect.height))
    guard let raw = Self.votes?.apply(extent: rect, arguments: [source, blue]) else { return nil }
    let small = raw.clampedToExtent().applyingGaussianBlur(sigma: 0.45 / scale).transformed(by: down)
    var bytes = [UInt8](repeating: 0, count: w * h * 4)
    context.render(small, toBitmap: &bytes, rowBytes: w * 4, bounds: grid, format: .RGBA8, colorSpace: space)
    let result = Self.regionMap(bytes, width: w)
    return CIImage(bitmapData: Data(result), bytesPerRow: w * 4, size: grid.size,
                   format: .RGBA8, colorSpace: space)
      .clampedToExtent().applyingGaussianBlur(sigma: 0.7)
      .transformed(by: down.inverted()).cropped(to: rect)
  }

  // A tracked outline only selects the palette. The full-resolution texture
  // and visibility masks still protect fish, sand, highlights and dark water.
  private func coralMask(
    _ patches: [CoralPatch]?, _ rect: CGRect, excluding: [(CGRect, Double)] = [],
    reserved: [[Double]] = []
  ) -> CIImage {
    let blank = CIImage(color: .black).cropped(to: rect)
    guard let patches, !patches.isEmpty else { return blank }
    let scale = 480 / max(rect.width, rect.height)
    let w = max(1, Int((rect.width * scale).rounded()))
    let h = max(1, Int((rect.height * scale).rounded()))
    guard let ctx = CGContext(
      data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4, space: space,
      bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return blank }
    ctx.setFillColor(red: 0, green: 0, blue: 0, alpha: 1)
    ctx.fill(CGRect(x: 0, y: 0, width: w, height: h))
    func fill(_ path: [Double], _ strength: Double) {
      ctx.setFillColor(red: strength, green: 0, blue: 0, alpha: 1)
      ctx.addLines(between: stride(from: 0, to: path.count, by: 2).map {
        CGPoint(x: path[$0] * Double(w), y: (1 - path[$0 + 1]) * Double(h))
      })
      ctx.closePath()
      ctx.fillPath()
    }
    ctx.setBlendMode(.lighten)
    for patch in patches where patch.valid && patch.strength > 0 {
      fill(patch.outline, patch.strength)
    }
    ctx.setBlendMode(.darken)
    // Partition before feathering. If two tracked outlines meet during a pan,
    // the earlier selection keeps its branches and the later one yields.
    for path in reserved { fill(path, 0) }
    for (box, weight) in excluding {
      ctx.setFillColor(red: 1 - weight, green: 0, blue: 0, alpha: 1)
      ctx.fillEllipse(in: CGRect(x: box.minX * Double(w), y: (1-box.maxY) * Double(h),
                                 width: box.width * Double(w), height: box.height * Double(h)))
    }
    guard let image = ctx.makeImage() else { return blank }
    let fit = CGAffineTransform(scaleX: rect.width / CGFloat(w), y: rect.height / CGFloat(h))
      .concatenating(CGAffineTransform(translationX: rect.minX, y: rect.minY))
    return CIImage(cgImage: image).clampedToExtent().applyingGaussianBlur(sigma: 2.2)
      .transformed(by: fit).cropped(to: rect)
  }

  // A fish crossing a tracked reef can have enough fine texture at a gill
  // or a stripe intersection to look like coral. Test the much larger
  // silhouette independently, in the untreated source, including between
  // detections. The coarse field stays at the same scale in preview and 4K.
  private static let silhouette = CIColorKernel(source: """
    kernel vec4 silhouette(__sample left, __sample right, __sample top, __sample bottom,
                            __sample wide, __sample area) {
      vec2 d = clamp(vec2(right.g-left.g,top.g-bottom.g),-0.5,0.5);
      // At the rounded end of a muzzle there is no dominant direction.
      // Accumulate the energy of broad patches of light in the fourth channel.
      float contrast = wide.g-area.g;
      return vec4(d.x*d.x,d.y*d.y,0.5+d.x*d.y*0.5,1.0-min(0.25,8.0*contrast*contrast));
    }
    """)
  private static let protectSilhouette = CIColorKernel(source: """
    kernel vec4 protect(__sample coral, __sample shape) {
      float trace = shape.r+shape.g;
      float axis = length(vec2(shape.r-shape.g,2.0*shape.b-1.0));
      // Require both contrast and alignment. An isolated weak gradient in
      // shadow has high directional coherence but is not a silhouette.
      float guard = smoothstep(0.002,0.006,axis)
                  * smoothstep(0.32,0.58,axis/max(0.0001,trace));
      float broadLight = smoothstep(0.0020,0.0045,(1.0-shape.a)/8.0);
      return vec4(coral.r*(1.0-max(guard,broadLight)),0.0,0.0,1.0);
    }
    """)

  private func automaticCoral(_ grade: Grade, _ wide: CIImage, _ area: CIImage) -> CIImage {
    let rect = wide.extent
    let blank = CIImage(color: .black).cropped(to: rect)
    guard let patches = grade.corals, !patches.isEmpty else { return blank }
    let fish = (grade.accents ?? []).filter { $0.kind == .fish }.map { p in
      (CGRect(x: p.x-0.7*p.w, y: p.y-0.7*p.h, width: 1.4*p.w, height: 1.4*p.h), p.strength)
    }
    let coral = coralMask(patches, rect, excluding: fish)
    let scale = min(1, 960 / max(rect.width, rect.height))
    let down = CGAffineTransform(scaleX: scale, y: scale)
    let grid = rect.applying(down)
    let radius = max(grid.width, grid.height) / 160
    let low = wide.transformed(by: down).clampedToExtent()
    func shift(_ x: CGFloat, _ y: CGFloat) -> CIImage {
      low.transformed(by: CGAffineTransform(translationX: x, y: y))
    }
    guard let tensor = Self.silhouette?.apply(extent: grid, arguments: [
      shift(radius, 0), shift(-radius, 0), shift(0, radius), shift(0, -radius),
      low, area.transformed(by: down),
    ]) else { return blank }
    let shape = tensor.clampedToExtent().applyingGaussianBlur(sigma: radius * 1.6)
      .transformed(by: down.inverted()).cropped(to: rect)
    return Self.protectSilhouette?.apply(extent: rect, arguments: [coral, shape]) ?? blank
  }

  // Structure tensor of the green channel. A silhouette or a stripe has
  // one dominant direction. Branches have gradients in many directions.
  private static let reefSupport = CIColorKernel(source: """
    kernel vec4 reliefMap(__sample region, __sample avg, __sample west, __sample east,
                          __sample north, __sample south, float tracked) {
      vec2 d = vec2(east.g-west.g,north.g-south.g);
      float size = length(d);
      float near = 1.0-smoothstep(0.125,0.26,(avg.b-avg.g)/max(avg.g,0.20));
      float evidence = max(region.r,max(region.g,region.b));
      d *= max(near,evidence)*min(1.0,0.18/max(0.001,size))*(1.0-smoothstep(0.28,0.55,size));
      // Only inside a track, store the midtone red evidence in the spare
      // channel. The tensor components are bounded by 10 * 0.18 squared.
      float residual = smoothstep(0.003,0.048,avg.r-0.45*max(0.0,avg.g-0.32));
      float middle = smoothstep(0.17,0.28,avg.g)*(1.0-smoothstep(0.59,0.74,avg.g));
      return vec4(10.0*vec3(d.x*d.x,d.y*d.y,d.x*d.y),1.0-0.5*tracked*(1.0-residual*middle));
    }
    """)
  // A fin, a turtle's scales and the intersection of two stripes can all
  // pass a single texture test. Untracked branches must repeat across a
  // neighbourhood. Average the confidence, not the tensor, so intersecting
  // long edges do not look like a field of independent small branches.
  private static let coverage = CIColorKernel(source: """
    kernel vec4 coverage(__sample field) {
      float trace = field.r+field.g;
      float axis = length(vec2(field.r-field.g,2.0*field.b));
      float density = smoothstep(0.066,0.136,trace-axis)
                    *(1.0-smoothstep(0.22,0.54,axis/max(0.001,trace)));
      // Faint but consistently multidirectional relief can disappear
      // after downscaling. Require much wider agreement for that signal.
      float faint = smoothstep(0.018,0.043,trace-axis)
                  *(1.0-smoothstep(0.10,0.295,axis/max(0.001,trace)));
      return vec4(density,faint,0.0,1.0);
    }
    """)
  private static let reefKernel = CIColorKernel(source: """
    kernel vec4 reefLook(__sample base, __sample avg, __sample wide,
                         __sample field, __sample area, __sample region, __sample coral, float power,
                         float measuredPower, float vivid, float split, float width,
                         __sample detailField, __sample broad, __sample repeating) {
      if (destCoord().x < width*split) return base;
      // Twice the smaller eigenvalue measures variation across the weaker axis.
      float trace = field.r+field.g;
      float axis = length(vec2(field.r-field.g,2.0*field.b));
      float texture = smoothstep(0.021,0.097,trace-axis)
                     *(1.0-smoothstep(0.34,0.77,axis/max(0.001,trace)));
      float tintBG = mix(area.b-area.g,wide.b-wide.g,0.12);
      float close = 1.0-smoothstep(0.069,0.117,tintBG);
      float blue = avg.b-avg.g;
      float surface = 1.0-smoothstep(0.128,0.244,blue/max(avg.g,0.21));
      // Reject the dark side of a silhouette and narrow over-sharpened edges.
      float side = 1.0-smoothstep(0.05,0.17,area.g-wide.g);
      float ridge = 1.0-smoothstep(0.12,0.26,abs(avg.g-wide.g));
      float deficit = smoothstep(0.30,0.82,1.0-avg.r/max(avg.g,0.08));
      float y = dot(base.rgb,vec3(0.2126,0.7152,0.0722));
      float mid = smoothstep(0.226,0.40,y)*(1.0-smoothstep(0.59,0.86,y));
      float lit = smoothstep(0.24,0.42,0.60*wide.g+0.40*area.g);
      lit *= 1.0-smoothstep(0.69,0.81,area.g);
      float support = power*texture*close*surface*deficit*lit*side;
      float mask = support*mid*ridge;
      float relief = smoothstep(0.065,0.18,trace-axis);
      float gold = 1.0-smoothstep(-0.027,0.038,wide.b-wide.g);
      mask *= 0.62+0.38*max(relief,gold);
      float detail = clamp(wide.g-area.g,-0.095,0.095)*0.25;
      if (vivid < 0.5) {
        float warm = smoothstep(-0.01,0.09,base.r-base.b);
        vec3 pigment = clamp((base.rgb-vec3(y))*1.25,-0.12,0.12)*warm;
        float room = clamp((1.0-base.r)/max(0.001,pigment.r+0.05),0.0,1.0);
        float floorRoom = base.b/max(0.001,0.018-pigment.b);
        mask = min(1.0,mask)*min(room,floorRoom);
        return vec4(clamp(base.rgb+mask*(pigment+vec3(detail+0.010)),0.0,1.0),base.a);
      }
      // A missing red channel carries no evidence for a red pigment.
      // Keep a single family from honey in shade to lemon in direct light.
      float sun = smoothstep(0.26,0.68,area.g);
      float chroma = 0.31+0.14*gold+0.105*relief;
      mask *= 0.78+0.22*max(gold,relief);
      vec3 hue = mix(vec3(0.302,0.015,-0.698),vec3(0.205,0.058,-0.795),sun);
      float light = y+0.092+detail;
      float headroom = min((1.0-light)/hue.r,light/(-hue.b));
      vec3 target = vec3(light)+hue*min(chroma,max(0.0,headroom));
      float coverage = smoothstep(0.34,0.80,repeating.r)
                     *(0.59+0.41*smoothstep(0.85,0.985,repeating.r));
      float uniformRelief = smoothstep(0.68,0.91,repeating.g);
      coverage = max(coverage,uniformRelief);
      // When the outline is uncertain, keep some of the underlying hue.
      // Lower the saturation of inferred yellows on irregular surfaces.
      vec3 amber = vec3(y+0.052+detail)+vec3(0.383,-0.045,-0.614)*min(0.38,chroma);
      target = mix(amber,target,max(max(coral.r,uniformRelief),smoothstep(0.66,0.97,repeating.r)));
      float fallback = mask*coverage;
      // Warm coral. A single hue covers a compact group of branches,
      // retaining changes in brightness and the pale ends of the branches.
      if (coral.r>0.0) {
        vec3 tint = vec3(0.54,-0.106,-0.235);
        float depth = 0.62*(0.50+0.50*smoothstep(0.17,0.42,y))
                     *(1.0-0.75*smoothstep(0.53,0.76,y));
        float value = y+detail+0.058*smoothstep(0.14,0.37,y);
        float room = min((1.0-value)/tint.r,value/(-tint.b));
        vec3 warm = vec3(value)+tint*min(depth,max(0.0,room));
        target = mix(target,warm,coral.r);
        float branches = power*texture*side*ridge*surface*deficit*
                         smoothstep(0.169,0.37,y)*(1.0-smoothstep(0.55,0.86,y));
        // In shadow the same blue offset is a much larger fraction of green.
        // Recover raised tips inside the track from their local brightness.
        float tip = smoothstep(0.014,0.072,avg.g-wide.g+0.48*(wide.g-area.g));
        float localTrace = detailField.r+detailField.g;
        float localAxis = length(vec2(detailField.r-detailField.g,2.0*detailField.b));
        // A fish can cross a tracked colony. Require fine detail in both
        // directions at the pixel itself, also on the light side of stripes.
        float contour = smoothstep(0.032,0.096,localTrace-localAxis)
                         *(1.0-smoothstep(0.24,0.46,localAxis/max(0.001,localTrace)));
        float shade = power*deficit*ridge*tip*smoothstep(0.155,0.31,y)
                     *(1.0-smoothstep(0.43,0.62,y))*(1.0-smoothstep(0.077,0.141,blue));
        float signal = smoothstep(0.012,0.125,2.0*detailField.a-1.0);
        float raised = smoothstep(0.014,0.055,avg.g-wide.g)*smoothstep(0.016,0.064,avg.g-area.g);
        // A bright mark on a fin may pass the fine test in isolation.
        // Check that the surrounding branches also vary along both axes.
        float spread = broad.r+broad.g;
        float line = length(vec2(broad.r-broad.g,2.0*broad.b));
        float grouping = smoothstep(0.043,0.099,spread-line)
                       *(1.0-smoothstep(0.24,0.51,line/max(0.001,spread)));
        float valid = max(signal,raised);
        // Closely spaced tips are still visible when a whole colony is in shade.
        float shadowTips = smoothstep(0.045,0.094,avg.b-avg.g)
                         * (1.0-smoothstep(0.29,0.40,area.g));
        valid = max(valid,shadowTips*tip);
        fallback = mix(fallback,max(mask,max(branches,shade))*min(contour,grouping)*valid,coral.r);
      }
      mask = fallback;
      // Separate a genuine colour from the gold fallback. Fade through
      // the base on uncertain borders, never mix two pigments on an edge.
      float evidence = max(region.r,max(region.g,region.b));
      float priority = smoothstep(0.0,0.24,evidence);
      vec3 color = mix(base.rgb,target,min(1.0,mask*1.12)*(1.0-priority));
      // Keep strong measured colours, including dark crimson that the base
      // can mistake for a silhouette. Do not lower a saturated blue channel.
      vec3 red = vec3(max(base.r,avg.r)+0.035,base.g,base.b);
      vec3 lime = vec3(y+0.018,y+0.195,max(0.035,y-0.33))+detail;
      vec3 azure = vec3(base.r*0.74,base.g*0.95,max(base.b,avg.b)+0.058);
      // Feather each colour towards the base at a shared border. A red
      // and a blue region touching should not produce a violet stripe.
      float other = region.r+region.g+region.b-evidence;
      vec3 dominant = max(vec3(0.0),region.rgb-vec3(other));
      vec3 measured = (dominant.r*red+dominant.g*lime+dominant.b*azure)
                      /max(0.001,evidence-other);
      float visible = smoothstep(0.12,0.35,max(avg.r,avg.g))
                    *(1.0-smoothstep(0.61,0.86,y));
      float confirmed = measuredPower*texture*side*visible*ridge*smoothstep(0.23,0.70,evidence-other);
      // The coarse patch can be a warm fish recorded almost entirely in G.
      // Its blurred footprint must not colour the textured reef next to it.
      // Require green in the fine detail at this position as well.
      // If R is at the noise floor we cannot distinguish lime from amber.
      float green = avg.g-max(avg.r,avg.b);
      float limeSupport = smoothstep(0.086,0.176,green)
                        * smoothstep(0.19,0.34,green/max(0.20,avg.g))
                        * smoothstep(0.025,0.14,avg.r);
      confirmed *= mix(1.0,limeSupport,dominant.g/max(0.001,evidence-other));
      color = mix(color,clamp(measured,0.0,1.0),min(1.0,confirmed));
      // Neutralise the cyan fringe on pale tips without lifting the sand.
      float tips = smoothstep(0.52,0.78,y)*(1.0-smoothstep(0.94,1.0,y));
      float pale = 1.0-smoothstep(0.12,0.31,abs(base.r-base.b));
      float ivory = min(1.0,y+0.03);
      color = mix(color,vec3(ivory),0.76*vivid*min(1.0,support)*max(coral.r,coverage)*tips*pale);
      return vec4(clamp(color,0.0,1.0),base.a);
    }
    """)
  // A warm mark in blue water can record as green. Look for a local
  // departure from the water and remaining red before rotating the hue.
  // Use the original pixel for the edge, never a blurred colour matte alone.
  private static let warmScales = CIColorKernel(source: """
    kernel vec4 warmScales(__sample p, __sample left, __sample right) {
      float mid = smoothstep(0.19,0.34,p.g)*(1.0-smoothstep(0.59,0.76,p.g));
      float trace = smoothstep(0.036,0.155,p.r)*smoothstep(-0.032,0.067,p.g-p.b);
      // A dark bar between two brighter markings in blue water.
      float dark = min(left.g,right.g)-p.g;
      float light = p.g-max(left.g,right.g);
      float band = smoothstep(0.029,0.154,max(dark,light));
      float edge = smoothstep(0.065,0.238,max(abs(left.g-p.g),abs(right.g-p.g)));
      float bar = max(band,0.51*edge)*smoothstep(0.036,0.120,p.b-p.g);
      // In shade, a group of weaker scales with little blue can be as
      // informative as a single bright mark. Pack four masks into one
      // blur. The half range keeps RGB <= alpha for premultiplication.
      float core = smoothstep(0.074,0.152,p.g-p.b)*(1.0-smoothstep(0.376,0.518,p.b));
      return 0.5*vec4(mid*trace,smoothstep(0.155,0.305,p.g-p.b),bar,1.0+core);
    }
    """)
  private static let pigment = CIColorKernel(source: """
    kernel vec4 pigment(__sample base, __sample p, __sample avg, __sample wide,
                        __sample area, __sample masks, __sample above, __sample below,
                        float power, float blue, float green,
                        float split, float width) {
      if (destCoord().x < width*split) return base;
      vec4 scales = 2.0*masks-vec4(0.0,0.0,0.0,1.0);
      vec3 near = mix(avg.rgb,p.rgb,0.46);
      float hue = near.g-near.b;
      float local = area.b-area.g;
      float peak = hue+local;
      float y = dot(base.rgb,vec3(0.2126,0.7152,0.0722));
      float mid = smoothstep(0.125,0.29,y)*(1.0-smoothstep(0.65,0.84,y));
      float residual = 0.68*near.r+0.32*wide.r;
      float red = smoothstep(0.015,0.136,residual-0.45*max(0.0,near.g-0.57));
      float water = smoothstep(0.01,0.156,local);
      float rise = smoothstep(-0.014,0.17,peak);
      float inside = smoothstep(-0.093,0.034,hue)*smoothstep(-0.135,-0.014,p.g-p.b);
      float blueLight = smoothstep(0.120,0.211,blue);
      // Across an orange scale both G-B and the weak R channel improve
      // relative to water. At a colour boundary, roll the gain in gently.
      float signal = max(0.77*rise*water,red*max(rise,smoothstep(0.0,0.111,hue)));
      // The shadow side of a small body can have no red samples. Borrow
      // confidence from adjacent scales, only on its warm side of the edge.
      float band = smoothstep(0.028,0.32,scales.r)*smoothstep(-0.038,0.055,hue);
      float mixed = max(band,max(signal,smoothstep(0.013,0.175,hue)));
      float greenLight = smoothstep(0.08,0.33,green);
      float warm = greenLight*(0.030+0.12*green);
      float cluster = max(smoothstep(0.053,0.38,scales.g),smoothstep(0.018,0.14,peak));
      float strong = smoothstep(0.032,0.246,hue)*greenLight*(0.29+0.71*cluster)*
                     (1.0-smoothstep(0.37,0.77,green)*0.81);
      float separate = max(blueLight*mixed,strong);
      float intact = smoothstep(0.51,0.88,area.r/max(0.12,area.g));
      float weight = power*inside*mid*separate*(1.0-intact);
      // The thin shadow between pale branches can have the same G-B
      // as an orange flank. Check the light on both sides of the edge.
      // A strong pigment or open blue water should not trigger this gate.
      float pale = smoothstep(0.441,0.566,wide.b)*smoothstep(0.483,0.591,area.b)
                 *smoothstep(0.494,0.599,wide.g)*(1.0-smoothstep(0.114,0.22,hue))
                 *(1.0-smoothstep(0.062,0.155,local));
      weight *= 1.0-0.94*pale;
      // Preserve the measured variation along the flank. Raise missing R
      // in proportion to the remaining chroma. Do not colour a whole mask.
      float extra = max(0.0,hue-warm);
      float gain = min(0.47,0.93*extra+0.43*residual+greenLight*0.085+
                     blueLight*(0.091+0.44*max(0.0,peak)+0.039*red+0.085*band));
      float r = max(max(base.r,base.g),y)+gain;
      float shoulder = max(0.0,r-0.88);
      r = min(0.88,r)+0.12*(1.0-exp(-8.333*shoulder));
      float g = base.g-min(0.075,0.13*gain);
      float b = max(0.37*near.b,base.b-gain*(0.40-0.34*greenLight));
      vec3 result = mix(base.rgb,vec3(r,g,b),weight);
      // Reduce a weak green cast on these highlights at constant luminance.
      // Leave genuinely saturated greens and the blue side of an edge alone.
      float excessGreen = max(0.0,min(base.g-base.r,base.g-base.b));
      float glint = smoothstep(0.583,0.764,y)*smoothstep(0.012,0.072,hue)
                  *(1.0-smoothstep(0.138,0.213,excessGreen));
      // Under a green cast even the highlights on a pale surface may
      // have lost red. Avoid a green seam where the midtone mask tapers.
      float spill = greenLight*(1.0-smoothstep(0.045,0.18,near.r));
      result += vec3(0.88,-0.256,0.025)*min(0.158,excessGreen)*glint*max(spill,pale)*power;
      // A passing fin can shade a pale branch enough to defeat the
      // highlight check. Look for neighbouring scales with a stronger
      // loss of blue before adding orange on a reflective surface.
      float ratio = area.r/max(0.16,area.g);
      float sheen = smoothstep(0.24,0.354,wide.b)*smoothstep(0.062,0.159,ratio);
      float strongCore = smoothstep(0.001,0.012,scales.g)*smoothstep(-0.033,0.016,-local)
                       * (1.0-smoothstep(0.363,0.441,ratio));
      float shadedCore = smoothstep(0.012,0.03,scales.a)*(1.0-smoothstep(0.18,0.23,ratio));
      float weak = (1.0-smoothstep(0.022,0.085,local))
                 * (1.0-smoothstep(0.197,0.307,hue));
      // Allow neutralisation plus a small warm tint. Limit the extra
      // R-G by reducing this layer, preserving the underlying grade.
      float cap = max(0.0,base.g-base.r)+0.036;
      float added = (result.r-result.g)-(base.r-base.g);
      float excess = 1.0-min(1.0,cap/max(0.001,added));
      result = mix(result,base.rgb,excess*weak*sheen*(1.0-max(strongCore,shadedCore)));
      // Distinguish a reflected silver bar from a yellow back by the
      // recorded blue excess. Keep the dark bars and the blue water intact.
      float silver = smoothstep(0.21,0.39,blue)*smoothstep(0.09,0.24,local)
                   *smoothstep(0.052,0.14,-hue)
                   *smoothstep(0.035,0.17,near.g-area.g)*smoothstep(0.49,0.71,y)
                   *smoothstep(0.011,0.092,near.r)*(1.0-smoothstep(0.32,0.59,near.r));
      // At a clipped blue highlight we cannot invert the colour loss.
      // Preserve a modest warm tint with smaller B-G, especially at the
      // upper edge against blue water. Protect the silvery underside.
      float top = smoothstep(-0.014,0.022,(above.b-above.g)-(below.b-below.g));
      float bars = smoothstep(0.264,0.305,local)*smoothstep(0.012,0.078,scales.b);
      float gold = (1.0-smoothstep(0.136,0.219,-hue))*(0.125+0.875*top)*bars;
      vec3 pearl = vec3(y)+mix(vec3(-0.006,0.002,0.011),vec3(0.136,0.018,-0.368),gold);
      result = mix(result,pearl,silver*power);
      // Only preserve violet where the camera actually recorded red and
      // blue together. A red-starved blue shadow is not a violet mark.
      float violet = smoothstep(0.053,0.174,near.r-near.g)
                    *smoothstep(0.046,0.155,near.b-near.g);
      result = mix(result,max(result,vec3(p.r,result.g,p.b)),power*violet);
      return vec4(clamp(result,0.0,1.0),base.a);
    }
    """)
  // Finish the corrected colours together. A gentle S-curve separates
  // midtones, then expand chroma around luminance with a shared RGB limit.
  // Independent channel clipping would rotate the hue of fins and water.
  private static let vividFinish = CIColorKernel(source: """
    kernel vec4 vividFinish(__sample p, float power, float split, float width) {
      if (destCoord().x < width*split) return p;
      float y = dot(p.rgb,vec3(0.2126,0.7152,0.0722));
      float hi = max(p.r,max(p.g,p.b));
      float lo = min(p.r,min(p.g,p.b));
      float chroma = hi-lo;
      float mid = smoothstep(0.065,0.31,y)*(1.0-smoothstep(0.67,0.93,y));
      float tone = clamp(0.31*(y-0.40)+0.012,-0.047,0.062);
      float lift = tone*mid*smoothstep(0.0,0.13,mix(lo,1.0-hi,step(0.0,tone)));
      float gain = 0.48*smoothstep(0.015,0.090,chroma)*(1.0-smoothstep(0.21,0.64,chroma));
      float room = min((1.0-hi-lift)/max(0.001,hi-y),(lo+lift)/max(0.001,y-lo));
      vec3 boost = (p.rgb-vec3(y))*max(0.0,min(mid*gain,0.82*room));
      return vec4(clamp(p.rgb+power*(vec3(lift)+boost),0.0,1.0),p.a);
    }
    """)

  func enrich(_ image: CIImage, power: Double, split: Double = 0) -> CIImage {
    guard power > 0 else { return image }
    return Self.vividFinish?.apply(extent: image.extent, arguments: [
      image, min(1, power), split, image.extent.width,
    ]) ?? image
  }

  // Red and green carry the near and distant support of the same school.
  // Blue bounds a patterned surface. Max blending avoids double accents.
  private func detailField(_ regions: [DetailRegion]?, _ rect: CGRect) -> CIImage {
    let blank = CIImage(color: .black).cropped(to: rect)
    guard let regions, !regions.isEmpty else { return blank }
    let scale = 480 / max(rect.width, rect.height)
    let w = max(1, Int((rect.width * scale).rounded()))
    let h = max(1, Int((rect.height * scale).rounded()))
    guard let ctx = CGContext(
      data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4, space: space,
      bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return blank }
    ctx.setFillColor(red: 0, green: 0, blue: 0, alpha: 1)
    ctx.fill(CGRect(x: 0, y: 0, width: w, height: h))
    ctx.setBlendMode(.lighten)
    for p in regions {
      let near = min(1, max(0, (sqrt(p.w * p.h) - 0.034) / 0.045))
      let fish = p.kind == .fish ? p.strength : 0
      ctx.setFillColor(red: near * fish, green: (1 - near) * fish,
                       blue: p.kind == .pattern ? p.strength : 0, alpha: 1)
      let margin = p.kind == .fish ? 0.70 : 0.56
      ctx.fillEllipse(in: CGRect(
        x: (p.x - p.w * margin) * Double(w), y: (1 - p.y - p.h * margin) * Double(h),
        width: p.w * margin * 2 * Double(w), height: p.h * margin * 2 * Double(h)))
    }
    guard let image = ctx.makeImage() else { return blank }
    let fit = CGAffineTransform(scaleX: rect.width / CGFloat(w), y: rect.height / CGFloat(h))
      .concatenating(CGAffineTransform(translationX: rect.minX, y: rect.minY))
    return CIImage(cgImage: image).clampedToExtent().applyingGaussianBlur(sigma: 3)
      .transformed(by: fit).cropped(to: rect)
  }

  // Silver fish can be brighter than the coral, with almost no red left.
  // Compare high-frequency detail on the flank with the surrounding branches
  // in the source. Use 8-bit channel differences, independent of the grade.
  private static let flankKernel = CIColorKernel(source: """
    kernel vec4 flanks(__sample fine, __sample field, __sample wide, __sample area) {
      float grain = 255.0*fine.g;
      float context = 255.0*field.g;
      float relative = 1.0-smoothstep(0.58,0.85,(grain+1.0)/(context+1.0));
      float quiet = 1.0-smoothstep(7.0,12.0,grain);
      float blue = smoothstep(12.0,20.0,255.0*(wide.b-wide.g));
      float red = 255.0*wide.r;
      float dull = 1.0-smoothstep(7.0,15.0,red);
      float shadow = 1.0-smoothstep(-9.0,-3.0,red-255.0*area.r);
      float flank = max(relative,quiet)*smoothstep(8.0,11.0,context)*max(blue,max(dull,shadow));
      float silver = blue*(1.0-smoothstep(10.0,20.0,red))
                       *(1.0-smoothstep(207.0,218.0,255.0*wide.g));
      return vec4(vec3(max(flank,silver)),1.0);
    }
    """)

  // The tracked contour selects a single palette. Verify branch colour
  // in the untreated source at display resolution, including between probes.
  static let colonyKernel = CIColorKernel(source: """
    kernel vec4 selectedColony(__sample base, __sample pixel, __sample avg, __sample wide, __sample area,
                                __sample relief, __sample animals, __sample shape, __sample flanks,
                                vec4 reference, vec4 tint,
                                vec4 bounds, float split, float show) {
      vec2 pos = (destCoord()-bounds.xy)/bounds.zw;
      if (pos.x < split) return base;
      pos.y = 1.0-pos.y;
      float y = dot(base.rgb,vec3(0.2126,0.7152,0.0722));
      float trace = relief.r+relief.g;
      float axis = length(vec2(relief.r-relief.g,2.0*relief.b));
      float texture = smoothstep(0.002,0.025,trace-axis);
      float visible = smoothstep(0.08,0.25,y)*(1.0-0.65*smoothstep(0.94,1.0,y));
      float water = smoothstep(0.088,0.19,wide.b-wide.g);
      // Reject gaps and passing animals differing from the measured surface.
      // The low end is relative to the selected branches, not to the scene.
      float light = reference.x;
      float floorG = min(pixel.g,min(avg.g,wide.g+0.044));
      float floorB = min(pixel.b,min(avg.b,wide.b+0.040));
      float silver = smoothstep(0.034,0.075,avg.b-avg.g)*(1.0-smoothstep(0.01,0.06,avg.r));
      float blue = max(0.05,light+reference.y);
      float surface = smoothstep(light*(0.85+0.08*silver),light*1.01,floorG)
                    * smoothstep(blue*0.73,blue*0.88,floorB);
      float hue = avg.g-avg.b;
      float local = hue-(area.g-area.b);
      float warm = max(smoothstep(0.028,0.104,hue+reference.y),
                       smoothstep(0.031,0.106,local));
      float dark = 1.0-smoothstep(-0.112,0.032,avg.g-area.g);
      float red = smoothstep(0.012,0.10,avg.r-reference.z);
      float tracked = smoothstep(0.035,0.30,max(animals.r,animals.g));
      float flank = max(warm,max(red,dark));
      float fish = max(tracked*smoothstep(0.01,0.2,flank),
                       max(warm*max(dark,red),smoothstep(0.10,0.17,hue)));
      fish = max(fish,animals.b*smoothstep(0.04,0.12,abs(local)));
      fish = max(fish,smoothstep(0.51,0.88,flanks.g));
      float branch = mix(1.0, surface, reference.w);
      float clock = smoothstep(0.67,0.70,pos.x)*smoothstep(0.93,0.95,pos.y);
      float mask = shape.r*branch*visible*(1.0-water)*(1.0-fish)*(1.0-clock)*texture;
      if (show > 0.5) return vec4(vec3(mask),base.a);
      vec3 chroma = tint.rgb-vec3(dot(tint.rgb,vec3(0.2126,0.7152,0.0722)));
      float top = max(chroma.r,max(chroma.g,chroma.b));
      float low = -min(chroma.r,min(chroma.g,chroma.b));
      float room = min((1.0-y)/max(0.001,top),y/max(0.001,low));
      vec3 target = vec3(y)+chroma*min(0.56,0.92*room);
      return vec4(mix(base.rgb,target,mask*tint.a),base.a);
    }
    """)

  static let detailKernel = CIColorKernel(source: """
    vec3 detailColor(vec3 base, float y, vec3 automatic, vec4 selected) {
      if (selected.a < 0.5) return automatic;
      vec3 chroma = selected.rgb - vec3(dot(selected.rgb, vec3(0.2126,0.7152,0.0722)));
      float top = max(0.001,max(chroma.r,max(chroma.g,chroma.b)));
      float low = max(0.001,-min(chroma.r,min(chroma.g,chroma.b)));
      float room = min((1.0-y)/top, y/low);
      return vec3(y) + chroma*min(0.70,0.92*room) - base;
    }
    kernel vec4 colourDetails(__sample base, __sample p, __sample near, __sample wide,
                              __sample area, __sample field, vec4 powers, vec4 other,
                              vec4 nearTint, vec4 farTint, vec4 finTint, vec4 spotTint,
                              vec4 bodyTint, vec4 barTint, vec4 waterTint,
                              vec4 bounds, float split, float show) {
      vec2 pos = (destCoord()-bounds.xy)/bounds.zw;
      if (pos.x < split) return base;
      float clock = smoothstep(0.67,0.70,pos.x)*(1.0-smoothstep(0.050,0.070,pos.y));
      float y = dot(base.rgb,vec3(0.2126,0.7152,0.0722));
      float safe = (1.0-clock)*smoothstep(0.055,0.19,y)*(1.0-smoothstep(0.72,0.94,y));
      float hue = near.g-near.b;
      float local = hue-(area.g-area.b);
      float small = hue-(wide.g-wide.b);
      float edge = abs(p.g-wide.g);
      float light = smoothstep(0.18,0.45,area.r);
      float red = smoothstep(0.009,0.086,near.r);
      float pigment = max(smoothstep(-0.005,0.095,hue),smoothstep(0.025,0.14,local));
      float warm = safe*pigment*smoothstep(-0.074,0.022,hue)
                   *max(red,max(smoothstep(0.03,0.145,local),smoothstep(0.10,0.35,hue)));
      // At a fish/branch crossing the neighbourhood can be orange while
      // the source pixel is cyan or white. Do not carry the accent across.
      warm *= smoothstep(-0.024,0.052,p.g-p.b)
            * (1.0-smoothstep(0.047,0.14,max(0.0,p.g-near.g)));
      // Bright fins have a pronounced blue deficit even when R is gone.
      float fins = safe*smoothstep(0.21,0.43,hue)*smoothstep(0.30,0.50,near.g)
                   *(1.0-smoothstep(0.20,0.36,near.b));
      warm *= 1.0-fins;
      float fish = field.r*warm;
      float distant = min(1.0-field.r,field.g)*warm;
      float contrast = max(-local,-2.0*small);
      float blue = smoothstep(0.018,0.116,contrast)*smoothstep(0.008,0.074,-hue);
      float spots = field.b*safe*blue*(1.0-smoothstep(0.12,0.24,area.b-area.g));
      float body = field.b*safe*(1.0-blue)*smoothstep(-0.06,0.028,hue)
                   *(1.0-smoothstep(0.50,0.73,area.g))*(1.0-smoothstep(0.045,0.14,edge));
      float stripe = smoothstep(0.045,0.14,near.r)*smoothstep(0.83,0.985,near.b)
                     *smoothstep(0.08,0.19,near.g-wide.g+0.55*(near.g-area.g));
      float bars = safe*smoothstep(0.47,0.72,near.g)*smoothstep(0.078,0.22,near.g-area.g)
                   *smoothstep(0.048,0.14,-hue)*max(stripe,smoothstep(-0.05,0.10,area.g-area.b))
                   *(1.0-smoothstep(0.10,0.26,area.r));
      float water = safe*smoothstep(0.092,0.265,-hue)*(1.0-smoothstep(0.015,0.09,near.r))
                    *(1.0-smoothstep(0.012,0.065,abs(local)+abs(near.g-area.g)+edge))
                    *(1.0-field.b)*(1.0-bars);
      if (show >= 0.0) {
        float m = show < 0.5 ? fish : (show < 1.5 ? distant : (show < 2.5 ? fins :
          (show < 3.5 ? spots : (show < 4.5 ? body : (show < 5.5 ? bars : water)))));
        return vec4(vec3(m),base.a);
      }
      // Roll off each delta near its endpoint before limiting the vector.
      // A clipped blue channel must not disable the R/G shift inside a fin.
      float texture = clamp(p.g-wide.g,-0.08,0.08);
      float warmth = max(0.0,base.g-base.r);
      vec3 delta = fish*powers.x*detailColor(base.rgb,y,
                       vec3(0.39+warmth,-0.05,-0.17)+vec3(0.45*texture),nearTint)
                 + distant*powers.y*detailColor(base.rgb,y,
                       vec3(0.245+warmth,0.088,-0.032)+vec3(0.39*texture),farTint)
                 + fins*powers.z*detailColor(base.rgb,y,vec3(0.18+warmth,-0.22,-0.05),finTint)
                 + spots*powers.w*detailColor(base.rgb,y,vec3(-0.085,0.055,0.31),spotTint)
                 + body*other.x*detailColor(base.rgb,y,
                       vec3(0.163+warmth,0.029-0.06*light,-0.083)+vec3(0.52*texture),bodyTint)
                 + bars*other.y*detailColor(base.rgb,y,vec3(y+0.045)-base.rgb,barTint)
                 + water*other.z*detailColor(base.rgb,y,vec3(-0.064,-0.037,0.098),waterTint);
      delta *= other.w;
      vec3 room = mix(base.rgb,vec3(1.0)-base.rgb,step(vec3(0.0),delta));
      delta *= smoothstep(vec3(0.0),max(abs(delta)*1.5,vec3(0.001)),max(room,vec3(0.0)));
      vec3 ratio = abs(delta)/max(room,vec3(0.001));
      float peak = max(ratio.r,max(ratio.g,ratio.b));
      float gain = 1.0/max(1.0,peak+0.16*smoothstep(0.65,1.0,peak));
      return vec4(clamp(base.rgb+gain*delta,0.0,1.0),base.a);
    }
    """)

  func filter(
    _ source: CIImage, _ g: Grade, _ split: Double = 0, mask: DetailChannel? = nil, colonyMask: UUID? = nil
  ) -> CIImage {
    if split >= 1 { return source }
    let rect = source.extent
    let img = hideStamp(source, g.stamp)
    if g.amount == 0 { return img }
    let scale = max(rect.width, rect.height) / 960
    let cl = img.clampedToExtent()
    let avg = cl.applyingGaussianBlur(sigma: max(0.68, scale * 0.91)).cropped(to: rect)
    let wide = cl.applyingGaussianBlur(sigma: max(1.25, scale * 3)).cropped(to: rect)
    let radius = max(2, scale * 3.1)
    let sides = avg.clampedToExtent()
    func neighbor(_ x: CGFloat, _ y: CGFloat) -> CIImage {
      sides.transformed(by: CGAffineTransform(translationX: x, y: y)).cropped(to: rect)
    }
    let west = neighbor(radius, 0), east = neighbor(-radius, 0)
    let north = neighbor(0, radius), south = neighbor(0, -radius)
    let base = kernel!.apply(
      extent: rect,
      arguments: [
        img, avg, wide, west, east, north, south, g.amount, g.warmth, g.water, g.contrast,
        g.detail, g.exposure, split,
        rect.width, (g.light ?? .clear).vector, g.light?.blue ?? -1, g.light?.poolOfLight ?? 0,
      ])!
    let area = cl.applyingGaussianBlur(sigma: scale * 15).cropped(to: rect)
    func details(_ layer: CIImage) -> CIImage {
      let mix = g.detailMix ?? .off
      guard mix.valid, mix != .off || mask != nil || g.colonies != nil else { return layer }
      let field = detailField(g.accents, rect)
      var result = layer
      if mask == nil, let colonies = g.colonies, let time = g.sampleTime,
        colonies.contains(where: { $0.position(at: time) != nil }),
        let samples = Self.reefSupport?.apply(
          extent: rect, arguments: [field, avg, west, east, north, south, 0.0])
      {
        let relief = samples.clampedToExtent().applyingGaussianBlur(sigma: max(1, scale * 4.8))
          .cropped(to: rect)
        let difference = img.applyingFilter("CIDifferenceBlendMode",
          parameters: [kCIInputBackgroundImageKey: avg]).clampedToExtent()
        let nearDetail = difference.applyingGaussianBlur(sigma: scale * 2.25)
        let farDetail = difference.applyingGaussianBlur(sigma: scale * 12.75)
        // Extend protection from the smooth interior to fin and gill edges.
        guard let flanks = Self.flankKernel?.apply(extent: rect,
          arguments: [nearDetail, farDetail, wide, area])?.clampedToExtent()
            .applyingFilter("CIMorphologyMaximum", parameters: [kCIInputRadiusKey: max(1, scale * 3)])
            .applyingGaussianBlur(sigma: max(0.75, scale * 1.1)).cropped(to: rect)
        else { return result }
        var reserved = [[Double]]()
        for colony in colonies {
          guard let outline = colony.outline(at: time) else { continue }
          defer { if colony.strength > 0 { reserved.append(outline) } }
          if let colonyMask, colonyMask != colony.id { continue }
          if colonyMask == nil && colony.strength == 0 { continue }
          let color = colony.tint.rgb
          let tint = CIVector(x: color.0, y: color.1, z: color.2, w: colony.weight(at: time) * g.amount)
          let shape = coralMask([CoralPatch(id: 0, outline: outline, strength: 1)], rect,
                                excluding: colony.occlusions(at: time), reserved: reserved)
          let data = colony.contour
          let sample = CIVector(x: data?.light ?? 0.5, y: data?.blue ?? 0,
                                z: data?.red ?? 0, w: data == nil ? 0 : 1)
          result = Self.colonyKernel?.apply(extent: rect, arguments: [
            result, img, avg, wide, area, relief, field, shape, flanks, sample, tint, CIVector(cgRect: rect),
            split, colonyMask == nil ? 0.0 : 1.0,
          ]) ?? result
          if colonyMask != nil { return result }
        }
      }
      if colonyMask != nil { return CIImage(color: .black).cropped(to: rect) }
      if mix == .off && mask == nil { return result }
      return Self.detailKernel?.apply(extent: rect, arguments: [
        result, img, avg, wide, area, field,
        CIVector(x: mix.fish, y: mix.distant, z: mix.fins, w: mix.spots),
        CIVector(x: mix.body, y: mix.bars, z: mix.water, w: g.amount),
        mix.color(.fish), mix.color(.distant), mix.color(.fins), mix.color(.spots),
        mix.color(.body), mix.color(.bars), mix.color(.water),
        CIVector(cgRect: rect), split, Double(mask?.rawValue ?? -1),
      ]) ?? result
    }
    guard let light = g.light, let blue = light.blue else { return details(base) }
    func restorePigment(_ layer: CIImage) -> CIImage {
      guard let animals = g.faunaPower, animals > 0,
        let seeds = Self.warmScales?.apply(extent: rect, arguments: [avg, west, east]) else { return layer }
      let scales = seeds.clampedToExtent().applyingGaussianBlur(sigma: scale * 7).cropped(to: rect)
      let surroundings = area.clampedToExtent()
      let above = surroundings.transformed(by: CGAffineTransform(translationX: 0, y: -scale * 9))
      let below = surroundings.transformed(by: CGAffineTransform(translationX: 0, y: scale * 9))
      let power = min(1, animals) * g.amount * (1 - light.poolOfLight) * (1 - light.dim)
      return Self.pigment?.apply(extent: rect, arguments: [
        layer, img, avg, wide, area, scales, above, below, power, blue, light.green, split, rect.width,
      ]) ?? layer
    }
    guard let look = g.reefLook else { return details(restorePigment(base)) }
    // The existing montage slider starts at 40%, matching the full video.
    let level = min(1, max(0, g.reefPower ?? 0.40))
    let strength = level <= 0.40 ? level / 0.40 : 1 + (level - 0.40) * 0.65
    let strengthInLight = strength * g.amount * (1 - light.poolOfLight) * (1 - light.dim)
    func finish(_ layer: CIImage) -> CIImage {
      let result = restorePigment(layer)
      return details(g.vividFilm == true && look == .reefVivid
        ? enrich(result, power: strengthInLight, split: split) : result)
    }
    // Only infer gold under a blue cast. Recorded colours are useful even
    // in clear shallow water. Suppress them in strong green ambient light.
    let power = strengthInLight * min(1, blue / 0.13)
    let measuredPower = look == .reefVivid ? strengthInLight * (1 - light.green) : 0
    guard power > 0 || measuredPower > 0 else { return finish(base) }
    let region = (measuredPower > 0 ? regions(img, blue: blue) : nil)
      ?? CIImage(color: .black).cropped(to: rect)
    guard let samples = Self.reefSupport?.apply(
      extent: rect, arguments: [region, avg, west, east, north, south, 0.0])
    else { return finish(base) }
    let field = samples.clampedToExtent().applyingGaussianBlur(sigma: scale * 7).cropped(to: rect)
    let coral = look == .reefVivid ? automaticCoral(g, wide, area) : CIImage(color: .black).cropped(to: rect)
    let coverage: CIImage
    if look == .reefVivid, power > 0,
      let local = Self.coverage?.apply(extent: rect, arguments: [field])
    {
      coverage = local.clampedToExtent().applyingGaussianBlur(sigma: scale * 19).cropped(to: rect)
    } else {
      coverage = CIImage(color: .black).cropped(to: rect)
    }
    let peaks, broad: CIImage
    if look == .reefVivid, let c = g.corals, !c.isEmpty,
      let relief = Self.reefSupport?.apply(extent: rect, arguments: [coral, avg, west, east, north, south, 1.0])
    {
      broad = relief.clampedToExtent().applyingGaussianBlur(sigma: scale * 9).cropped(to: rect)
      peaks = relief.clampedToExtent().applyingGaussianBlur(sigma: scale * 4.2).cropped(to: rect)
    } else {
      peaks = field
      broad = field
    }
    let reef = Self.reefKernel?.apply(extent: rect, arguments: [
      base, avg, wide, field, area, region, coral, power, measuredPower,
      look == .reefVivid ? 1.0 : 0.0, split, rect.width, peaks, broad, coverage,
    ]) ?? base
    return finish(reef)
  }
  func composition(
    _ asset: AVAsset,
    local: (@Sendable (CIImage, Double) -> CIImage)? = nil,
    mask: DetailChannel? = nil,
    state: @escaping @Sendable () -> (Grade, Double)
  )
    -> AVVideoComposition
  {
    let ctx = context
    let comp = AVMutableVideoComposition(
      asset: asset,
      applyingCIFiltersWithHandler: { [self] request in
        let (grade, split) = state()
        let corrected = filter(
          request.sourceImage, grade.resolved(at: request.compositionTime.seconds), split, mask: mask)
        request.finish(
          with: local?(corrected, request.compositionTime.seconds) ?? corrected, context: ctx)
      })
    if let t = asset.tracks(withMediaType: .video).first, t.minFrameDuration.isNumeric,
      t.minFrameDuration.seconds > 0
    {
      comp.frameDuration = t.minFrameDuration
    }
    comp.colorPrimaries = AVVideoColorPrimaries_ITU_R_709_2
    comp.colorTransferFunction = AVVideoTransferFunction_ITU_R_709_2
    comp.colorYCbCrMatrix = AVVideoYCbCrMatrix_ITU_R_709_2
    return comp
  }
  func frame(_ asset: AVAsset, at second: Double, grade: Grade?, width: CGFloat = 1080) throws
    -> CGImage
  {
    let gen = AVAssetImageGenerator(asset: asset)
    gen.appliesPreferredTrackTransform = true
    gen.maximumSize = CGSize(width: width, height: width)
    gen.requestedTimeToleranceBefore = .zero
    gen.requestedTimeToleranceAfter = .zero
    let image = try gen.copyCGImage(
      at: CMTime(seconds: second, preferredTimescale: 600), actualTime: nil)
    guard let grade else { return image }
    let ci = CIImage(cgImage: image)
    return context.createCGImage(
      filter(ci, grade.resolved(at: second)), from: ci.extent, format: .RGBA8, colorSpace: space)!
  }
}
