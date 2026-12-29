import AVFoundation
import SwiftUI
import UniformTypeIdentifiers

// Файл плана содержит монтажные решения, настройки и маленькие миниатюры.
// Путь к видео всегда берём из явного выбора пользователя, никогда из документа.
struct SavedPlan: Codable {
  struct Source: Codable, Hashable {
    let name: String
    let bytes: Int

    init(_ url: URL) throws {
      guard url.isFileURL, let size = SourceVersion(url).size, size > 0 else {
        throw Failure.message("Нет доступа к видео «\(url.lastPathComponent)».")
      }
      name = url.lastPathComponent
      bytes = size
    }
  }

  let version: Int
  let sources: [Source]
  let options: ReelOptions
  let proposal: ReelProposal

  init(files: [URL], options: ReelOptions, proposal: ReelProposal) throws {
    version = 2
    sources = try files.map(Source.init)
    self.options = options
    self.proposal = proposal
    guard !sources.isEmpty, Set(sources).count == sources.count else {
      throw Failure.message("Есть файлы с одинаковым именем и размером. Уточни список исходников.")
    }
  }

  func match(_ urls: [URL]) -> [URL]? {
    var selected = [Source: URL]()
    for url in urls {
      guard let key = try? Source(url), selected[key] == nil else { return nil }
      selected[key] = url
    }
    let ordered = sources.compactMap { selected[$0] }
    return ordered.count == sources.count ? ordered : nil
  }

  static func read(_ url: URL) throws -> SavedPlan {
    guard let size = SourceVersion(url).size, size > 0, size <= 8 * 1024 * 1024 else {
      throw Failure.message("Выбери файл плана AquaLens в формате JSON.")
    }
    let doc = try JSONDecoder().decode(SavedPlan.self, from: Data(contentsOf: url))
    guard (1...2).contains(doc.version), !doc.sources.isEmpty,
      Set(doc.sources).count == doc.sources.count,
      doc.sources.allSatisfy({ !$0.name.isEmpty && !$0.name.contains("/") && $0.bytes > 0 }),
      doc.options.prompt.count <= 1000, (5...180).contains(doc.options.seconds),
      doc.options.detailMix?.valid != false,
      (0...1).contains(doc.options.subjectPower), (0...1).contains(doc.options.reefPower),
      ["crop", "blur", "keep"].contains(doc.options.stamp),
      ["hevc", "h264"].contains(doc.options.codec),
      ["cut", "slow", "fade"].contains(doc.options.ending),
      (1...maxReelScenes).contains(doc.proposal.shots.count), doc.proposal.summary.count <= 300,
      doc.proposal.review?.valid != false, (doc.proposal.hero?.count ?? 0) <= 100,
      ["fade", "slow", "cut"].contains(doc.proposal.ending),
      ["video", "photos", "mixed"].contains(doc.options.mode),
      (1...15).contains(doc.options.clip), (1...5).contains(doc.options.hold),
      doc.proposal.shots.allSatisfy({ doc.sources.indices.contains($0.source) && $0.isValid }),
      doc.proposal.length <= 180
    else { throw Failure.message("Формат или параметры плана не поддерживаются.") }
    return doc
  }
}

