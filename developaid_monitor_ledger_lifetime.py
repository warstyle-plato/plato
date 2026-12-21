"""Explicit construction-lifetime cumulative tables, never annualized by dates.

Only labelled source groups establish columns. The left current-act block is
not a plan. Cell values, including unknown formula results, are never repaired.
"""
from __future__ import annotations

import math
import re

SCOPE = 'construction_lifetime'
PROFILE = 'ks6-construction-lifetime-v1'


def _n(value):
    from developaid_monitor_ledgers import _norm
    return _norm(value)


def _plan_label(value):
    return _n(value) in {'сметный расчет', 'сметный объем'}


def _quantity(text):
    return bool(re.search(r'кол(?:[.\s-]*во|ичество)', text))


def _columns(head, first, last):
    from developaid_monitor_ledgers import LedgerProblem
    found = {key: [] for key in ('quantity', 'material_quantity', 'work', 'material', 'total', 'work_rate', 'material_rate', 'subquantities', 'subtotals')}
    for col in range(first, last):
        text = _n(head[col]) if col < len(head) else ''
        material, work = 'матер' in text or 'мтр' in text, bool(re.search(r'смр|пнр|работ', text))
        subdivision = bool(re.search(r'\bрдс\s*(?:№\s*)?\d', text))
        if _quantity(text):
            found['subquantities' if subdivision else 'material_quantity' if material and not work else 'quantity'].append(col)
        elif re.search(r'цен[аы]', text):
            if material != work:
                found['material_rate' if material else 'work_rate'].append(col)
        elif re.search(r'стоимост|сумма', text) and not re.search(r'за\s*(?:ед|единиц)', text):
            found['subtotals' if subdivision else 'material' if material and not work else 'work' if work and not material else 'total'].append(col)
    if len(found['quantity']) != 1 or len(found['total']) != 1 or any(len(v) > 1 for key,v in found.items() if key not in {'subquantities','subtotals'}):
        raise LedgerProblem('В накопительной с начала строительства не подтверждены однозначные колонки количества и полной стоимости.')
    return {key: values if key in {'subquantities','subtotals'} else values[0] if values else None for key, values in found.items()}


