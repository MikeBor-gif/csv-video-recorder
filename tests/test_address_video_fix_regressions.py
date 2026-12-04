"""Regression checks for identity, dependent controls and end-to-end deadlines."""
import asyncio
import inspect
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import capture_address_video as capture


def camera_page(camera):
    return SimpleNamespace(screencast=camera,set_viewport_size=AsyncMock(),
                           evaluate=AsyncMock(return_value={'width':1280,'height':720}))


@pytest.fixture
def fake_presentation_overlay(monkeypatch):
    """Retain stalled-cleanup scenarios while replacing the effects implementation."""
    import address_video_overlay as overlay
    import address_entry
    monkeypatch.setattr(address_entry,'present_control',AsyncMock())
    async def install(page):
        return await page.screencast.show_actions()
    async def remove(page):
        return await page.screencast.hide_actions()
    monkeypatch.setattr(overlay,'install_overlay',install)
    monkeypatch.setattr(overlay,'remove_overlay',remove)


@pytest.mark.parametrize('stalled', ['stop','hide'])
@pytest.mark.parametrize('primary', ['cancel','timeout','entry','success'])
def test_recording_cleanup_is_bounded_and_preserves_primary(tmp_path,monkeypatch,stalled,primary,fake_presentation_overlay):
    from address_entry import AddressEntryError
    import address_entry
    # Shorten the production budgets, while retaining a separate test watchdog.
    monkeypatch.setattr(capture,'RECORDING_STOP_TIMEOUT',.03,raising=False)
    monkeypatch.setattr(capture,'RECORDING_ANNOTATIONS_TIMEOUT',.03,raising=False)
    entered = asyncio.Event()
    hidden = []
    class Screencast:
        async def show_actions(self,**kwargs):
            return object()
        async def start(self,**kwargs):
            from pathlib import Path
            Path(kwargs['path']).write_bytes(b'video'*100)
        async def stop(self):
            if stalled == 'stop':
                entered.set()
                await asyncio.Future()
        async def hide_actions(self):
            hidden.append(True)
            if stalled == 'hide':
                entered.set()
                await asyncio.Future()
    async def entry(*args,**kwargs):
        if primary == 'cancel':
            raise asyncio.CancelledError()
        if primary == 'timeout':
            await asyncio.Future()
        if primary == 'entry':
            raise AddressEntryError('city','original failure')
    monkeypatch.setattr(address_entry,'clear_address',AsyncMock())
    monkeypatch.setattr(address_entry,'enter_address',entry)
    row=dict(id=1,company_name='Fixture',postcode='01067',city='Dresden',street='Main',house_no='1')
    cfg=SimpleNamespace(video_dir=str(tmp_path),width=1280,height=720,autofill_timeout=.5,
                        suggestion_timeout=.5,suggestion_selector='[role=option]')
    result=capture.new_result(row)
    async def run():
        async def record():
            async with asyncio.timeout(.03 if primary == 'timeout' else 2):
                return await capture.record_address(camera_page(Screencast()),SimpleNamespace(country=None),row,cfg,result)
        task=asyncio.create_task(record())
        try:
            await asyncio.wait_for(entered.wait(),1)
            done,_=await asyncio.wait({task},timeout=.3)
            assert task in done, 'cleanup exceeded its independent deadline'
            expected={'cancel':asyncio.CancelledError,'timeout':TimeoutError,'entry':AddressEntryError}.get(primary)
            if expected is not None:
                with pytest.raises(expected,match='original failure' if primary == 'entry' else None):
                    await task
            elif stalled == 'stop':
                with pytest.raises(capture.WorkflowError) as exc:
                    await task
                assert exc.value.status == 'recording_failed'
            else:
                assert await task == result['video_path']
            assert hidden == [True]
            assert result['cleanup_error']
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task,return_exceptions=True)
    asyncio.run(run())


