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

// Времена принадлежат исходному asset. Одинаковый результат при перемотке и экспорте.
struct GradeKey: Equatable, Codable {
  let at, scale, warmth, water, contrast, detail, exposure: Double
  let cut: Bool
  var light: SceneLight? = nil
  var corals: [CoralPatch]? = nil
}

struct Grade: Equatable, Codable {
  var stamp: String? = nil
  enum ReefLook: String, Codable { case reefSoft, reefVivid }
  var reefLook: ReefLook? = nil
  var reefPower: Double? = nil
  var faunaPower: Double? = nil
  // Set by montage previews and exports. A standalone reef look stays local.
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

  func resolved(at time: Double) -> Grade {
    guard time.isFinite, amount > 0, let keys = curve, !keys.isEmpty else { return self }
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
    var g = self
    g.curve = nil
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
  private func coralMask(_ patches: [CoralPatch]?, _ rect: CGRect) -> CIImage {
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
    ctx.setBlendMode(.lighten)
    for patch in patches where patch.valid && patch.strength > 0 {
      let path = patch.outline
      ctx.setFillColor(red: patch.strength, green: 0, blue: 0, alpha: 1)
      ctx.addLines(between: stride(from: 0, to: path.count, by: 2).map {
        CGPoint(x: path[$0] * Double(w), y: (1 - path[$0 + 1]) * Double(h))
      })
      ctx.closePath()
      ctx.fillPath()
    }
    guard let image = ctx.makeImage() else { return blank }
    let fit = CGAffineTransform(scaleX: rect.width / CGFloat(w), y: rect.height / CGFloat(h))
      .concatenating(CGAffineTransform(translationX: rect.minX, y: rect.minY))
    return CIImage(cgImage: image).clampedToExtent().applyingGaussianBlur(sigma: 2.2)
      .transformed(by: fit).cropped(to: rect)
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

  func filter(_ source: CIImage, _ g: Grade, _ split: Double = 0) -> CIImage {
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
    guard let light = g.light, let blue = light.blue else { return base }
    let area = cl.applyingGaussianBlur(sigma: scale * 15).cropped(to: rect)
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
    guard let look = g.reefLook else { return restorePigment(base) }
    // The existing montage slider starts at 40%, matching the full video.
    let level = min(1, max(0, g.reefPower ?? 0.40))
    let strength = level <= 0.40 ? level / 0.40 : 1 + (level - 0.40) * 0.65
    let strengthInLight = strength * g.amount * (1 - light.poolOfLight) * (1 - light.dim)
    func finish(_ layer: CIImage) -> CIImage {
      let result = restorePigment(layer)
      return g.vividFilm == true && look == .reefVivid
        ? enrich(result, power: strengthInLight, split: split) : result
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
    let coral = coralMask(look == .reefVivid ? g.corals : nil, rect)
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
          request.sourceImage, grade.resolved(at: request.compositionTime.seconds), split)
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