def profile(rows):
    """Return a closed labelled profile; missing/ambiguous groups fail closed."""
    from developaid_monitor_ledgers import LedgerProblem, _period_dates
    candidates=[(hi,head)for hi,head in enumerate(rows[:45])
                if any('наименование работ'in _n(v)for v in head)
                and any(_n(v)in{'ед. изм.','ед.изм.','единица измерения'}for v in head)
                and any(re.search(r'выполнен.*с начала строительств',_n(v))for v in head)]
    if candidates:
        candidates.extend((hi, head) for hi, head in enumerate(rows[45:], 45)
            if any(isinstance(v,str) and 'наименование работ' in _n(v) for v in head)
            and any(_n(v) in {'ед. изм.','ед.изм.','единица измерения'} for v in head)
            and any(re.search(r'выполнен.*с начала строительств',_n(v)) for v in head))
    if len(candidates)>1:
        raise LedgerProblem('В листе несколько накопительных таблиц с начала строительства; их состав неоднозначен.')
    for hi, head in candidates:
        names = [j for j, v in enumerate(head) if 'наименование работ' in _n(v)]
        units = [j for j, v in enumerate(head) if _n(v) in {'ед. изм.', 'ед.изм.', 'единица измерения'}]
        cumulative = [j for j, v in enumerate(head) if re.search(r'выполнен.*с начала строительств', _n(v))]
        if not names or not units or not cumulative:
            continue
        plans = [j for j, v in enumerate(head) if _plan_label(v)]
        acts = [j for j, v in enumerate(head) if re.match(r'^выполнение\s*(?:№|n)\s*\d+', _n(v))]
        remaining = [j for j, v in enumerate(head) if re.fullmatch(r'осталось выполнить', _n(v))]
        if len(names) != 1 or len(units) != 1 or len(plans) != 1 or len(cumulative) != 1 or not acts:
            raise LedgerProblem('Не подтверждены отдельные группы сметного расчёта, периодов и итога с начала строительства.')
        start, total = plans[0], cumulative[0]
        if not start < min(acts) <= max(acts) < total:
            raise LedgerProblem('Группы накопительной с начала строительства расположены неоднозначно.')
        candidates = [i for i in range(hi+1, min(hi+4, len(rows)))
                      if sum(_quantity(_n(v)) for v in rows[i]) >= len(acts)+2]
        if len(candidates) != 1:
            raise LedgerProblem('Не подтверждена строка заголовков количества и стоимости накопительной.')
        qi, sub = candidates[0], rows[candidates[0]]
        boundaries = sorted(set([start, *acts, total, *remaining, len(sub)]))
        groups = {}
        for col in [start, *acts, total]:
            end = min(j for j in boundaries if j > col)
            groups[col] = _columns(sub, col, end)
        period_headers = []
        for col in acts:
            label = str(head[col]).strip()
            # A trailing dash has no end date. The legacy date reader treats a
            # lone date as one day, so detect empty/open ranges BEFORE calling it.
            empty = bool(re.search(r'\(\s*\)\s*$', label))
            opened = re.search(r'(\d{1,2}[./]\d{1,2}[./]20\d\d)\s*[-–—]\s*\)\s*$', label)
            if empty:
                first, last = None, None
            elif opened:
                from developaid_monitor_ledgers import _day
                first, last = _day(opened[1]), None
                if not first:
                    raise LedgerProblem('Не подтверждена дата начала незавершённого периода.')
            else:
                dates = re.findall(r'(?<!\d)\d{1,2}[./]\d{1,2}[./]20\d\d(?!\d)',label)
                first, last = _period_dates(label)
                if len(dates) != 2 or not first or not last or first > last:
                    raise LedgerProblem('В периоде накопительной с начала строительства не подтверждены полные даты начала и окончания.')
            period_headers.append(dict(label=label, date_start=first, date_end=last,
                date_basis='unfilled_period_header' if empty else 'open_period_header' if opened else 'explicit_source_range',
                header_column=col, **groups[col]))
        dated = [(x['date_start'], x['date_end']) for x in period_headers if x['date_end']]
        if any(start <= prior_end for (_, prior_end), (start, _) in zip(dated, dated[1:])):
            raise LedgerProblem('Датированные периоды накопительной пересекаются или расположены не по порядку; выполнение не сложено.')
        split = groups[total]['material_quantity'] is not None
        if any((groups[col]['material_quantity'] is not None) != split for col in acts):
            raise LedgerProblem('Количество материалов и работ разделено неодинаково в периодах и накопительном итоге.')
        return dict(hi=hi, qi=qi, name=names[0], unit=units[0], plan=groups[start],
                    cumulative=groups[total], periods=period_headers, split=split,
                    plan_header=start, cumulative_header=total)
    return None


def _proof(filename, sheet, rows, p):
    from developaid_monitor_ledgers import _cell
    return {'schema': PROFILE, 'period_scope': SCOPE, 'period_year': None,
            'plan_header': {'cell': _cell(p['plan_header']+1,p['hi']+1), 'label': str(rows[p['hi']][p['plan_header']])},
            'cumulative_header': {'cell': _cell(p['cumulative_header']+1,p['hi']+1), 'label': str(rows[p['hi']][p['cumulative_header']])},
            'period_headers': [{'cell': _cell(x['header_column']+1,p['hi']+1), 'label': x['label'],
                                'date_start': x['date_start'], 'date_end': x['date_end']} for x in p['periods']],
            'source': {'filename': filename, 'sheet': sheet}}


