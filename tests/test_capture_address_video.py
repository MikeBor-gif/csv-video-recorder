import subprocess
import sys
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, AsyncMock

import pytest

import capture_address_video as capture


def test_help_does_not_require_runtime_configuration():
    result = subprocess.run([sys.executable,'capture_address_video.py','--help'],
                            capture_output=True,text=True)
    assert result.returncode == 0, result.stderr
    assert '--extension-dir' in result.stdout


def test_address_completeness_and_merge_keep_string_values():
    from address_entry import Address
    assert Address('01067','Dresden','Hauptstraße','12a').complete
    assert not Address(' ','Dresden','Hauptstraße','12a').complete


@pytest.fixture
def row():
    return dict(id=3,company_name='Fixture',web='https://shop.test',country='DE',
                postcode='01067',city='Dresden',street='Hauptstraße',house_no='12a',
                status=0,updated_at='revision1')


def test_complete_address_does_not_call_impressum(row,monkeypatch):
    extract=AsyncMock(side_effect=AssertionError('no extraction for complete address'))
    monkeypatch.setattr(capture,'_extract_address_async',extract)
    assert asyncio.run(capture.ensure_address({},row,capture.new_result(row)))==row
    extract.assert_not_called()


def test_missing_address_uses_nested_components_even_when_status_ok(row,monkeypatch):
    import company_data as data
    row['city']=None
    updated=dict(row,city='Dresden',updated_at='revision2')
    monkeypatch.setattr(capture,'_extract_address_async',AsyncMock(return_value=(
        {'raw_json':{'postal_address':{'city':'Dresden'}}},{'city':'Dresden'},None)))
    save=Mock(return_value=updated)
    monkeypatch.setattr(data,'save_missing_address',save)
    result=capture.new_result(row)
    assert asyncio.run(capture.ensure_address({},row,result))==updated
    assert save.call_args.args[2]=={'city':'Dresden'}
    assert result['address_source']=='Impressum'


def test_incomplete_address_never_opens_browser_or_uploads(row,monkeypatch):
    monkeypatch.setattr(capture,'ensure_address',AsyncMock(side_effect=capture.WorkflowError('address_incomplete','missing city')))
    checkout=AsyncMock()
    upload=AsyncMock()
    monkeypatch.setattr(capture,'checkout_and_record',checkout)
    monkeypatch.setattr(capture,'upload_and_finish',upload)
    result=capture.new_result(row)
    asyncio.run(capture.process_company(None,{},row,result,{}))
    assert result['status']=='address_incomplete'
    checkout.assert_not_awaited()
    upload.assert_not_awaited()


def test_committed_upload_timeout_is_reconciled_without_second_upload(row,monkeypatch):
    import company_data as data
    import video_client
    monkeypatch.setattr(capture,'snapshot_current',AsyncMock(return_value=True))
    monkeypatch.setattr(data,'find_address_video',Mock(side_effect=[None,'http://server/video','http://server/video']))
    monkeypatch.setattr(data,'finish_address_video',Mock(return_value=dict(row,status=0)))
    monkeypatch.setattr(capture,'published_video_matches',AsyncMock(return_value=True))
    upload=AsyncMock(side_effect=TimeoutError('response lost'))
    monkeypatch.setattr(capture,'_upload_video_async',upload)
    result=capture.new_result(row)
    result['video_path']='record.webm'
    asyncio.run(capture.upload_and_finish(SimpleNamespace(server='http://server'),{},row,result))
    assert result['status']=='success'
    assert result['video_url']=='http://server/video'
    assert result['published']
    assert upload.call_count==1


def test_http_rejection_does_not_certify_another_process_video(row,monkeypatch):
    import company_data as data
    import video_client
    monkeypatch.setattr(capture,'snapshot_current',AsyncMock(return_value=True))
    monkeypatch.setattr(data,'find_address_video',Mock(side_effect=[None,'http://server/OTHER.webm','http://server/OTHER.webm']))
    monkeypatch.setattr(data,'finish_address_video',Mock(return_value=row))
    monkeypatch.setattr(capture,'_upload_video_async',AsyncMock(side_effect=video_client.VideoClientError('HTTP 413 upload rejected')))
    result=capture.new_result(row)
    result['video_path']='my-record.webm'
    with pytest.raises(capture.WorkflowError) as exc:
        asyncio.run(capture.upload_and_finish(SimpleNamespace(server='http://server'),{},row,result))
    assert exc.value.status=='upload_failed'
    assert not result['published']


def test_published_video_retained_when_company_update_conflicts(row,monkeypatch):
    import company_data as data
    import video_client
    monkeypatch.setattr(capture,'snapshot_current',AsyncMock(return_value=True))
    monkeypatch.setattr(data,'find_address_video',Mock(side_effect=[None,'http://server/video']))
    monkeypatch.setattr(data,'finish_address_video',Mock(return_value=None))
    monkeypatch.setattr(capture,'_upload_video_async',AsyncMock(return_value='http://server/video'))
    result=capture.new_result(row)
    with pytest.raises(capture.WorkflowError) as exc:
        asyncio.run(capture.upload_and_finish(SimpleNamespace(server='http://server'),{},row,result))
    assert exc.value.status=='db_update_failed'
    assert result['published'] and result['video_url']=='http://server/video'


