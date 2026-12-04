from contextlib import closing

import pytest

import company_data as data
from tests import pg_helpers


@pytest.fixture
def database():
    config = pg_helpers.test_db_config()
    pg_helpers.reset_companies_table(config)
    pg_helpers.reset_videos_table(config)
    data.initialize(config)
    with closing(data.connect(config)) as db, db, db.cursor() as cur:
        cur.execute('CREATE TABLE videos (company_name TEXT UNIQUE, video_url TEXT)')
        for name in ('missing','empty','ready'):
            cur.execute('INSERT INTO companies(company_name,web,postcode,status) VALUES (%s,%s,%s,0)',
                        (name,'https://example.org','01067'))
        cur.execute("INSERT INTO videos VALUES ('empty','  '),('ready','http://server/a.webm')")
    return config


def test_only_companies_without_usable_video_are_selected(database):
    assert [r['company_name'] for r in data.select_for_address_video(database)] == ['missing','empty']
    assert len(data.select_for_address_video(database,limit=1)) == 1
    assert data.select_for_address_video(database,company_name='ready') == []


def test_fill_missing_address_preserves_existing_and_checks_snapshot(database):
    row = data.select_for_address_video(database)[0]
    updated = data.save_missing_address(database, row,
        dict(postcode='99999',city='Dresden',street='Hauptstraße',house_no='12a'), {})
    assert updated['postcode']=='01067'
    assert updated['city']=='Dresden'
    assert updated['status']==0
    assert updated['updated_at'] != row['updated_at']
    assert data.save_missing_address(database,row,dict(city='Elsewhere'),{}) is None


def test_partial_merge_marks_incomplete_and_preserves_literal_fields(database):
    with closing(data.connect(database)) as db,db,db.cursor() as cur:
        cur.execute("UPDATE companies SET postcode=' 01067 ',city=' ',street='Hauptstraße' WHERE company_name='missing'")
    row=data.select_for_address_video(database)[0]
    updated=data.save_missing_address(database,row,dict(postcode='wrong',city='Dresden'),{})
    assert updated['postcode']==' 01067 '
    assert updated['city']=='Dresden'
    assert updated['street']=='Hauptstraße'
    assert updated['status']==3


def test_tabs_and_unicode_blanks_are_missing_values(database):
    with closing(data.connect(database)) as db,db,db.cursor() as cur:
        cur.execute('UPDATE companies SET postcode=%s WHERE company_name=%s',('\t\n\u00a0','missing'))
        cur.execute('UPDATE videos SET video_url=%s WHERE company_name=%s',('\t\n\u00a0','empty'))
    rows=data.select_for_address_video(database)
    assert [r['company_name'] for r in rows]==['missing','empty']
    updated=data.save_missing_address(database,rows[0],dict(postcode='01067',city='Dresden',street='Hauptstraße',house_no='12a'),{})
    assert updated['postcode']=='01067'
    assert updated['status']==0


def test_successful_finish_updates_only_current_company_snapshot(database):
    row=data.select_for_address_video(database)[0]
    ready=data.save_missing_address(database,row,dict(city='Dresden',street='Hauptstraße',house_no='12a'),{})
    saved=data.finish_address_video(database,ready)
    assert saved['status']==0 and saved['updated_at']!=ready['updated_at']
    assert all(saved[key]==ready[key] for key in data.ADDRESS_COLUMNS)
    assert data.finish_address_video(database,ready) is None
