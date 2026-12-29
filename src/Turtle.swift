import CoreImage
import Vision

// Red holds Vision's full silhouette, green and blue the shell seen from
// above and from the side. Build both once per sample, so a change of
// perspective in the preview need not start another Vision pass.
struct TurtleMatte {
  private(set) var image: CIImage
  let center: CGPoint
  private let localColor: CIImage
  private var between = [(fraction: Double, image: CIImage)]()

  private static let combine = CIColorKernel(
    source: """
      kernel vec4 turtleMatte(__sample animal, __sample shell) {
        return vec4(animal.r, min(vec2(animal.r),shell.gb), 1.0);
      }
      """)

  // Closely spaced scales on the neck have more fine than broad contrast.
  // Measure that ratio on the tracking frame, at a consistent resolution.
  private static let texture = CIColorKernel(
    source: """
      kernel vec4 turtleDetail(__sample p, __sample small, __sample broad) {
        vec3 luma = vec3(0.2126,0.7152,0.0722);
        return vec4(abs(dot(p.rgb-small.rgb,luma)),abs(dot(small.rgb-broad.rgb,luma)),0.0,1.0);
      }
      """)

  private static let classify = CIColorKernel(
    source: """
      kernel vec4 shellSupport(__sample shape, __sample animal, __sample shell,
          __sample local, __sample texture) {
        // Limit refinements to the junctions between the shell and thinner limbs.
        float seam = max(0.0,animal.r-shell.r);
        float light = 255.0*dot(local.rgb,vec3(0.2126,0.7152,0.0722));
        float warm = 255.0*(local.r-local.b);
        float tip = smoothstep(3.0,32.0,-warm)*(1.0-smoothstep(149.0,183.0,light))
          *smoothstep(0.0,0.19,shell.r);
        float pale = max(smoothstep(5.0,38.0,warm),smoothstep(156.0,201.0,light));
        float overhead = max(shape.r,tip)*(1.0-smoothstep(0.08,0.21,seam)*pale);

        float grain = smoothstep(0.77,1.17,texture.r/(texture.g+0.003))*smoothstep(4.5,9.0,255.0*texture.r);
        float dark = 1.0-smoothstep(113.0,165.0,light);
        float scales = smoothstep(0.085,0.16,seam)*grain*(1.0-smoothstep(138.0,185.0,light));
        float neck = max(smoothstep(0.195,0.28,seam)*dark,scales);
        neck = max(neck,0.75*smoothstep(0.145,0.21,seam)*dark*(1.0-smoothstep(15.0,38.0,warm)));
        float rim = smoothstep(0.08,0.33,shape.r)*smoothstep(158.0,190.0,light)*smoothstep(0.11,0.28,shell.r);
        return vec4(shape.r,overhead,max(shape.r,rim)*(1.0-neck),1.0);
      }
      """)

