import pymupdf
import pytest
import developaid_contract_disk_source as disk
from tests.test_contract_documents_are_read_from_their_tables import _page, _text

ROW = dict(customer='ООО «Один»', contractor='ООО «Два»')


def annex(issue=''):
    with pymupdf.open() as doc:
        for i in range(2):
            page = _page(doc)
            if not (i == 0 and issue == 'missing'):
                _text(page, 40, 510, 'ОТПРАВЛЕНО ООО "Два", представитель')
            name = 'Три' if i == 0 and issue == 'other' else 'Один'
            _text(page, 40, 540, f'УТВЕРЖДЕНО ООО "{name}", представитель')
        _text(page, 75, 400, 'ГЕНПОДРЯДЧИК:')
        _text(page, 75, 413, 'Директор')
        _text(page, 75, 426, 'ООО "Один"')
        _text(page, 460, 413, 'Генеральный директор')
        _text(page, 480 if issue == 'shift' else 460, 426, 'ООО "Два"')
        _text(page, 460, 400, 'ПОДРЯДЧИК:')
        if issue == 'duplicate':
            _text(page, 480, 300, 'ПОДРЯДЧИК:')
        if issue == 'extra':
            _text(page, 250, 426, 'ООО "Три"')
        return doc.tobytes()


def test_annex_signatures_use_geometry_only_for_verified_annex():
    raw = annex()
    proofs = disk.pdf_party_proofs(raw, ROW, annex=True)
    assert proofs['contractor']['quote'] == 'ООО "Два"'
    assert proofs['customer']['role_cell'] == 'ГЕНПОДРЯДЧИК:'
    for proof in proofs.values():
        assert proof['page'] == 2 and proof['basis'] == 'annex_signature_cells'
    with pytest.raises(disk.DiskSourceProblem):
        disk.pdf_party_proofs(raw, ROW)
    with pytest.raises(disk.DiskSourceProblem):
        disk.pdf_party_proofs(raw, dict(customer=ROW['contractor'], contractor=ROW['customer']), annex=True)


@pytest.mark.parametrize('issue', ['shift', 'missing', 'other', 'duplicate', 'extra'])
def test_ambiguous_annex_stays_in_review(issue):
    with pytest.raises(disk.DiskSourceProblem):
        disk.pdf_party_proofs(annex(issue), ROW, annex=True)


def compact(annex, issue):
    from tests.test_contract_documents_are_read_from_their_tables import _font
    with pymupdf.open() as doc:
        for i in range(3 if annex else 2):
            if annex:
                page = _page(doc)
            else:
                page = doc.new_page(width=595, height=842)
                page.insert_font(fontname='cyr', fontfile=_font())
            _text(page, 40, 510, 'ОТПРАВЛЕНО ООО "Два", представитель')
            if i or issue != 'missing':
                _text(page, 40, 540, 'УТВЕРЖДЕНО ООО "Один", представитель')
        x = 410 if annex else 330
        _text(page, 60, 360, 'ГЕНПОДРЯДЧИК' if annex else 'Генподрядчик:')
        _text(page, x, 360, 'ПОДРЯДЧИК' if annex else 'Подрядчик:')
        _text(page, 60, 372, ('Директор ' if annex else '') + 'ООО "Один"')
        name = 'Три' if issue == 'other' else 'Два'
        _text(page, x + (10 if issue == 'shift' else 0), 372,
              ('Генеральный директор ' if annex else '') + f'ООО «{name}»')
        if issue == 'extra':
            _text(page, 230, 372, 'ООО «Три»')
        if issue == 'duplicate':
            _text(page, x, 300, 'ПОДРЯДЧИК:')
        return doc.tobytes()


@pytest.mark.parametrize('is_annex', [True, False])
def test_compact_signature_layout_only_for_its_document_type(is_annex):
    raw = compact(is_annex, '')
    proof = disk.pdf_party_proofs(raw, ROW, annex=is_annex, amendment=not is_annex)
    assert proof['contractor']['page'] == (3 if is_annex else 2)
    assert proof['customer']['quote'].endswith('ООО "Один"')
    with pytest.raises(disk.DiskSourceProblem):
        disk.pdf_party_proofs(raw, ROW, annex=not is_annex, amendment=is_annex)


@pytest.mark.parametrize('is_annex', [True, False])
@pytest.mark.parametrize('issue', ['other', 'missing', 'extra', 'duplicate', 'shift'])
def test_compact_signature_layout_rejects_conflict(is_annex, issue):
    with pytest.raises(disk.DiskSourceProblem):
        disk.pdf_party_proofs(compact(is_annex, issue), ROW, annex=is_annex, amendment=not is_annex)


@pytest.mark.parametrize('issue', ['', 'missing', 'shift', 'swapped', 'other', 'duplicate'])
def test_multi_page_legal_columns_require_every_page_and_alignment(issue):
    with pymupdf.open() as doc:
        for i in range(5):
            page = _page(doc)
            if i or issue != 'missing':
                _text(page, 40, 510, 'ОТПРАВЛЕНО ООО "Два", представитель')
            name = 'Три' if issue == 'other' and i == 2 else 'Один'
            _text(page, 40, 540, f'УТВЕРЖДЕНО ООО "{name}", представитель')
        _text(page, 60, 350, 'Генподрядчик:')
        _text(page, 460, 350, 'Подрядчик:')
        _text(page, 60, 364, 'ООО «Два»' if issue == 'swapped' else 'ООО «Один»')
        _text(page, 480 if issue == 'shift' else 460, 364, 'ООО "Два"')
        if issue == 'duplicate':
            _text(page, 460, 300, 'Подрядчик:')
        raw = doc.tobytes()
    if issue:
        with pytest.raises(disk.DiskSourceProblem):
            disk.pdf_party_proofs(raw, ROW, annex=True)
    else:
        parties = disk.pdf_party_proofs(raw, ROW, annex=True)
        assert parties['contractor']['page'] == 5
        assert parties['customer']['quote'] == 'ООО «Один»'
