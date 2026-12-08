"""Read-only preliminary card projection; the same rows drive JSON and XLSX."""
from datetime import date
from io import BytesIO
import json
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from radar.commercial.cohort_evidence import CRITERIA
from radar.commercial.market_reference import concept

SCHEMA = 'pharmaradar.commercial.indication_funnel.v1'
DOSSIER = 'pharmaradar.commercial.molecule_dossier.v1'
STAGES = dict(zip(('eligible','access','prescriptions','therapy_volume','packs','manufacturer_revenue'),
                  ('Подходящая когорта РФ','Доступ','Назначения (экв. пациенто-лет)','Объём терапии','Экв. упаковок','Выручка производителя')))
UNITS = dict(zip(STAGES, ('patients_RU','patients','treated_patient_year_equivalents','dosage_units','pack_equivalents','RUB')))
CASES = ('pessimistic','base','optimistic')
COLS = ('indication','nct','group','field','value','unit','status','dates','links','reason','path','context')


def obj(x):
    return x if isinstance(x, dict) else {}


def arr(x):
    return x if isinstance(x, list) else []


def compact(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True, allow_nan=False) if isinstance(x,(dict,list)) else x


def metadata(x):
    dates, links = [], []
    def walk(v, key=''):
        if isinstance(v,dict):
            for k,w in v.items(): walk(w,k)
        elif isinstance(v,list):
            for w in v: walk(w,key)
        elif isinstance(v,str):
            if v.startswith(('https://','http://')) and (key in ('source','sources','url','official_catalog') or key.endswith('_url')):
                links.append(v)
            if ('date' in key or key in ('as_of','checked_at','retrieved_at','observed_on','edition','guideline_edition','effective_raw','period','status_as_of','imported_at')):
                dates.append(key+': '+v)
        elif type(v) is int and key in ('year','observation_years','publication_year','period'):
            dates.append(key+': '+str(v))
    walk(x)
    return '\n'.join(dict.fromkeys(dates)), '\n'.join(dict.fromkeys(links))


