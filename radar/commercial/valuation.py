"""Industry phase benchmarks and a discrete, evidence-labelled commercial valuation."""
from html import escape
from math import expm1, fsum, isclose, isfinite, log1p, prod


BIO_URL = "https://go.bio.org/rs/490-EHZ-999/images/ClinicalDevelopmentSuccessRates2011_2020.pdf#page=11"
STAGES = ("Phase I", "Phase II", "Phase III", "NDA/BLA")
TRANSITIONS = (0.520, 0.289, 0.578, 0.906)
STATUSES = {"verified", "benchmark", "estimate", "scenario", "missing"}

# Label, unit, decision relevance, source to obtain, commercial impact.
FIELDS = {
    "p_global_approval": ("P(global approval)", "%", "Вероятность дойти до одобрения якорным регулятором.", "Подтверждённый регуляторный статус или независимая калиброванная оценка программы; для сценария явно назовите регулятора.", "Масштабирует шанс регистрации и продаж."),
    "p_ru_given_approval": ("P(RU registration | global approval)", "%", "Учитывает российский регуляторный маршрут.", "Регуляторная команда, требования к досье, данные по сопоставимым российским заявлениям.", "Определяет шанс доступности продукта для запуска в РФ."),
    "p_launch_given_registration": ("P(commercial launch | registration)", "%", "Учитывает барьеры между регистрацией и продажами.", "Коммерческая команда, финансирование, снабжение и доступ к каналам.", "Меняет ожидаемую выручку и шанс положительного NPV."),
    "development": ("Оставшиеся затраты на разработку", "₽", "Это будущие расходы по выбранному маршруту.", "Бюджет оставшихся работ, сметы CRO и регуляторной команды.", "Увеличивает потребность в капитале до запуска."),
    "approval_years": ("Время до регистрации в РФ", "лет", "Задаёт горизонты расходов и начала продаж.", "План разработки и регистрации с датами, согласованный с командой.", "Задержка уменьшает приведённую стоимость выручки."),
    "eligible_cohort": ("Подходящая российская когорта", "пациентов в год", "Определяет поток по полным критериям TRIUMPH‑1.", "Российский регистр или выборка с совместным учётом ИМТ, коморбидности и отсутствия диабета.", "Определяет достижимый объём и его запас относительно порога окупаемости."),
    "net_price": ("Цена нетто", "₽ / пациент-месяц", "Определяет фактическую выручку компании.", "Канальные условия, скидки, контрактные данные и ценовой анализ.", "Меняет маржу и порог требуемого охвата."),
    "penetration": ("Доля подходящей когорты, начавшая лечение", "%", "Переводит клиническую когорту в назначения.", "Данные о доступе к терапии, воронке назначений и динамике аналогов.", "Определяет объём продаж при заданной цене."),
    "treatment_months": ("Длительность лечения", "месяцев", "Определяет месяцы терапии на пациента в рыночной практике.", "Данные о продолжении терапии в реальной практике и по сопоставимым схемам.", "Меняет объём доз, выручку и переменные затраты."),
    "cogs": ("COGS", "₽ / пациент-месяц", "Задаёт себестоимость единицы терапии.", "Калькуляция производителя или предложение CMO с учётом дозировки и упаковки.", "Определяет вклад продажи в покрытие расходов."),
    "cmc_transfer": ("Затраты CMC и трансфера", "₽", "Учитывает разработку и перенос технологии производства.", "Смета CMC, коммерческие предложения площадки и перечень работ по трансферу.", "Меняет денежный порог локализации."),
    "license_upfront": ("Аванс по лицензии", "₽", "Это обязательство при заключении сделки.", "Предложение правообладателя или term sheet.", "Снижает NPV даже при срыве запуска."),
    "license_milestones": ("Платежи за этапы", "₽ при регистрации в РФ", "Фиксирует часть платежей, зависящую от события.", "График платежей с условиями наступления в проекте сделки.", "Меняет NPV даже при регистрации без фактического запуска."),
    "royalty": ("Роялти", "% выручки", "Определяет долю выручки правообладателя.", "Term sheet с базой начисления и ставкой роялти.", "Меняет маржу и минимальную цену."),
    "discount_rate": ("Ставка дисконтирования", "% в год", "Приводит будущие потоки к текущей стоимости.", "Финансовая политика компании для российского проекта.", "Меняет NPV и порог окупаемости."),
    "sales_years": ("Горизонт продаж", "лет", "Задаёт длительность учитываемых потоков.", "План продаж с учётом срока прав и появления конкурентов.", "Меняет PV выручки и требуемый размер когорты."),
}
FRACTIONS = {"p_global_approval", "p_ru_given_approval", "p_launch_given_registration",
             "penetration", "royalty", "discount_rate"}