  init?(_ mask: CIImage, area: Double, frame: CIImage) {
    guard (0.01...0.75).contains(area), let combine = Self.combine else { return nil }
    let rect = mask.extent
    let radius = sqrt(rect.width * rect.height * area / .pi)
    guard radius >= 8 else { return nil }

    // Normalize to an equivalent disk. A round opening removes the neck and
    // flippers in any orientation. Extend edges for close-ups cut by the frame.
    let scale = 24 / radius
    let w = Int((rect.width * scale).rounded())
    let h = Int((rect.height * scale).rounded())
    guard w > 0, h > 0 else { return nil }
    let down = CGAffineTransform(scaleX: CGFloat(w) / rect.width, y: CGFloat(h) / rect.height)
    let small = mask.clampedToExtent().transformed(by: down)
    let shape = small.applyingGaussianBlur(sigma: 0.65)
      .applyingFilter("CIMorphologyMinimum", parameters: [kCIInputRadiusKey: 9.5])
      .applyingFilter("CIMorphologyMaximum", parameters: [kCIInputRadiusKey: 10.5])
      .applyingGaussianBlur(sigma: 1.25)
    let input = frame.clampedToExtent()
    let unit = max(frame.extent.width, frame.extent.height) / 704
    let broad = input.applyingGaussianBlur(sigma: 5.5 * unit)
    let size = CGRect(x: 0, y: 0, width: w, height: h)
    guard
      let detail = Self.texture?.apply(
        extent: frame.extent,
        arguments: [input, input.applyingGaussianBlur(sigma: 1.4 * unit), broad]),
      let support = Self.classify?.apply(
        extent: size,
        arguments: [
          shape, small.applyingGaussianBlur(sigma: 7.2), shape.applyingGaussianBlur(sigma: 7.2),
          broad.transformed(by: down),
          detail.clampedToExtent().applyingGaussianBlur(sigma: 5 * unit).transformed(by: down),
        ])
    else { return nil }

    // Cache the actual pixels. Moving flippers can change the bounding box by
    // a third of its height in a single sample. Align by the shell instead.
    var bytes = [UInt8](repeating: 0, count: w * h * 4)
    Engine.shared.context.render(
      support, toBitmap: &bytes, rowBytes: w * 4, bounds: size, format: .RGBA8, colorSpace: nil)
    var total = 0
    var x = 0
    var y = 0
    for i in 0..<(w * h) {
      let value = Int(bytes[4 * i])
      total += value
      x += (i % w) * value
      y += (i / w) * value
    }
    // Reject a thin or fragmented silhouette rather than painting its box.
    guard Double(total) > Double(w * h) * area * 255 * 0.28 else { return nil }
    center = CGPoint(
      x: (Double(x) / Double(total) + 0.5) / Double(w),
      y: 1 - (Double(y) / Double(total) + 0.5) / Double(h))
    let shell = CIImage(
      bitmapData: Data(bytes), bytesPerRow: w * 4, size: size.size, format: .RGBA8, colorSpace: nil
    ).clampedToExtent().transformed(by: down.inverted())
    guard let packed = combine.apply(extent: rect, arguments: [mask, shell]) else { return nil }
    image = packed
    localColor = Self.cache(broad.transformed(by: down).cropped(to: size))
  }

  private func aligned(to rect: CGRect, at target: CGPoint) -> CIImage {
    let size = image.extent.size
    return image.clampedToExtent().transformed(
      by: CGAffineTransform(
        a: rect.width / size.width, b: 0, c: 0, d: rect.height / size.height,
        tx: rect.minX + (target.x - center.x) * rect.width,
        ty: rect.minY + (target.y - center.y) * rect.height))
  }
}

// Track at thumbnail resolution once. Preview, seeking and export then sample
// the same result, independently of the order in which frames are requested.
extension TurtleMatte {
  struct Coverage {
    let image: CIImage
    let weight: Double

    // Fade both corrections together if Vision loses the shell but can still
    // recognise an animal. Switching at the first missing frame creates a flash.
    func subjectMask(or fallback: @autoclosure () -> CIImage) -> CIImage {
      guard weight < 1 else { return image }
      let original = fallback()
      return blend?.apply(extent: image.extent, arguments: [original, image, weight]) ?? original
    }
  }

  // Vision vectors are in pixels from the top left. Core Image samples from below.
  private static let warp = CIKernel(
    source: """
      kernel vec4 follow(sampler mask, sampler field) {
        vec2 p = destCoord();
        vec2 delta = sample(field,samplerTransform(field,p)).rg * vec2(1.0,-1.0);
        return sample(mask,samplerTransform(mask,p+delta));
      }
      """)
  private static let blend = CIColorKernel(
    source: """
      kernel vec4 combineMasks(__sample a, __sample b, float fraction) {
        return mix(a,b,fraction);
      }
      """)

