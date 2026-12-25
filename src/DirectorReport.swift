import SwiftUI

struct DirectorReport: Codable {
  struct Step: Codable {
    let stage, detail: String
    let calls: Int
    let seconds: Double
  }
  var agent: AnalysisAgent? = nil
  let steps: [Step]
  let note: String
  let changes, warnings: [String]

  var valid: Bool {
    steps.count == 5
      && steps.allSatisfy {
        $0.stage.count <= 40 && $0.detail.count <= 400 && $0.calls >= 1 && $0.seconds >= 0
      } && note.count <= 300
      && changes.count <= maxReelScenes && warnings.count <= 2 * maxReelScenes + 40
      && (changes + warnings).allSatisfy { $0.count <= 300 }
  }
}

struct PlanningProgress: View {
  let status: String
  let agent: AnalysisAgent
  let names = ["Исследователь", "Режиссёр", "Колорист", "Монтажёр", "Критик"]
  var current: Int? {
    guard let first = status.first?.wholeNumberValue, (1...5).contains(first),
      status.hasPrefix("\(first)/5")
    else { return nil }
    return first
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 15) {
      if let current {
        ForEach(names.indices, id: \.self) { i in
          HStack(spacing: 12) {
            if i == current - 1 {
              ProgressView().controlSize(.small).frame(width: 20)
            } else {
              Image(systemName: i < current ? "checkmark.circle.fill" : "\(i+1).circle")
                .frame(width: 20).foregroundStyle(i < current ? aqua : Color.secondary)
            }
            Text(names[i]).fontWeight(i == current - 1 ? .semibold : .regular)
              .foregroundStyle(i < current ? Color.primary : Color.secondary)
          }
        }
        Divider()
      } else {
        ProgressView()
      }
      Text(status).font(.headline).fixedSize(horizontal: false, vertical: true)
      Text("\(agent.label). После анализа можно будет проверить и изменить план.")
        .foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
    }.padding(.horizontal, 12).frame(maxWidth: .infinity, maxHeight: .infinity)
  }
}

struct ReportSheet: View {
  let plan: ReelProposal
  let report: DirectorReport
  @Environment(\.dismiss) private var dismiss
  var body: some View {
    VStack(alignment: .leading, spacing: 14) {
      HStack {
        Text("Как собран план").font(.title2.bold())
        Spacer()
        Text((report.agent ?? .qwen).label).foregroundStyle(aqua)
      }
      if let hero = plan.hero {
        Label(hero, systemImage: "scope").font(.headline)
      }
      Divider()
      ScrollView {
        VStack(alignment: .leading, spacing: 14) {
          ForEach(report.steps.indices, id: \.self) { i in
            let step = report.steps[i]
            VStack(alignment: .leading, spacing: 4) {
              HStack {
                Text("\(i+1). \(step.stage)").font(.headline)
                Spacer()
                Text(String(format: "%.0f с", step.seconds)).monospacedDigit().foregroundStyle(aqua)
              }
              Text(step.detail).foregroundStyle(.secondary)
            }
          }
          if !report.note.isEmpty { Text(report.note) }
          ForEach(report.changes.indices, id: \.self) { Text(report.changes[$0]) }
          ForEach(report.warnings.indices, id: \.self) {
            Text(report.warnings[$0]).foregroundStyle(.orange)
          }
          Divider()
          Text("Сцены").font(.headline)
          ForEach(plan.shots.indices, id: \.self) { i in
            let s = plan.shots[i]
            VStack(alignment: .leading, spacing: 4) {
              Text("\(i+1). \(s.title)").fontWeight(.semibold)
              Text(String(format: "Запись №%d · начало %02d:%04.1f · длина %.1f с",
                          s.source + 1, Int(s.start / 60), s.start.truncatingRemainder(dividingBy: 60),
                          Double(s.frames) / 30))
                .font(.callout).foregroundStyle(.secondary).monospacedDigit()
              Text(
                ([s.event, s.look].compactMap { $0 } + (s.conditions ?? [])).joined(
                  separator: " · ")
              )
              .foregroundStyle(.secondary)
              ForEach(Array((s.actors ?? []).enumerated()), id: \.offset) { _, a in
                Text("\(a.name) · \(a.paletteName)").foregroundStyle(aqua)
              }
            }
          }
          Text(
            "Оттенки и поведение оценены по выборке кадров. Цвет при потере канала приблизительный. Отчёт относится к плану до ручных правок."
          )
          .font(.callout).foregroundStyle(.secondary)
        }.frame(maxWidth: .infinity, alignment: .leading).padding(.trailing, 10)
      }
      HStack {
        Spacer()
        Button("Готово") { dismiss() }.keyboardShortcut(.cancelAction).controlSize(.large)
      }
    }.padding(22).frame(width: 550, height: 580).preferredColorScheme(.dark)
  }
}

extension Actor {
  var paletteName: String { Self.title(palette) }
  static func title(_ palette: String) -> String {
    switch palette {
    case "silver": return "Серебристый"
    case "amber": return "Янтарный"
    case "olive": return "Оливковый"
    case "red": return "Красный"
    case "blue": return "Синий"
    case "teal": return "Бирюзовый"
    case "violet": return "Фиолетовый"
    default: return "Естественный"
    }
  }
}