def test_cancellation_during_stop_still_attempts_bounded_annotations_cleanup(tmp_path,monkeypatch,fake_presentation_overlay):
    import address_entry
    monkeypatch.setattr(capture,'RECORDING_ANNOTATIONS_TIMEOUT',.03)
    monkeypatch.setattr(address_entry,'clear_address',AsyncMock())
    monkeypatch.setattr(address_entry,'enter_address',AsyncMock())
    entered=asyncio.Event()
    hidden=[]
    async def stop():
        entered.set()
        await asyncio.Future()
    async def hide():
        hidden.append(True)
        await asyncio.Future()
    camera=SimpleNamespace(show_actions=AsyncMock(return_value=object()),start=AsyncMock(),
                           stop=stop,hide_actions=hide)
    row=dict(id=1,company_name='Fixture')
    cfg=SimpleNamespace(video_dir=str(tmp_path),width=1280,height=720,autofill_timeout=.5,
                        suggestion_timeout=.5,suggestion_selector='[role=option]')
    async def run():
        task=asyncio.create_task(capture.record_address(camera_page(camera),SimpleNamespace(country=None),row,cfg,capture.new_result(row)))
        try:
            await asyncio.wait_for(entered.wait(),1)
            task.cancel()
            done,_=await asyncio.wait({task},timeout=.3)
            assert task in done
            with pytest.raises(asyncio.CancelledError):
                await task
            assert hidden == [True]
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task,return_exceptions=True)
    asyncio.run(run())


def test_both_recording_cleanup_errors_are_retained(tmp_path,monkeypatch,fake_presentation_overlay):
    import address_entry
    monkeypatch.setattr(address_entry,'clear_address',AsyncMock())
    monkeypatch.setattr(address_entry,'enter_address',AsyncMock())
    camera=SimpleNamespace(show_actions=AsyncMock(return_value=object()),start=AsyncMock(),
        stop=AsyncMock(side_effect=RuntimeError('stop failed')),
        hide_actions=AsyncMock(side_effect=RuntimeError('hide failed')))
    row=dict(id=1,company_name='Fixture')
    cfg=SimpleNamespace(video_dir=str(tmp_path),width=1280,height=720,autofill_timeout=.5,
                        suggestion_timeout=.5,suggestion_selector='[role=option]')
    result=capture.new_result(row)
    with pytest.raises(capture.WorkflowError) as exc:
        asyncio.run(capture.record_address(camera_page(camera),SimpleNamespace(country=None),row,cfg,result))
    assert str(exc.value.__cause__) == 'stop failed'
    assert 'stop failed' in result['cleanup_error'] and 'hide failed' in result['cleanup_error']
    camera.hide_actions.assert_awaited_once()


@pytest.mark.parametrize('name', [' Fixture ', '\tFixture', 'Fixture\u00a0'])
def test_noncanonical_company_identity_stops_before_external_work(name, monkeypatch):
    row = dict(id=1, company_name=name, web='https://shop.test')
    ensure = AsyncMock(side_effect=AssertionError('must reject before enrichment'))
    monkeypatch.setattr(capture, 'ensure_address', ensure)
    result = capture.new_result(row)
    asyncio.run(capture.process_company(None, {}, row, result, {}))
    assert result['status'] == 'configuration_error'
    assert row['company_name'] == name
    ensure.assert_not_awaited()


def test_upload_rejects_padded_identity_before_database_or_network(monkeypatch):
    snapshot = AsyncMock(side_effect=AssertionError('no DB operation allowed'))
    monkeypatch.setattr(capture, 'snapshot_current', snapshot)
    with pytest.raises(capture.WorkflowError) as exc:
        asyncio.run(capture.upload_and_finish(None, {}, {'company_name':' Fixture '}, {}))
    assert exc.value.status == 'configuration_error'
    snapshot.assert_not_awaited()


@pytest.mark.parametrize('stage', ['create', 'enable', 'evaluate', 'fields', 'detach'])
def test_extension_deadline_covers_each_cdp_phase(stage):
    class Session:
        def on(self, event, listener):
            self.listener = listener
        def remove_listener(self, event, listener):
            pass
        async def send(self, method, *args):
            if stage == ('enable' if method == 'Runtime.enable' else 'evaluate'):
                await asyncio.sleep(.6)
            if method == 'Runtime.enable':
                self.listener({'context': dict(id=1, auxData=dict(isDefault=False))})
            return {'result': {'value': '{"id":"extension","manifest":{"name":"QWFV","version":"1"}}'}}
        async def detach(self):
            if stage == 'detach':
                await asyncio.sleep(2)
    class Context:
        async def new_cdp_session(self, page):
            if stage == 'create':
                await asyncio.sleep(.6)
            return Session()
    class Control:
        async def get_attribute(self, name):
            await asyncio.sleep(.6)
            return 'on'
    async def run():
        started = time.monotonic()
        try:
            fields = SimpleNamespace(postcode=Control()) if stage == 'fields' else None
            await capture.extension_evidence(Context(), None, dict(name='QWFV', version='1'), timeout=.05, fields=fields)
        except capture.WorkflowError as exc:
            assert exc.status == 'extension_not_loaded'
        else:
            assert stage == 'detach', 'late evidence must not be accepted'
        assert time.monotonic() - started < 1.2
    asyncio.run(run())