def parse(filename, sheet, rows):
    import developaid_monitor_ledgers as l
    p = profile(rows)
    if p is None:
        return None
    meta = l._metadata(rows, filename, sheet)
    scope_proof = _proof(filename,sheet,rows,p)
    warnings = list(meta.get('identity_warnings') or [])
    warnings.append('Это накопление с начала строительства. Годовой итог из дат периодов не выводится.')
    items, locations, stack, contexts = [], [], [], []
    parent_nodes = []
    for ri, row in enumerate(rows,1):
        if ri <= p['qi']+1:
            continue
        def at(col): return row[col] if col is not None and col < len(row) else None
        def number(col): return l._number(at(col))
        def cell(col): return l._cell(col+1,ri) if col is not None else None
        name, unit = l._text(at(p['name'])), l._text(at(p['unit']))
        raw_position = at(max(0,p['name']-1))
        position = str(int(raw_position)) if isinstance(raw_position,(int,float)) and not isinstance(raw_position,bool) and math.isfinite(raw_position) and raw_position == int(raw_position) else l._text(raw_position)
        if not name or l._total_label(name):
            continue
        unit_known = bool(unit and unit.upper() not in {'X','Х'} and not re.fullmatch(r'[\d., ]+',unit))
        node = {'position':position,'name':name,'source':{'row':ri,'cell':cell(p['name'])}}
        code = tuple(position.rstrip('.').split('.')) if re.fullmatch(r'\d+(?:\.\d+)*\.?',position) else ()
        heading = bool(re.search(r'[a-zа-я]',name,re.I)) and not unit_known
        if heading:
            if re.search(r'корпус|секци|паркинг|автостоян',name,re.I):
                locations,stack,contexts=[node],[],[]
            elif re.search(r'этаж|подземн|уровень|отметк',name,re.I):
                locations=locations[:1]+[node] if locations else[node]
            elif not code:
                contexts=(contexts+[node])[-4:]
        if code:
            while stack and not (len(stack[-1][0])<len(code) and code[:len(stack[-1][0])]==stack[-1][0]):
                stack.pop()
        parents=[]
        for n in [*locations,*(entry[1] for entry in stack)]:
            if n['source']['row']!=ri and n['source']['row'] not in {x['source']['row'] for x in parents}:
                parents.append(n)
        parents.sort(key=lambda x:x['source']['row'])
        if code:stack.append((code,node))
        plan,cum=p['plan'],p['cumulative']
        if not unit_known and not any(number(c) is not None for c in (plan['quantity'],plan['total'],cum['quantity'],cum['total'])):
            continue
        item_warnings=[]
        if not unit_known:item_warnings.append('Единица измерения не подтверждена; строка сохранена для проверки состава.')
        if number(plan['quantity']) is None:item_warnings.append('Полное количество позиции не подтверждено; процент не рассчитан.')
        if number(cum['quantity']) is None:item_warnings.append('Нет сохранённого выполненного количества; значение не заменено нулём.')
        periods=[]
        for group in p['periods']:
            work,material=number(group['work']),number(group['material'])
            amount=number(group['total'])
            reconciled = work is not None and material is not None and amount is not None and math.isclose(work+material,amount,rel_tol=0,abs_tol=0.005)
            invalid=[field for field in ('quantity','material_quantity','total','work','material')
                     if group[field] is not None and at(group[field]) is not None
                     and (not isinstance(at(group[field]), str) or at(group[field]).strip())
                     and number(group[field]) is None]
            field_names={'total':'amount','work':'work_amount','material':'material_amount'}
            if invalid:item_warnings.append('В периоде не прочитаны числовые значения: '+', '.join(cell(group[k])for k in invalid)+'. Они не заменены нулями.')
            periods.append({'label':group['label'],'date_start':group['date_start'],'date_end':group['date_end'],
                'quantity':number(group['quantity']),'material_quantity':number(group['material_quantity']),
                'amount':amount,'work_amount':work,'material_amount':material,'amount_split':reconciled,
                'amount_basis':l.amount_basis(str(rows[p['qi']][group['total']])),
                'date_basis':group['date_basis'],
                'source':l._source(filename,sheet,ri,quantity_cell=cell(group['quantity']),
                    work_quantity_cell=cell(group['quantity']) if p['split'] else None,
                    material_quantity_cell=cell(group['material_quantity']), amount_cell=cell(group['total']),
                    work_amount_cell=cell(group['work']),material_amount_cell=cell(group['material']))})
            if invalid:periods[-1]['invalid_fields']=[field_names.get(k,k)for k in invalid]
        planned,completed=number(plan['total']),number(cum['total'])
        for column,subcolumns in ((plan['quantity'],plan['subquantities']),(plan['total'],plan['subtotals'])):
            if subcolumns and number(column) is not None:
                values=[number(c)for c in subcolumns]
                if all(value is not None for value in values) and abs(math.fsum(values)-number(column))>0.005:
                    raise l.LedgerProblem('Полный сметный итог не сходится с подписанными частями РДС; требуется сверка исходной строки '+str(ri)+'.')

        plan_work,plan_material=number(plan['work']),number(plan['material'])
        method='labelled_subtotals'
        work_cell,material_cell=cell(plan['work']),cell(plan['material'])
        if plan_work is None and plan_material is None and number(plan['quantity']) is not None:
            work_rate,material_rate=number(plan['work_rate']),number(plan['material_rate'])
            if work_rate is not None and material_rate is not None:
                plan_work=number(plan['quantity'])*work_rate;plan_material=number(plan['quantity'])*material_rate
                method='quantity_times_labelled_unit_price'
                work_cell=f"{cell(plan['quantity'])} × {cell(plan['work_rate'])}"
                material_cell=f"{cell(plan['quantity'])} × {cell(plan['material_rate'])}"
        plan_split = planned is not None and plan_work is not None and plan_material is not None and math.isclose(plan_work+plan_material,planned,rel_tol=0,abs_tol=0.005)
        if not plan_split:plan_work=plan_material=None
        work,material=number(cum['work']),number(cum['material'])
        split = work is not None and material is not None and completed is not None and math.isclose(work+material,completed,rel_tol=0,abs_tol=0.005)
        if p['split'] and not split:item_warnings.append('Раздельные суммы работ и материалов не подтверждены полной стоимостью позиции.')
        if split and not all(period['amount_split'] for period in periods):item_warnings.append('Разделение стоимости работ и материалов подтверждено не во всех периодах.')
        for field,column,total in [('quantity',cum['quantity'],number(cum['quantity'])),('material_quantity',cum['material_quantity'],number(cum['material_quantity'])),('amount',cum['total'],completed)]:
            if column is None:continue
            values=[period[field]for period in periods]
            if total is not None and abs(math.fsum(v for v in values if v is not None)-total)>max(1e-6,abs(total)*1e-9):
                item_warnings.append('Накопительный итог не сходится с датированными периодами; факт на срез требует проверки.')
        amount_basis=l.amount_basis(str(rows[p['qi']][plan['total']]))
        completed_basis=l.amount_basis(str(rows[p['qi']][cum['total']]))
        source=l._source(filename,sheet,ri,unit_cell=cell(p['unit']),plan_quantity_cell=cell(plan['quantity']),
            completed_quantity_cell=cell(cum['quantity']),material_quantity_cell=cell(cum['material_quantity']),
            planned_amount_cell=cell(plan['total']),planned_work_amount_cell=work_cell if plan_split else None,
            planned_material_amount_cell=material_cell if plan_split else None,completed_amount_cell=cell(cum['total']),
            work_amount_cell=cell(cum['work']),material_amount_cell=cell(cum['material']))
        items.append({'position':position,'name':name,'scope':' · '.join(x['name']for x in locations),
            'unit':unit if unit_known else'','plan_quantity':number(plan['quantity']),
            'completed_quantity':number(cum['quantity']),'material_quantity':number(cum['material_quantity']),
            'quantity_kind':'installation'if p['split'] else'work_quantity','planned_amount':planned,'completed_amount':completed,
            'planned_work_amount':plan_work,'planned_material_amount':plan_material,'planned_cost_split':plan_split,
            'planned_work_amount_basis':amount_basis,'planned_cost_method':method if plan_split else'',
            'completed_work_amount':work,'completed_material_amount':material,'amount_split':split,
            'planned_amount_basis':amount_basis,'completed_amount_basis':completed_basis,
            'period_year':None,
            'section_path':parents,'context_headings':list(contexts),'parent_row':parents[-1]['source']['row']if parents else None,
            'is_group':False,'periods':periods,'warnings':item_warnings,'source':source})
        if p['split']:
            # Literal component cells have a separate lifetime witness. A
            # combined zero and an annual witness cannot certify these cells.
            items[-1]['reported_lifetime_component_amounts'] = {
                'schema':'ks6-lifetime-source-components-v1',
                'basis':'labelled_lifetime_work_material_columns',
                'work':work,'material':material,'total':completed,
                'work_cell':cell(cum['work']),'material_cell':cell(cum['material']),
                'total_cell':cell(cum['total'])}
        if len(items)>l.MAX_ITEMS or len(items)*len(p['periods'])>l.MAX_PERIOD_VALUES:
            raise l.LedgerProblem('В накопительной слишком много строк или периодов для одного импорта.')
    if not items:raise l.LedgerProblem('В накопительной не найдено строк с объёмами работ.')
    by_row={x['source']['row']:x for x in items};descendants={}
    for item in items:
        for parent in item['section_path']:
            if parent['source']['row']in by_row:descendants.setdefault(parent['source']['row'],set()).add(item['source']['row'])
    for number in sorted(descendants,key=lambda r:len(descendants[r])):
        parent=by_row[number];children=[by_row[r]for r in descendants[number]if not by_row[r]['is_group']]
        parent['group_basis']=l.group_basis(parent,children);parent['is_group']=bool(parent['group_basis'])
    incomplete = _incomplete_count(items)
    footer=footer_evidence(rows,p,items)
    for check in footer:
        if check['state']=='unknown':
            warnings.append('Напечатанный общий итог не подтверждён числом; исходная ячейка '+check['cell']+'. Сумма строк сохранена отдельно для сверки.')
        elif check['state']!='exact':
            warnings.append('Напечатанный итог и сумма строк отличаются на '+f"{check['difference']:.2f}".replace('.',',')
                +' руб. Исходные значения сохранены отдельно; используется сумма строк.'
                +(' Разница укладывается в границу округления ячеек исходника.'if check['state']=='rounding_difference'else' Требуется сверка итога.'))
    footer_ok=not any(check['state']in{'different','unknown'}for check in footer)
    return {**meta,'amount_scope':SCOPE,'document_form':'cumulative','period_year':None,'period_scope':SCOPE,'source_profile':PROFILE,
        'scope_proof':scope_proof,'footer_evidence':footer,'financial_source_complete':footer_ok,
        'items':items,'source_complete':incomplete==0 and footer_ok,'incomplete_rows_count':incomplete,
        'duplicate_rows_count':0,'unread_rows_count':0,'source':l._source(filename,sheet,p['hi']+1),
        'warnings':warnings,'period_dates_known':True}


