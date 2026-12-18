"""Synthetic two-page acts with separate label cells in PDF drawing order."""
import pymupdf
import pytest

import developaid_contract_disk_source as disk
from tests.test_contract_documents_are_read_from_their_tables import _page, _font

ROW = dict(customer='ООО «Один»', contractor='ООО «Два»')


def cells(swap=False, extra=False, offset=0):
    with pymupdf.open() as doc:
        for i in range(2):
            p = _page(doc)
            positions = []
            for j, label in enumerate(['Генподрядчик:', 'Подрядчик:']):
                y = 60+j*45
                p.insert_text((40, y), label, fontsize=7, fontname='cyr')
                right = p.get_text('words')[-1][2]
                positions.append((j, y, right))
            for j, y, right in positions:
                name = list(ROW.values())[1-j if i and swap else j]
                text = 'Директор '+name if i else name+(', 123456, город' if j else ', ИНН 1234567890 КПП 123456789')
                p.insert_text((right+3+offset, y), text, fontsize=7, fontname='cyr')
                if extra:
                    p.insert_text((400, y), 'ООО «Три»', fontsize=7, fontname='cyr')
        return doc.tobytes()


def test_pair_requires_both_pages_and_both_distinct_parties():
    raw = cells()
    proofs = disk.pdf_party_proofs(raw, ROW, act=True)
    assert proofs['customer']['quote'] == ROW['customer']
    assert proofs['contractor']['repeated_page'] == 2
    for content in (cells(swap=True), cells(extra=True), cells(offset=25)):
        with pytest.raises(disk.DiskSourceProblem):
            disk.pdf_party_proofs(content, ROW, act=True)
    with pytest.raises(disk.DiskSourceProblem):
        disk.pdf_party_proofs(raw, ROW)


def stacked(swap=False, shift=0, extra=False):
    with pymupdf.open(stream=cells(offset=24), filetype='pdf') as doc:
        doc.delete_page(1)
        page = _page(doc)
        for i, label in enumerate(['Генподрядчик:', 'Подрядчик:']):
            y = 110+50*i
            page.insert_text((60, y), label+'    ', fontsize=8, fontname='cyr')
            page.insert_text((710, y), 'Примеров А. Б.', fontsize=8, fontname='cyr')
            name = list(ROW.values())[1-i if swap else i].replace('«', '"').replace('»', '"')
            font = pymupdf.Font(fontfile=_font())
            for line, dy in [('Директор', -5), (name, 5)]:
                x = 345-font.text_length(line, fontsize=8)/2
                page.insert_text((x+(shift if dy > 0 else 0), y+dy), line, fontsize=8, fontname='cyr')
            if extra:
                page.insert_text((655, y), 'ООО «Три»', fontsize=8, fontname='cyr')
        return doc.tobytes()


def test_stacked_roles_require_centred_names_and_consistent_header():
    result = disk.pdf_party_proofs(stacked(), ROW, act=True)
    assert result['customer']['repeated_quote'] == 'ООО "Один"'
    for raw in (stacked(swap=True), stacked(shift=12), stacked(extra=True)):
        with pytest.raises(disk.DiskSourceProblem):
            disk.pdf_party_proofs(raw, ROW, act=True)


@pytest.mark.parametrize('swapped', [False, True])
def test_single_page_act_requires_roles_above_and_below_table(swapped):
    with pymupdf.open() as doc:
        page = _page(doc)
        for base in (70, 440):
            for i, role in enumerate(('Генподрядчик:', 'Подрядчик:')):
                page.insert_text((40, base+i*38), role, fontsize=7, fontname='cyr')
            labels = page.get_text('words')[-2:]
            for i, label in enumerate(labels):
                name = list(ROW.values())[1-i if swapped and base == 440 else i]
                line = name+', 123456, город' if base == 70 else 'Директор '+name.replace('«', '"').replace('»', '"')
                page.insert_text((label[2]+3, base+i*38), line, fontsize=7, fontname='cyr')
        raw = doc.tobytes()
    if swapped:
        with pytest.raises(disk.DiskSourceProblem):
            disk.pdf_party_proofs(raw, ROW, act=True)
    else:
        assert disk.pdf_party_proofs(raw, ROW, act=True)['contractor']['repeated_page'] == 1


@pytest.mark.parametrize('case', ['inline', 'stacked', 'swapped', 'extra', 'middle', 'two', 'four', 'counter', 'other_footer', 'extra_role'])
def test_three_page_portrait_requires_matching_signature_roles(case):
    with pymupdf.open() as doc:
        count = {'two':2, 'four':4}.get(case,3)
        for i in range(count):
            page = doc.new_page(width=595, height=842)
            page.insert_font(fontname='cyr', fontfile=_font())
            if i == 2 and case in ('counter','other_footer'):
                page.insert_text((40,810),'Страница  3 из 3',fontsize=8,fontname='cyr')
                if case == 'other_footer':
                    page.insert_text((40,120),'Другая редакция',fontsize=8,fontname='cyr')
                continue
            if i == 0 and case == 'extra_role':
                page.insert_text((30,70),'Подрядчик:',fontsize=8,fontname='cyr')
            if 0 < i < count-1 and case not in ('counter','other_footer'):
                if case == 'middle':
                    page.insert_text((40, 110), 'Подрядчик: ООО «Три»', fontsize=8, fontname='cyr')
                continue
            for j, label in enumerate(['Генподрядчик:', 'Подрядчик:']):
                page.insert_text((40, 100+j*60), label, fontsize=8, fontname='cyr')
            labels = page.get_text('words')
            for j, label in enumerate(labels):
                y = 100+j*60
                name = list(ROW.values())[1-j if case == 'swapped' and i and j < 2 else j % 2]
                if i == 0:
                    page.insert_text((label[2]+16, y), name+', 123456, город', fontsize=8, fontname='cyr')
                    continue
                name = name.replace('«','"').replace('»','"')
                lines = [('Директор', -5), (name, 5)] if case == 'stacked' else [('Директор '+name, 0)]
                for text, offset in lines:
                    x = 245-pymupdf.Font(fontfile=_font()).text_length(text, fontsize=8)/2
                    page.insert_text((x, y+offset), text, fontsize=8, fontname='cyr')
                if case == 'extra':
                    page.insert_text((340, y), 'ООО «Три»', fontsize=8, fontname='cyr')
        content = doc.tobytes()
    if case in ('inline', 'stacked', 'two', 'four', 'counter'):
        expected = 2 if case == 'counter' else count
        assert disk.pdf_party_proofs(content, ROW, act=True)['customer']['repeated_page'] == expected
    else:
        with pytest.raises(disk.DiskSourceProblem):
            disk.pdf_party_proofs(content, ROW, act=True)
