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