def format_precision(value):
    """Only explicit fixed decimal formats establish a rounding bound."""
    if not isinstance(value,str) or len(value)>200 or re.search(r'[eE][+-]|%|/',value):
        return None
    value=re.sub(r'"[^"]*"|\[[^]]*\]', '', value.split(';',1)[0])
    match=re.search(r'[0#?,]+\.(0{1,6})(?![0#?])',value)
    return len(match[1]) if match else None


def observe_formats(rows, cells, row_number):
    """Bounded per-column precision statistics; no per-item style trees."""
    import developaid_monitor_ledgers as l
    if not hasattr(rows,'_lifetime_units'):
        rows._lifetime_units=set();rows._lifetime_names=set();rows.money_precision={};rows.footer_precision={}
    if row_number<=45:
        rows._lifetime_units.update(i for i,c in enumerate(cells)if _n(c.value)in{'ед. изм.','ед.изм.','единица измерения'})
        rows._lifetime_names.update(i for i,c in enumerate(cells)if 'наименование работ'in _n(c.value))
    if not rows._lifetime_units or not rows._lifetime_names:return
    total=any(l._total_label(l._text(cells[i].value))for i in range(min(max(rows._lifetime_names)+1,len(cells))))
    unit=not total and any(isinstance(cells[i].value,str)and cells[i].value.strip()and cells[i].value.strip().upper()not in{'X','Х'}
                          and _n(cells[i].value)not in{'ед. изм.','ед.изм.','единица измерения'}
                          for i in rows._lifetime_units if i<len(cells))
    if not unit and not total:return
    footer={}
    for col,cell in enumerate(cells):
        if not isinstance(cell.value,(int,float))or isinstance(cell.value,bool)or not math.isfinite(cell.value):continue
        precision=format_precision(cell.number_format)
        if unit:
            record=rows.money_precision.setdefault(col,{'numeric_cells':0,'unknown_formats':0,'decimal_places':None})
            record['numeric_cells']+=1
            if precision is None:record['unknown_formats']+=1
            else:record['decimal_places']=precision if record['decimal_places']is None else min(record['decimal_places'],precision)
        elif total:footer[col]=precision
    if total and footer:
        rows.footer_precision[row_number]=footer
        while len(rows.footer_precision)>10:del rows.footer_precision[min(rows.footer_precision)]


