import AppKit
import Foundation

@main struct PlanTests {
  @MainActor static func main() throws {
    let fm = FileManager.default
    let folder = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    try fm.createDirectory(at: folder, withIntermediateDirectories: false)
    defer { try? fm.removeItem(at: folder) }
    let files = ["one.mp4", "two.mp4"].map { folder.appendingPathComponent($0) }
    for file in files { try Data([1, 2, 3]).write(to: file) }
    let image = NSBitmapImageRep(
      bitmapDataPlanes: nil, pixelsWide: 192, pixelsHigh: 108,
      bitsPerSample: 8, samplesPerPixel: 3, hasAlpha: false, isPlanar: false,
      colorSpaceName: .deviceRGB,
      bytesPerRow: 0, bitsPerPixel: 0)!
    let thumbnail = image.representation(using: .jpeg, properties: [:])!
    var grade = Grade.dive
    grade.curve = [
      GradeKey(
        at: 1, scale: 1, warmth: 0.12, water: 0, contrast: 0, detail: 0, exposure: 0, cut: false)
    ]
    let cut = ReelProposal.Cut(
      source: 1, frames: 180, center: 3, start: 1, span: 6,
      title: "Черепаха", focus: "single", accent: "warm", box: [0.1, 0.2, 0.5, 0.9], reef: [],
      thumbnail: thumbnail, photo: false, grade: grade)
    let plan = ReelProposal(summary: "На рифе", ending: "fade", sound: false, shots: [cut])
    var options = ReelOptions()
    options.prompt = "Спокойный план"
    options.reefPower = 0.2
    let doc = try SavedPlan(files: files, options: options, proposal: plan)
    let url = folder.appendingPathComponent("plan.json")
    let data = try JSONEncoder().encode(doc)
    precondition(!String(decoding: data, as: UTF8.self).contains(folder.lastPathComponent))
    try data.write(to: url)
    let copy = try SavedPlan.read(url)
    precondition(copy.options == options)
    precondition(copy.match(files.reversed()) == files)
    precondition(copy.match([files[0]]) == nil)
    precondition(copy.proposal.shots[0].grade == grade)
    precondition(copy.proposal.shots[0].accent == "warm")
    var malformed = try JSONSerialization.jsonObject(with: data) as! [String: Any]
    var proposal = malformed["proposal"] as! [String: Any]
    let shots = proposal["shots"] as! [[String: Any]]
    for (key, value) in [
      ("frames", Int.max as Any), ("span", 600), ("source", -1), ("start", 6),
      ("box", [0, 0, 2, 2]), ("thumbnail", "AA=="),
    ] {
      var broken = shots
      broken[0][key] = value
      proposal["shots"] = broken
      malformed["proposal"] = proposal
      try JSONSerialization.data(withJSONObject: malformed).write(to: url)
      precondition((try? SavedPlan.read(url)) == nil)
    }
    let s = Studio()
    s.reelFiles = files
    s.reel = options
    s.sourceVersions = files.map(SourceVersion.init)
    s.proposal = plan
    s.reel.subjectPower = 0.9
    s.reel.adaptive = false
    precondition(s.checkPlan())
    s.savedReel = options
    s.reel.calm = false
    precondition(s.proposal == nil && !s.reel.calm)
    s.sourceVersions = files.map(SourceVersion.init)
    s.proposal = plan
    try Data([4, 5, 6, 7]).write(to: files[0])
    precondition(!s.checkPlan() && s.proposal == nil && copy.match(files) == nil)
    print(
      "Проверены запись и чтение плана, настройки, порядок, изменённые файлы и некорректные данные."
    )
  }
}
