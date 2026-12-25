import CoreImage
import Foundation

// Искусственный штамп на чёрном фоне. Для теста не нужны записи и модель.
@main struct StampTests {
  static func main() {
    let engine = Engine.shared
    let rect = CGRect(x: 0, y: 0, width: 1920, height: 1080)
    let mark = CIImage(color: .white).cropped(to: CGRect(x: 1440, y: 20, width: 6, height: 23))
    let center = CIImage(color: .white).cropped(to: CGRect(x: 940, y: 540, width: 40, height: 80))
    let frame = mark.composited(over: center).composited(over: CIImage(color: .black)).cropped(to: rect)
    func pixel(_ image: CIImage, _ x: CGFloat, _ y: CGFloat) -> Int {
      var rgba = [UInt8](repeating: 0, count: 4)
      engine.context.render(
        image, toBitmap: &rgba, rowBytes: 4, bounds: CGRect(x: x, y: y, width: 1, height: 1),
        format: .RGBA8, colorSpace: engine.space)
      return Int(rgba[0])
    }
    var grade = Grade(stamp: "crop", amount: 0)
    let crop = engine.filter(frame, grade)
    precondition(crop.extent == rect && pixel(crop, 1443, 30) == 0 && pixel(crop, 960, 550) > 250)
    precondition(pixel(engine.filter(frame, grade, 1), 1443, 30) > 250)
    grade.stamp = "blur"
    let blur = engine.filter(frame, grade)
    precondition(blur.extent == rect && pixel(blur, 960, 570) > 250)
    precondition(pixel(blur, 1443, 30) < 100 && pixel(blur, 1450, 30) > 0)
    grade.stamp = "keep"
    precondition(pixel(engine.filter(frame, grade), 1443, 30) > 250)
    print("Проверены обрезка, размытие, сохранение штампа и просмотр оригинала.")
  }
}