extension ReelProposal.Cut {
  fileprivate var isValid: Bool {
    guard (1...450).contains(frames), start >= 0, span > 0, span <= 15,
      center >= start - 0.001, center <= start + span + 0.001,
      photo ? span <= 0.151 : abs(Double(frames) / 30 - span) < 0.001,
      ["single", "school", "reef", "water"].contains(focus),
      turtleLook == nil || supportsTurtleLook,
      ["warm", "cool", "neutral"].contains(accent ?? "neutral"), title.count <= 100,
      detailMix?.valid != false, grade.detailMix?.valid != false,
      DetailRegion.valid(grade.accents), (grade.colonies?.count ?? 0) <= Colony.limit,
      Set((grade.colonies ?? []).map(\.id)).count == (grade.colonies?.count ?? 0),
      grade.colonies?.allSatisfy({ c in
        c.valid && c.path.allSatisfy { $0.at >= start - 0.001 && $0.at <= start + span + 0.001 }
      }) != false,
      grade.light?.valid != false, (actors?.count ?? 0) <= 3,
      (grade.corals ?? []).count <= 2, grade.corals?.allSatisfy(\.valid) != false,
      ColorPart.valid(layers, actors: actors?.count ?? 0, reef: reef, habitat: habitat),
      [event, subject, look].compactMap({ $0 }).allSatisfy({ $0.count <= 100 }),
      (0...100).contains(confidence ?? 0), (conditions?.count ?? 0) <= 4,
      conditions?.allSatisfy({ $0.count <= 64 }) != false,
      actors?.allSatisfy({ a in
        a.box.count == 4 && a.name.count <= 64 && Actor.palettes.contains(a.palette)
          && ["warm", "cool", "neutral"].contains(a.accent) && (0...100).contains(a.confidence)
          && (0...1).contains(a.strength)
      }) != false,
      ([box, reef] + (actors ?? []).map { $0.box }).allSatisfy({ a in
        a.isEmpty
          || (a.count == 4 && a.allSatisfy { (0...1).contains($0) }
            && a[0] < a[2] && a[1] < a[3])
      }),
      thumbnail.count < 102400, let source = CGImageSourceCreateWithData(thumbnail as CFData, nil),
      CGImageSourceGetType(source) as String? == UTType.jpeg.identifier,
      let props = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
      props[kCGImagePropertyPixelWidth] as? Int == 192,
      props[kCGImagePropertyPixelHeight] as? Int == 108,
      [grade.amount, grade.detail, grade.contrast].allSatisfy({ (0...1).contains($0) }),
      [grade.exposure, grade.warmth, grade.water].allSatisfy({ abs($0) <= 1 })
    else { return false }
    if let curve = grade.curve {
      guard curve.count <= 256 else { return false }
      var time = -1.0
      for key in curve {
        guard DetailRegion.valid(key.accents), key.light?.valid != false, key.at > time, key.at >= start - 1,
          (key.corals ?? []).count <= 2, key.corals?.allSatisfy(\.valid) != false,
          key.at <= start + span + 1,
          (0...3).contains(key.scale),
          [key.exposure, key.contrast, key.detail, key.warmth, key.water].allSatisfy({
            abs($0) <= 2
          })
        else { return false }
        time = key.at
      }
    }
    return true
  }
}

extension Studio {
  func planDocument(_ proposal: ReelProposal) throws -> SavedPlan {
    var settings = reel
    settings.seconds = limitAgent ? (validSeconds ?? 180) : 180
    settings.stamp = stamp
    settings.codec = hevc ? "hevc" : "h264"
    return try SavedPlan(files: reelFiles, options: settings, proposal: proposal)
  }

  func writePlan() {
    guard !analyzing, checkPlan(), let proposal else { return }
    let panel = NSSavePanel()
    panel.title = "Сохранить план монтажа"
    panel.allowedContentTypes = [.json]
    panel.nameFieldStringValue = "AquaLens-Plan.json"
    panel.message =
      "План сохранит миниатюры, названия файлов, пожелания и настройки. Для монтажа понадобятся исходники."
    guard panel.runModal() == .OK, let url = panel.url else { return }
    do {
      let document = try planDocument(proposal)
      try JSONEncoder().encode(document).write(to: url, options: .atomic)
      reelError = ""
    } catch {
      reelError = error.localizedDescription
    }
  }

  func readPlan() {
    guard !analyzing else { return }
    let panel = NSOpenPanel()
    panel.title = "Открыть план AquaLens"
    panel.allowedContentTypes = [.json]
    panel.allowsMultipleSelection = false
    guard panel.runModal() == .OK, let url = panel.url else { return }
    do {
      let document = try SavedPlan.read(url)
      var files = document.match(reelFiles)
      if files == nil {
        let picked = pickSources(
          "Выбери исходные видео для этого плана (\(document.sources.count)). Порядок не важен.")
        guard !picked.isEmpty else { return }
        files = document.match(picked)
      }
      guard let files else {
        throw Failure.message("Имена или размеры исходных видео не совпадают с планом.")
      }
      let durations = files.map { AVURLAsset(url: $0).duration.seconds }
      guard
        document.proposal.shots.allSatisfy({ cut in
          let t = durations[cut.source]
          return t.isFinite && cut.start + cut.span <= t + 0.001
        })
      else { throw Failure.message("Длительности записей не соответствуют плану.") }
      restore(document, files)
    } catch {
      reelError = error.localizedDescription
    }
  }

  func restore(_ document: SavedPlan, _ files: [URL]) {
    discardPlan()
    reelFiles = files
    let manual = reel
    let settings = document.options
    limitAgent = settings.seconds < 180
    lengthText = String(settings.seconds)
    reel = settings
    savedReel = manual
    hevc = settings.codec == "hevc"
    stamp = settings.stamp
    sourceVersions = files.map(SourceVersion.init)
    proposal = document.proposal
  }
}