def footer_evidence(rows, p, items, *, through_row=None):
    import developaid_monitor_ledgers as l
    last=max(x['source']['row']for x in items)
    members=l.aggregation_members(items)
    evidence=[]
    for ri,row in enumerate(rows,1):
        if ri<=last or not any(re.fullmatch(r'(?:итого|всего)(?:\s+работ(?:\s+и\s+затрат)?)?\s*,?\s*(?:(?:с|без)\s+ндс(?:\s*,?\s*руб\.?)?)?\s*:?',_n(v))
                             for v in row[:p['name']+1]):continue
        for key,col in [('planned_amount',p['plan']['total']),('completed_amount',p['cumulative']['total'])]:
            declared=l._number(row[col])if col<len(row)else None
            values=[l._number(x.get(key))for x in members]
            if not values or any(v is None for v in values):
                if through_row is not None:
                    evidence.append({'field':key,'declared':declared,'derived_rows_total':None,
                        'difference':None,'state':'unknown','rounding_bound':None,'row_count':len(values),
                        'cell':l._cell(col+1,ri),'basis':'qualified_source_rows_not_footer_replacement'})
                continue
            derived=math.fsum(values)
            if declared is None:
                evidence.append({'field':key,'declared':None,'derived_rows_total':derived,'difference':None,
                    'state':'unknown','rounding_bound':None,'row_count':len(values),
                    'cell':l._cell(col+1,ri),'basis':'qualified_source_rows_not_footer_replacement'})
                continue
            difference=declared-derived
            stats=getattr(rows,'money_precision',{}).get(col,{})
            footer_places=getattr(rows,'footer_precision',{}).get(ri,{}).get(col)
            places=stats.get('decimal_places');rounding_bound=None
            if (stats.get('numeric_cells')==len(values)and stats.get('unknown_formats')==0
                    and isinstance(places,int)and places>=2 and isinstance(footer_places,int)and footer_places>=2):
                rounding_bound=len(values)*.5*10**(-places)+.5*10**(-footer_places)
            floating_bound=max(math.ulp(declared)*4,math.ulp(derived)*4,1e-8)
            state='exact'if abs(difference)<=floating_bound else 'rounding_difference'if rounding_bound is not None and abs(difference)<=rounding_bound else 'different'
            evidence.append({'field':key,'declared':declared,'derived_rows_total':derived,'difference':difference,
                'state':state,'rounding_bound':rounding_bound,'rounding_basis':'native_fixed_decimal_formats'if rounding_bound is not None else None,
                'row_count':len(values),'row_decimal_places':places,'footer_decimal_places':footer_places,
                'cell':l._cell(col+1,ri),'basis':'qualified_source_rows_not_footer_replacement'})
        if through_row is None or ri >= through_row:
            break
    return evidence


