from pathlib import Path
import pytest

from scripts.prepare_address_demo import prepare_demo


def test_demo_roundtrip_uses_real_importer_and_preserves_unicode_and_postcode(tmp_path):
    target=tmp_path/'demo.csv'
    rows=prepare_demo('employer-01',target)
    assert [r['company_name'] for r in rows]==['Task5 Rupp employer-01','Task5 Schmuck employer-01']
    assert rows[1]['postcode']=='08344' and rows[1]['city']=='Grünhain-Beierfeld'
    assert rows[0]['street']=='Bahnhofstraße'
    assert target.read_bytes().decode('utf-8').startswith('URL;Company Name;')


def test_demo_refuses_to_overwrite_existing_csv(tmp_path):
    target=tmp_path/'demo.csv'
    target.write_text('existing',encoding='utf-8')
    with pytest.raises(FileExistsError):
        prepare_demo('employer-01',target)
    assert target.read_text(encoding='utf-8')=='existing'


@pytest.mark.parametrize('label',['','../escape','bad label'])
def test_demo_rejects_invalid_labels_without_creating_files(tmp_path,label):
    with pytest.raises(ValueError):
        prepare_demo(label,tmp_path/'demo.csv')
    assert list(tmp_path.iterdir())==[]
