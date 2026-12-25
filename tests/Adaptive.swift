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
    let guide = ZoneGuide(
      focus: "single", accent: "warm", box: [0, 0.2, 1, 0.5], reef: [],
      center: 1, subjectPower: 0.85, reefPower: 0.4)
    precondition(guide.rect(guide.box)?.height == 0.3)
    precondition(guide.rect([0, 0, 2, 1]) == nil && guide.rect([.nan, 0, 1, 1]) == nil)
    print("Проверены цвет, тени, границы, интерполяция, сброс и обе программы Core Image.")
  }
}