def test_json_checkpoint_keeps_previous_valid_file_on_serialization_error(tmp_path):
    target=tmp_path/'result.json'
    capture.write_results(target,[{'status':'success','company_name':'Straße'}])
    with pytest.raises(TypeError):
        capture.write_results(target,[object()])
    assert json.loads(target.read_text(encoding='utf-8'))[0]['status']=='success'
    assert list(tmp_path.glob('*.tmp'))==[]


def test_stop_on_first_waits_for_success(row,tmp_path,monkeypatch):
    import company_data as data
    monkeypatch.setattr(data,'db_config_from_env',lambda: {})
    monkeypatch.setattr(data,'select_for_address_video',lambda *args:[row,dict(row,id=4),dict(row,id=5)])
    monkeypatch.setattr(capture,'runtime_preflight',lambda config: {})
    async def process(config,db,item,result,manifest):
        result['status']='success' if item['id']==4 else 'blocked'
    monkeypatch.setattr(capture,'process_company',process)
    cfg=SimpleNamespace(company=None,limit=None,output=str(tmp_path/'result.json'),stop_on_first=True)
    assert asyncio.run(capture.run_batch(cfg))==1
    assert len(json.loads(Path(cfg.output).read_text()))==2


def test_config_file_env_and_cli_precedence(tmp_path,monkeypatch):
    for key in ('QWFV_WIDTH','QWFV_HEIGHT','QWFV_PROFILE_DIR'):
        monkeypatch.delenv(key,raising=False)
    env=tmp_path/'test.env'
    env.write_text('QWFV_WIDTH=1000\nQWFV_HEIGHT=600\n',encoding='utf-8')
    monkeypatch.setenv('QWFV_WIDTH','1200')
    cfg=capture.parse_config(['--env-file',str(env),'--width','1280'])
    assert cfg.width==1280 and cfg.height==600


def test_non_german_complete_address_is_not_presented_as_german(row):
    row['country']='Austria'
    with pytest.raises(capture.WorkflowError,match='not Germany'):
        asyncio.run(capture.ensure_address({},row,capture.new_result(row)))


@pytest.mark.parametrize('source,extracted', [('AT','DE'),('DE','AT'),(None,'AT')])
def test_partial_foreign_address_never_reaches_persistence(row,monkeypatch,source,extracted):
    import company_data as data
    row.update(country=source,city=None)
    extract=AsyncMock(return_value=({},dict(country=extracted,city='Dresden'),None))
    save=Mock(return_value=dict(row,city='Dresden'))
    monkeypatch.setattr(capture,'_extract_address_async',extract)
    monkeypatch.setattr(data,'save_missing_address',save)
    with pytest.raises(capture.WorkflowError,match='not Germany'):
        asyncio.run(capture.ensure_address({},row,capture.new_result(row)))
    save.assert_not_called()
    if source == 'AT':
        extract.assert_not_called()


@pytest.mark.parametrize('source,extracted', [(None,'DE'),('DE',None),(None,None),(' de ','Deutschland')])
def test_partial_german_or_unspecified_countries_can_merge(row,monkeypatch,source,extracted):
    import company_data as data
    row.update(country=source,city=None)
    updated=dict(row,city='Dresden')
    monkeypatch.setattr(capture,'_extract_address_async',AsyncMock(return_value=(
        {},dict(country=extracted,city='Dresden'),None)))
    save=Mock(return_value=updated)
    monkeypatch.setattr(data,'save_missing_address',save)
    assert asyncio.run(capture.ensure_address({},row,capture.new_result(row))) == updated
    save.assert_called_once()
    assert updated['country'] == source


@pytest.mark.parametrize('remote_bytes,match',[(b'current-record',True),(b'OTHER-record',False)])
def test_ambiguous_upload_proof_compares_actual_published_bytes(tmp_path,remote_bytes,match):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(remote_bytes)
        def log_message(self,*args):
            pass
    source=tmp_path/'record.webm'
    source.write_bytes(b'current-record')
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    try:
        origin=f'http://127.0.0.1:{server.server_port}'
        assert asyncio.run(capture.published_video_matches(origin+'/media/record',source,origin)) is match
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_cancelled_batch_checkpoints_current_company(row,tmp_path,monkeypatch):
    import company_data as data
    monkeypatch.setattr(data,'db_config_from_env',lambda: {})
    monkeypatch.setattr(data,'select_for_address_video',lambda *args:[row])
    monkeypatch.setattr(capture,'runtime_preflight',lambda config: {})
    monkeypatch.setattr(capture,'ensure_address',AsyncMock(side_effect=asyncio.CancelledError()))
    cfg=SimpleNamespace(company=None,limit=None,output=str(tmp_path/'result.json'),stop_on_first=False)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(capture.run_batch(cfg))
    assert json.loads(Path(cfg.output).read_text())[0]['status']=='cancelled'


