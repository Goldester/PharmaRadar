"""Read-only preliminary card projection; the same rows drive JSON and XLSX."""
from io import BytesIO
import json
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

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
            if ('date' in key or key in ('as_of','checked_at','retrieved_at','observed_on','edition','guideline_edition','effective_raw','period')):
                dates.append(key+': '+v)
    walk(x)
    return '\n'.join(dict.fromkeys(dates)), '\n'.join(dict.fromkeys(links))


def project(dossier):
    if dossier.get('schema') != DOSSIER or dossier.get('status') != 'preliminary_not_approved':
        raise ValueError('Нужен предварительный результат досье, не выбор идентичности или финансовый пакет.')
    cards=[]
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
                                      fact.get('missing_reason') or fact.get('reason') or fact.get('assumption') or ('Значение не передано' if value is None else ''),path,compact(meta)))))
        def range_rows(group, field, fact, path, context=None):
            fact=obj(fact)
            for bound, title in (('low','нижняя граница'),('high','верхняя граница')):
                if bound in fact:
                    add(group,field+' · '+title,{**fact,'value':fact[bound]},path+'/'+bound,context)
        def chain(group, case, path, scope=None):
            case=obj(case)
            stages={obj(s).get('id'):(j,obj(s)) for j,s in enumerate(arr(case.get('stages')))}
            for stage,label in STAGES.items():
                j,fact=stages.get(stage,(None,{}))
                deps={k:obj(case.get('inputs')).get(k) or obj(case.get('independent_coefficients')).get(k) for k in arr(fact.get('depends_on'))}
                add(group,label,{'unit':UNITS[stage],**fact},f'{path}/stages/{j}' if j is not None else f'{path}/missing/{stage}',{'scope':scope,'dependencies':deps})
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
                if basis=='comparator_annual_cost_positioning_only':
                    case={**case,'stages':[s for s in arr(case.get('stages')) if obj(s).get('id') not in ('packs','manufacturer_revenue')]}
                title=f'Сценарий {g+1} · {basis} · {sid}'
                group_scope={'scope':scope,'basis':basis,**{k:group.get(k) for k in ('inn','regimen_id','price_registry_id','presentation')}}
                chain(title,case,path,group_scope)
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
        ru=obj(dossier.get('desktop_ru_evidence'))
        registration=obj(ru.get('registration')); access=obj(ru.get('access') or dossier.get('access'))
        candidates=[(j,obj(m)) for j,m in enumerate(arr(dossier.get('russian_market_evidence'))) if obj(m).get('role')=='target']
        if registration:
            candidates=[(-1,{'result':{'grls':registration}})]
        for j,m in candidates or [(-2,{})]:
            data=obj(obj(m.get('result')).get('grls'))
            # Never turn missing/empty products into a negative registration finding.
            status=data.get('status') or ('records_present_unreviewed' if data.get('products') else 'unknown')
            rp='/desktop_ru_evidence/registration' if j==-1 else f'/russian_market_evidence/{j}/result/grls' if j>=0 else '/missing/registration'
            add('ГРЛС','Результат проверки',{'value':status,'status':status},rp,data)
            for record_key in ('products','records'):
                for k,rec in enumerate(arr(data.get(record_key))):
                    add('ГРЛС',f'Запись {k+1}',{'value':rec,'status':status},f'{rp}/{record_key}/{k}',data.get('source'))
        status=access.get('status') or 'unknown'
        ap='/desktop_ru_evidence/access' if ru.get('access') else '/access'
        add('Программы доступа','Результат проверки',{'value':status,'status':status},ap,access)
        for k, rec in enumerate(arr(access.get('records'))): add('Программы доступа',f'Запись {k+1}',{'value':rec,'status':status},f'{ap}/records/{k}',access.get('source'))
        next_action=obj(p.get('next_action'))
        add('Решение','Следующее действие',{'value':next_action.get('action') or 'Проверить первый недостающий вход и его применимость к когорте','status':'preliminary','reason':next_action.get('basis')},root+'/preliminary_potential/next_action/action',next_action)
        for j, change in enumerate(arr(next_action.get('changes_if')) or ['Подтверждение клинической пользы и когорты','Доступ и цена нетто РФ','Территориальные права и реализуемость']):
            add('Решение','Что изменит решение',{'value':change,'status':'needs_review'},root+f'/preliminary_potential/next_action/changes_if/{j}',next_action)
        blocker=obj(f.get('actual')).get('first_blocked_stage') if valid else None
        add('Решение','Первый незакрытый этап',{'value':STAGES.get(blocker,blocker),'status':'needs_review','missing_reason':'Подтвердить применимость источников и оба шлюза.'},fp+'/actual/first_blocked_stage')
        cards.append({'indication':indication,'nct':nct,'index':i,'rows':out})
    return {'status':'preliminary_not_approved','usable_in_financial_model':False,'cards':cards}


def workbook(projection):
    book=Workbook(); sheet=book.active; sheet.title='Карточка'; sheet.append(COLS)
    for card in projection['cards']:
        for row in card['rows']:
            for col,key in enumerate(COLS,1):
                value=row[key]
                # Excel has a cell size limit. Fail rather than silently truncate provenance.
                if isinstance(value,str) and len(value)>32767: raise ValueError('Поле слишком велико для XLSX; сохраните исходный JSON.')
                c=sheet.cell(sheet.max_row+1 if col==1 else sheet.max_row,col,value)
                if isinstance(value,str): c.data_type='s'  # no spreadsheet formula injection
    for c in sheet[1]: c.font=Font(bold=True,color='FFFFFF'); c.fill=PatternFill('solid',fgColor='27435B')
    sheet.freeze_panes='F2'; sheet.auto_filter.ref=sheet.dimensions
    for col,width in zip('ABCDEFGHIJKL',(32,18,44,45,30,24,28,35,50,50,50,65)): sheet.column_dimensions[col].width=width
    stream=BytesIO(); book.save(stream); return stream.getvalue()