OUTPUTS = {
    "spend": ("Ожидаемые оставшиеся затраты на разработку", "₽"),
    "weighted_revenue": ("Выручка с учётом вероятности запуска за горизонт", "₽"),
    "npv": ("Ожидаемый NPV", "₽"),
    "p_positive": ("P(NPV > 0)", "%"),
    "break_even_cohort": ("Когорта для нулевого ожидаемого NPV", "пациентов в год"),
    "break_even_price": ("Цена нетто для нулевого ожидаемого NPV", "₽ / пациент-месяц"),
    "p10": ("P10 NPV", "₽"), "p50": ("P50 NPV", "₽"), "p90": ("P90 NPV", "₽"),
}


def cumulative_approval():
    return dict(zip(STAGES, (prod(TRANSITIONS[i:]) for i in range(len(STAGES)))))


def _inputs(fields):
    unknown = fields.keys() - FIELDS.keys()
    if unknown:
        raise ValueError("Unknown valuation fields: " + ", ".join(sorted(unknown)))
    result = {}
    for name in FIELDS:
        item = fields.get(name, {"value": None, "status": "missing"})
        status, value = item.get("status"), item.get("value")
        if status not in STATUSES or (status == "missing") != (value is None):
            raise ValueError(f"{name}: invalid value/status pair")
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))
                                  or not isfinite(value) or value < 0
                                  or (name in FRACTIONS and value > 1)
                                  or (name in {"sales_years", "treatment_months"} and value <= 0)
                                  or (name == "sales_years" and int(value) != value)
                                  or not isinstance(item.get("source"), str) or not item["source"].strip()):
            raise ValueError(f"{name}: invalid value or missing source/rationale")
        result[name] = {**item, "value": value}
    return result


def _values(fields):
    # A benchmark remains context. An analyst must explicitly supply a scenario to use it.
    return {key: item["value"] if item["status"] != "benchmark" else None for key, item in fields.items()}


def _one(v):
    out = dict.fromkeys(OUTPUTS)
    out["spend"] = v["development"]
    if all(v[key] is not None for key in ("p_global_approval", "p_ru_given_approval", "p_launch_given_registration")):
        p_ru = v["p_global_approval"] * v["p_ru_given_approval"]
        p_sale = p_ru * v["p_launch_given_registration"]
        sales = ("eligible_cohort", "net_price", "penetration", "treatment_months", "sales_years")
        if all(v[key] is not None for key in sales):
            months = v["penetration"] * v["treatment_months"]
            out["weighted_revenue"] = p_sale * v["eligible_cohort"] * v["net_price"] * months * v["sales_years"]
        if all(value is not None for value in v.values()):
            registration_discount = (1 + v["discount_rate"]) ** -v["approval_years"]
            rate = v["discount_rate"]
            annuity = -expm1(-v["sales_years"] * log1p(rate)) / rate if rate else v["sales_years"]
            volume_pv = months * registration_discount * annuity
            advance = v["development"] + v["cmc_transfer"] + v["license_upfront"]
            milestone = v["license_milestones"] * registration_discount
            contribution = v["net_price"] * (1 - v["royalty"]) - v["cogs"]
            outcomes = [(1 - p_ru, -advance), (p_ru - p_sale, -advance - milestone),
                        (p_sale, -advance - milestone + volume_pv * v["eligible_cohort"] * contribution)]
            out["npv"] = fsum(weight * npv for weight, npv in outcomes)
            out["p_positive"] = fsum(weight for weight, npv in outcomes if npv > 0)
            fixed = advance + p_ru * milestone
            cohort_slope = p_sale * volume_pv * contribution
            if cohort_slope > 0:
                out["break_even_cohort"] = fixed / cohort_slope
            denominator = p_sale * volume_pv * v["eligible_cohort"] * (1 - v["royalty"])
            if denominator > 0:
                out["break_even_price"] = (fixed + p_sale * volume_pv * v["eligible_cohort"] * v["cogs"]) / denominator
            return out, outcomes
    return out, None


def evaluate(data=None):
    data = data or {}
    fields = _inputs(data.get("inputs", {}))
    for case in data.get("cases", []):
        weight = case.get("weight")
        if isinstance(weight, bool) or not isinstance(weight, (int, float)) or not isfinite(weight) or weight < 0:
            raise ValueError("Scenario weights must be finite and nonnegative")
    cases = [case for case in data.get("cases", []) if case["weight"] > 0]
    if data.get("cases") and not isclose(fsum(case["weight"] for case in cases), 1, abs_tol=1e-9):
        raise ValueError("Scenario weights must sum to 1")
    central, _ = _one(_values(fields))
    # Thresholds refer to the declared base inputs, since a distribution may vary price and cohort jointly.
    if cases:
        calculated = [(case["weight"], *_one(_values(_inputs({**fields, **case.get("inputs", {})}))))
                      for case in cases]
        for key in ("spend", "weighted_revenue", "npv", "p_positive"):
            central[key] = (fsum(w * out[key] for w, out, _ in calculated)
                            if all(out[key] is not None for _, out, _ in calculated) else None)
        if all(outcomes is not None for _, _, outcomes in calculated):
            distribution = sorted((npv, w * prob) for w, _, outcomes in calculated for prob, npv in outcomes if prob > 0)
            for label, quantile in (("p10", .1), ("p50", .5), ("p90", .9)):
                total = 0
                for npv, weight in distribution:
                    total += weight
                    if total + 1e-12 >= quantile:
                        central[label] = npv
                        break
    return fields, central