def test_extension_cancellation_cleans_session_without_masking_cancel():
    entered = asyncio.Event()
    detached = []
    class Session:
        def on(self, *args):
            pass
        def remove_listener(self, *args):
            pass
        async def send(self, *args):
            entered.set()
            await asyncio.Future()
        async def detach(self):
            detached.append(True)
            raise RuntimeError('cleanup failed')
    async def run():
        context = SimpleNamespace(new_cdp_session=AsyncMock(return_value=Session()))
        task = asyncio.create_task(capture.extension_evidence(context, None, {}, timeout=5))
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert detached == [True]
    asyncio.run(run())


def test_video_proof_cancellation_leaves_no_owned_worker(tmp_path):
    import multiprocessing
    request_received = threading.Event()
    release = threading.Event()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_GET(self):
            request_received.set()
            release.wait(timeout=5)
    server = ThreadingHTTPServer(('127.0.0.1',0), Handler)
    thread = threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    path = tmp_path/'cancel.webm'
    path.write_bytes(b'content')
    baseline = {p.pid for p in multiprocessing.active_children()}
    async def run():
        url = f'http://127.0.0.1:{server.server_port}/video'
        task = asyncio.create_task(capture.published_video_matches(url,path,url))
        try:
            async with asyncio.timeout(5):
                while not request_received.is_set():
                    await asyncio.sleep(.01)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert {p.pid for p in multiprocessing.active_children()} <= baseline
    try:
        asyncio.run(run())
    finally:
        release.set()
        server.shutdown()
        server.server_close()
        thread.join(timeout=1)


def test_trickling_video_has_total_deadline(tmp_path, monkeypatch):
    started_request = []
    real_clock = time.monotonic
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_GET(self):
            started_request.append(real_clock())
            self.send_response(200)
            self.send_header('Content-Length', '40')
            self.end_headers()
            try:
                for _ in range(40):
                    self.wfile.write(b'x')
                    self.wfile.flush()
                    time.sleep(.05)
            except (BrokenPipeError, ConnectionResetError):
                pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    path = tmp_path/'video.webm'
    path.write_bytes(b'x'*40)
    def clock():
        now = real_clock()
        return now if not started_request else started_request[0]+100*(now-started_request[0])
    # Accelerate only this module's deadline clock; actual HTTP still trickles.
    monkeypatch.setattr(capture, 'time', SimpleNamespace(monotonic=clock))
    async def run():
        url = f'http://127.0.0.1:{server.server_port}/video'
        result = capture.published_video_matches(url, path, url)
        if inspect.isawaitable(result):
            result = await result
        assert result is False
        assert real_clock()-started_request[0] < 1.2
    try:
        asyncio.run(run())
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=1)


@pytest.mark.browser
def test_country_reset_during_control_resolution_cannot_report_success(monkeypatch):
    import address_entry as entry
    from tests.test_address_entry_browser import FORM
    from playwright.async_api import async_playwright
    original = entry.resolve_fields
    async def resolve(page):
        await asyncio.sleep(.1)
        return await original(page)
    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.set_content(FORM.replace('AUTOFILL', 'true'))
                fields = await original(page)
                await fields.country.evaluate('e=>e.addEventListener("change",()=>setTimeout(()=>e.value="US",25))')
                monkeypatch.setattr(entry, 'resolve_fields', resolve)
                with pytest.raises(entry.AddressEntryError):
                    await entry.enter_address(page, fields, entry.Address('01067','Dresden','Hauptstraße','12a'),
                                              entry.EntryConfig(autofill_timeout=.8))
            finally:
                await browser.close()
    asyncio.run(run())


@pytest.mark.browser
def test_germany_option_can_use_non_iso_value():
    import address_entry as entry
    from tests.test_address_entry_browser import FORM
    from playwright.async_api import async_playwright
    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.set_content(FORM.replace('AUTOFILL','true').replace('value="DE"','value="276"'))
                fields = await entry.resolve_fields(page)
                result = await entry.enter_address(page,fields,entry.Address('01067','Dresden','Hauptstraße','12a'),
                                                   entry.EntryConfig(autofill_timeout=.8))
                assert result['country'] == 'DE'
                assert await fields.country.input_value() == '276'
            finally:
                await browser.close()
    asyncio.run(run())