def valid_scope(ledger):
    """An explicit native profile and its byte-bound header proof, not any None year."""
    import developaid_monitor_ledgers as l
    if not isinstance(ledger, dict):return False
    if ledger.get('period_scope')!=SCOPE or ledger.get('source_profile')!=PROFILE or ledger.get('period_year')is not None:return False
    proof=ledger.get('scope_proof')or{};source=ledger.get('source')or{}
    if not isinstance(source,dict) or any(not isinstance(source.get(k),str) or not source[k].strip() for k in ('filename','sheet')):return False
    if (not isinstance(proof,dict)or proof.get('schema')!=PROFILE or proof.get('period_scope')!=SCOPE
            or proof.get('period_year')is not None or not re.fullmatch('[0-9a-f]{64}',str(ledger.get('file_sha256')or''))
            or proof.get('file_sha256')!=ledger.get('file_sha256')or proof.get('source')!={k:source.get(k)for k in('filename','sheet')}):return False
    plan,cumulative=proof.get('plan_header')or{},proof.get('cumulative_header')or{}
    if not isinstance(plan,dict) or not isinstance(cumulative,dict):return False
    if not _plan_label(plan.get('label'))or not re.search(r'выполнен.*с начала строительств',_n(cumulative.get('label'))):return False
    coords=[l._cell_coordinates(x.get('cell'))for x in [plan,cumulative]]
    headers=proof.get('period_headers')
    if not (all(coords) and coords[0][1]==coords[1][1] and coords[0][0]<coords[1][0]
            and isinstance(headers,list) and 0<len(headers)<=l.MAX_COLUMNS):return False
    header_cells=[]
    for h in headers:
        if not isinstance(h,dict) or not isinstance(h.get('label'),str):return False
        cell=l._cell_coordinates(h.get('cell'))
        if (not cell or cell[1]!=coords[0][1] or not coords[0][0]<cell[0]<coords[1][0]
                or not re.match(r'^выполнение\s*(?:№|n)\s*\d+',_n(h['label']))):return False
        header_cells.append(cell)
        first,last=h.get('date_start'),h.get('date_end')
        if first is not None and l._day(first)!=first or last is not None and l._day(last)!=last:return False
        if last is not None and (first is None or first>last):return False
    return len(header_cells)==len(set(header_cells)) and header_cells==sorted(header_cells)