def test_empty_selection_does_not_validate_or_launch_browser(tmp_path,monkeypatch):
    import company_data as data
    monkeypatch.setattr(data,'db_config_from_env',lambda: {})
    monkeypatch.setattr(data,'select_for_address_video',lambda *args:[])
    preflight=Mock(side_effect=AssertionError('no browser/config work for empty selection'))
    monkeypatch.setattr(capture,'runtime_preflight',preflight)
    cfg=SimpleNamespace(company=None,limit=None,output=str(tmp_path/'result.json'))
    assert asyncio.run(capture.run_batch(cfg))==0
    preflight.assert_not_called()


def test_company_change_before_checkout_prevents_browser(row,monkeypatch):
    monkeypatch.setattr(capture,'snapshot_current',AsyncMock(return_value=False))
    checkout=AsyncMock()
    monkeypatch.setattr(capture,'checkout_and_record',checkout)
    result=capture.new_result(row)
    asyncio.run(capture.process_company(None,{},row,result,{}))
    assert result['status']=='conflict'
    checkout.assert_not_awaited()


@pytest.mark.parametrize('failure',[None,'runtime','extension','key','database','server'])
def test_check_config_reports_readiness_without_external_side_effects(tmp_path,monkeypatch,caplog,failure):
    from unittest.mock import MagicMock
    import company_data as data
    import requests
    monkeypatch.setenv('DEEPSEEK_API_KEY','diagnostic-secret')
    config=SimpleNamespace(env_file=str(tmp_path/'local.env'),extension_dir=str(tmp_path/'extension'),
                           server='http://127.0.0.1:8000')
    monkeypatch.setattr(capture,'validate_runtime',Mock())
    monkeypatch.setattr(capture,'read_manifest',Mock(return_value={}))
    monkeypatch.setattr(data,'db_config_from_env',lambda: {'host':'127.0.0.1'})
    storage=Mock()
    monkeypatch.setattr(data,'check_address_video_storage',storage)
    session=MagicMock()
    session.__enter__.return_value=session
    response=session.get.return_value.__enter__.return_value
    response.status_code=200
    response.json.return_value={'status':'ok'}
    monkeypatch.setattr(requests,'Session',lambda:session)
    if failure in ('runtime','extension'):
        getattr(capture,'validate_runtime' if failure=='runtime' else 'read_manifest').side_effect=ValueError('invalid fixture')
    elif failure=='key':
        monkeypatch.delenv('DEEPSEEK_API_KEY')
    elif failure=='database':
        monkeypatch.setattr(data,'db_config_from_env',Mock(side_effect=RuntimeError('missing DB_NAME, DB_USER, DB_PASSWORD')))
    elif failure=='server':
        response.status_code=503
    for name in ('run_batch','checkout_and_record','_extract_address_async','_upload_video_async'):
        monkeypatch.setattr(capture,name,Mock(side_effect=AssertionError('no side effects in diagnostics')))
    with caplog.at_level('DEBUG'):
        assert capture.check_config(config)==(2 if failure else 0)
    assert 'READY' in caplog.text and 'diagnostic-secret' not in caplog.text
    assert list(tmp_path.iterdir())==[]
    assert session.trust_env is False
    if failure!='database':
        storage.assert_called_once()


def test_check_config_cli_routes_without_batch(monkeypatch):
    monkeypatch.setattr(capture,'parse_config',lambda argv:SimpleNamespace(check_config=True))
    monkeypatch.setattr(capture,'configure_logging',lambda:None)
    monkeypatch.setattr(capture,'check_config',Mock(return_value=0))
    batch=Mock(side_effect=AssertionError('batch must not start'))
    monkeypatch.setattr(capture,'run_batch',batch)
    assert capture.main(['--check-config'])==0
    batch.assert_not_called()


def test_deepseek_provider_builds_with_socks_proxy_without_network(monkeypatch):
    """Browser-Use masks missing SOCKS transport as a misleading DeepSeek-extra error."""
    import socket
    from pydantic_ai.models import infer_model
    monkeypatch.setenv('DEEPSEEK_API_KEY','offline-provider-fixture')
    monkeypatch.setenv('HTTPS_PROXY','socks5://127.0.0.1:9')
    monkeypatch.setenv('ALL_PROXY','socks5://127.0.0.1:9')
    monkeypatch.delenv('NO_PROXY',raising=False)
    monkeypatch.delenv('no_proxy',raising=False)
    with monkeypatch.context() as network_guard:
        network_guard.setattr(socket.socket,'connect',Mock(side_effect=AssertionError('no API calls in provider setup')))
        model=infer_model('deepseek:deepseek-flash')
    assert model.model_name=='deepseek-flash'
    asyncio.run(model.client.close())
