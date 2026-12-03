"""Render an independent offline HTML report; never modify the frozen demo."""
from html import escape
from urllib.parse import urlparse

from .source_catalog import catalog


def e(value):
    return escape(str(value) if value is not None else "Нет данных", quote=True)


def link(url, label):
    if isinstance(url, str) and urlparse(url).scheme == "https":
        return f'<a href="{e(url)}" rel="noopener noreferrer">{e(label)}</a>'
    return e(label)


def render(batch):
    out = ['<!doctype html><html lang="ru"><meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width,initial-scale=1">',
           '<title>PharmaRadar Commercial</title><style>body{font:16px system-ui;max-width:1100px;margin:30px auto;padding:0 16px;color:#183148}table{border-collapse:collapse;width:100%;font-size:14px}td,th{border-bottom:1px solid #ddd;text-align:left;padding:8px;vertical-align:top;overflow-wrap:anywhere}section{margin:30px 0;padding:18px;border:1px solid #cad4df;border-radius:8px}summary{cursor:pointer;font-weight:600}small{color:#546477}a{color:#176193}.warn{background:#fff4d8;padding:12px}.pill{display:inline-block;padding:2px 7px;border-radius:12px;background:#edf1f5;font-size:12px}</style>',
           '<h1>PharmaRadar · коммерческие данные</h1>',
           f'<p>Рейтинг: {e(batch.get("ranking_source"))} · тип: {e(batch.get("ranking_type"))} · дата: {e(batch.get("ranking_date"))}</p>',
           '<p class="warn">Предварительный отчёт. Поисковые совпадения требуют проверки. Число участников испытания не является размером рынка. Реестровая предельная цена не равна будущей чистой цене производителя.</p>']
    inventory = catalog()
    out += ['<details><summary>Российские источники и готовность интеграции</summary>',
            '<p>Это реестр покрытия в коде, не проверка доступности сайтов в реальном времени.</p>',
            '<table><tr><th>Источник</th><th>Роль</th><th>Статус</th><th>Ограничение</th></tr>']
    for source in inventory["sources"]:
        out.append(f'<tr><td>{link(source.get("url"),source["name"])}</td><td>{e(source["role"])}</td><td>{e(source["implementation"])}</td><td>{e(source["limitation"])}</td></tr>')
    out.append('</table></details>')
    for row in batch.get("programs", []):
        nct = row.get("nct")
        title = row.get("label") or row.get("id")
        if nct:
            title = f'{e(title)} · {link("https://clinicaltrials.gov/study/"+nct,nct)}'
        else:
            title = e(title)
        rank = f'№ {e(row.get("rank"))}' if row.get("rank") is not None else "Без места в рейтинге"
        score = f' · клинический балл {e(row.get("clinical_score"))}' if row.get("clinical_score") is not None else ""
        out += [f'<section><h2>{rank} · {title}{score}</h2>',
                f'<p>Показание: {e(row.get("indication"))}</p>']
        discovery = row.get("discovery")
        if discovery:
            cohort = discovery.get("cohort", {})
            out += [f'<p>Состояния протокола: {e(", ".join(cohort.get("conditions") or []))}</p>',
                    f'<p>Возраст: {e(cohort.get("age_min"))} – {e(cohort.get("age_max"))}; пол: {e(cohort.get("sex"))}; здоровые добровольцы: {e(cohort.get("healthy_volunteers"))}</p>',
                    f'<details><summary>Критерии протокола</summary><p>{e(cohort.get("eligibility"))}</p></details>']
            context = cohort.get("cohort_context", [])
            out.append(f'<details><summary>Распознанные квалификаторы когорты ({len(context)})</summary>')
            if context:
                out.append('<table><tr><th>Тип</th><th>Значение</th><th>Источник и цитата</th></tr>')
                for item in context:
                    refs = " · ".join(f'{e(ref.get("field"))}: {e(ref.get("quote"))}' for ref in item.get("evidence", []))
                    out.append(f'<tr><td>{e(item.get("kind"))}</td><td>{e(item.get("value"))}</td><td>{refs}</td></tr>')
                out.append('</table>')
            else:
                out.append('<p>Квалификаторы не извлечены; это не означает, что ограничений нет.</p>')
            out.append('</details>')
            source = cohort.get("source", {})
            out.append(f'<small>ClinicalTrials.gov snapshot: {e(source.get("retrieved_at"))}; SHA-256 {e(source.get("sha256"))}</small>')
            out += ['<details><summary>Журнал поиска</summary><table><tr><th>Показатель</th><th>Состояние</th><th>Найдено</th><th>Просмотрено</th></tr>']
            for task in discovery.get("searches", []):
                out.append(f'<tr><td>{e(task.get("parameter"))} · {e(task.get("condition"))}</td><td>{e(task.get("status"))}</td><td>{e(task.get("hit_count", task.get("error")))}</td><td>{e(task.get("articles_scanned"))}</td></tr>')
            out.append('</table>')
            unsearched = discovery.get("unsearched", [])
            out.append(f'<p>Не выполнено запросов: {len(unsearched)} из-за лимита поиска.</p>')
            if unsearched:
                out.append('<details><summary>Не выполненные запросы</summary><ul>')
                for task in unsearched:
                    out.append(f'<li>{e(task.get("parameter"))} · {e(task.get("condition"))}</li>')
                out.append('</ul></details>')
            out.append('</details>')
            hits = discovery.get("evidence_candidates", [])
            out.append(f'<details><summary>Численные фрагменты-кандидаты ({len(hits)}) — не рыночные оценки</summary>')
            if hits:
                out.append('<table><tr><th>Показатель и значение</th><th>Контекст источника</th><th>География</th></tr>')
                for hit in hits:
                    identifiers = " · ".join(
                        f"{label} {hit[key]}" for label, key in (("DOI", "doi"), ("PMID", "pmid"))
                        if hit.get(key)
                    )
                    source_label = f'{hit.get("article_title") or "Публикация"} · {hit.get("publication_year") or "год неизвестен"}'
                    if identifiers:
                        source_label += " · " + identifiers
                    out.append(f'<tr><td>{e(hit.get("parameter"))}: <b>{e(hit.get("raw_value"))}</b></td><td>{link(hit.get("url"),source_label)}<p>{e(hit.get("quote"))}</p></td><td>{ "Россия упомянута в этом предложении" if hit.get("russia_mentioned") else "Россия в этом предложении не упомянута" }</td></tr>')
                out.append('</table>')
            else:
                out.append('<p>Численные фрагменты не найдены в просмотренных аннотациях. Это не доказывает отсутствие данных.</p>')
            out.append('<p><small>Фрагменты и SHA-256 ответа сохранены в локальном JSON. Проверяйте лицензию и первоисточник перед коммерческим использованием.</small></p></details>')
        else:
            out.append('<p class="warn">Клинический протокол или поиск не получен. Размер когорты неизвестен.</p>')

        if row.get("price_evidence"):
            out.append('<details><summary>Предельные цены аналогов без НДС</summary><table><tr><th>МНН и бренд</th><th>Форма</th><th>Цена ₽</th><th>Статус</th></tr>')
            for group in row["price_evidence"]:
                for price in group["result"]["rows"]:
                    out.append(f'<tr><td>{link(price.get("registry_url"),(price.get("inn") or "")+" / "+(price.get("brand") or ""))}</td><td>{e(price.get("presentation"))}</td><td>{e(price.get("ceiling_rub_ex_vat"))}</td><td>{e(price.get("status_label"))}</td></tr>')
                if group["result"].get("rejected"):
                    out.append(f'<tr><td colspan="4">Строки, требующие проверки: {len(group["result"]["rejected"])}</td></tr>')
            out.append('</table><p>Предельная зарегистрированная цена не является ценой нетто, тендерной ценой или прогнозом цены нового препарата.</p></details>')

        out.append('<h3>Финансовые сценарии</h3><table><tr><th>Сценарий</th><th>Когорты / курсы</th><th>Единицы в год</th><th>Выручка ₽</th><th>Операционный остаток ₽</th><th>Пробелы</th></tr>')
        for name, result in row.get("scenarios", {}).items():
            v = result or {}
            out.append(f'<tr><td>{e(name)}</td><td>{e(v.get("starts_annual"))} {e(v.get("starts_annual_unit"))}</td><td>{e(v.get("units_annual"))}</td><td>{e(v.get("revenue_annual"))}</td><td>{e(v.get("operating_balance_annual"))}</td><td>{e(", ".join(v.get("missing", [])) if result else "Нет входных данных")}</td></tr>')
        out.append('</table><h3>Коммерческие маршруты — проверка готовности доказательств</h3>')
        commercial = row.get("commercial", {})
        out.append(f'<p>Следующее действие: <b>{e(commercial.get("recommended_action"))}</b> · экономика: {e(commercial.get("economics_status"))}</p>')
        for route in commercial.get("routes", []):
            out.append(f'<p><b>{e(route.get("action"))}</b>: <span class="pill">{e(route.get("status"))}</span>; недостаёт: {e(", ".join(route.get("missing_evidence", [])))}; блокирующие факты: {e(", ".join(route.get("blocking_evidence", [])))} </p>')
        if commercial.get("decision_limit"):
            out.append(f'<small>{e(commercial["decision_limit"])}</small>')
        for err in row.get("errors", []):
            out.append(f'<p class="warn">{e(err.get("stage"))}: {e(err.get("error"))}</p>')
        out.append('</section>')
    out.append('</html>')
    return "\n".join(out)