def _number(value, unit):
    if value is None:
        return "—"
    if unit == "%":
        return f"{value:.1%}".replace(".", ",")
    return f"{value:,.2f}".rstrip("0").rstrip(".").replace(",", " ").replace(".", ",")


def _display(value, unit):
    number = _number(value, unit)
    return f"{number} {unit}" if value is not None and unit != "%" else number


def render_market_entry():
    accumulated = cumulative_approval()
    labels = ("Phase I → II", "Phase II → III", "Phase III → NDA/BLA", "NDA/BLA → FDA approval")
    transitions = "".join(f"<li>{label} <strong>{_number(rate, '%')}</strong></li>"
                          for label, rate in zip(labels, TRANSITIONS))
    bars = "".join(f'<div class="entry-bar"><span>{stage}</span><meter min="0" max="1" value="{rate}" '
                   f'aria-label="{stage} до FDA approval"></meter><strong>{_number(rate, "%")}</strong></div>'
                   for stage, rate in accumulated.items())
    return (
        '<section id="market-entry"><h2>Market Entry · отраслевые ориентиры</h2>'
        '<p><b>industry benchmark.</b> BIO / Informa / QLS, все показания, 2011–2020. '
        'Категория <code>benchmark</code>. Не индивидуальный прогноз CatBoost 2. '
        'Конечное событие в источнике — одобрение FDA. Для российской регистрации и фактического '
        'коммерческого запуска нужны отдельные оценки.</p><div class="entry-grid">'
        f'<div><h3>Переходы между этапами</h3><ul>{transitions}</ul></div>'
        f'<div><h3>От текущего этапа до одобрения FDA</h3>{bars}</div></div>'
        f'<p><a href="{BIO_URL}">Первичный отчёт BIO / Informa / QLS</a></p></section>'
    )


def render_valuation(data=None):
    fields, outputs = evaluate(data)
    cards = []
    for name, (label, unit, why, source, impact) in FIELDS.items():
        item = fields[name]
        display = "Значение отсутствует" if item["value"] is None else _display(item["value"], unit)
        entered = f'<p><b>Основание.</b> {escape(item["source"])}</p>' if item["value"] is not None else ""
        cards.append(f'<article><h4>{escape(label)}</h4><span class="status {item["status"]}">{item["status"]}</span> '
                     f'<strong>{display}</strong>{entered}<p><b>Зачем.</b> {why}</p>'
                     f'<p><b>Где взять.</b> {source}</p><p><b>Влияние на решение.</b> {impact}</p></article>')
    results = "".join(f'<li>{label} <strong>{_display(outputs[key], unit)}</strong></li>'
                      for key, (label, unit) in OUTPUTS.items())
    return (
        '<div id="risk-adjusted-valuation"><h3>Risk-adjusted Commercial Valuation · Retatrutide / TRIUMPH‑1</h3>'
        '<p>Фаза III даёт отраслевой ориентир 52,4% до FDA approval по BIO / Informa / QLS. '
        'Для ретатрутида это контекст со статусом <code>benchmark</code>. Поле P(global approval) '
        'заполняется отдельно для указанной якорной юрисдикции.</p>'
        '<p>Статусы: <code>verified</code> — подтверждено, <code>benchmark</code> — отраслевой ориентир, '
        '<code>estimate</code> — оценка с источником, <code>scenario</code> — допущение, '
        '<code>missing</code> — значение отсутствует. Знак «—» в результатах означает, что входов недостаточно '
        'либо заданный порог недостижим.</p>'
        f'<ul class="valuation-results">{results}</ul><details open><summary>Входные данные и что запросить</summary>'
        f'<div class="valuation-grid">{"".join(cards)}</div></details>'
        '<details><summary>Допущения расчёта</summary><p>Вероятность продаж равна произведению трёх '
        'условных этапов. Разработка, CMC и аванс отнесены к началу проекта при любом исходе. '
        'Платежи за этапы отнесены к регистрации в РФ. Продажи начинаются после неё при успешном запуске. '
        'Расчёт использует постоянный годовой поток и полные годы продаж в устойчивом режиме, без '
        'налогов, дополнительных постоянных расходов и терминальной стоимости. Отраслевые ориентиры '
        'исключены из автоматической подстановки. Квантили рассчитываются при наличии явных взвешенных '
        'сценариев с заполненными входами.</p></details></div>'
    )