def diagnostic_card(dossier, ranking_context=None):
    """Molecule-level result without an eligible protocol. No fictitious indication."""
    identity=obj(dossier.get('identity_resolution'))
    molecule=dossier.get('molecule')
    unresolved=dossier.get('status')=='identity_resolution_required'
    label=obj(dossier.get('label_evidence'))
    coverage=obj(dossier.get('registry_coverage'))
    bundle=obj(dossier.get('ru_source_bundle'))
    out=[]
    def add(group,field,value,status,path,context=None,reason=None):
        meta=context or {}
        dates,links=metadata(meta)
        out.append(dict(zip(COLS,(None,None,group,field,compact(value),None,status,dates,links,
                                  compact(reason or ('Значение не установлено' if value is None else '')),path,compact(meta)))))
    add('Диагностика','Исходный запрос',identity.get('query') or molecule,identity.get('status') or 'unknown','/identity_resolution/query')
    add('Диагностика','Первый блокер','identity' if unresolved else 'registry/indication','needs_review','/status',
        {'dossier_status':dossier.get('status')},'Уточнить идентичность' if unresolved else 'Не найден подходящий протокол в проверенном охвате. Это не означает отсутствие зарегистрированного показания.')
    add('Идентификация','Клинические поисковые термины',identity.get('clinical_search_terms'),identity.get('status') or 'unknown','/identity_resolution/clinical_search_terms')
    for path,items in (('/identity_resolution/chembl/exact',arr(obj(identity.get('chembl')).get('exact'))),
                       ('/identity_resolution/russian_name_candidates',arr(identity.get('russian_name_candidates'))),
                       ('/identity_resolution/registry_spelling_probe/observations',arr(obj(identity.get('registry_spelling_probe')).get('observations')))):
        for i,item in enumerate(items):
            item=obj(item)
            candidate={k:item[k] for k in ('chembl_id','preferred_name','inn','match','term','status','exact_drug_ncts') if k in item}
            add('Идентификация','Кандидат — не подтверждение',candidate,'needs_review',path+'/'+str(i),candidate)
    add('Клинический реестр','Охват',coverage.get('status'),'not_searched_identity_unresolved' if unresolved else coverage.get('status') or 'unknown','/registry_coverage',coverage)
    for i,search in enumerate(arr(obj(dossier.get('registry')).get('searches'))):
        search=obj(search)
        meta={k:search[k] for k in ('term','status','reported_count','results_scanned','page_truncated','source','reason','error') if k in search}
        add('Клинический реестр','Проверенный запрос',meta,search.get('status') or 'unknown','/registry/searches/'+str(i),meta)
    add('Инструкции США','Охват',label.get('status'),label.get('status') or ('not_searched_identity_unresolved' if unresolved else 'unknown'),'/label_evidence/status')
    for i,row in enumerate(arr(label.get('records'))):
        row=obj(row)
        if row.get('usable_in_financial_model') is not False: continue
        # Only metadata/locator; no unreviewed raw label text in export.
        meta={k:row.get(k) for k in ('set_id','version','source_date','url','source','identity_scope','jurisdiction','section_locator')}
        add('Инструкции США','Кандидат инструкции',row.get('set_id'),'reference_only','/label_evidence/records/'+str(i),meta,
            'Не подтверждает показание в РФ или пригодность когорты; NCT не присваивается.')
    for title,key,entries in (('ГРЛС','registration',[bundle.get('registration')]),
                               ('Программы доступа','access_programs',arr(bundle.get('access_programs')))):
        if not entries: entries=[None]
        for i,rec in enumerate(entries):
            rec=obj(rec)
            path='/ru_source_bundle/'+key+('/'+str(i) if key=='access_programs' else '')
            status=rec.get('status') or 'unknown'
            add(title,'Результат проверки',status,status,path,rec,rec.get('reason'))
    for i,source in enumerate(arr(dossier.get('sources'))):
        source=obj(source)
        meta={k:source[k] for k in ('name','source','url','status','error','retrieved_at','checked_at') if k in source}
        add('Источники','Проверка',meta.get('name') or meta.get('url'),meta.get('status') or 'unknown','/sources/'+str(i),meta,
            meta.get('error') or meta.get('reason'))
    literature=obj(dossier.get('global_literature'))
    if literature:
        reason=literature.get('error') or literature.get('recovery_error') or literature.get('reason')
        outcome=literature.get('source_outcome') or literature.get('recovery_source_outcome')
        if outcome:
            reason=(str(reason)+' · '+str(outcome)) if reason else str(outcome)
        add('Публикации о молекуле','Статус общего поиска',literature.get('status') or 'unknown',
            literature.get('status') or 'unknown','/global_literature',literature,reason)
    for key,title in STAGES.items():
        add('Воронка не построена',title,None,'blocked_by_identity' if unresolved else 'blocked_by_indication','/financial_inputs',
            reason='Отсутствует подтверждённая область показания и когорты; не ноль.')
    if dossier.get('test_fixture') is True:
        add('Диагностика','Режим данных','СИНТЕТИЧЕСКИЙ ТЕСТ — НЕ ДАННЫЕ РЫНКА','test_fixture','/test_fixture')
    if ranking_context:
        for key,value in ranking_context.items():
            add('Происхождение рейтинга',key,value,'ranking_context_only','/batch/ranking/'+key,ranking_context)
    return {'status':dossier['status'],'usable_in_financial_model':False,'molecule':molecule,
            'test_fixture':dossier.get('test_fixture') is True,'diagnostic':True,
            'cards':[{'indication':None,'nct':None,'index':0,'rows':out}]}