  // Inverse mapping: for each destination pixel, find its source in the mask.
  private static func project(_ mask: CIImage, from: CGImage, to: CGImage) -> CIImage? {
    autoreleasepool {
      guard from.width == to.width, from.height == to.height else { return nil }
      let request = VNGenerateOpticalFlowRequest(targetedCGImage: from)
      // Revision 1 tracks small translations accurately on these thumbnails.
      request.revision = VNGenerateOpticalFlowRequestRevision1
      request.computationAccuracy = .medium
      request.outputPixelFormat = kCVPixelFormatType_TwoComponent32Float
      guard (try? VNImageRequestHandler(cgImage: to).perform([request])) != nil,
        let buffer = request.results?.first?.pixelBuffer
      else { return nil }
      let field = CIImage(cvPixelBuffer: buffer, options: [.colorSpace: NSNull()])
      let rect = mask.extent
      return warp?.apply(
        extent: rect, roiCallback: { index, region in index == 0 ? rect : region },
        arguments: [
          mask.clampedToExtent(), field.clampedToExtent().applyingGaussianBlur(sigma: 2.4),
        ])
    }
  }

  private static let accumulate = CIColorKernel(
    source: """
      kernel vec4 temporalMask(__sample local, __sample prior, __sample ref, float weight) {
        vec3 support = mix(local.rgb,prior.rgb,weight);
        // A thin flipper may disappear from several detections. Carry skin
        // forwards only where the image still contains its warm markings.
        float warm = smoothstep(-4.0,21.0,255.0*(ref.r-ref.b))*smoothstep(0.24,0.52,ref.g);
        float skin = 1.0-smoothstep(0.03,0.45,max(prior.g,prior.b));
        support.r = mix(support.r,max(support.r,prior.r*pow(weight,0.08)),warm*skin);
        return vec4(support,1.0);
      }
      """)

  // Materialize each pass. A lazy Core Image chain would otherwise replay the
  // entire shot when seeking, and keep all of the source frames alive.
  private static func cache(_ mask: CIImage) -> CIImage {
    let size = mask.extent.size
    let stride = Int(size.width) * 4
    var bytes = [UInt8](repeating: 0, count: stride * Int(size.height))
    Engine.shared.context.render(
      mask, toBitmap: &bytes, rowBytes: stride, bounds: mask.extent, format: .RGBA8, colorSpace: nil
    )
    return CIImage(
      bitmapData: Data(bytes), bytesPerRow: stride, size: size, format: .RGBA8, colorSpace: nil)
  }

