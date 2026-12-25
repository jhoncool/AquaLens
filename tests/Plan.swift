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
    grade.light = SceneLight(green: 0.7, dim: 0.1, spot: 0, haze: 0.3)
    grade.curve = [
      GradeKey(
        at: 1, scale: 1, warmth: 0.12, water: 0, contrast: 0, detail: 0, exposure: 0, cut: false)
    ]
    var cut = ReelProposal.Cut(
      source: 1, frames: 180, center: 3, start: 1, span: 6,
      title: "Черепаха", focus: "single", accent: "warm", box: [0.1, 0.2, 0.5, 0.9], reef: [],
      thumbnail: thumbnail, photo: false, grade: grade)
    let legacy = ReelProposal(summary: "На рифе", ending: "fade", sound: false, shots: [cut])
    let primary = Actor(
      name: "Рыба", box: cut.box, palette: "amber", accent: "warm", confidence: 85, strength: 0.72)
    let secondary = Actor(
      name: "Сосед", box: [0.61, 0.3, 0.8, 0.65], palette: "silver",
      accent: "neutral", confidence: 90, strength: 0.9)
    cut.actors = [primary, secondary]
    cut.confidence = 84
    cut.event = "Взаимодействие"
    var plan = ReelProposal(summary: "На рифе", ending: "fade", sound: false, shots: [cut])
    plan.hero = primary.name
    plan.review = DirectorReport(
      agent: .astra,
      steps: (1...5).map {
        DirectorReport.Step(stage: "Этап \($0)", detail: "Готово", calls: 1, seconds: 0.3)
      }, note: "Спокойный финал", changes: [], warnings: [])
    var options = ReelOptions()
    options.prompt = "Спокойный план"
    options.reefPower = 0.2
    let doc = try SavedPlan(files: files, options: options, proposal: plan)
    let url = folder.appendingPathComponent("plan.json")
    let first = try SavedPlan(files: files, options: options, proposal: legacy)
    var v1 = try JSONSerialization.jsonObject(with: JSONEncoder().encode(first)) as! [String: Any]
    v1["version"] = 1
    try JSONSerialization.data(withJSONObject: v1).write(to: url)
    let old = try SavedPlan.read(url)
    precondition(old.version == 1 && old.proposal.shots[0].actors == nil)
    let data = try JSONEncoder().encode(doc)
    precondition(!String(decoding: data, as: UTF8.self).contains(folder.lastPathComponent))
    try data.write(to: url)
    let copy = try SavedPlan.read(url)
    precondition(copy.version == 2 && copy.options == options)
    precondition(copy.proposal.review?.agent == .astra && copy.proposal.hero == primary.name)
    precondition(copy.proposal.shots[0].actors == [primary, secondary])
    precondition(copy.match(files.reversed()) == files)
    precondition(copy.match([files[0]]) == nil)
    precondition(copy.proposal.shots[0].grade == grade)
    precondition(copy.proposal.shots[0].accent == "warm")
    var malformed = try JSONSerialization.jsonObject(with: data) as! [String: Any]
    var proposal = malformed["proposal"] as! [String: Any]
    let shots = proposal["shots"] as! [[String: Any]]
    var badGrade = shots[0]["grade"] as! [String: Any]
    badGrade["light"] = ["green": 1.6, "dim": 0.2, "spot": 0.0, "haze": 0.1]
    let actors = shots[0]["actors"] as! [[String: Any]]
    for (key, value) in [
      ("frames", Int.max as Any), ("span", 600), ("source", -1), ("start", 6),
      ("box", [0, 0, 2, 2]), ("thumbnail", "AA=="), ("actors", actors + actors),
      ("grade", badGrade), ("confidence", 101),
      ("actors", [actors[0].merging(["palette": "pink"]) { _, new in new }]),
    ] {
      var broken = shots
      broken[0][key] = value
      proposal["shots"] = broken
      malformed["proposal"] = proposal
      try JSONSerialization.data(withJSONObject: malformed).write(to: url)
      precondition((try? SavedPlan.read(url)) == nil)
    }
    let s = Studio()
    precondition(s.agent == .qwen && s.analyzeOnOpen == s.automatic)
    s.agent = .astra
    precondition(
      !s.analyzeOnOpen && agentProcess(s.agent).environment?["AQUALENS_AGENT"] == "gpt-6.3-astra")
    s.chooseAgent(.qwen)
    s.restore(copy, files)
    precondition(s.agent == .qwen && s.proposal?.review?.agent == .astra)
    precondition(agentProcess(s.agent).environment?["AQUALENS_AGENT"] == "qwen")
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