def project(dossier, ranking_context=None):
    if (dossier.get('schema')=='pharmaradar.commercial.identity_choice.v1'
            and dossier.get('status')=='identity_resolution_required'):
        return diagnostic_card(dossier, ranking_context)
    if dossier.get('schema') != DOSSIER or dossier.get('status') != 'preliminary_not_approved':
        raise ValueError('Нужен предварительный результат досье, не выбор идентичности или финансовый пакет.')
    indication_rows = [(row, f'/indication_dossiers/{i}') for i, row in enumerate(arr(dossier.get('indication_dossiers')))]
    label_rows = arr(obj(dossier.get('label_indication_dossiers')).get('dossiers'))
    indication_rows.extend((row, f'/label_indication_dossiers/dossiers/{i}') for i, row in enumerate(label_rows))
    if not indication_rows:
        return diagnostic_card(dossier, ranking_context)
    cards=[]
    identity=obj(dossier.get('identity_resolution'))
    molecule=dossier.get('molecule')
    synthetic=dossier.get('test_fixture') is True
    for i, (row, root) in enumerate(indication_rows):
        if not isinstance(row,dict): continue
        indication,nct=row.get('indication'),row.get('anchor_nct')
        out=[]
        def add(group, field, fact, path, context=None):
            fact=obj(fact)
            meta={'fact':fact,'context':context or {}}
            dates,links=metadata(meta)
            value=fact.get('value')
            out.append(dict(zip(COLS,(indication,nct,group,field,compact(value),fact.get('unit'),fact.get('status') or 'unknown',dates,links,
                                      compact(fact.get('missing_reason') or fact.get('reason') or fact.get('assumption') or ('Значение не передано' if value is None else '')),path,compact(meta)))))
        def range_rows(group, field, fact, path, context=None):
            fact=obj(fact)
            for bound, title in (('low','нижняя граница'),('high','верхняя граница')):
                if bound in fact:
                    add(group,field+' · '+title,{**fact,'value':fact[bound]},path+'/'+bound,context)
        def chain(group, case, path, scope=None, suppress=(), scoped=False):
            case=obj(case)
            stages={obj(s).get('id'):(j,obj(s)) for j,s in enumerate(arr(case.get('stages')))}
            for stage,label in STAGES.items():
                if scoped and stage=='prescriptions': label='Назначения / эквиваленты экспозиции'
                j,fact=stages.get(stage,(None,{}))
                if stage in suppress:
                    j,fact=None,{'missing_reason':'Только позиционирование компаратора; не объём или выручка целевого препарата.'}
                keys=arr(fact.get('depends_on')) or arr(fact.get('dependencies')) or arr(fact.get('blocked_by'))
                deps={k:obj(case.get('inputs')).get(k) or obj(case.get('independent_coefficients')).get(k) for k in keys}
                add(group,label,{'unit':None if scoped else UNITS[stage],**fact},f'{path}/stages/{j}' if j is not None else f'{path}/missing/{stage}',{'scope':scope,'dependencies':deps})
                range_rows(group+' · диапазон',label,fact,f'{path}/stages/{j}',scope)
            for key,fact in obj(case.get('inputs')).items():
                add(group+' · входы',key,fact,path+'/inputs/'+key,scope)
                range_rows(group+' · входы / диапазон',key,fact,path+'/inputs/'+key,scope)
            for key,fact in obj(case.get('independent_coefficients')).items(): add(group+' · коэффициенты',key,fact,path+'/independent_coefficients/'+key,scope)
        p=obj(row.get('preliminary_potential')); f=obj(p.get('indication_funnel')); scope=obj(f.get('scope'))
        valid=(f.get('schema')==SCHEMA and f.get('usable_in_financial_model') is False
               and concept(scope.get('indication')) == concept(indication)
               and bool(scope.get('anchor_nct')) and bool(nct)
               and str(scope.get('anchor_nct')).strip().upper() == str(nct).strip().upper())
        fp=root+'/preliminary_potential/indication_funnel'
        chain('Фактическая / предварительная воронка',f.get('actual') if valid else {},fp+'/actual',scope if valid else {})
        if valid:
            for bound, case in obj(obj(f.get('actual')).get('range_calculations')).items():
                if bound in ('low','high'):
                    chain('Расчёт по границе диапазона · '+bound,case,fp+'/actual/range_calculations/'+bound,scope)
        groups=arr(f.get('scenario_groups')) if valid else []
        if not groups: groups=[{'basis':'insufficient_evidence','scenarios':[]}]
        for g, group in enumerate(groups):
            group=obj(group); basis=group.get('basis') or 'unknown'
            indexed={obj(c).get('scenario_id'):(j,obj(c)) for j,c in enumerate(arr(group.get('scenarios')))}
            for sid in CASES:
                j,case=indexed.get(sid,(None,{})); path=f'{fp}/scenario_groups/{g}/scenarios/{j}' if j is not None else f'{fp}/missing/{sid}'
                # Comparator expenditure must never be promoted to target packs/revenue.
                suppress=('packs','manufacturer_revenue') if basis=='comparator_annual_cost_positioning_only' else ()
                title=f'Сценарий {g+1} · {basis} · {sid}'
                group_scope={'scope':scope,'basis':basis,**{k:group.get(k) for k in ('inn','regimen_id','price_registry_id','presentation')}}
                chain(title,case,path,group_scope,suppress)
                positioning=obj(case.get('conditional_price_positioning_rub'))
                if positioning:
                    range_rows(title+' · только позиционирование', 'Условная стоимость относительно компаратора (не выручка)',positioning,path+'/conditional_price_positioning_rub',group_scope)
        if valid:
            for j,case in enumerate(arr(f.get('published_funnels'))):
                chain(f'Опубликованная модель {j+1} — не наблюдаемый доступ',case,f'{fp}/published_funnels/{j}',scope)
            for j,model in enumerate(arr(f.get('published_cohort_funnels'))):
                model=obj(model)
                chain(f'Историческая программная когорта {j+1} — не текущий доступ',model.get('funnel'),f'{fp}/published_cohort_funnels/{j}/funnel',model.get('scope'))
            for key in ('reference_therapy','prices','fixed_course','input_assessment','cohort_estimate'):
                if key in f: add('Контекст воронки',key,{'value':f[key],'status':'context_only'},fp+'/'+key,f[key])
        # New optional contracts from the independently developed source and
        # commercial streams. Keep fixed-exposure arithmetic separate from RC3
        # legacy annual estimates; never silently replace or sum their results.
        if valid:
            scoped=obj(f.get('scoped_market_funnel'))
            cohort=obj(f.get('cohort_estimate'))
            # Display independently reviewed population paths as their own
            # evidence table; they remain preliminary and never finance inputs.
            cp=fp+'/cohort_estimate'
            if cohort.get('first_missing'):
                review_group = 'Экспертный разбор когорты'
                scope = obj(cohort.get('scope'))
                add(review_group, 'Что требуется для расчёта',
                    {'value': cohort['first_missing'], 'status': 'needs_manual_review'},
                    cp+'/first_missing', scope)
                source = cohort.get('criteria_source')
                add(review_group, 'Критерии целевой популяции',
                    {'value': cohort.get('criteria') if source else None,
                     'status': 'reviewed_preliminary' if source else 'missing_in_source',
                     'reason': None if source else
                        'Укажите источник и место в документе для возраста, подтипа, тяжести, линии лечения и противопоказаний.'},
                    cp+'/criteria', {'scope': scope, 'source': source})
                if not source:
                    checks = (
                        'source_checked', 'identity_confirmed', 'indication_match_confirmed',
                        'national_ru_scope_confirmed', 'clinical_scope_confirmed', 'criteria_source_defined')
                    draft = dict(
                        schema='pharmaradar.commercial.target_definition_review.v1',
                        inn=molecule, indication=indication, territory='RU',
                        period=str(date.today().year),
                        population_id=None, metric='eligible_prevalent_patients', unit='patients',
                        clinical_scope='drug_specific_market_eligibility',
                        criteria={name: None for name in CRITERIA},
                        source={'url': None, 'locator': None},
                        source_date=None, method=None, reviewer=None,
                        reviewed_at=None, rationale=None,
                        checks={name: False for name in checks})
                    add(review_group, 'Черновик определения целевой популяции',
                        {'value': draft, 'status': 'needs_manual_review',
                         'reason': 'Заполните источник, пять клинических критериев и все экспертные подтверждения; система не выводит их из протокола.'},
                        cp+'/target_definition_draft', {'scope': scope})
                for index, assessment in enumerate(arr(cohort.get('candidate_assessment'))):
                    assessment = obj(assessment)
                    if assessment.get('decision') == 'rejected':
                        add(review_group, 'Причина отклонения наблюдения',
                            {'value': assessment.get('reason'), 'status': 'rejected'},
                            cp+'/candidate_assessment/'+str(index), assessment)
            assembled=[a for a in arr(cohort.get('candidate_assessment')) if obj(a).get('kind')=='assembled_chain']
            if assembled:
                for j,audit in enumerate(arr(cohort.get('candidate_assessment'))):
                    if obj(audit).get('kind')!='assembled_chain': continue
                    add('Расчёт когорты · проверка связей','Результат сборки',
                        {'value':audit.get('decision'),'status':'needs_review','reason':audit.get('reason')},
                        cp+'/candidate_assessment/'+str(j),audit)
                estimate=obj(cohort.get('eligible_estimate'))
                if estimate.get('method')=='denominator_times_conditional_fractions':
                    for j,step in enumerate(arr(estimate.get('steps'))):
                        step=obj(step)
                        unit=step.get('unit')
                        val=step.get('value')
                        if unit=='fraction' and val is None and step.get('low')==step.get('high'):
                            val=step.get('low')
                        path=cp+'/eligible_estimate/steps/'+str(j)
                        field='Исходный знаменатель' if j==0 else 'Условная клиническая доля '+str(j)
                        fact={'value':val,'unit':unit,'status':'reviewed_preliminary','reason':'Не финансовое подтверждение.'}
                        add('Расчёт когорты · источники',field,fact,path,step)
                        if step.get('low')!=step.get('high'):
                            range_rows('Расчёт когорты · источники',field,{**fact,'low':step.get('low'),'high':step.get('high')},path,step)
            protocol_candidate = obj(cohort.get('protocol_unverified_candidate'))
            if protocol_candidate:
                candidate_reason = (protocol_candidate.get('reason')
                                    or 'Протокольная применимость не подтверждена; кандидат не является eligible.')
                add('Экспертный разбор когорты',
                    'Непроверенный кандидат когорты — benchmark, не eligible',
                    {'value': protocol_candidate.get('value'), 'unit': protocol_candidate.get('unit'),
                     'status': 'benchmark', 'reason': candidate_reason},
                    cp+'/protocol_unverified_candidate',
                    {'scope': cohort.get('scope'),
                     'protocol_applicability': cohort.get('protocol_applicability'),
                     'candidate': protocol_candidate})
                source_key = 'steps' if arr(protocol_candidate.get('steps')) else 'source'
                protocol_steps = arr(protocol_candidate.get(source_key))
                for j, step in enumerate(protocol_steps):
                    step = obj(step)
                    unit = step.get('unit')
                    value = step.get('value')
                    if unit == 'fraction' and value is None and step.get('low') == step.get('high'):
                        value = step.get('low')
                    field = ('Исходный знаменатель (benchmark)' if j == 0
                             else 'Условная клиническая доля (benchmark) '+str(j))
                    fact = {'value': value, 'unit': unit, 'status': 'benchmark',
                            'reason': 'Протокольная применимость не подтверждена; не использовать как eligible или финансовый вход.'}
                    path = cp+'/protocol_unverified_candidate/'+source_key+'/'+str(j)
                    add('Расчёт когорты · источники', field, fact, path, step)
                    if step.get('low') != step.get('high'):
                        range_rows('Расчёт когорты · источники', field,
                                   {**fact, 'low': step.get('low'), 'high': step.get('high')},
                                   path, step)
            scoped_scope=obj(scoped.get('scope'))
            cohort_scope=obj(cohort.get('scope'))
            sp=fp+'/scoped_market_funnel'
            if scoped:
                compatible=(scoped.get('schema')=='pharmaradar.commercial.scoped_market_funnel.v1'
                            and scoped.get('usable_in_financial_model') is False
                            and bool(cohort_scope) and scoped_scope==cohort_scope
                            and bool(scoped_scope.get('indication'))
                            and concept(scoped_scope['indication'])==concept(indication)
                            and scoped_scope.get('anchor_nct',nct)==nct)
                group='Уточнённая воронка · фиксированная экспозиция'
                add(group,'Статус',{'value':scoped.get('status') if compatible else 'scope_not_verified',
                    'status':'context_only' if compatible else 'needs_review',
                    'reason':scoped.get('limitation') if compatible else 'Контракт или область когорты не совпадают.'},sp,scoped_scope)
                if compatible:
                    chain(group,scoped,sp,{'scope':scoped_scope,'basis':scoped.get('basis')},scoped=True)
                    add(group,'Первый блокер',{'value':scoped.get('first_blocked_stage'),'status':'needs_review'},sp+'/first_blocked_stage',scoped_scope)
                    add(group+' · аудит','Проверка входов',{'value':scoped.get('audit'),'status':'context_only'},sp+'/audit',scoped_scope)
            for key,title in (('regimen_exposure','Режим и упаковка — условная экспозиция'),
                              ('foreign_price_references','Зарубежные цены — только сравнение')):
                evidence=obj(f.get(key))
                if not evidence: continue
                ep=fp+'/'+key
                safe=evidence.get('usable_in_financial_model') is False
                add(title,'Статус',{'value':evidence.get('status') if safe else 'contract_not_verified',
                    'status':'reference_only' if safe else 'needs_review','reason':evidence.get('limitation')},ep)
                if safe:
                    for j,obs in enumerate(arr(evidence.get('observations'))):
                        if not isinstance(obs,dict) or obs.get('usable_in_financial_model') is not False: continue
                        op=ep+'/observations/'+str(j)
                        if key=='foreign_price_references':
                            add(title,'Стоимость сравнимой экспозиции',obs.get('rub_per_comparable_exposure'),op+'/rub_per_comparable_exposure',obs)
                        else:
                            for field,unit in (('administered_quantity',obj(obs.get('exposure')).get('dosage_unit')),('pack_equivalents','pack_equivalents'),('whole_packs_for_one_exposure','whole_packs')):
                                v=obj(obs.get('exposure')).get(field)
                                add(title,field,{'value':v,'unit':unit,'status':'conditional_exposure'},op+'/exposure/'+field,obs)
                            for k,price in enumerate(arr(obs.get('price_references'))):
                                add(title,'Потолок цены — не цена нетто',{'value':price,'status':'reference_only'},op+'/price_references/'+str(k),price)
            for key,title in (('reference_observations','Публикации — справочная эпидемиология'),
                              ('official_statistics','Официальная статистика — справочный контекст')):
                for j,obs in enumerate(arr(cohort.get(key))):
                    obs=obj(obs)
                    safe=obs.get('usable_in_financial_model') is False
                    raw_status=obs.get('status')
                    status=('missing' if obs.get('value') is None or raw_status=='missing_in_source'
                            else 'benchmark' if raw_status=='benchmark'
                            else raw_status if raw_status in ('verified','estimate','scenario','missing','reference_only')
                            else 'reference_only' if raw_status is None else 'needs_review') if safe else 'needs_review'
                    add(title,obs.get('metric') or 'Наблюдение '+str(j+1),
                        {'value':obs.get('value') if safe else None,'unit':obs.get('unit'),
                         'status':status,
                         'reason':'Справочная популяция, не подходящая когорта для расчёта.'},
                        fp+'/cohort_estimate/'+key+'/'+str(j),obs)
            stats_index=obj(obj(cohort.get('source_coverage')).get('official_statistics_index'))
            for j,search in enumerate(arr(stats_index.get('live_searches'))):
                search=obj(search)
                network_status=search.get('network_status') or 'unknown'
                add('Официальная статистика · проверка источника','Результат поиска',
                    {'value':search.get('status'),'status':'benchmark' if search.get('status')=='found'
                     else 'missing' if search.get('status') in ('source_unavailable','no_matching_source')
                     else 'needs_review','reason':search.get('reason') or network_status},
                    fp+'/cohort_estimate/source_coverage/official_statistics_index/live_searches/'+str(j),search)
                add('Официальная статистика · проверка источника','Сетевой статус',
                    {'value':network_status,'status':'benchmark' if network_status in ('downloaded','cache','stale')
                     else 'missing' if network_status in ('error','not_queried')
                     else 'needs_review','reason':'Сетевой статус поставщика; не подтверждение клинической пригодности.'},
                    fp+'/cohort_estimate/source_coverage/official_statistics_index/live_searches/'+str(j)+'/network_status',search)
        literature=obj(dossier.get('global_literature'))
        if literature:
            literature_status=literature.get('status') or 'unknown'
            literature_reason=literature.get('error') or literature.get('recovery_error') or literature.get('reason')
            literature_outcome=literature.get('source_outcome') or literature.get('recovery_source_outcome')
            if literature_outcome:
                literature_reason=(str(literature_reason)+' · '+str(literature_outcome)) if literature_reason else str(literature_outcome)
            add('Публикации о молекуле','Статус общего поиска',
                {'value':literature_status,'status':literature_status,'reason':literature_reason},
                '/global_literature',literature)
            if literature_outcome:
                add('Публикации о молекуле','Результат обращения к источнику',
                    {'value':literature_outcome,'status':literature_outcome,'reason':literature_reason},
                    '/global_literature/source_outcome',literature)
        research=obj(row.get('cohort_discovery'))
        if research:
            add('Поиск публикаций','Статус',{'value':research.get('status'),'status':'context_only','reason':research.get('gap_reason')},root+'/cohort_discovery/status',research.get('coverage_summary'))
            for j,search in enumerate(arr(research.get('searches'))):
                search=obj(search)
                add('Поиск публикаций · охват',search.get('kind') or 'Запрос',{'value':search.get('hit_count'),'unit':'publications','status':search.get('status') or 'unknown','reason':search.get('reason')},root+'/cohort_discovery/searches/'+str(j),search)
            for key,value in obj(research.get('coverage_summary')).items():
                add('Поиск публикаций · охват',key,{'value':value,'status':'context_only'},root+'/cohort_discovery/coverage_summary/'+key)
            for j,doc in enumerate(arr(research.get('documents'))):
                doc=obj(doc)
                add('Поиск публикаций · документы',doc.get('title') or 'Публикация',{'value':doc.get('pmid'),'status':doc.get('full_text_status') or 'not_checked'},root+'/cohort_discovery/documents/'+str(j),doc)
            for j,obs in enumerate(arr(research.get('candidates'))):
                obs=obj(obs)
                add('Поиск публикаций','Кандидат — не вход модели',{'value':obs.get('raw_value') if obs.get('usable_in_financial_model') is False else None,
                    'unit':obs.get('unit_hint'),'status':'needs_manual_review',
                    'reason':'Число из поиска не подтверждает территорию, период, когорту или пригодность для расчёта.'},root+'/cohort_discovery/candidates/'+str(j),obs)
        market=obj(row.get('market_research'))
        if market.get('usable_in_financial_model') is False:
            mp=root+'/market_research'
            add('Поиск рыночных доказательств','Числовые кандидаты',{'value':market.get('numeric_candidate_count'),'unit':'candidates','status':'context_only','reason':market.get('limitation')},mp+'/numeric_candidate_count')
            for j,search in enumerate(arr(market.get('searches'))):
                search=obj(search)
                add('Поиск рыночных доказательств · охват',search.get('metric') or 'Запрос',{'value':search.get('hit_count'),'unit':'publications','status':search.get('status') or 'unknown','reason':search.get('error')},mp+'/searches/'+str(j),search)
            for j,pub in enumerate(arr(market.get('publications'))):
                for k,numeric in enumerate(arr(obj(pub).get('numeric_candidates'))):
                    numeric=obj(numeric)
                    if numeric.get('usable_in_financial_model') is not False: continue
                    add('Поиск рыночных доказательств · кандидаты',numeric.get('metric') or 'Число',{'value':numeric.get('raw_value'),
                        'unit':numeric.get('unit_family'),'status':'needs_manual_review',
                        'reason':'Не измеренный рынок; требуется проверка источника, территории, когорты, периода, знаменателя и единицы.'},
                        mp+'/publications/'+str(j)+'/numeric_candidates/'+str(k),numeric)
                    if (numeric.get('metric') == 'clinical_eligibility'
                            and numeric.get('unit_family') in ('patients', 'percent')
                            and numeric.get('search_scope') == 'RU_SEARCH'
                            and numeric.get('status') == 'candidate' and not numeric.get('flags')
                            and numeric.get('id') and obj(numeric.get('source')).get('sha256')):
                        draft = dict(candidate_id=numeric['id'], source_sha256=numeric['source']['sha256'],
                                     inn=molecule, indication=indication, field=None, metric=None,
                                     population_id=None, period=None, reviewed_at=None)
                        draft.update(dict.fromkeys(('reviewer', 'method', 'source_locator',
                                                    'population_evidence', 'geography_evidence',
                                                    'denominator_evidence', 'period_evidence', 'metric_definition')))
                        draft['criteria'] = dict.fromkeys(('age', 'subtype', 'severity', 'treatment_line', 'contraindications'))
                        for check in ('source_checked', 'identity_confirmed', 'cohort_match', 'national_ru_scope',
                                      'unit_confirmed', 'period_confirmed', 'denominator_confirmed'):
                            draft[check] = False
                        add('Экспертный разбор когорты', 'Черновик решения по наблюдению',
                            {'value': draft, 'status': 'needs_manual_review',
                             'reason': 'Заполните основания и проверки для выбранного поля перед передачей в market-evidence-review.'},
                            mp+'/publications/'+str(j)+'/numeric_candidates/'+str(k), numeric)
        evidence=obj(row.get('indication_evidence'))
        if evidence and evidence.get('usable_in_financial_model') is False:
            ep=root+'/indication_evidence'
            add('Статус показания','Контекст клинического реестра',{'value':'registry_condition_candidate','status':'not_approved',
                'reason':'Условие исследования не подтверждает зарегистрированное показание.'},root+'/indication',{'nct':nct})
            add('Статус показания','Упоминание в инструкции США',{'value':evidence.get('status'),'status':'needs_review',
                'reason':evidence.get('limitation')},ep+'/status',{'label_search_status':evidence.get('label_search_status')})
            add('Статус показания','Показание в РФ',{'value':None,'status':'not_verified',
                'reason':'Регистрация молекулы не подтверждает регистрацию именно этого показания.'},ep+'/russian_indication_status')
            for j,match in enumerate(arr(evidence.get('matches'))):
                add('Статус показания','Датированная инструкция — кандидат',{'value':obj(match).get('set_id'),
                    'status':'reference_only'},ep+'/matches/'+str(j),match)
        ru=obj(dossier.get('desktop_ru_evidence'))
        registration=obj(ru.get('registration')); access=obj(ru.get('access') or dossier.get('access'))
        candidates=[(j,obj(m)) for j,m in enumerate(arr(dossier.get('russian_market_evidence'))) if obj(m).get('role')=='target']
        bundle=obj(dossier.get('ru_source_bundle'))
        bundle_valid=bundle.get('schema')=='pharmaradar.ru_source_bundle.v1' and bundle.get('finance_ready') is False
        if bundle_valid and obj(bundle.get('registration')).get('schema')=='pharmaradar.ru_registration_evidence.v1':
            candidates=[(-3,{'result':{'grls':bundle['registration']}})]
        elif registration:
            candidates=[(-1,{'result':{'grls':registration}})]
        for j,m in candidates or [(-2,{})]:
            data=obj(obj(m.get('result')).get('grls'))
            # Never turn missing/empty products into a negative registration finding.
            source_status=data.get('status')
            status=source_status or ('records_present_unreviewed' if data.get('products') else 'unknown')
            if source_status == 'snapshot_parsed':
                status='found_in_checked_snapshot' if data.get('products') else 'not_found_in_checked_snapshot'
            rp='/ru_source_bundle/registration' if j==-3 else '/desktop_ru_evidence/registration' if j==-1 else f'/russian_market_evidence/{j}/result/grls' if j>=0 else '/missing/registration'
            add('ГРЛС','Результат проверки',{'value':status,'status':status,'reason':data.get('reason') or data.get('limitation') or data.get('error') or m.get('error')},rp,data)
            if source_status and source_status != status:
                add('ГРЛС','Исходный статус адаптера',{'value':source_status,'status':source_status},rp+'/status',data.get('source'))
            for record_key in ('products','records'):
                for k,rec in enumerate(arr(data.get(record_key))):
                    record_context={k:v for k,v in data.items() if k not in ('products','records')}
                    add('ГРЛС',f'Запись {k+1}',{'value':rec,'status':status},f'{rp}/{record_key}/{k}',record_context)
        access_rows=[('/desktop_ru_evidence/access' if ru.get('access') else '/access',access)]
        if bundle_valid and arr(bundle.get('access_programs')):
            access_rows=[('/ru_source_bundle/access_programs/'+str(j),rec) for j,rec in enumerate(bundle['access_programs'])
                         if obj(rec).get('schema')=='pharmaradar.ru_access_evidence.v1']
            if not access_rows: access_rows=[('/ru_source_bundle/access_programs',{'status':'needs_manual_review'})]
        for ap,access in access_rows:
            status=access.get('status') or 'unknown'
            add('Программы доступа','Результат проверки',{'value':status,'status':status,'reason':access.get('reason')},ap,access)
            for k, rec in enumerate(arr(access.get('records'))):
                add('Программы доступа',f'Запись {k+1}',{'value':rec,'status':obj(rec).get('status') or status},f'{ap}/records/{k}',{'source':access.get('source'),'record':rec})
        next_action=obj(p.get('next_action'))
        add('Решение','Следующее действие',{'value':next_action.get('action') or 'Проверить первый недостающий вход и его применимость к когорте','status':'preliminary','reason':next_action.get('basis')},root+'/preliminary_potential/next_action/action',next_action)
        for j, change in enumerate(arr(next_action.get('changes_if')) or ['Подтверждение клинической пользы и когорты','Доступ и цена нетто РФ','Территориальные права и реализуемость']):
            add('Решение','Что изменит решение',{'value':change,'status':'needs_review'},root+f'/preliminary_potential/next_action/changes_if/{j}',next_action)
        blocker=obj(f.get('actual')).get('first_blocked_stage') if valid else row.get('first_blocked_stage')
        add('Решение','Первый незакрытый этап',{'value':STAGES.get(blocker,blocker),'status':'needs_review','missing_reason':'Подтвердить применимость источников и оба шлюза.'},fp+'/actual/first_blocked_stage')
        add('Идентификация','Молекула',{'value':molecule,'status':identity.get('status') or 'unreviewed'},'/molecule')
        add('Идентификация','Исходный запрос',{'value':identity.get('query'),'status':identity.get('status') or 'unreviewed'},'/identity_resolution/query',identity)
        if row.get('error'):
            add('Диагностика','Ошибка показания',{'value':row['error'],'status':'error'},root+'/error')
        if synthetic:
            add('Идентификация','Режим данных',{'value':'СИНТЕТИЧЕСКИЙ ТЕСТ — НЕ ДАННЫЕ РЫНКА','status':'test_fixture'},'/test_fixture')
        if ranking_context:
            for key,value in ranking_context.items():
                add('Происхождение рейтинга',key,{'value':value,'status':'ranking_context_only'},'/batch/ranking/'+key,ranking_context)
        cards.append({'indication':indication,'nct':nct,'index':i,'rows':out})
    return {'status':'preliminary_not_approved','usable_in_financial_model':False,'molecule':molecule,'test_fixture':synthetic,'cards':cards}