  // Track the head, shell and flippers independently. A brief hole in one
  // segmentation should not switch patches of skin to the much darker reef.
  static func stabilize(
    _ samples: inout [ZoneTrack.Sample], frames: [Double: CGImage],
    intermediate: (Double) -> (at: Double, image: CGImage)?
  ) {
    guard let blend, let accumulate, warp != nil else { return }
    let indices = samples.indices.filter { samples[$0].turtle != nil }
    var keys = [Int]()
    for i in indices {
      if Task.isCancelled { return }
      if let j = keys.last, samples[j].at == samples[i].at { continue }
      keys.append(i)
      guard let frame = frames[samples[i].at], var mask = samples[i].turtle else { continue }
      let rect = CGRect(x: 0, y: 0, width: frame.width, height: frame.height)
      let shape = mask.aligned(to: rect, at: mask.center)
      mask.image = cache(shape.applyingGaussianBlur(sigma: 1.05).cropped(to: rect))
      samples[i].turtle = mask
    }
    // Forward and backward passes keep the filter centred in time. Reset
    // across gaps or failed flow, and never depend on playback order.
    for order in [keys, keys.reversed()] {
      for (j, i) in zip(order, order.dropFirst()) {
        if Task.isCancelled { return }
        let gap = abs(samples[i].at - samples[j].at)
        guard gap < ZoneTrack.bridgeLimit, let mask = samples[i].turtle,
          let other = samples[j].turtle,
          let prior = frames[samples[j].at], let frame = frames[samples[i].at],
          let moved = project(other.image, from: prior, to: frame)
        else { continue }
        let weight = exp(-gap / 0.44)
        let rect = mask.image.extent
        let size = mask.localColor.extent.size
        let ref = mask.localColor.clampedToExtent().transformed(
          by: CGAffineTransform(scaleX: rect.width / size.width, y: rect.height / size.height))
        if let smooth = accumulate.apply(extent: rect, arguments: [mask.image, moved, ref, weight])
        {
          samples[i].turtle?.image = cache(smooth)
        }
      }
    }
    // Camera shake between two detections can reverse direction. Measure the
    // actual intermediate frames and keep only their small, registered mattes.
    for (i, j) in zip(keys, keys.dropFirst()) {
      let start = samples[i].at
      let span = samples[j].at - start
      guard span > 0, span < ZoneTrack.bridgeLimit,
        let a = samples[i].turtle, let b = samples[j].turtle,
        let first = frames[start], let last = frames[samples[j].at]
      else { continue }
      let count = Int((span * 30).rounded())
      guard count > 1 else { continue }
      var between = [(fraction: Double, image: CIImage)]()
      for k in 1..<count {
        if Task.isCancelled { return }
        autoreleasepool {
          guard let frame = intermediate(start + Double(k) * span / Double(count)) else { return }
          let f = (frame.at - start) / span
          guard f > (between.last?.fraction ?? 0) + 0.001, f < 0.999,
            let left = project(a.image, from: first, to: frame.image),
            let right = project(b.image, from: last, to: frame.image),
            let mixed = blend.apply(extent: left.extent, arguments: [left, right, f])
          else { return }
          between.append((f, cache(mixed)))
        }
      }
      samples[i].turtle?.between = between
    }
    // A generator may return the same frame for the requested cut and first anchor.
    for (i, j) in zip(indices, indices.dropFirst()) where samples[i].at == samples[j].at {
      samples[j].turtle = samples[i].turtle
    }
  }

  static func interpolate(
    _ left: TurtleMatte?, _ right: TurtleMatte?, _ fraction: Double, in rect: CGRect
  ) -> Coverage? {
    guard let a = left ?? right, let b = right ?? left, let blend else { return nil }
    let f = min(1, max(0, fraction))
    let weight = (left == nil ? 0 : 1 - f) + (right == nil ? 0 : f)
    guard weight > 0 else { return nil }
    if left != nil, right != nil, !a.between.isEmpty {
      let start = a.between.last { $0.fraction <= f } ?? (fraction: 0, image: a.image)
      let end = a.between.first { $0.fraction > f } ?? (fraction: 1, image: b.image)
      let phase = (f - start.fraction) / (end.fraction - start.fraction)
      guard
        let mixed = blend.apply(
          extent: start.image.extent, arguments: [start.image, end.image, phase])
      else { return nil }
      let transform = CGAffineTransform(
        a: rect.width / mixed.extent.width, b: 0, c: 0, d: rect.height / mixed.extent.height,
        tx: rect.minX, ty: rect.minY)
      return Coverage(
        image: mixed.clampedToExtent().transformed(by: transform).cropped(to: rect), weight: weight)
    }
    let center = CGPoint(
      x: a.center.x * (1 - f) + b.center.x * f,
      y: a.center.y * (1 - f) + b.center.y * f)
    guard
      let image = blend.apply(
        extent: rect,
        arguments: [a.aligned(to: rect, at: center), b.aligned(to: rect, at: center), f])
    else { return nil }
    return Coverage(image: image, weight: weight)
  }
}

enum TurtleLook: String, Codable, CaseIterable {
  case seabed, shell

  var title: String { self == .seabed ? "У дна" : "Панцирь" }

  func apply(
    _ image: CIImage, from left: TurtleMatte?, to right: TurtleMatte?,
    fraction: Double, power: Double, showMask: Bool = false
  ) -> CIImage {
    guard power > 0, let matte = TurtleMatte.interpolate(left, right, fraction, in: image.extent)
    else { return image }
    return apply(image, matte: matte, power: power, showMask: showMask)
  }

