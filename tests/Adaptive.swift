import CoreImage
import Foundation

// Проверка расчёта по исходному времени и компиляции фильтров на Mac.
@main struct AdaptiveTests {
  static func checkTurtle() {
    let rect = CGRect(x: 0, y: 0, width: 160, height: 120)
    let base = CIImage(color: CIColor(red: 0.50, green: 0.50, blue: 0.50)).cropped(to: rect)
    let black = CIImage(color: .black).cropped(to: rect)
    func matte(_ x: Int, _ y: Int) -> TurtleMatte {
      let shell = CIImage(color: .white).cropped(to: CGRect(x: x, y: y, width: 56, height: 42))
      let neck = CIImage(color: .white).cropped(
        to: CGRect(x: x + 56, y: y + 17, width: 32, height: 8))
      let silhouette = neck.composited(over: shell.composited(over: black))
      return TurtleMatte(silhouette, area: 0.136, frame: base)!
    }
    func pixel(_ image: CIImage, _ x: Int, _ y: Int) -> [Int] {
      var rgba = [UInt8](repeating: 0, count: 4)
      Engine.shared.context.render(
        image, toBitmap: &rgba, rowBytes: 4, bounds: CGRect(x: x, y: y, width: 1, height: 1),
        format: .RGBA8, colorSpace: Engine.shared.space)
      return rgba.map(Int.init)
    }
    let a = matte(14, 14)
    let b = matte(58, 66)
    precondition(abs(a.center.x * 160 - 42) < 3 && abs(a.center.y * 120 - 35) < 3)
    precondition(TurtleMatte(black, area: 0.136, frame: base) == nil)
    precondition(TurtleMatte(black, area: 0, frame: base) == nil)
    for look in TurtleLook.allCases {
      let output = look.apply(base, from: a, to: b, fraction: 0.5, power: 1)
      let copper = pixel(output, 64, 61)
      let skin = pixel(output, 107, 61)
      let reef = pixel(output, 14, 100)
      precondition(copper[0] - copper[2] > 45 && copper[0] - copper[1] > 40)
      precondition(abs(skin[0] - skin[2]) < 16 && skin[1] > reef[1])
      precondition(reef[2] > reef[0] && reef[1] < 115)
      let overlay = look.apply(base, from: a, to: b, fraction: 0.5, power: 1, showMask: true)
      let shellMask = pixel(overlay, 64, 61)
      let skinMask = pixel(overlay, 107, 61)
      precondition(shellMask[0] > shellMask[1] && shellMask[1] > shellMask[2])
      precondition(skinMask[1] - skinMask[0] > 100 && skinMask[2] - skinMask[0] > 100)
      precondition(pixel(overlay, 14, 100)[1] < 32)
      precondition(
        pixel(look.apply(base, from: a, to: b, fraction: 0.5, power: 1), 64, 61) == copper)
      let vacated = pixel(output, 42, 35)
      precondition(vacated[2] > vacated[0] && vacated[1] < 115, "Остался двойной контур")
      precondition(look.apply(base, from: a, to: b, fraction: 0.5, power: 0) === base)
      precondition(look.apply(base, from: nil, to: nil, fraction: 0.5, power: 1) === base)
      precondition(look.apply(base, from: a, to: nil, fraction: 1, power: 1) === base)
      let fading = look.apply(base, from: a, to: nil, fraction: 0.5, power: 1)
      let faded = pixel(fading, 42, 35)
      precondition(abs(2 * (faded[0] - faded[2]) - (copper[0] - copper[2])) <= 3)

      // A shell boundary in a flat field cannot be brighter than both sides.
      let water = pixel(
        look.apply(
          base, matte: .init(image: black, weight: 1),
          power: 1, showMask: false), 64, 61)
      for i in 1...9 {
        let a = CGFloat(i) / 10
        let edge = CIImage(color: CIColor(red: a, green: a, blue: a)).cropped(to: rect)
        let cover = TurtleMatte.Coverage(image: edge, weight: 1)
        let color = pixel(look.apply(base, matte: cover, power: 1, showMask: false), 64, 61)
        for k in 0..<3 {
          precondition(
            color[k] >= min(copper[k], water[k]) - 2 && color[k] <= max(copper[k], water[k]) + 2,
            "Светлый ореол между панцирем и рифом")
        }
      }
    }

    // Identical endpoints, with camera motion halfway through. A translation
    // of the two centres alone would leave the edge at the old coordinates.
    let engine = Engine.shared
    var bytes = [UInt8](repeating: 255, count: 160 * 120 * 4)
    var noise: UInt32 = 13579
    for i in 0..<(160 * 120) {
      noise = noise &* 1_664_525 &+ 1_013_904_223
      let grey = UInt8(noise >> 24)
      for c in 0..<3 { bytes[4 * i + c] = grey }
    }
    let texture = CIImage(
      bitmapData: Data(bytes), bytesPerRow: 640, size: rect.size, format: .RGBA8, colorSpace: nil)
    func guide(_ x: Int, _ y: Int) -> CGImage {
      let shifted = texture.clampedToExtent().applyingGaussianBlur(sigma: 0.8).transformed(
        by: CGAffineTransform(translationX: CGFloat(x), y: CGFloat(y)))
      return engine.context.createCGImage(shifted, from: rect)!
    }
    func sample(_ time: Double, _ mask: TurtleMatte?) -> ZoneTrack.Sample {
      ZoneTrack.Sample(
        at: time, rect: nil, reef: nil, mask: nil, contour: nil, certainty: 1,
        reefCertainty: 0, turtle: mask)
    }
    let key = matte(30, 33)
    let frame = guide(0, 0)
    let shifted = guide(9, 7)
    var samples = [sample(0, key), sample(0, key), sample(0.2, key), sample(1.2, b)]
    TurtleMatte.stabilize(&samples, frames: [0: frame, 0.2: frame, 1.2: frame]) { t in
      precondition(t > 0 && t < 0.2, "Нельзя переносить маску через длинный пропуск")
      return abs(t - 0.1) < 0.0001 ? (t, shifted) : nil
    }
    func coverage(_ index: Int, _ f: Double) -> CIImage {
      TurtleMatte.interpolate(samples[index].turtle, samples[2].turtle, f, in: rect)!.image
    }
    for i in [0, 1] {
      let middle = coverage(i, 0.5)
      precondition(pixel(middle, 34, 48)[0] < 70 && pixel(middle, 90, 69)[0] > 180)
      precondition(pixel(middle, 54, 35)[0] < 70 && pixel(middle, 58, 79)[0] > 180)
      precondition(pixel(coverage(i, 0), 34, 48)[0] > 180)
      precondition(pixel(coverage(i, 0.5), 34, 48) == pixel(middle, 34, 48))
    }
    // A missed thin limb should not flash dark for a single observation.
    let core = CIImage(color: .white).cropped(to: CGRect(x: 30, y: 33, width: 56, height: 42))
    let miss = TurtleMatte(core.composited(over: black), area: 0.123, frame: base)!
    var lost = [sample(0, key), sample(0.2, miss), sample(0.4, key)]
    TurtleMatte.stabilize(&lost, frames: [0: frame, 0.2: frame, 0.4: frame]) { _ in nil }
    let kept = TurtleMatte.interpolate(lost[1].turtle, nil, 0, in: rect)!
    precondition(pixel(kept.image, 103, 54)[0] > 128)
    let fading = TurtleMatte.interpolate(key, nil, 0.5, in: rect)!
    precondition(abs(pixel(fading.subjectMask(or: black), 52, 54)[0] - 128) < 3)
  }

