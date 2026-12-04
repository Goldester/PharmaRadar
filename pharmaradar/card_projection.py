"""Read-only preliminary card projection; the same rows drive JSON and XLSX."""
from io import BytesIO
import json
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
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


def project(dossier, ranking_context=None):
    if dossier.get('schema') != DOSSIER or dossier.get('status') != 'preliminary_not_approved':
        raise ValueError('Нужен предварительный результат досье, не выбор идентичности или финансовый пакет.')
    cards=[]
    identity=obj(dossier.get('identity_resolution'))
    molecule=dossier.get('molecule')
    synthetic=dossier.get('test_fixture') is True
    for i, row in enumerate(arr(dossier.get('indication_dossiers'))):
        if not isinstance(row,dict): continue
        indication,nct=row.get('indication'),row.get('anchor_nct')
        out=[]
        root=f'/indication_dossiers/{i}'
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
        valid=(f.get('schema')==SCHEMA and f.get('usable_in_financial_model') is False and scope.get('indication')==indication and scope.get('anchor_nct')==nct)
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
                    add(title,obs.get('metric') or 'Наблюдение '+str(j+1),
                        {'value':obs.get('value') if safe else None,'unit':obs.get('unit'),
                         'status':('missing_in_source' if obs.get('value') is None else 'reference_only') if safe else 'needs_review',
                         'reason':'Справочная популяция, не подходящая когорта для расчёта.'},
                        fp+'/cohort_estimate/'+key+'/'+str(j),obs)
        research=obj(row.get('cohort_discovery'))
        if research:
            add('Поиск публикаций','Статус',{'value':research.get('status'),'status':'context_only'},root+'/cohort_discovery/status',research)
            for j,obs in enumerate(arr(research.get('candidates'))):
                obs=obj(obs)
                add('Поиск публикаций','Кандидат — не вход модели',{'value':obs.get('raw_value') if obs.get('usable_in_financial_model') is False else None,
                    'unit':obs.get('unit_hint'),'status':'needs_manual_review',
                    'reason':'Число из поиска не подтверждает территорию, период, когорту или пригодность для расчёта.'},root+'/cohort_discovery/candidates/'+str(j),obs)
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
        blocker=obj(f.get('actual')).get('first_blocked_stage') if valid else None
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
