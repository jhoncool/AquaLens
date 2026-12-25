import CoreImage
import Foundation

// Проверка расчёта по исходному времени и компиляции обоих фильтров на Mac.
@main struct AdaptiveTests {
  static func main() throws {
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
    print("Проверены цвет, тени, границы, интерполяция, сброс и обе программы Core Image.")
  }
}