def workbook(projection):
    book=Workbook(); sheet=book.active; sheet.title='Карточка'; sheet.append(COLS)
    overflow=None
    row_number=1
    for card in projection['cards']:
        for row in card['rows']:
            row_number+=1
            for col,key in enumerate(COLS,1):
                value=row[key]
                # Keep the complete original text: Excel cells allow 32767
                # UTF-16 code units. Use numbered chunks in a separate sheet.
                if isinstance(value,str) and len(value.encode('utf-16-le'))//2>32767:
                    if overflow is None:
                        overflow=book.create_sheet('Длинные поля')
                        overflow.append(('row','column','part','text'))
                        overflow.freeze_panes='D2'
                        overflow.column_dimensions['D'].width=100
                    for part,start in enumerate(range(0,len(value),15000),1):
                        overflow.append((row_number,key,part,value[start:start+15000]))
                        overflow.cell(overflow.max_row,4).data_type='s'
                    value=f'См. лист «Длинные поля»: строка {row_number}, поле {key}'
                c=sheet.cell(row_number,col,value)
                if isinstance(value,str): c.data_type='s'  # no spreadsheet formula injection
    for c in sheet[1]: c.font=Font(bold=True,color='FFFFFF'); c.fill=PatternFill('solid',fgColor='27435B')
    sheet.freeze_panes='F2'; sheet.auto_filter.ref=sheet.dimensions
    for col,width in zip('ABCDEFGHIJKL',(32,18,44,45,30,24,28,35,50,50,50,65)): sheet.column_dimensions[col].width=width
    stream=BytesIO(); book.save(stream); return stream.getvalue()
