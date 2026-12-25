import AVFoundation
import AppKit
import CoreImage

struct Grade: Equatable, Codable {
  var stamp: String? = nil
  var amount: Double = 1
  var warmth: Double = 0
  var water: Double = 0
  var contrast: Double = 0.72
  var detail: Double = 0.4
  var exposure: Double = 0
  static let dive = Grade(amount: 0.94, warmth: 0.23, water: 0.12, contrast: 0.78, detail: 0.32)
  static let free = Grade(amount: 0.74, contrast: 0.52, detail: 0.32)
  static let snorkel = Grade(amount: 0.42, contrast: 0.34, detail: 0.20)
}

final class Engine: @unchecked Sendable {
  static let shared = Engine()
  let space = CGColorSpace(name: CGColorSpace.sRGB)!
  lazy var context = CIContext(options: [.workingColorSpace: space, .cacheIntermediates: false])
  let kernel = CIColorKernel(
    source: """
      kernel vec4 aqua(__sample p, __sample avg, __sample wide, float amount, float warmth, float water, float contrast, float detail, float exposure, float split, float width) {
          if (destCoord().x < width*split) return p;
          float g = max(avg.g,0.07);
          float deficit = clamp(1.0-avg.r/g,0.0,1.0);
          float chroma = (avg.b-avg.g)/max(g,0.30);
          float near = 1.0-smoothstep(0.015,0.265,chroma);
          float clear = smoothstep(0.68,0.99,deficit);
          float surface = smoothstep(0.32,0.94,deficit);
          float haze = contrast * (0.55+0.45*surface);
          float edge = clamp(p.g-wide.g,-0.12,0.12)*detail*0.75;
          float lift = (p.g-0.70)*0.43*haze-0.035*haze + edge + exposure*0.24;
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
          return vec4(clamp(mix(p.rgb,c,amount),0.0,1.0),p.a);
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
        rect.width,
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
        let corrected = filter(request.sourceImage, grade, split)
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
      filter(ci, grade), from: ci.extent, format: .RGBA8, colorSpace: space)!
  }
}