def _incomplete_count(items):
    import developaid_monitor_ledgers as l
    members=l.aggregation_members(items)
    return sum(not x['unit']or any(l._number(x.get(k))is None for k in ('plan_quantity','completed_quantity','planned_amount','completed_amount'))
                   or any(period.get('invalid_fields')for period in x['periods'])for x in members)


def customer_material_block(rows, ledger):
    """Recognize only a closed, separately numbered receipt table after work totals."""
    if not has_customer_header(ledger):
        return None
    headers = [i for i, row in enumerate(rows) if len(row) >= 5 and
               [_n(v) for v in row[:5]] == ['№ п/п', 'основание передачи', 'давальческие материалы',
                                             'ед. изм.', 'кол-во']]
    if len(headers) != 1:
        return None
    start, = headers
    if not start:
        return None
    total = start - 1
    if rows[total] and _n(rows[total][0]).startswith('в том числе ндс'):
        total -= 1
    if total < 0 or not rows[total]:
        return None
    rubles = _n(rows[total][0]) == 'всего работ, с ндс, руб.:'
    if not rubles and _n(rows[total][0]) != 'всего работ:':
        return None
    footer = ('всего давальческих материалов, без ндс, руб.:' if rubles else
              'всего давальческих материалов, без ндс:')

    def receipt(value):
        text = _n(value)
        return text.startswith('накладная ') or (rubles and bool(
            re.match(r'^накладные по форме № м-15:\s+\S', text)))

    for end in range(start + 1, len(rows)):
        row = rows[end]
        if row and _n(row[0]) == footer:
            break
        if (len(row) < 4 or type(row[0]) not in (int, float) or row[0] != end - start
                or not _n(row[2]) or not _n(row[3])
                or (_n(row[1]) and not receipt(row[1]))):
            return None
    else:
        return None
    if end <= start + 1 or not receipt(rows[start+1][1]):
        return None
    items = ledger['items']
    work = [x for x in items if x['source']['row'] <= total]
    if not work or [x['source']['row'] for x in items[len(work):]] != list(range(start+1, end+1)):
        return None
    # Preserve all competing totals up to the receipt boundary. More than one pair
    # cannot certify the work amount, regardless of which pair matches first.
    checks = footer_evidence(rows, profile(rows), work, through_row=total + 1)
    return {'file_sha256':ledger['file_sha256'], 'sheet':ledger['source']['sheet'],
            'filename':ledger['source']['filename'], 'header':start+1, 'last':end, 'footer_evidence':checks}


def has_customer_header(ledger):
    return ledger.get('period_scope') == SCOPE and any(
        _n(x.get('position')) == 'основание передачи' and _n(x.get('name')) == 'давальческие материалы'
        and _n(x.get('unit')) == 'ед. изм.' for x in ledger.get('items') or [])


def work_projection(ledger, blocks):
    """Filter only a derived work view. Keep native items and selection tokens intact."""
    if not has_customer_header(ledger):
        return ledger
    matches = [b for b in blocks if b['file_sha256'] == ledger.get('file_sha256')
               and b['sheet'] == ledger['source']['sheet'] and b['filename'] == ledger['source']['filename']]
    if len(matches) != 1:
        return ledger
    block, = matches
    first, last = block['header'], block['last']
    items = ledger['items']
    work = [x for x in items if x['source']['row'] < first]
    if not work or [x['source']['row'] for x in items[len(work):]] != list(range(first,last+1)):
        return ledger
    checks = block['footer_evidence']
    complete = ([x['field'] for x in checks] == ['planned_amount', 'completed_amount']
                and all(x['state'] in ('exact','rounding_difference') for x in checks))
    incomplete = _incomplete_count(work)
    return dict(ledger, items=work, footer_evidence=checks, financial_source_complete=complete,
                incomplete_rows_count=incomplete, source_complete=complete and incomplete == 0)
