"""Real loopback HTTP and standalone process exit; no paid API or DB writes."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import sys
import threading
import asyncio
import json
import multiprocessing
import os
from contextlib import contextmanager
from urllib.parse import urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('operation',['upload','extract'])
def test_cancelled_network_phase_does_not_hold_cli_executor(tmp_path,operation):
    received=threading.Event()
    release=threading.Event()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def do_POST(self):
            self.rfile.read(int(self.headers.get('Content-Length','0')))
            self.do_GET()
        def do_GET(self):
            received.set()
            release.wait(timeout=12)
            try:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"video_url":"http://server/video"}')
            except (BrokenPipeError,ConnectionResetError):
                pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    # Inject the extraction transport at the module boundary in both parent and
    # spawned child; all actual HTTP remains real, with no public-site/API access.
    (tmp_path/'enrich_companies.py').write_text('''
def enrich_one(row,session,extractor=None,**kwargs):
    session.trust_env=False
    session.get(row['web'],timeout=10)
    return {}
''',encoding='utf-8')
    video=tmp_path/'video.webm'
    video.write_bytes(b'video'*100)
    driver=tmp_path/'cancel_driver.py'
    cancel_marker=tmp_path/'cancel'
    driver.write_text(f'''
import asyncio
import sys
import os
from pathlib import Path
sys.path.insert(0,{str(ROOT)!r})
sys.path.insert(0,{str(tmp_path)!r})
from types import SimpleNamespace
from unittest.mock import AsyncMock
import capture_address_video as capture
import company_data
os.environ['QWFV_LOG_LEVEL']='DEBUG'
capture.configure_logging()

async def main():
    row=dict(id=1,company_name='Fixture',country='DE',web=sys.argv[2],updated_at='revision')
    result=capture.new_result(row)
    result['video_path']={str(video)!r}
    capture.snapshot_current=AsyncMock(return_value=True)
    company_data.find_address_video=lambda *args:None
    if sys.argv[1]=='upload':
        call=capture.upload_and_finish(SimpleNamespace(server=sys.argv[2]),{{}},row,result)
    else:
        call=capture.ensure_address({{}},row,result)
    task=asyncio.create_task(call)
    while not Path({str(cancel_marker)!r}).exists():
        await asyncio.sleep(.01)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        import multiprocessing
        assert not multiprocessing.active_children(), 'owned HTTP worker survived cancellation'
        print('CANCELLED',flush=True)

if __name__=='__main__':
    asyncio.run(main())
''',encoding='utf-8')
    process=subprocess.Popen([sys.executable,str(driver),operation,
        f'http://127.0.0.1:{server.server_port}'],cwd=ROOT,
        stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        if not received.wait(timeout=8):
            cancel_marker.touch()
            stdout,stderr=process.communicate(timeout=3)
            pytest.fail('network phase did not reach the fixture: '+stdout+stderr)
        cancel_marker.touch()
        try:
            stdout,stderr=process.communicate(timeout=3)
        except subprocess.TimeoutExpired:
            pytest.fail('cancelled HTTP phase kept standalone CLI alive')
        assert process.returncode==0,stderr
        assert 'CANCELLED' in stdout
    finally:
        release.set()
        if process.poll() is None:
            process.communicate(timeout=5)
        server.shutdown()
        server.server_close()
        thread.join(timeout=1)


@contextmanager
def loopback_server(*,status=200,body=b'{"video_url":"http://server/video"}',stall=False):
    received=threading.Event()
    release=threading.Event()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def do_POST(self):
            self.rfile.read(int(self.headers.get('Content-Length','0')))
            self.do_GET()
        def do_GET(self):
            received.set()
            if stall:
                release.wait(timeout=10)
            try:
                self.send_response(status)
                self.send_header('Content-Type','text/html' if self.path != '/upload' else 'application/json')
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError,ConnectionResetError):
                pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}',received
    finally:
        release.set()
        server.shutdown()
        server.server_close()
        thread.join(timeout=1)


@pytest.mark.parametrize('status,body,success',[
    (200,b'{"video_url":"http://server/video"}',True),
    (413,b'{"error":"too large"}',False),
    (200,b'not JSON',False),
])
def test_spawn_upload_preserves_success_and_definitive_failures(tmp_path,status,body,success):
    import capture_address_video as capture
    path=tmp_path/'video.webm'
    path.write_bytes(b'video'*100)
    baseline={p.pid for p in multiprocessing.active_children()}
    with loopback_server(status=status,body=body) as (url,_):
        if success:
            assert asyncio.run(capture._upload_video_async(url,path,'Fixture')) == 'http://server/video'
        else:
            with pytest.raises(capture.NetworkOperationError) as exc:
                asyncio.run(capture._upload_video_async(url,path,'Fixture'))
            assert not capture.ambiguous_upload_error(exc.value)
    assert {p.pid for p in multiprocessing.active_children()} <= baseline


@pytest.mark.parametrize('operation',['upload','extract'])
def test_network_total_deadline_reaps_worker(tmp_path,monkeypatch,operation):
    import capture_address_video as capture
    path=tmp_path/'video.webm'
    path.write_bytes(b'video'*100)
    baseline={p.pid for p in multiprocessing.active_children()}
    if operation=='extract':
        monkeypatch.setattr(capture,'_network_worker',_extraction_fixture_worker)
    with loopback_server(stall=True) as (url,received):
        arguments=(url,str(path),'Fixture') if operation=='upload' else ({'web':url,'company_name':'Fixture','id':1},)
        with pytest.raises(TimeoutError) as exc:
            asyncio.run(capture._run_network_operation(operation,arguments,timeout=2))
        assert received.is_set()
        assert capture.ambiguous_upload_error(exc.value)
        assert {p.pid for p in multiprocessing.active_children()} <= baseline


def _extraction_fixture_worker(operation,arguments,result_path):
    """Child-only injection: real discovery/fetch/merge, fake paid API and DNS."""
    import capture_address_video as capture
    import impressum
    def pin(url):
        parts=urlsplit(url)
        assert parts.hostname == '127.0.0.1'
        return url,url,parts.netloc,parts.hostname
    def extract(text,company_name):
        padding=arguments[0].get('padding',0)
        return {'raw_json':{'postal_address':dict(postcode='01067',city='Dresden',
            street='Main',house_no='1',country='DE'),'padding':'x'*padding}}
    impressum._pin_url=pin
    impressum.extract_company_data=extract
    capture._network_worker(operation,arguments,result_path)


@pytest.mark.parametrize('padding',[0,200000,2*1024*1024])
def test_real_extraction_has_no_nested_worker_and_bounded_result(monkeypatch,padding):
    import capture_address_video as capture
    monkeypatch.setattr(capture,'_network_worker',_extraction_fixture_worker)
    baseline={p.pid for p in multiprocessing.active_children()}
    with loopback_server(body=b'<html><a href="/impressum">Impressum</a><p>Fixture address</p></html>') as (url,_):
        call=capture._run_network_operation('extract',({'web':url,'company_name':'Fixture','id':1,'padding':padding},),timeout=8)
        if padding > capture.NETWORK_RESULT_LIMIT:
            with pytest.raises(capture.NetworkOperationError,match='byte limit'):
                asyncio.run(call)
        else:
            changes,address,reason=asyncio.run(call)
            assert address['postcode']=='01067' and address['country']=='DE'
            assert len(changes['raw_json']['padding'])==padding
            assert reason is None
    assert {p.pid for p in multiprocessing.active_children()} <= baseline


def _transport_timeout_worker(operation,arguments,result_path):
    import requests
    import video_client
    import capture_address_video as capture
    def upload(*args):
        try:
            raise requests.Timeout('response lost')
        except requests.Timeout as exc:
            raise video_client.VideoClientError('transport failed') from exc
    video_client.UploadVideo=upload
    capture._network_worker(operation,arguments,result_path)


def test_child_transport_timeout_preserves_ambiguous_classification(monkeypatch):
    import capture_address_video as capture
    monkeypatch.setattr(capture,'_network_worker',_transport_timeout_worker)
    with pytest.raises(capture.NetworkOperationError) as exc:
        asyncio.run(capture._run_network_operation('upload',('http://server','unused','Fixture'),timeout=5))
    assert capture.ambiguous_upload_error(exc.value)


def _broken_worker(operation,arguments,result_path):
    if arguments[0]=='crash':
        os._exit(7)
    Path(result_path).write_text('{',encoding='utf-8')


@pytest.mark.parametrize('mode',['crash','partial'])
def test_broken_upload_worker_cannot_confirm_success(monkeypatch,mode):
    import capture_address_video as capture
    monkeypatch.setattr(capture,'_network_worker',_broken_worker)
    baseline={p.pid for p in multiprocessing.active_children()}
    with pytest.raises(capture.NetworkOperationError) as exc:
        asyncio.run(capture._run_network_operation('upload',(mode,),timeout=5))
    assert capture.ambiguous_upload_error(exc.value)
    assert {p.pid for p in multiprocessing.active_children()} <= baseline
