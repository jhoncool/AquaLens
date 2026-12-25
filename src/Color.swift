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

// Времена принадлежат исходному asset. Одинаковый результат при перемотке и экспорте.
struct GradeKey: Equatable, Codable {
  let at, scale, warmth, water, contrast, detail, exposure: Double
  let cut: Bool
  var light: SceneLight? = nil
}

struct Grade: Equatable, Codable {
  var stamp: String? = nil
  var amount: Double = 1
  var warmth: Double = 0
  var water: Double = 0
  var contrast: Double = 0.72
  var detail: Double = 0.4
  var exposure: Double = 0
  var curve: [GradeKey]? = nil
  var light: SceneLight? = nil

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
      kernel vec4 aqua(__sample p, __sample avg, __sample wide, float amount, float warmth, float water, float contrast, float detail, float exposure, float split, float width, vec4 light, float castBlue, float poolOfLight) {
          if (destCoord().x < width*split) return p;
          float g = max(avg.g,0.07);
          float deficit = clamp(1.0-avg.r/g,0.0,1.0);
          float chroma = (avg.b-avg.g)/max(g,0.30);
          float smoothWater = 1.0-smoothstep(0.004,0.050,abs(avg.g-wide.g)+0.35*abs(p.g-wide.g));
          float waterMask = smoothstep(0.025,0.26,chroma);
          float near = 1.0-waterMask;
          float clear = smoothstep(0.68,0.99,deficit);
          float surface = smoothstep(0.32,0.94,deficit);
          float haze = contrast * (0.55+0.45*surface);
          float edge = clamp(p.g-wide.g,-0.12,0.12)*detail*0.75;
          float toe = smoothstep(0.055,0.36,p.g);
          float relief = (p.g-0.70)*0.43*haze-0.035*haze;
          float lift = max(relief,0.0) + min(relief,0.0)*toe
              + edge*(0.18+0.82*toe) + exposure*0.24*(0.30+0.70*toe);
          float y = p.g + lift;
          float redRatio = clamp(0.995 - 1.54*chroma + warmth*0.28,0.12,1.30);
          float r = mix(p.r + (p.g-avg.r)*min(1.0,deficit*1.5)*0.88, redRatio*p.g,clear);
          r = mix(p.r,r,0.25+0.75*near);
          float b = p.b + (avg.b-avg.g)*0.46*surface - (0.052+warmth*0.13)*near*g*surface;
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
          float greenCast = light.x * smoothstep(0.035,0.22,(wide.g-wide.b)/max(0.16,wide.g))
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
                            *(0.42+0.58*smoothWater);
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
            float k = sharedTint*(0.38+0.62*textured)*smoothstep(0.08,0.29,p.g);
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
            c = mix(c,lampGrade,poolOfLight);
          }
          // Limit fine contrast in fog. A small broad adjustment preserves detail.
          float reliefBroad=clamp(avg.g-wide.g,-0.028,0.028);
          c+=light.w*(0.50+0.50*toe)*vec3(0.66*reliefBroad);
          return vec4(clamp(mix(p.rgb,c,amount*(1.0-0.94*preserve)),0.0,1.0),p.a);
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
  func filter(_ source: CIImage, _ g: Grade, _ split: Double = 0) -> CIImage {
    if split >= 1 { return source }
    let rect = source.extent
    let img = hideStamp(source, g.stamp)
    if g.amount == 0 { return img }
    let scale = max(rect.width, rect.height) / 960
    let cl = img.clampedToExtent()
    let avg = cl.applyingGaussianBlur(sigma: scale * 2.4).cropped(to: rect)
    let wide = cl.applyingGaussianBlur(sigma: scale * 7).cropped(to: rect)
    return kernel!.apply(
      extent: rect,
      arguments: [
        img, avg, wide, g.amount, g.warmth, g.water, g.contrast, g.detail, g.exposure, split,
        rect.width, (g.light ?? .clear).vector, g.light?.blue ?? -1, g.light?.poolOfLight ?? 0,
      ])!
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