  func apply(
    _ image: CIImage, matte: TurtleMatte.Coverage, power: Double, showMask: Bool
  ) -> CIImage {
    guard power > 0, let kernel = Self.kernel else { return image }
    let rect = image.extent
    let base = image.clampedToExtent()
    let scale = max(rect.width, rect.height) / 1920
    func blur(_ sigma: Double) -> CIImage {
      base.applyingGaussianBlur(sigma: max(0.5, sigma * scale)).cropped(to: rect)
    }
    let amount = 1 - pow(1 - min(1, power), 3)
    let args: [Any] = [
      image, blur(0.85), blur(2.5), blur(14.8),
      matte.image, amount * matte.weight, self == .seabed ? 1.0 : 0.0, showMask ? 1.0 : 0.0,
      CIVector(x: rect.minX, y: rect.minY, z: rect.width, w: rect.height),
    ]
    return kernel.apply(extent: rect, arguments: args) ?? image
  }

  // Work in display-referred 0...255 values, matching the reference grade.
  // Y, R-B and G-(R+B)/2 keep tonal contrast independent of copper density.
  static let kernel = CIColorKernel(
    source: """
      vec3 components(vec3 p) {
        return 255.0 * vec3(dot(p,vec3(0.2126,0.7152,0.0722)),p.r-p.b,p.g-(p.r+p.b)*0.5);
      }
      vec3 displayRGB(vec3 p) {
        float l = clamp(p.x,5.0,249.0);
        vec3 c = vec3(0.5*p.y,p.z,-0.5*p.y) - 0.0702*p.y - 0.7152*p.z;
        float v = max(max(c.r,max(c.g,c.b))/(254.5-l),-min(c.r,min(c.g,c.b))/(l-0.8));
        float excess = max(0.0,v-0.83);
        float gain = (0.83+excess/(1.0+excess/0.17))/max(0.83,v);
        return vec3(l)+gain*c;
      }
      // Three independent luminance curves for reef, shell and skin.
      vec3 tones(float l) {
        vec3 t = mix(vec3(3.0),vec3(10.7,10.2,10.0),clamp(l/34.0,0.0,1.0));
        t = mix(t,vec3(27.2,23.3,22.3),clamp((l-34.0)/26.0,0.0,1.0));
        t = mix(t,vec3(40.2,36.0,36.9),clamp((l-60.0)/16.0,0.0,1.0));
        t = mix(t,vec3(53.1,49.6,56.0),clamp((l-76.0)/14.0,0.0,1.0));
        t = mix(t,vec3(68.5,66.0,82.6),clamp((l-90.0)/15.0,0.0,1.0));
        t = mix(t,vec3(83.2,78.9,107.0),clamp((l-105.0)/13.0,0.0,1.0));
        t = mix(t,vec3(99.9,95.0,131.3),clamp((l-118.0)/15.0,0.0,1.0));
        t = mix(t,vec3(127.8,132.0,168.6),clamp((l-133.0)/25.0,0.0,1.0));
        t = mix(t,vec3(149.5,166.0,199.2),clamp((l-158.0)/23.0,0.0,1.0));
        t = mix(t,vec3(171.0,212.0,224.8),clamp((l-181.0)/24.0,0.0,1.0));
        t = mix(t,vec3(196.9,238.7,239.0),clamp((l-205.0)/24.0,0.0,1.0));
        return mix(t,vec3(228.0,251.0,250.0),clamp((l-229.0)/26.0,0.0,1.0));
      }
      float limitDetail(float x, float ceiling) {
        return x*ceiling/(ceiling+abs(x));
      }
      kernel vec4 turtle(__sample p, __sample tiny, __sample small, __sample wide,
          __sample masks, float amount, float seabed,
          float showMask, vec4 frame) {
        vec2 uv = (destCoord()-frame.xy)/frame.zw;
        uv.y = 1.0-uv.y;
        vec2 offset = uv-vec2(0.51,0.49);
        float vignette = smoothstep(0.08,0.52,dot(offset,offset));
        vec3 original = components(p.rgb);
        vec3 near = components(small.rgb);
        vec3 far = components(wide.rgb);
        float l = original.x;
        float d = mix(original.y,near.y,0.47*(1.0-smoothstep(10.0,63.0,abs(original.y-near.y))));
        float t = mix(original.z,near.z,0.55);
        float z = components(tiny.rgb).x;
        float fine = limitDetail(l-z,15.0);
        float micro = limitDetail(z-near.x,18.0);
        float broad = limitDetail(near.x-far.x,28.0);
        float shade = 1.0-smoothstep(50.0,205.0,l);
        vec3 curves = tones(l);
        // Roll off the toe in the sRGB working space before the Rec.709 export.
        curves.x += mix(-6.0,1.3,smoothstep(103.0,180.0,l));
        curves.y -= (5.5+2.0*shade)*(1.0-smoothstep(189.0,236.0,l));
        curves.z -= (6.8-2.5*seabed)*(1.0-smoothstep(106.0,192.0,l));
        float white = smoothstep(163.0,231.0,l);
        float sea = smoothstep(26.0,142.0,-d);
        float coral = smoothstep(5.0,80.0,mix(near.y,far.y,0.38))*(1.0-0.65*white);
        float plant = smoothstep(-4.0,15.0,mix(near.z,t,0.31)+0.035*d);
        vec3 reef = vec3(
          curves.x+0.03*fine-0.08*micro-12.0*vignette+3.0*smoothstep(5.0,97.0,-d),
          -0.45*abs(d)-14.0*shade-7.0+coral*(63.0+54.0*(1.0-plant)+26.0*smoothstep(43.0,126.0,d))
            +15.0*smoothstep(12.0,102.0,far.y)+10.0*smoothstep(8.0,71.0,d),
          t*0.38+sea*18.0+coral*(plant-0.42)*38.0+11.0*plant+2.2);
        float warm = smoothstep(69.0,119.0,d)*(1.0-smoothstep(-6.0,14.0,t));
        reef = mix(reef,vec3(l,d*1.2,t),0.76*warm*(1.0-seabed));
        float water = smoothstep(40.0,115.0,-far.y)*(1.0-0.52*smoothstep(175.0,215.0,l));
        water *= mix(1.0-smoothstep(0.12,0.62,uv.y),0.44,seabed);
        reef = mix(reef,vec3(curves.x+11.0-7.0*vignette,-86.0-78.0*sea,17.0+23.0*sea),water);
        float sand = smoothstep(155.0,223.0,near.x)*smoothstep(14.0,88.0,-near.y);
        reef.yz = mix(reef.yz,vec2(-28.0-10.0*sea,6.0+4.0*sea),sand*vec2(0.80,0.75));
        reef.y -= (3.7*shade+6.5*sea)*(1.0-sand);
        reef.z += sea*(1.0-sand)*(4.0-2.5*seabed);

        // Lift the light skin between dark scales, keeping the eyes and markings dark.
        float cream = smoothstep(47.0,127.0,l)*(1.0-smoothstep(167.0,245.0,l));
        float ink = 1.0-smoothstep(36.0,111.0,l);
        vec3 skin = vec3(
          mix(curves.z,l,0.29)+0.18*broad+0.08*micro-15.0*white*seabed,
          d*0.44+cream*(6.0+smoothstep(0.0,54.0,d)*8.0)-17.0*ink-5.0,
          t*0.63+cream*7.0+ink*2.1+smoothstep(91.0,202.0,l)*4.2);

        // Copper midtones, ivory seams and reflected blue light.
        float ridge = smoothstep(3.0,33.0,l-far.x);
        float blue = smoothstep(6.0,78.0,-d);
        float sheen = smoothstep(107.0,200.0,l)*blue;
        float ivory = smoothstep(159.0,220.0,l+0.49*max(0.0,l-far.x)+0.15*max(0.0,-d));
        float depth = smoothstep(38.0,95.0,l);
        float amber = smoothstep(-12.0,67.0,d+4.0)*(1.0-0.16*ridge);
        float plate = (0.60+0.40*depth)*(1.0-0.78*ivory)*(1.0-0.83*sheen);
        vec3 shell = vec3(
          curves.y+0.31*broad+0.09*micro+seabed*(3.0+6.0*depth),
          plate*(54.5+17.0*amber+8.0*shade+13.0*ridge-21.0*blue+12.0*seabed)
            +d*0.72*mix(0.45,0.68,smoothstep(75.0,169.0,l))+ivory*(4.0+8.0*amber)-sheen*9.0,
          plate*(-35.5+10.0*amber-12.5*shade+10.0*ridge+7.0*seabed)+0.46*t+6.0*sheen+ivory*2.0);
        float reflection = (1.0-smoothstep(-79.0,6.0,near.y))*smoothstep(90.0,175.0,l);
        shell = mix(shell,vec3(l+8.0,d*0.42,t*0.60),reflection*0.62*(1.0-seabed));

        vec2 matte = vec2(masks.r,mix(masks.b,masks.g,seabed));
        float body = matte.r;
        float cap = matte.g;
        if (seabed < 0.5) {
          body *= 1.0-0.91*smoothstep(13.0,94.0,-near.y)*(1.0-smoothstep(0.12,0.95,matte.r));
          cap *= 1.0-0.96*smoothstep(10.0,71.0,-mix(near.y,far.y,0.51))*(1.0-smoothstep(0.13,0.99,matte.g));
          cap *= 1.0-0.80*smoothstep(7.0,75.0,-far.y)*(1.0-smoothstep(0.30,0.59,uv.y));
          cap *= 1.0-0.68*smoothstep(7.0,86.0,-near.y)*(1.0-smoothstep(100.0,186.0,near.x));
        }
        float scales = smoothstep(5.0,25.0,far.y)*(1.0-smoothstep(0.02,0.52,matte.g));
        body += body*(1.0-body)*scales;
        float edge = 1.0-0.56*(1.0-smoothstep(0.0,0.89,matte.r))*(1.0-smoothstep(1.0,25.0,far.y));
        cap *= edge;
        float hero = max(body*edge,cap);
        // A shell edge fades straight into the reef. Applying the skin curve
        // underneath it would introduce a bright ring at partial coverage.
        float skinWeight = max(0.0,hero-cap);
        if (showMask > 0.5) {
          vec3 guide = vec3(0.10)*(1.0-hero)+vec3(0.07,0.83,0.78)*skinWeight
            +vec3(1.0,0.53,0.16)*cap;
          return vec4(guide*(0.65+0.35*l/255.0),p.a);
        }
        vec3 rgb = displayRGB(reef)*(1.0-hero) + displayRGB(skin)*skinWeight + displayRGB(shell)*cap;

        // Bounded, luminance-only detail on the animal. No reef sharpening.
        float y = dot(rgb,vec3(0.2126,0.7152,0.0722));
        float textureWeight = 0.52+0.48*smoothstep(0.7,4.1,abs(l-near.x));
        float delta = limitDetail(0.77*fine+0.78*micro+0.19*broad,31.0)
          *smoothstep(0.57,0.96,hero)*textureWeight;
        delta *= smoothstep(12.0,47.0,y)*(1.0-smoothstep(211.0,245.0,y));
        float target = delta > 0.0 ? 255.0 : 0.0;
        rgb = mix(rgb,vec3(target),min(0.28,abs(delta)/(abs(target-y)+0.001)));
        return vec4(mix(p.rgb,rgb/255.0,amount),p.a);
      }
      """)
}