  static func main() throws {
    checkTurtle()
    func key(_ at: Double, _ scale: Double, _ delta: Double, cut: Bool = false) -> GradeKey {
      GradeKey(
        at: at, scale: scale, warmth: delta, water: -delta, contrast: 0.03,
        detail: 0, exposure: delta, cut: cut)
    }
    var grade = Grade(
      amount: 0.7,
      curve: [
        key(12, 0.5, -0.2), key(14, 1.5, 0.2), key(18, 0.1, -0.4, cut: true),
      ])
    let difficult = SceneLight(green: 1, dim: 1, spot: 1, haze: 0.2)
    grade.curve?[0].light = .clear
    grade.curve?[1].light = difficult
    grade.curve?[2].light = .clear
    let data = try JSONEncoder().encode(grade)
    let copy = try JSONDecoder().decode(Grade.self, from: data)
    precondition(copy == grade)
    let middle = copy.resolved(at: 13)
    precondition(middle.amount == 0.7 && middle.warmth == 0 && middle.curve == nil)
    precondition(copy.resolved(at: 1).amount == 0.35)
    precondition(copy.resolved(at: 17.999).amount == 1)
    precondition(copy.resolved(at: 18).exposure == -0.4)
    precondition(copy.resolved(at: 31) == copy.resolved(at: 18))
    let path = [0.25, 0.1, 0.5, 0.1, 0.5, 0.9, 0.25, 0.9]
    let patch = CoralPatch(id: 2, outline: path, strength: 1)
    let moved = CoralPatch(id: 2, outline: path.map { $0 + 0.25 }, strength: 0.5)
    let nextPatch = CoralPatch(id: 3, outline: path, strength: 1)
    var tracked = copy
    tracked.reefLook = .reefVivid
    tracked.curve?[0].corals = [patch]
    tracked.curve?[1].corals = [moved]
    tracked.curve?[2].corals = [nextPatch]
    let midway = tracked.resolved(at: 13).corals!
    precondition(midway.count == 1 && midway[0].strength == 0.75 && midway[0].outline[0] == 0.375)
    precondition(tracked.resolved(at: 17.99).corals == [moved])
    precondition(tracked.resolved(at: 18).corals == [nextPatch])
    let fade = CoralPatch.interpolate([moved], [nextPatch], 0.5)!
    precondition(fade.map(\.outline) == [moved.outline, nextPatch.outline])
    precondition(fade.map(\.strength) == [0.25, 0.5])
    precondition(CoralPatch.interpolate([patch], nil, 0.75)?.first?.strength == 0.25)
    precondition(CoralPatch.interpolate(nil, [patch], 0.25)?.first?.strength == 0.25)
    precondition(middle.light == SceneLight(green: 0.5, dim: 0.5, spot: 0.5, haze: 0.1))
    precondition(copy.resolved(at: 17.999).light == difficult)
    precondition(copy.resolved(at: 18).light == .clear)
    grade.curve?[0].light?.blue = 0.2
    grade.curve?[1].light?.blue = 0.8
    precondition(abs((grade.resolved(at: 13).light?.blue ?? 0) - 0.5) < 1e-6)
    let legacy = try JSONDecoder().decode(
      SceneLight.self, from: Data(#"{"green":0,"dim":0,"spot":0,"haze":0}"#.utf8))
    precondition(legacy.blue == nil && legacy.valid)
    precondition(!SceneLight(green: 0, dim: 0, spot: 0, haze: 0, blue: 1.25).valid)
    grade.amount = 0
    precondition(grade.resolved(at: 13).amount == 0)
    precondition(Grade.dive.resolved(at: 0) == Grade.dive)
    let engine = Engine.shared
    precondition(engine.kernel != nil && ZoneTrack.kernel != nil, "Не удалось собрать фильтры")
    let side = 64
    let input = Data(Array(repeating: [UInt8(10), 40, 43, 255], count: side * side).flatMap { $0 })
    let frame = CIImage(
      bitmapData: input, bytesPerRow: 4 * side, size: CGSize(width: side, height: side),
      format: .RGBA8, colorSpace: engine.space)
    func pixel(_ ci: CIImage) -> [UInt8] {
      var rgba = [UInt8](repeating: 0, count: 4)
      engine.context.render(
        ci, toBitmap: &rgba, rowBytes: 4,
        bounds: CGRect(x: 32, y: 32, width: 1, height: 1),
        format: .RGBA8, colorSpace: engine.space)
      return rgba
    }
    precondition(pixel(engine.filter(frame, grade)) == [10, 40, 43, 255])
    let dark = pixel(engine.filter(frame, .dive))
    precondition(dark[1] > 8 && dark[2] > 8, "Потеря деталей в тенях")
    func changed(_ a: [UInt8], _ b: [UInt8]) -> Int {
      zip(a, b).reduce(0) { $0 + abs(Int($1.0) - Int($1.1)) }
    }
    var night = Grade.dive
    night.light = SceneLight(green: 0, dim: 1, spot: 1, haze: 0)
    let actual = pixel(frame)
    precondition(changed(actual, pixel(engine.filter(frame, night))) < changed(actual, dark))
    let lamp = CIImage(color: CIColor(red: 0.83, green: 0.92, blue: 0.82)).cropped(to: frame.extent)
    precondition(
      changed(pixel(lamp), pixel(engine.filter(lamp, night)))
        < changed(pixel(lamp), pixel(engine.filter(lamp, .dive))))
    let green = CIImage(color: CIColor(red: 0.11, green: 0.58, blue: 0.36)).cropped(
      to: frame.extent)
    var water = Grade.dive
    water.light = SceneLight(green: 1, dim: 0, spot: 0, haze: 0)
    precondition(
      changed(pixel(engine.filter(green, water)), pixel(engine.filter(green, .dive))) > 1)
    let blueData = Data(Array(repeating: [UInt8(2), 128, 198, 255], count: side * side).flatMap { $0 })
    let deepWater = CIImage(
      bitmapData: blueData, bytesPerRow: 4 * side, size: CGSize(width: side, height: side),
      format: .RGBA8, colorSpace: engine.space)
    let before = pixel(deepWater)
    let old = pixel(engine.filter(deepWater, .dive))
    var recovery = Grade.dive
    recovery.light = SceneLight(green: 0, dim: 0, spot: 0, haze: 0, blue: 0.55)
    let after = pixel(engine.filter(deepWater, recovery))
    func brightness(_ p: [UInt8]) -> Int {
      Int(p[0]) * 21 + Int(p[1]) * 72 + Int(p[2]) * 7
    }
    precondition(brightness(after) > brightness(old) && brightness(after) >= brightness(before))
    precondition(after[2] > after[1] && after[1] > after[0] && after[0] > old[0])
    precondition(after[2] - after[1] < before[2] - before[1])
    precondition(pixel(engine.filter(deepWater, recovery, 1)) == before)
    // A blue, already bright surface should keep its texture without drawing
    // attention away from a darker animal. Test the actual rendered pixels.
    func bluePixel(_ g: UInt8, _ b: UInt8) -> CIImage {
      let pixels = Data(Array(repeating: [UInt8(2), g, b, 255], count: side * side).flatMap { $0 })
      return CIImage(
        bitmapData: pixels, bytesPerRow: 4 * side, size: CGSize(width: side, height: side),
        format: .RGBA8, colorSpace: engine.space)
    }
    let sand = bluePixel(178, 251)
    let lighterSand = bluePixel(194, 254)
    let sandAfter = pixel(engine.filter(sand, recovery))
    let paleAfter = pixel(engine.filter(lighterSand, recovery))
    precondition(brightness(sandAfter) <= brightness(pixel(sand)) + 800)
    precondition(brightness(paleAfter) > brightness(sandAfter) + 400)
    precondition(sandAfter[0] > 30 && sandAfter[2] > sandAfter[1])
    let fish = bluePixel(80, 125)
    precondition(brightness(pixel(engine.filter(fish, recovery))) > brightness(pixel(fish)))
    var torch = Grade.dive
    torch.light = SceneLight(green: 0, dim: 0, spot: 0.35, haze: 0, blue: 0.18)
    var ambient = torch
    ambient.light = SceneLight(green: 0, dim: 0, spot: 0, haze: 0, blue: 0.18)
    var prior = torch
    prior.light?.blue = nil
    let backdrop = bluePixel(85, 104)
    let blueShadow = pixel(engine.filter(backdrop, torch))
    precondition(changed(blueShadow, pixel(engine.filter(backdrop, prior))) < 3)
    precondition(brightness(blueShadow) + 800 < brightness(pixel(engine.filter(backdrop, ambient))))
    precondition(blueShadow[2] > blueShadow[1] && blueShadow[1] > blueShadow[0])
    precondition(legacy.poolOfLight == 0 && difficult.poolOfLight == 0)
    ambient.light = SceneLight(green: 0, dim: 0, spot: 0.19, haze: 0, blue: 0.18)
    precondition(abs((ambient.light?.poolOfLight ?? 0) - 0.5) < 1e-6)
    recovery.amount = 0
    precondition(pixel(engine.filter(deepWater, recovery)) == before)
    let guide = ZoneGuide(
      focus: "single", accent: "warm", box: [0, 0.2, 1, 0.5], reef: [],
      center: 1, subjectPower: 0.85, reefPower: 0.4)
    precondition(guide.rect(guide.box)?.height == 0.3)
    precondition(guide.rect([0, 0, 2, 1]) == nil && guide.rect([.nan, 0, 1, 1]) == nil)
    // Strong step edge next to flat water. Outside the first two pixels
    // sharpening and color recovery must not leave a broad warm band.
    let area = CGRect(x: 0, y: 0, width: 960, height: 64)
    func field(_ color: CIColor) -> CIImage {
      CIImage(color: color).cropped(to: area)
    }
    func read(_ image: CIImage, _ x: Int) -> [Int] {
      var rgba = [UInt8](repeating: 0, count: 4)
      engine.context.render(
        image, toBitmap: &rgba, rowBytes: 4,
        bounds: CGRect(x: x, y: 32, width: 1, height: 1), format: .RGBA8, colorSpace: engine.space)
      return rgba.map(Int.init)
    }
    let waterSide = field(CIColor(red: 0.001, green: 0.626, blue: 0.714))
    let silhouette = field(CIColor(red: 0.001, green: 0.464, blue: 0.531))
      .cropped(to: CGRect(x: 0, y: 0, width: 480, height: 64)).composited(over: waterSide)
    var school = Grade.dive
    school.light = SceneLight(green: 0, dim: 0, spot: 0, haze: 0.15, blue: 0.17)
    let graded = engine.filter(silhouette, school)
    let reference = read(graded, 530)
    for x in 482...500 {
      let p = read(graded, x)
      precondition((0..<3).allSatisfy { abs(p[$0] - reference[$0]) <= 5 }, "Ореол со стороны воды")
    }
    precondition(read(graded, 460)[1] + 20 < reference[1])
    // A mild sharpening ridge recorded on the bright side of an edge
    // should not turn into a white outline when red is reconstructed.
    let sandSide = field(CIColor(red: 0, green: 0.718, blue: 0.886))
    let body = field(CIColor(red: 0, green: 0.43, blue: 0.455))
      .cropped(to: CGRect(x: 0, y: 0, width: 480, height: 64)).composited(over: sandSide)
    let ridge = field(CIColor(red: 0, green: 0.796, blue: 0.882))
      .cropped(to: CGRect(x: 480, y: 0, width: 2, height: 64)).composited(over: body)
    var ray = Grade.dive
    ray.light = SceneLight(green: 0, dim: 0, spot: 0, haze: 0, blue: 0.21)
    let rayImage = engine.filter(ridge, ray)
    func luma(_ x: Int) -> Int {
      let p = read(rayImage, x)
      return (21 * p[0] + 72 * p[1] + 7 * p[2]) / 100
    }
    precondition(max(luma(480), luma(481)) - luma(520) < 20, "Усилена светлая кромка")
    precondition(luma(520) - luma(450) > 35, "Потеряна граница силуэта")
    precondition(ColorPart.kernel != nil, "Не удалось собрать фильтр деталей")
    let part = ColorPart(
      owner: 1, part: "body", palette: "amber", rgb: [0.7, 0.55, 0.33],
      box: [0.0, 0.0, 1, 1], strength: 0.8)
    let protect = ColorPart(
      owner: 1, part: "protect", palette: "silver", rgb: [0.7, 0.55, 0.33],
      box: [0.0, 0.0, 1, 1], strength: 0.65)
    let track = CGRect(x: 0.2, y: 0.1, width: 0.45, height: 0.8)
    let blank = ZoneTrack.black.clampedToExtent().cropped(to: area)
    let gold = field(CIColor(red: 0.7, green: 0.55, blue: 0.33))
    let masks = ColorPart.mask(gold, [part, part, protect], track, blank)
    let inside = read(masks, 400)
    precondition(abs(inside[0] - 204) < 4 && abs(inside[1] - 166) < 4 && inside[2] == 0)
    precondition(read(masks, 156)[0] == 0 && read(masks, 770)[0] == 0)
    let other = ColorPart.mask(waterSide, [part], track, blank)
    precondition(read(other, 400)[0] == 0, "Контур не должен красить воду")
    precondition(ReefBalance.kernel != nil, "Не удалось собрать фильтр рифа")
    let empty = read(ReefBalance.map(waterSide)!, 400)
    precondition(empty.prefix(3).allSatisfy { $0 <= 1 }, "Гладкая вода принята за коралл")
    let stripes = Data(
      (0..<(side * side)).flatMap { i -> [UInt8] in
        (i % side) % 8 < 4 ? [36, 112, 151, 255] : [114, 182, 214, 255]
      })
    let branches = CIImage(
      bitmapData: stripes, bytesPerRow: 4 * side, size: CGSize(width: side, height: side),
      format: .RGBA8, colorSpace: engine.space)
    let evidence = pixel(ReefBalance.map(branches)!)
    precondition(evidence[0] > 32 && evidence[1] > 32, "Не найдены тени и светлые ветви")
    // Hold mean colour constant and vary only gradient directions.
    func pattern(_ delta: Int, stripes: Bool = false, level: Int = 125, red: Int = 2) -> CIImage {
      var bytes = [UInt8]()
      for row in 0..<64 {
        for x in 0..<960 {
          let high = (x / 7 + (stripes ? 0 : row / 7)) % 2 == 0
          let g = level + (high ? 22 : -22)
          bytes += [UInt8(red), UInt8(g), UInt8(g + delta), 255]
        }
      }
      return CIImage(
        bitmapData: Data(bytes), bytesPerRow: 960 * 4, size: area.size,
        format: .RGBA8, colorSpace: engine.space)
    }
    var vivid = school
    vivid.reefLook = .reefVivid
    let neutral = field(CIColor(red: 0.54, green: 0.54, blue: 0.54))
    let grey = read(engine.enrich(neutral, power: 1), 402)
    precondition(grey[0] == grey[1] && grey[1] == grey[2] && grey[0] > 138)
    let muted = field(CIColor(red: 0.37, green: 0.48, blue: 0.59))
    let richer = read(engine.enrich(muted, power: 1, split: 0.5), 700)
    precondition(richer[2] - richer[0] > 75 && abs(richer[2]+richer[0]-2*richer[1]) <= 2)
    precondition(read(engine.enrich(muted, power: 1, split: 0.5), 402) == read(muted, 402))
    let bright = field(CIColor(red: 0.987, green: 0.65, blue: 0.53))
    precondition(read(engine.enrich(bright, power: 1), 402)[0] < 255)
    for image in [field(.white), field(.black), field(CIColor(red: 1, green: 0.52, blue: 0))] {
      precondition(read(engine.enrich(image, power: 1), 402) == read(image, 402))
    }
    var soft = school
    soft.reefLook = .reefSoft
    let goldReef = pattern(2), coolReef = pattern(16)
    // Crossed marks on a turtle's head can have the same local tensor
    // as branches. In a small isolated patch they must not trigger gold.
    let scales = goldReef.cropped(to: CGRect(x: 390, y: 20, width: 26, height: 24))
      .composited(over: waterSide)
    let unmodified = engine.filter(scales, school)
    let protected = engine.filter(scales, vivid)
    for x in stride(from: 388, through: 420, by: 2) {
      precondition(read(protected, x) == read(unmodified, x), "Золото на одиночном рисунке")
    }
    var blueScene = school
    blueScene.light?.blue = 0.24
    var fauna = blueScene
    fauna.faunaPower = 0.85
    let sea = field(CIColor(red: 0, green: 0.48, blue: 0.73))
    let flank = field(CIColor(red: 0.21, green: 0.55, blue: 0.42))
      .cropped(to: CGRect(x: 390, y: 24, width: 23, height: 16)).composited(over: sea)
    let restored = engine.filter(flank, fauna)
    let warmFlank = read(restored,402)
    precondition(warmFlank[0] > warmFlank[1]+24 && warmFlank[1] > warmFlank[2]+15,
                 "На тёплой чешуе осталась зелень \(warmFlank)")
    let waterOnly = engine.filter(flank, blueScene)
    for x in 414...424 {
      precondition(read(restored,x) == read(waterOnly,x), "Оранжевая кайма со стороны воды")
    }
    precondition(read(engine.filter(flank,fauna,0.5),402) == read(flank,402))
    // A dark crease on a bright, pale branch has approximately the same
    // green-blue difference as a warm fin. Its surroundings are different.
    let paleSurface = field(CIColor(red: 0.32, green: 0.75, blue: 0.65))
    let gapOnSurface = field(CIColor(red: 0.21, green: 0.61, blue: 0.51))
      .cropped(to: CGRect(x: 400, y: 0, width: 5, height: 64)).composited(over: paleSurface)
    let plain = engine.filter(gapOnSurface, blueScene)
    let withColour = engine.filter(gapOnSurface, fauna)
    for x in 400...404 {
      let line = read(withColour, x), reference = read(plain, x)
      precondition(abs(line[0]-reference[0]) < 13 && line[0]-line[1] < 9,
                   "Оранжевый контур между светлыми ветвями")
    }
    let paleTip = read(withColour, 390), priorTip = read(plain, 390)
    precondition(abs(paleTip[0]-paleTip[1]) < abs(priorTip[0]-priorTip[1])
                 && abs(brightness(paleTip.map(UInt8.init))-brightness(priorTip.map(UInt8.init))) < 380,
                 "Окраска или пересвет на светлом кончике")
    // The shaded branch and the flank share the same centre RGB.
    // Only the flank has adjacent scales with pronounced warm chroma.
    let shade = field(CIColor(red: 0.08, green: 0.38, blue: 0.42))
    let tip = field(CIColor(red: 0.33, green: 0.63, blue: 0.54))
      .cropped(to: CGRect(x: 397, y: 0, width: 11, height: 64)).composited(over: shade)
    let withScales = field(CIColor(red: 0.19, green: 0.62, blue: 0.31))
      .cropped(to: CGRect(x: 408, y: 0, width: 15, height: 64)).composited(over: tip)
    let branchInShade = engine.filter(tip, fauna)
    let flankInShade = engine.filter(withScales, fauna)
    for x in [400, 402, 404, 406] {
      let branch = read(branchInShade, x), fish = read(flankInShade, x)
      precondition(abs(branch[0]-branch[1]) < 14, "Оранжевый всплеск в тени \(branch)")
      precondition(fish[0]-fish[1] > 42 && fish[1]-fish[2] > 18,
                   "Потерян тёплый цвет по соседству с чешуёй \(fish)")
    }
    // Check the transition into deeper shade as the red channel drops.
    for red in [0.33, 0.27, 0.20, 0.15, 0.10] {
      let shadow = field(CIColor(red: red * 0.50, green: 0.35, blue: 0.37))
      let end = field(CIColor(red: red, green: 0.49, blue: 0.43))
        .cropped(to: CGRect(x: 397, y: 0, width: 11, height: 64)).composited(over: shadow)
      let shaded = read(engine.filter(end, fauna), 402)
      precondition(abs(shaded[0]-shaded[1]) < 19, "Скачок при затенении ветви \(shaded)")
    }
    // At depth even neighbouring scales may have too little chroma to
    // pass the strong mark test. Exercise the fourth blurred mask.
    let deepShade = field(CIColor(red: 0.045, green: 0.35, blue: 0.41))
    let faint = field(CIColor(red: 0.095, green: 0.49, blue: 0.43))
      .cropped(to: CGRect(x: 397, y: 0, width: 11, height: 64)).composited(over: deepShade)
    let group = field(CIColor(red: 0.046, green: 0.45, blue: 0.33))
      .cropped(to: CGRect(x: 408, y: 0, width: 12, height: 64)).composited(over: faint)
    let alone = read(engine.filter(faint, fauna), 402)
    let together = read(engine.filter(group, fauna), 402)
    precondition(alone[0]-alone[1] < 22 && together[0]-together[1] > 44,
                 "Не учтено соседство тёплых чешуек в тени \(alone) \(together)")
    let violet = field(CIColor(red: 0.63, green: 0.23, blue: 0.74))
    let purple = read(engine.filter(violet,fauna),402)
    precondition(purple[0] > purple[1]+45 && purple[2] > purple[1]+60,
                 "Потеряна записанная фиолетовая отметина")
    // Same partly clipped pale scales above and below the lateral line.
    // Their surroundings, not a fixed coordinate, distinguish the two.
    var sergeant = fauna
    sergeant.light?.blue = 0.43
    let ocean = field(CIColor(red: 0, green: 0.50, blue: 0.92))
    func bars(_ bottom: Int) -> CIImage {
      var result = ocean
      for i in 0..<9 {
        let mark = i % 2 == 0
          ? CIColor(red: 0, green: 0.22, blue: 0.42)
          : CIColor(red: 0.21, green: 0.84, blue: 1)
        result = field(mark).cropped(to: CGRect(x: 385+5*i, y: bottom, width: 5, height: 26))
          .composited(over: result)
      }
      return result
    }
    let back = bars(11), underside = bars(27)
    let backResult = engine.filter(back, sergeant)
    let top = read(backResult,402), belly = read(engine.filter(underside,sergeant),402)
    precondition(top[0]-top[2] > belly[0]-belly[2]+12,
                 "Нет разделения спинки и брюшка \(top) \(belly)")
    var noFauna = sergeant
    noFauna.faunaPower = 0
    for x in [383, 397, 407, 431] {
      precondition(read(backResult,x) == read(engine.filter(back,noFauna),x),
                   "Тёплый оттенок на тёмной полосе или в воде")
    }
    fauna.faunaPower = 0
    precondition(read(engine.filter(flank,fauna),402) == read(waterOnly,402))
    let warmBase = read(engine.filter(goldReef, school), 402)
    let softGold = read(engine.filter(goldReef, soft), 402)
    let vividGold = read(engine.filter(goldReef, vivid), 402)
    let coolGold = read(engine.filter(coolReef, vivid), 402)
    let coolBase = read(engine.filter(coolReef, school), 402)
    precondition(softGold[0] > warmBase[0] && vividGold[0] > softGold[0])
    precondition(vividGold[2] < warmBase[2] - 15)
    precondition(vividGold[1] > warmBase[1] + 10, "Оранжевый вместо золотистого")
    var selected = vivid
    selected.corals = [patch]
    let textured = pattern(12, level: 106, red: 25)
    let accent = read(engine.filter(textured, selected), 409)
    precondition(accent[0] > accent[1] + 42, "Нет тёплого акцента на ветвях \(accent)")
    // The tracked colony stays in the same place. A marked fish crosses it
    // even if the fine-scale texture on its head matches the coral exactly.
    var markedFish = selected
    markedFish.accents = [DetailRegion(id: 0, kind: .fish, x: 409.0/960, y: 0.5,
                                     w: 0.09, h: 0.8, strength: 1)]
    let protectedHead = read(engine.filter(textured, markedFish), 409)
    precondition(protectedHead == read(engine.filter(textured, vivid),409),
                 "Автоматический цвет коралла попал на рыбу")
    precondition(read(engine.filter(textured, markedFish), 311) == read(engine.filter(textured, selected), 311))
    // Simulate a missed detection. A broad light silhouette with small
    // crossing marks must not be tinted red at its rounded end.
    let shadow = field(CIColor(red: 0, green: 0.12, blue: 0.16))
    let raisedHead = textured.cropped(to: CGRect(x: 397, y: 10, width: 24, height: 44))
      .composited(over: shadow)
    for x in [404,409,415] {
      let value = read(engine.filter(raisedHead, selected), x)
      precondition(value[0] < value[1] + 22, "Коралловый акцент на светлом силуэте \(value)")
    }
    precondition(read(engine.filter(textured, selected), 642) == read(engine.filter(textured, vivid), 642))
    let striped = pattern(12, stripes: true, level: 106, red: 25)
    precondition(read(engine.filter(striped, selected), 402) == read(engine.filter(striped, school), 402))
    selected.reefLook = .reefSoft
    precondition(read(engine.filter(textured, selected), 402) == read(engine.filter(textured, soft), 402))
    var film = vivid
    film.reefPower = 0.4
    precondition(read(engine.filter(goldReef, film), 402) == vividGold)
    film.vividFilm = true
    precondition(read(engine.filter(muted, film), 402) != read(engine.filter(muted, vivid), 402))
    precondition(read(engine.filter(muted, film, 0.5), 402) == read(muted, 402))
    film.reefPower = 0
    precondition(read(engine.filter(goldReef, film), 402) == warmBase)
    // Changing only B/G within the same colony must never inject pink.
    precondition(coolGold[0] > coolBase[0] + 15 && coolGold[1] > coolGold[2] + 15)
    for delta in stride(from: -8, through: 16, by: 4) {
      let sample = read(engine.filter(pattern(delta), vivid), 402)
      precondition(sample[1] > sample[2] + 10 && abs(sample[0] - sample[1]) < 42)
    }
    let crimson = pattern(-13, level: 101, red: 187)
    let lime = pattern(-88, level: 162, red: 68)
    let azure = pattern(106, level: 106, red: 24)
    for (channel, image) in [crimson, lime, azure].enumerated() {
      let old = read(engine.filter(image, school), 402)
      let new = read(engine.filter(image, vivid), 402)
      precondition(new[channel] > old[channel] + 5 && new[channel] == new.prefix(3).max())
    }
    // In clear water, boost measured hues but do not infer gold.
    var clear = vivid
    clear.light?.blue = 0
    var clearBase = clear
    clearBase.reefLook = nil
    precondition(read(engine.filter(goldReef, clear), 402) == read(engine.filter(goldReef, clearBase), 402))
    precondition(read(engine.filter(crimson, clear), 402)[0] > read(engine.filter(crimson, clearBase), 402)[0] + 5)
    // A moving flank is green in the recording. The blurred region
    // must never spread lime onto the neighbouring textured anemone.
    var cast = clear
    cast.light = SceneLight(green: 0.30, dim: 0, spot: 0, haze: 0, blue: 0)
    cast.faunaPower = 0.85
    cast.vividFilm = true
    var plainCast = cast
    plainCast.reefLook = nil
    let anemone = pattern(-24, level: 151, red: 2)
    for edge in [470, 480, 491] {
      for side in [pattern(-86, level: 150, red: 1), lime] {
        let border = side.cropped(to: CGRect(x: 0, y: 0, width: edge, height: 64))
          .composited(over: anemone)
        let corrected = engine.filter(border, cast)
        let reference = engine.enrich(engine.filter(border, plainCast), power: plainCast.amount)
        for x in (edge+1)...(edge+18) {
          let p = read(corrected, x), q = read(reference, x)
          precondition(p[1]-p[0] <= q[1]-q[0]+2, "Зелёная кайма на актинии у \(edge), x=\(x)")
        }
      }
    }
    let paleEdge = field(CIColor(red: 0, green: 0.88, blue: 0.70))
    let palePixel = read(engine.filter(paleEdge, cast), 402)
    precondition(palePixel[1]-palePixel[0] <= 6, "Зелёная кромка на блике \(palePixel)")
    let touching = crimson.cropped(to: CGRect(x: 0, y: 0, width: 480, height: 64))
      .composited(over: azure)
    for (channel, x) in [(0, 402), (2, 542)] {
      let old = read(engine.filter(touching, school), x)
      let new = read(engine.filter(touching, vivid), x)
      precondition(new[channel] > old[channel] + 5 && new[channel] == new.prefix(3).max())
    }
    // A single outlier inside a connected patch follows the majority.
    let r: [UInt8] = [255, 0, 0, 255], b: [UInt8] = [0, 0, 255, 255]
    let gap: [UInt8] = [0, 0, 0, 255]
    let cells = [r, r, r, r, gap, b, b, b, b, r, b, r, r, gap, b, b, b, b]
    let regions = Engine.regionMap(cells.flatMap { $0 }, width: 9)
    precondition(regions[10*4] > 200 && regions[10*4+2] == 0)
    precondition(regions[5*4+2] == 255 && regions[4*4] == 0)
    let noise = Engine.regionMap((r + gap + gap + r), width: 2)
    precondition(noise[0] == 0 && noise[12] == 0)
    let mixed = Engine.regionMap(Array(repeating: r+b, count: 5).flatMap { $0 }, width: 5)
    precondition(mixed[0] == 0 && mixed[6] == 0)
    let neighbours = Engine.regionMap(Array(repeating: [r, r, b, b], count: 4).flatMap { $0 }.flatMap { $0 }, width: 4)
    precondition(neighbours[4] == 255 && neighbours[6] == 0)
    precondition(neighbours[8] == 0 && neighbours[10] == 255)
    let lowRed: [UInt8] = [110, 0, 0, 255]
    let uncertain = Engine.regionMap(Array(repeating: lowRed, count: 8).flatMap { $0 }, width: 4)
    precondition(uncertain[0] == 0)
    for (index, scene) in [waterSide, silhouette, pattern(5, stripes: true), pattern(62),
                  pattern(9, level: 222), pattern(8, level: 42)].enumerated() {
      for x in [402, 479, 481] {
        let a = read(engine.filter(scene, vivid), x), b = read(engine.filter(scene, school), x)
        precondition(a == b, "Sample \(index), x \(x) \(a) vs \(b)")
      }
    }
    precondition(read(engine.filter(goldReef, vivid, 0.5), 402) == read(goldReef, 402))
    // All controls are independent. Empty and zero settings preserve the old grade.
    precondition(Engine.detailKernel != nil && Engine.colonyKernel != nil)
    var details = school
    details.detailMix = .off
    let warmFish = field(CIColor(red: 0.09, green: 0.41, blue: 0.26))
    let ungraded = read(engine.filter(warmFish, school), 402)
    let subject = DetailRegion(id: 5, kind: .fish, x: 0.419, y: 0.50, w: 0.16, h: 0.6, strength: 1)
    details.accents = [subject]
    precondition(read(engine.filter(warmFish, details), 402) == ungraded)
    details.detailMix?.fish = 1
    let coloured = engine.filter(warmFish, details)
    precondition(read(coloured, 402) != ungraded)
    precondition(read(coloured, 100) == ungraded)
    precondition(read(engine.filter(warmFish, details, mask: .fish), 402)[0] > 100)
    precondition(read(engine.filter(warmFish, details, mask: .spots), 402)[0] == 0)
    details.detailMix?[.fish] = .blue
    precondition(read(engine.filter(warmFish, details), 402)[2] > read(coloured, 402)[2])
    precondition(read(engine.filter(warmFish, details), 100) == ungraded)
    details.detailMix?[.fish] = nil
    precondition(read(engine.filter(warmFish, details), 402) == read(coloured, 402))
    precondition(!DetailRegion.valid([subject, subject]))
    var shifted = subject
    shifted.x += 0.08
    let half = DetailRegion.interpolate([subject], [shifted], 0.5)!.first!
    precondition(abs(half.x - 0.459) < 0.001)
    precondition(DetailRegion.interpolate([subject], nil, 0.5)!.first!.strength == 0.5)
    let aKey = ColonyKey(at: 2, x: 0.42, y: 0.5, w: 0.14, h: 0.7)
    let bKey = ColonyKey(at: 2.2, x: 0.44, y: 0.5, w: 0.14, h: 0.7)
    let aLayer = Colony(tint: .rose, anchor: 2, path: [aKey,bKey])
    var bLayer = Colony(tint: .mint, anchor: 2, path: [aKey,bKey])
    for i in bLayer.path.indices { bLayer.path[i].x += 0.25 }
    precondition(aLayer.valid && aLayer.position(at: 3) == nil)
    precondition(abs(aLayer.position(at: 2.1)!.x - 0.43) < 0.001)
    precondition(!Colony(anchor: 2, path: [bKey,aKey]).valid)
    details = school
    details.colonies = [aLayer,bLayer]
    let two = engine.filter(goldReef, details.resolved(at: 2))
    let untinted = engine.filter(goldReef, school)
    precondition(read(two, 402)[0] > read(untinted, 402)[0])
    precondition(read(two, 642)[1] > read(untinted, 642)[1])
    precondition(read(two, 100) == read(untinted, 100))
    let only = engine.filter(goldReef, details.resolved(at: 2), colonyMask: bLayer.id)
    precondition(read(only, 402)[0] == 0 && read(only, 642)[0] > 0)
    // When a pan brings two independent crowns together, shared pixels cannot
    // receive a full-strength second tint. A disabled layer releases its area.
    var crossing = details
    var meeting = bLayer
    meeting.path[1].x = bKey.x
    crossing.colonies = [aLayer, meeting]
    var firstOnly = details
    firstOnly.colonies = [aLayer]
    let overlapping = crossing.resolved(at: 2.2)
    precondition(read(engine.filter(goldReef, overlapping, colonyMask: meeting.id), 422)[0] == 0)
    precondition(read(engine.filter(goldReef, overlapping), 422) ==
                 read(engine.filter(goldReef, firstOnly.resolved(at: 2.2)), 422))
    crossing.colonies?[0].strength = 0
    precondition(read(engine.filter(goldReef, crossing.resolved(at: 2.2),
                                    colonyMask: meeting.id), 422)[0] > 0)
    // A second drag on the same colony must reuse its layer. Two disjoint
    // shapes sharing a bounding box are still independently selectable.
    var traced = aLayer
    traced.contour = ColonyContour(points: [0,0, 1,0, 1,1, 0,1], light: 0.45, blue: 0.01, red: 0.02)
    precondition(traced.valid && traced.overlaps(traced) && !traced.overlaps(bLayer))
    var upper = traced, lower = traced
    upper.contour = ColonyContour(points: [0,0, 1,0, 0,1], light: 0.45, blue: 0.01, red: 0.02)
    lower.contour = ColonyContour(points: [1,1, 0,1, 1,0], light: 0.45, blue: 0.01, red: 0.02)
    precondition(!upper.overlaps(lower))
    precondition(traced.position(at: 2.21) == nil)
    traced.contour?.atEnd = true
    precondition(traced.position(at: 2.30) != nil && traced.weight(at: 2.30) == traced.strength)
    traced.tint = .violet
    traced.strength = 1
    var full = school
    full.colonies = [traced]
    let proof = full.resolved(at: 2)
    precondition(read(engine.filter(goldReef, proof, colonyMask: traced.id), 402)[0] > 0)
    // Silver flanks can match the brightness of the tips and have no warm
    // fish key. The branch outline alone must not pick them up.
    let silverFlank = field(CIColor(red: 0.01, green: 0.75, blue: 0.87))
      .cropped(to: CGRect(x: 390, y: 25, width: 28, height: 15)).composited(over: goldReef)
    let silverMask = engine.filter(silverFlank, proof, colonyMask: traced.id)
    precondition(read(silverMask, 402)[0] == 0 && read(silverMask, 440)[0] > 0)
    precondition(read(engine.filter(silverFlank, proof), 402) ==
                 read(engine.filter(silverFlank, school), 402))
    // Simulate a flank at several positions, including the untracked case.
    for x in [385, 402, 426] {
      let overlay = warmFish.cropped(to: CGRect(x: x-6, y: 24, width: 13, height: 17))
        .composited(over: goldReef)
      precondition(read(engine.filter(overlay, proof, colonyMask: traced.id), x)[0] == 0)
      precondition(read(engine.filter(overlay, proof), x) == read(engine.filter(overlay, school), x))
    }
    full.colonies?[0].path[0].exclusions = [100, 64, 115, 192]
    precondition(read(engine.filter(goldReef, full.resolved(at: 2), colonyMask: traced.id), 402)[0] == 0)
    full.colonies?[0].path[0].exclusions = [100, 64, 115]
    precondition(full.colonies?.first?.valid == false)
    precondition(read(engine.filter(goldReef, details.resolved(at: 3)), 402) == read(untinted, 402))
    let blueSea = field(CIColor(red: 0.005, green: 0.45, blue: 0.74))
    precondition(read(engine.filter(blueSea, details.resolved(at: 2)), 402) ==
                 read(engine.filter(blueSea, school), 402))
    var tuning = WholeTuning()
    tuning.amount = 0
    precondition(read(engine.filter(goldReef, tuning.apply(to: details).resolved(at: 2)), 402)
                 == read(goldReef, 402))
    vivid.amount = 0
    precondition(read(engine.filter(goldReef, vivid), 402) == read(goldReef, 402))
    print("Проверены границы, свет, интерполяция и раздельные маски Core Image.")
  }
}
