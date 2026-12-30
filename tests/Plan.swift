import AppKit
import Foundation

@main struct PlanTests {
  @MainActor static func verifyMontageOutput(_ folder: URL, _ s: Studio) throws {
    let name = "Риф #1 & 2.mp4"
    let dest = folder.appendingPathComponent(name)
    let original = folder.appendingPathComponent("result.json")
    try Data([7]).write(to: original)
    let first = try MontageOutput(destination: dest, automatic: false, launchResolve: true)
    let second = try MontageOutput(destination: dest, automatic: false, launchResolve: false)
    precondition(first.mode == "auto" && second.mode == "auto-quiet")
    precondition(first.manualName == name && second.manualName == name)
    precondition(first.directory != second.directory && first.directory.path != folder.path)
    precondition(first.movie.deletingLastPathComponent() == first.directory)
    for launch in [true, false] {
      let auto = try MontageOutput(
        destination: folder.appendingPathComponent("AquaLens.mp4"), automatic: true,
        launchResolve: launch)
      precondition(auto.mode == (launch ? first.mode : second.mode))
      precondition(auto.directory.path == folder.path && auto.manualName == nil)
    }
    // Simulate an existing MP4. No changes until the verified movie is committed.
    try Data([9]).write(to: dest)
    try Data([1]).write(to: first.movie)
    precondition((try? Data(contentsOf: dest)) == Data([9]))
    try commitMovie(first.movie, dest)
    precondition((try? Data(contentsOf: dest)) == Data([1]))
    precondition(!FileManager.default.fileExists(atPath: first.movie.path))
    let html = first.directory.appendingPathComponent("AquaLens-Color.html")
    try Data([3]).write(to: html)
    let result = first.directory.appendingPathComponent("result.json")
    try Data(#"{"engine":"Resolve","choices":["A","C","E"],"report":true}"#.utf8).write(to: result)
    s.outputs = [dest]
    s.readMontageResult(in: first.directory)
    precondition(s.colorReport == html && s.finishStatus.contains("DaVinci Resolve"))
    precondition(s.finishStatus.contains("AquaLens — 1") && s.finishStatus.contains("Resolve — 2"))
    try Data(#"{"engine":"Resolve","proofEngine":"Resolve","choices":["F","G","A"],"resolveClosed":false,"maskLibrary":2,"needsReview":1}"#.utf8).write(to: result)
    s.readMontageResult(in: first.directory)
    precondition(s.finishStatus.contains("MP4 в AquaLens") && s.finishStatus.contains("остался открыт"))
    precondition(s.lastMasks?.lastPathComponent == "Masks")
    let fallback = #"{"engine":"AquaLens","explanation":"Нет доступа","fallback":"Accessibility permission unavailable","report":true}"#
    try Data(fallback.utf8).write(to: second.directory.appendingPathComponent("result.json"))
    s.readMontageResult(in: second.directory)
    precondition(s.needsResolveAccess && s.finishStatus.contains("Нет доступа") && s.colorReport == nil)
    precondition(!s.finishStatus.contains("DaVinci"))
    s.readMontageResult(in: folder)
    precondition(s.finishStatus.contains("Нет данных") && s.colorReport == nil)
    precondition((try? Data(contentsOf: original)) == Data([7]))
    s.outputs = []
    precondition(s.finishStatus.isEmpty && s.colorReport == nil)
  }

  @MainActor static func main() throws {
    let fm = FileManager.default
    let folder = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    try fm.createDirectory(at: folder, withIntermediateDirectories: false)
    defer { try? fm.removeItem(at: folder) }
    let files = ["one.mp4", "two.mp4"].map { folder.appendingPathComponent($0) }
    for file in files { try Data([1, 2, 3]).write(to: file) }
    // Импорт из Finder и из диалога всегда остаётся на главном экране.
    let picker = Studio()
    precondition(!AutoEdition.canLaunchResolve(arguments: [], saved: false))
    precondition(AutoEdition.canLaunchResolve(arguments: [], saved: true))
    precondition(!AutoEdition.canLaunchResolve(arguments: ["--batch"], saved: true))
    precondition(AutoEdition.canLaunchResolve(arguments: ["--batch", "--launch-resolve"], saved: false))
    precondition(!AutoEdition.canLaunchResolve(
      arguments: ["--batch", "--launch-resolve", "--quiet"], saved: true))
    try verifyMontageOutput(folder, picker)
    precondition(picker.agent == .qwen && picker.colorLook == .reefVivid && !picker.limitAgent)
    picker.openFiles([])
    picker.openFiles([files[0]])
    precondition(picker.reelFiles == [files[0]] && !picker.editingReel && !picker.analyzing)
    picker.agent = .astra
    let alias = folder.appendingPathComponent("alias.MP4")
    try fm.createSymbolicLink(at: alias, withDestinationURL: files[0])
    picker.openFiles([files[0], files[1], alias])
    precondition(picker.reelFiles == files && !picker.editingReel && picker.agentTask == nil)
    // Finder can return its file representations asynchronously. The
    // first URL for each original determines the order in the batch.
    let dropped = Studio()
    let providers = [files[1], files[0], files[1], alias].map { NSItemProvider(object: $0 as NSURL) }
    dropped.receiveDrop(providers)
    let deadline = Date().addingTimeInterval(5)
    while dropped.reelFiles.isEmpty && dropped.error == nil && Date() < deadline {
      RunLoop.main.run(until: Date().addingTimeInterval(0.01))
    }
    precondition(dropped.error == nil && dropped.reelFiles == [files[1], files[0]])
    precondition(!dropped.editingReel && dropped.agentTask == nil)
    let existing = folder.appendingPathComponent("one-Color.mp4")
    try Data([7]).write(to: existing)
    let other = folder.appendingPathComponent("b/ONE.mov")
    let names = Studio.colorDestinations([files[0], other, files[0]], in: folder)
    precondition(names.map { $0.lastPathComponent } == [
      "one-Color-2.mp4", "ONE-Color-3.mp4", "one-Color-4.mp4",
    ])
    picker.startMontage(to: files[0])
    precondition(picker.error != nil && picker.agentTask == nil)
    picker.error = nil
    picker.correctWholeFile(files[0], files[1])
    precondition(picker.error != nil && picker.agentTask == nil)
    picker.error = nil
    picker.openFiles([existing, folder])
    precondition(picker.reelFiles == files && picker.error != nil)
    picker.error = nil
    picker.analyzing = true
    picker.openFiles([existing])
    picker.montageSettings()
    precondition(picker.reelFiles == files && !picker.editingReel)
    picker.analyzing = false
    picker.montageSettings()
    picker.openFiles([existing])
    precondition(picker.editingReel && picker.reelFiles == files && !picker.analyzing)
    picker.editingReel = false
    picker.limitAgent = true
    picker.lengthText = "0"
    picker.startMontage(to: folder.appendingPathComponent("test.mp4"))
    precondition(picker.error != nil && picker.agentTask == nil)
    for file in files {
      let bytes = try Data(contentsOf: file)
      precondition(bytes == Data([1, 2, 3]))
    }
    let image = NSBitmapImageRep(
      bitmapDataPlanes: nil, pixelsWide: 192, pixelsHigh: 108,
      bitsPerSample: 8, samplesPerPixel: 3, hasAlpha: false, isPlanar: false,
      colorSpaceName: .deviceRGB,
      bytesPerRow: 0, bitsPerPixel: 0)!
    let thumbnail = image.representation(using: .jpeg, properties: [:])!
    var grade = Grade.dive
    grade.light = SceneLight(green: 0.7, dim: 0.1, spot: 0, haze: 0.3, blue: 0.32)
    grade.curve = [
      GradeKey(
        at: 1, scale: 1, warmth: 0.12, water: 0, contrast: 0, detail: 0, exposure: 0, cut: false)
    ]
    func scene(_ grade: Grade) -> ReelProposal.Cut {
      ReelProposal.Cut(
        source: 1, frames: 180, center: 3, start: 1, span: 6,
        title: "Черепаха", focus: "single", accent: "warm", box: [0.1, 0.2, 0.5, 0.9], reef: [],
        thumbnail: thumbnail, photo: false, grade: grade)
    }
    let legacy = ReelProposal(summary: "На рифе", ending: "fade", sound: false, shots: [scene(grade)])
    let coral = CoralPatch(id: 1, outline: [-0.1, 0.2, 0.3, 0.2, 0.2, 0.4], strength: 0.8)
    grade.curve?[0].corals = [coral]
    let selection = Colony(tint: .violet, anchor: 2,
      path: [ColonyKey(at: 2, x: 0.3, y: 0.7, w: 0.2, h: 0.1, exclusions: [68,118,84,130])],
      contour: ColonyContour(points: [0.1,0, 1,0, 1,1, 0,1], light: 0.61, blue: 0.04, red: 0.02))
    grade.colonies = [selection]
    grade.curve?[0].accents = [DetailRegion(
      id: 1, kind: .fish, x: 0.3, y: 0.4, w: 0.2, h: 0.3, strength: 0.5)]
    var cut = scene(grade)
    cut.detailMix = DetailMix(fish: 0.31, tints: ["fish": .amber])
    let primary = Actor(
      name: "Рыба", box: cut.box, palette: "amber", accent: "warm", confidence: 85, strength: 0.72)
    let secondary = Actor(
      name: "Сосед", box: [0.61, 0.3, 0.8, 0.65], palette: "silver",
      accent: "neutral", confidence: 90, strength: 0.9)
    cut.actors = [primary, secondary]
    cut.habitat = "none"
    cut.layers = [
      ColorPart(
        owner: 2, part: "mark", palette: "blue", rgb: [0.1, 0.5, 0.75],
        box: [0.05, 0.15, 0.7, 0.85], strength: 0.6)
    ]
    let bounds = cut.layers![0].searchArea(in: cut)
    precondition(bounds.count == 4)
    precondition(cut.layers![0].searchArea(in: WholeScene(cut)) == bounds)
    var tinted = secondary
    for name in Actor.palettes {
      tinted.choosePalette(name)
      precondition(tinted.palette == name && tinted.confidence == 100)
      precondition(tinted.strength == secondary.strength)
      precondition(tinted.accent == (["amber","olive","red"].contains(name)
        ? "warm" : ["blue","teal","violet"].contains(name) ? "cool" : "neutral"))
    }
    for (a, b) in zip(bounds, [0.6195, 0.3525, 0.743, 0.5975]) {
      precondition(abs(a - b) < 1e-6)
    }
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
    precondition(options.reefLook == .reefVivid)
    precondition(options.previewGrade(cut, result: true).detailMix?.fish == 0.31)
    precondition(options.previewGrade(cut, result: false).colonies == nil)
    precondition(options.previewGrade(cut, result: true).reefLook == .reefVivid)
    precondition(options.previewGrade(cut, result: true).vividFilm == true)
    precondition(options.previewGrade(cut, result: false).vividFilm != true)
    precondition(options.previewGrade(cut, result: false).reefLook == nil)
    var fixedOptions = options
    fixedOptions.adaptive = false
    var moving = cut
    moving.grade.curve?.append(GradeKey(
      at: 2, scale: 0.5, warmth: 0.7, water: 0, contrast: 0, detail: 0, exposure: 0, cut: false,
      accents: [DetailRegion(id: 1, kind: .fish, x: 0.7, y: 0.4, w: 0.2, h: 0.3, strength: 0.5)]))
    let fixed = fixedOptions.previewGrade(moving, result: true).resolved(at: 1.5)
    precondition(fixed.amount == grade.amount && fixed.warmth == grade.warmth)
    precondition(abs(fixed.accents![0].x - 0.5) < 1e-6)
    precondition(fixed.sampleTime == 1.5)
    precondition(fixedOptions.previewGrade(moving, result: false).curve == nil)
    precondition(options.previewGrade(moving, result: true).resolved(at: 1.5).warmth > fixed.warmth)
    var wreck = cut
    wreck.habitat = "wreck"
    precondition(options.previewGrade(wreck, result: true).reefLook == nil)
    precondition(options.previewGrade(wreck, result: true).vividFilm != true)
    options.zones = false
    precondition(options.previewGrade(cut, result: true).reefLook == nil)
    options.zones = true
    options.prompt = "Спокойный план"
    options.reefPower = 0.2
    let doc = try SavedPlan(files: files, options: options, proposal: plan)
    let url = folder.appendingPathComponent("plan.json")
    let first = try SavedPlan(files: files, options: options, proposal: legacy)
    var v1 = try JSONSerialization.jsonObject(with: JSONEncoder().encode(first)) as! [String: Any]
    v1["version"] = 1
    var oldOptions = v1["options"] as! [String: Any]
    oldOptions.removeValue(forKey: "reefLook")
    oldOptions.removeValue(forKey: "detailMix")
    v1["options"] = oldOptions
    try JSONSerialization.data(withJSONObject: v1).write(to: url)
    let old = try SavedPlan.read(url)
    precondition(old.options.reefLook == nil && old.options.detailMix == nil)
    precondition(old.version == 1 && old.proposal.shots[0].actors == nil)
    precondition(old.proposal.shots[0].turtleLook == nil && old.proposal.shots[0].showsTurtleLooks)
    precondition(!cut.showsTurtleLooks)
    var turtles = legacy
    turtles.shots = [scene(grade), scene(grade), scene(grade)]
    turtles.shots[0].colorLocked = true
    turtles.shots[0].turtleLook = .seabed
    turtles.shots[1].turtleLook = .shell
    let selected = try SavedPlan(files: files, options: options, proposal: turtles)
    try JSONEncoder().encode(selected).write(to: url)
    let loaded = try SavedPlan.read(url)
    precondition(loaded.proposal.shots[0].colorLocked == true)
    precondition(loaded.proposal.shots.map(\.turtleLook) == [.seabed, .shell, nil])
    let colour = Studio()
    colour.restore(loaded, files)
    let full = colour.wholeSettings(for: files[1], target: url)
    precondition(full.scenes[0].colorLocked == true)
    precondition(full.analysis && full.review && full.zones && full.adaptive)
    precondition(full.launchResolve == colour.launchResolve)
    precondition(full.studio.closeResolve && full.studio.compare)
    let savedDepth = colour.useDepth
    colour.useDepth = true
    for draft in [false,true] {
      let whole = colour.wholeSettings(for: files[1], target: url, preview: draft)
      let montage = colour.finishingOptions(preview: draft)
      precondition(whole.studio.depth && montage.depth)
      precondition(whole.studio.preview == draft && montage.preview == draft)
      precondition(whole.studio.closeResolve == !draft && montage.closeResolve == !draft)
      precondition(whole.scenes[0].colorLocked == true)
    }
    colour.useDepth = savedDepth
    let dest = folder.appendingPathComponent("test.mp4")
    let checked = try MontageOutput(destination: dest, automatic: false, launchResolve: false)
    let bytes = Data([8,7,1])
    try bytes.write(to: checked.movie)
    let backup = checked.keepVerifiedMovie()
    precondition(backup?.lastPathComponent == "AquaLens-Verified.mp4")
    precondition((try? Data(contentsOf: backup!)) == bytes)
    precondition(checked.keepVerifiedMovie() == nil)
    let proof = checked.directory.appendingPathComponent("AquaLens-Best-Preview.mp4")
    try bytes.write(to: proof)
    let paused = checked.directory.appendingPathComponent("paused.json")
    try Data(#"{"message":"Проверка времени","needsAccess":false,"bestPreview":"samples"}"#.utf8)
      .write(to: paused)
    precondition(colour.pausedFinish(in: checked.directory, retry: { _ in }))
    precondition(colour.bestPreview == proof && colour.retryFinish != nil)
    colour.error = nil
    colour.retryFinish = nil
    colour.bestPreview = nil
    colour.wholeReview = false
    let pinned = colour.wholeSettings(for: files[1], target: url, last: false)
    precondition(pinned.review && !pinned.studio.compare && !pinned.studio.closeResolve)
    colour.wholeReview = true
    precondition(full.scenes.map(\.turtleLook) == [.seabed, .shell, nil])
    precondition(full.scenes[0].grade?.colonies == [selection])
    let preview = colour.wholePreviewGrade(full.scenes[0], base: .free, colonies: [], details: true)
    let reference = ReelOptions().previewGrade(loaded.proposal.shots[0], result: true)
    precondition(preview == reference)
    precondition(full.scenes[1].guide(full.tuning, reefLook: .reefVivid).reefPower == 0)
    precondition(colour.scenes(for: files[0]).scenes.isEmpty)
    // Whole-video settings may not contain paths to other sources, thumbnails or the brief.
    let payload = String(decoding: try JSONEncoder().encode(full), as: UTF8.self)
    precondition(!payload.contains(files[0].path) && !payload.contains("thumbnail")
      && !payload.contains("prompt") && payload.contains("turtleLook"))
    let marked = WholeScene(at: 7.5, box: [0.2,0.15,0.8,0.9], duration: 42, cuts: [3,7,10])
    precondition(marked.start == 7 && marked.end == 10 && marked.canGradeTurtle)
    var hidden = marked
    hidden.actors?[0].strength = 0
    precondition(hidden.guide(full.tuning, reefLook: .reefVivid).turtleLook == nil)
    let marks = SourceScenes(version: SourceVersion(files[0]), scenes: [marked])
    precondition(marks.index(at: 7.5) == 0 && marks.index(at: 10) == nil && marks.index(at: 6) == nil)
    colour.colourScenes[files[0]] = marks
    precondition(colour.scenes(for: files[0]).scenes.first?.turtleLook == .shell)
    colour.reelFiles = [files[1]]
    precondition(colour.colourScenes[files[0]] == nil)
    let hard = FullMap.Window(start: 1, span: 6, zones: nil, hardStart: true, hardEnd: true)
    precondition(hard.weight(1, duration: 9) == 1 && hard.weight(7, duration: 9) == 0)
    let soft = FullMap.Window(start: 1, span: 6, zones: nil)
    precondition(soft.weight(1, duration: 9) == 0 && soft.weight(4, duration: 9) == 1)
    turtles.shots[0].actors = [primary, secondary]
    let ambiguous = try SavedPlan(files: files, options: options, proposal: turtles)
    try JSONEncoder().encode(ambiguous).write(to: url)
    precondition((try? SavedPlan.read(url)) == nil)
    let data = try JSONEncoder().encode(doc)
    precondition(!String(decoding: data, as: UTF8.self).contains(folder.lastPathComponent))
    try data.write(to: url)
    let copy = try SavedPlan.read(url)
    precondition(copy.version == 2 && copy.options == options)
    precondition(copy.proposal.review?.agent == .astra && copy.proposal.hero == primary.name)
    precondition(copy.proposal.shots[0].actors == [primary, secondary])
    precondition(copy.proposal.shots[0].layers == cut.layers)
    precondition(copy.match(files.reversed()) == files)
    precondition(copy.match([files[0]]) == nil)
    precondition(copy.proposal.shots[0].grade == grade)
    let restored = copy.options.previewGrade(copy.proposal.shots[0], result: true)
    precondition(restored.resolved(at: 1).corals == [coral])
    precondition(restored.colonies == [selection] && restored.detailMix == cut.detailMix)
    var invalidMix = DetailMix()
    invalidMix.spots = 1.5
    precondition(!invalidMix.valid)
    precondition(copy.proposal.shots[0].accent == "warm")
    // Длинная поездка. Сохраняются и сцены после 30-й, и замечания к ним.
    var trip = plan
    var entry = try JSONSerialization.jsonObject(with: JSONEncoder().encode(cut)) as! [String: Any]
    entry["frames"] = 90
    entry["span"] = 3
    let short = try JSONDecoder().decode(
      ReelProposal.Cut.self, from: JSONSerialization.data(withJSONObject: entry))
    trip.shots = Array(repeating: short, count: 58)
    let notes = Array(repeating: "Проверено", count: 58)
    trip.review = DirectorReport(agent: .qwen, steps: plan.review!.steps, note: "",
                                 changes: notes, warnings: notes)
    let big = try SavedPlan(files: files, options: options, proposal: trip)
    try JSONEncoder().encode(big).write(to: url)
    let readTrip = try SavedPlan.read(url)
    precondition(readTrip.proposal.shots.count == 58 && readTrip.proposal.length == 174)
    trip.shots = Array(repeating: short, count: maxReelScenes+1)
    let invalid = try SavedPlan(files: files, options: options, proposal: trip)
    try JSONEncoder().encode(invalid).write(to: url)
    precondition((try? SavedPlan.read(url)) == nil)
    var malformed = try JSONSerialization.jsonObject(with: data) as! [String: Any]
    var proposal = malformed["proposal"] as! [String: Any]
    let shots = proposal["shots"] as! [[String: Any]]
    var badGrade = shots[0]["grade"] as! [String: Any]
    var badTrack = badGrade
    var curve = badTrack["curve"] as! [[String: Any]]
    curve[0]["corals"] = [["id": 1, "outline": [0, 1, 0, 1, 0], "strength": 0.8]]
    badTrack["curve"] = curve
    badGrade["light"] = ["green": 1.6, "dim": 0.2, "spot": 0.0, "haze": 0.1]
    let actors = shots[0]["actors"] as! [[String: Any]]
    let key = (shots[0]["layers"] as! [[String: Any]])[0]
    for (key, value) in [
      ("frames", Int.max as Any), ("span", 600), ("source", -1), ("start", 6),
      ("box", [0, 0, 2, 2]), ("thumbnail", "AA=="), ("actors", actors + actors),
      ("grade", badGrade), ("grade", badTrack), ("confidence", 101),
      ("habitat", "invalid"), ("layers", [key, key, key, key]),
      ("layers", [key.merging(["owner": 3]) { _, new in new }]),
      ("layers", [key.merging(["rgb": [1, 0, 2]]) { _, new in new }]),
      ("layers", [key.merging(["box": [0.7, 0.2, 0.3, 0.8]]) { _, new in new }]),
      ("layers", [key.merging(["part": "metal"]) { _, new in new }]),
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
    precondition(s.agent == .qwen && !s.editingReel && !s.analyzing)
    s.agent = .astra
    precondition(
      agentProcess(s.agent).environment?["AQUALENS_AGENT"] == "gpt-6.3-astra")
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
      "Проверены импорт, защита исходников и копий, настройки, запись и чтение плана, некорректные данные."
    )
  }
}
