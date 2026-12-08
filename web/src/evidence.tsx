import { useState, type ReactNode } from "react"
import { str, object, External } from "./shared"

const labels: Record<string, string> = {
  status: "Статус",
  source: "Источник",
  sources: "Источники",
  receipt: "Сведения о загрузке",
  source_url: "Документ",
  source_date: "Дата источника",
  publication_date: "Дата публикации",
  checked_on: "Дата проверки",
  rights_status: "Условия использования",
  license_url: "Ссылка на лицензию",
  rights_url: "Источник условий использования",
  doi: "DOI",
  pmid: "PubMed ID",
  pmcid: "PubMed Central ID",
  full_text_status: "Статус полного текста",
  full_text_url: "Полный текст",
  full_text_sha256: "SHA-256 полного текста",
  full_text_license: "Лицензия полного текста",
  full_text_rights_status: "Проверка прав полного текста",
  full_text_source: "Сведения о загрузке полного текста",
  full_text_source_outcome: "Результат обращения к источнику полного текста",
  source_outcome: "Результат обращения к источнику",
  full_text_error: "Ошибка полного текста",
  line_status: "Статус линии терапии",
  place_in_therapy: "Место в терапии",
  match_scope: "Область совпадения",
  access: "Способ доступа",
  error: "Ошибка",
  reason: "Причина",
  query: "Запрос",
  role: "Роль",
  mode: "Режим",
  coverage: "Охват",
  source_status: "Доступность источника",
  scope: "Область применимости",
  date: "Дата",
  name: "Название",
  display: "Название в каталоге",
  identity_resolution: "Поиск соответствий",
  molecule: "Молекула",
  molecule_id: "ID молекулы",
  aliases: "Синонимы",
  identifiers: "Идентификаторы",
  intervention: "Вмешательство",
  interventions: "Вмешательства",
  conditions: "Показания в протоколе",
  sha256: "SHA-256",
  retrieved_at: "Дата загрузки",
  age: "Возраст",
  severity: "Тяжесть",
  stage: "Стадия",
  prior_therapy: "Предшествующая терапия",
  biomarker: "Биомаркер",
  statement: "Формулировка",
  original: "В оригинале",
  strength: "Уровень доказательности",
  line: "Линия терапии",
  kind: "Вид",
  doc_id: "Код документа",
  inns: "МНН",
  cohort: "Когорта",
  cohort_restrictions: "Критерии отбора",
  timing: "История включения",
  section: "Раздел",
  polarity: "Направление",
  edition: "Редакция",
  registration: "Регистрация",
  actual_use: "Фактическое применение",
  review_status: "Статус проверки",
  warning: "Ограничение",
  limitations: "Ограничения",
  documents: "Документы",
  catalogs: "Каталоги",
  discovery: "Поиск сведений",
  protocolSection: "Протокол",
  identificationModule: "Номер и название",
  statusModule: "Статус и даты",
  sponsorCollaboratorsModule: "Спонсор и партнёры",
  conditionsModule: "Заболевания",
  descriptionModule: "Описание",
  designModule: "Дизайн",
  armsInterventionsModule: "Группы и вмешательства",
  outcomesModule: "Конечные точки",
  eligibilityModule: "Критерии включения",
  contactsLocationsModule: "Контакты и места проведения",
  moreInfoModule: "Дополнительная информация",
  referencesModule: "Публикации",
  resultsSection: "Результаты",
  hasResults: "Результаты опубликованы",
  derivedSection: "Индексация",
  adverseEventsModule: "Нежелательные явления",
  outcomeMeasuresModule: "Результаты по конечным точкам",
  participantFlowModule: "Движение участников",
  baselineCharacteristicsModule: "Исходные характеристики",
  registry: "Поиск в реестре",
  global_literature: "Публикации",
  russian_market_evidence: "Российский рынок",
  indication_inventory: "Показания",
  deferred_indications: "Не вошли в досье",
  review_gates: "Экспертная проверка",
  review_packet: "Условия допуска",
  search_terms: "Поисковые термины",
  evidence: "Подтверждающие сведения",
  searches: "Запросы",
  candidate_matches: "Возможные совпадения",
  exact_matches: "Точные совпадения",
  candidate: "Вещество и показание",
  scenarios: "Сценарии",
  financial_inputs: "Предпосылки расчёта",
  inputs: "Исходные данные",
  calculation: "Расчёт",
  population_context: "Популяция",
  epidemiology_candidates: "Эпидемиология",
  price_anchors: "Ценовые ориентиры",
  source_coverage: "Охват источников",
  sensitivity: "Анализ чувствительности",
  next_action: "Следующий шаг",
  missing_reason: "Чего не хватает",
  indication: "Показание",
  anchor_nct: "Опорное исследование",
  alternative_ncts: "Другие протоколы",
  applicability: "Применимость",
  selected: "Выбранная запись",
  candidates: "Кандидаты",
  identity: "Идентификация",
  market: "Рынок",
  patient_forecast: "Прогноз численности пациентов",
  financial_model: "Финансовая модель",
  cashflow: "Денежные потоки",
  patient_revenue: "Пациенты и выручка",
}
export const terms: Record<string, string> = {
  source_unavailable: "Источник недоступен",
  timeout: "Таймаут",
  downloaded: "Загружен из сети",
  cache: "Проверенный кеш",
  stale: "Проверенный кеш · обновление не удалось",
  source_budget_exhausted: "Бюджет обращений к источнику исчерпан",
  no_results: "Нет результатов",
  needs_manual_review: "Требуется проверка",
  found: "Найдены сведения",
  found_metadata_only: "Найдены только метаданные",
  indexed_verified: "Рекомендация проверена",
  source_checked_needs_clinical_review: "Сверено с источником · нужна клиническая проверка",
  manual_source_checked_directive: "Положение сверено с источником",
  candidate: "Кандидат для проверки",
  benchmark: "Справочное свидетельство",
  verified: "Подтверждено",
  unconfirmed: "Не подтверждено",
  incompatible: "Несовместимо",
  pending: "Ожидает проверки",
  error: "Ошибка",
  partial: "Частичный охват",
  insufficient_evidence: "Недостаточно данных",
  preliminary_not_approved: "Предварительно",
  unresolved: "Не установлено",
  not_found_in_checked_edition: "В проверенной редакции не найдено",
  not_found_in_checked_search: "В проверенном поиске совпадений нет",
  first_documented_mention: "Самое раннее найденное упоминание",
  first_documented_initial_therapy_option: "Самое раннее найденное включение как вариант начальной терапии",
  edition_only_first_inclusion_unknown: "Дата первого включения неизвестна · показана проверенная редакция",
  already_recommended_in_edition: "Рекомендация присутствует в проверенной редакции · история не установлена",
  permission_required_no_derivative_extraction: "Требуется разрешение · текст не извлечён",
  "CC_BY_NC_ND_4.0_metadata_only_no_derivative_extraction": "CC BY-NC-ND 4.0 · сохранены только метаданные",
  CC_BY_NC_ND_metadata_only_no_derivative_extraction: "CC BY-NC-ND · сохранены только метаданные",
  publisher_permission_required_no_derivative_extraction: "Требуется разрешение издателя · текст не извлечён",
  publisher_license_not_verified_metadata_only: "Лицензия издателя не проверена · только метаданные",
  article_license_verified: "Лицензия статьи проверена",
  not_confirmed: "Права не подтверждены",
  not_checked: "Права не проверялись",
  not_requested: "Полный текст не запрашивался",
  not_available_or_not_open_access: "Полный текст недоступен по разрешённому каналу",
  public_full_text_available_pending_runtime_fetch: "Полный текст доступен · загрузка ещё не проверена",
  machine_extracted_needs_clinical_review: "Извлечено из полного текста · нужна клиническая проверка",
  not_stated_in_source: "Не указана в источнике",
  not_extracted: "Не извлечена",
  active_trial_comparator: "Активный препарат сравнения",
  background_therapy: "Фоновая терапия",
  placebo: "Плацебо",
  potential_market_alternative: "Возможная рыночная альтернатива",
  cointervention_unverified: "Сопутствующее вмешательство, роль не проверена",
  guideline_option: "Вариант из рекомендаций",
  negative: "Отрицательная",
  positive: "Положительная",
  mixed_evidence: "Сведения расходятся",
  possible_conflict: "Возможное противоречие",
  experimental: "Экспериментальная группа",
  comparator: "Препарат сравнения",
  unknown: "Не установлено",
}
export const term = (v: unknown) => (Object.hasOwn(terms, String(v)) ? terms[String(v)] : str(v))
const title = (k: string) => (Object.hasOwn(labels, k) ? labels[k] : k)
function Value({ v }: { v: unknown }) {
  if (typeof v === "string" && /^https?:\/\//i.test(v)) return <External url={v}>{v}</External>
  return <span title={str(v, "")}>{term(v)}</span>
}
export function Fold({
  label,
  children,
  open = false,
}: {
  label: ReactNode
  children: ReactNode
  open?: boolean
}) {
  const [show, set] = useState(open)
  return (
    <details
      open={show}
      onToggle={(e) => {
        if (e.target === e.currentTarget) set(e.currentTarget.open)
      }}
    >
      <summary>{label}</summary>
      {show && children}
    </details>
  )
}
export function Tree({ value }: { value: unknown }) {
  const [limit, set] = useState(40)
  if (!value || typeof value !== "object") return <Value v={value} />
  const list = Array.isArray(value)
  const entries = Object.entries(value)
  if (!entries.length) return <span className="muted">Нет записей</span>
  return (
    <div className="tree">
      {entries.slice(0, limit).map(([k, v]) => {
        const item = object(v)
        const label = list
          ? Number(k) +
            1 +
            ". " +
            str(
              item.name ||
                item.label ||
                item.display ||
                item.title ||
                item.inn ||
                item.nct ||
                item.indication ||
                item.original ||
                item.id ||
                item.year,
              "",
            ).slice(0, 180)
          : title(k)
        return v && typeof v === "object" ? (
          <Fold
            key={k}
            label={
              <span title={k}>
                {label} {Array.isArray(v) ? <span className="caption">· {v.length}</span> : null}
              </span>
            }
          >
            <Tree value={v} />
          </Fold>
        ) : (
          <div key={k} className="line py-2 whitespace-pre-wrap">
            <span title={k} className="muted mr-3">
              {label}
            </span>
            <Value v={v} />
          </div>
        )
      })}
      {entries.length > limit && (
        <button className="btn my-2" onClick={() => set(limit + 40)}>
          Показать ещё
        </button>
      )}
    </div>
  )
}
export function Evidence({ value, label, open }: { value: unknown; label: string; open?: boolean }) {
  return (
    <div className="tree">
      <Fold label={label} open={open}>
        <Tree value={value} />
      </Fold>
    </div>
  )
}
