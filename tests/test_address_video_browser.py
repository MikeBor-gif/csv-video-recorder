"""Real headed persistent Chromium, capture and optional real QWFV package smoke."""
import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
from types import SimpleNamespace

import pytest

from tests.test_address_entry_browser import FORM

pytestmark = pytest.mark.browser


def test_screencast_begins_on_form_and_finalizes_video(tmp_path,monkeypatch):
    from unittest.mock import AsyncMock
    from playwright.async_api import async_playwright
    from address_entry import resolve_fields
    from capture_address_video import record_address,new_result

    async def run():
        async with async_playwright() as p:
            context = await p.chromium.launch_persistent_context(str(tmp_path/'profile'),headless=False,
                viewport={'width':1280,'height':720})
            try:
                page = context.pages[0]
                monkeypatch.setattr(type(page.screencast),'show_actions',AsyncMock(
                    side_effect=AssertionError('technical selector callouts must not appear in presentation video')))
                await page.set_content('<h1>Earlier cart preparation, must not appear in video</h1>')
                await page.set_content(FORM.replace('AUTOFILL','true'))
                row = dict(id=1,company_name='Fixture',postcode='01067',city='Dresden',street='Hauptstraße',house_no='12a')
                result = new_result(row)
                cfg = SimpleNamespace(video_dir=str(tmp_path),width=1280,height=720,
                    autofill_timeout=.8,suggestion_timeout=.5,suggestion_selector='[role=option]')
                await record_address(page,await resolve_fields(page),row,cfg,result)
                path=Path(result['video_path'])
                assert path.stat().st_size>1000
                assert path.read_bytes()[:4]==b'\x1aE\xdf\xa3'
                assert result['city_autofilled'] and result['street_suggested']
                assert not page.is_closed()
                assert await page.locator('#__task5_presentation').count()==0
                return path
            finally:
                await context.close()
    path=asyncio.run(run())
    if shutil.which('ffprobe'):
        probe = subprocess.run(['ffprobe','-v','error','-show_streams','-of','json',str(path)],capture_output=True,check=True)
        stream=json.loads(probe.stdout)['streams'][0]
        assert (stream['width'],stream['height'])==(1280,720)


def test_presentation_overlay_is_idempotent_and_does_not_intercept_input(tmp_path):
    from playwright.async_api import async_playwright
    from address_video_overlay import install_overlay,remove_overlay
    async def run():
        async with async_playwright() as p:
            context=await p.chromium.launch_persistent_context(str(tmp_path/'profile'),headless=False)
            try:
                page=context.pages[0]
                await page.set_content('<input id="address"><button onclick="window.clicked=true">Select</button>')
                await install_overlay(page)
                await install_overlay(page)
                assert await page.locator('#__task5_presentation').count()==1
                await page.locator('input').press_sequentially('sample')
                await page.locator('button').click()
                assert await page.evaluate('clicked')
                assert await page.locator('input').input_value()=='sample'
                assert await page.locator('#__task5_presentation .pointer').is_visible()
                assert await page.locator('#__task5_presentation .click').count()>=1
                await remove_overlay(page)
                await remove_overlay(page)
                assert await page.locator('#__task5_presentation').count()==0
                assert await page.evaluate('typeof window.__task5Presentation')=='undefined'
            finally:
                await context.close()
    asyncio.run(run())


def test_real_qwfv_content_only_extension_activates(tmp_path):
    from playwright.async_api import async_playwright
    from capture_address_video import read_manifest,extension_evidence,WorkflowError
    extension=os.getenv('QWFV_TEST_EXTENSION_DIR')
    # Absence is not a skipped acceptance: verify the negative case with a real browser.
    async def run():
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body=FORM.replace('AUTOFILL','false').replace('<form id="shipping">',
                    '<form id="shipping" class="form-shipping-address">').encode()
                self.send_response(200)
                self.send_header('Content-Type','text/html; charset=utf-8')
                self.end_headers()
                self.wfile.write(body)
            def log_message(self,*args):
                pass
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            async with async_playwright() as p:
                args=[]
                if extension:
                    resolved=str(Path(extension).resolve())
                    args=[f'--disable-extensions-except={resolved}',f'--load-extension={resolved}']
                context=await p.chromium.launch_persistent_context(str(tmp_path/'profile'),headless=False,args=args)
                try:
                    page=context.pages[0]
                    await page.goto(f'http://127.0.0.1:{server.server_port}/checkout')
                    manifest=read_manifest(extension) if extension else {'name':'qWFV','version':'1.0'}
                    if extension:
                        from address_entry import resolve_fields
                        evidence=await extension_evidence(context,page,manifest,fields=await resolve_fields(page))
                        assert evidence['extension_id']
                        assert evidence['mode']=='isolated_content_script'
                        assert evidence['form_attached']
                        resources=await page.locator('link[href^="chrome-extension://"]').evaluate_all('es=>es.map(e=>e.href)')
                        assert any(evidence['extension_id'] in url and 'qAutocomplete.css' in url for url in resources)
                        if not manifest.get('background'):
                            assert evidence['worker_url'] is None
                    else:
                        with pytest.raises(WorkflowError,match='content script'):
                            await extension_evidence(context,page,manifest,timeout=.3)
                finally:
                    await context.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
    asyncio.run(run())


def test_post_capture_cleanup_keeps_reusable_profile_blank(tmp_path,monkeypatch):
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock
    from playwright.async_api import async_playwright
    import magento_cart_agent as cart
    import capture_address_video as capture
    monkeypatch.setenv('DEEPSEEK_API_KEY','fixture-not-a-real-key')
    async def run():
        async with async_playwright() as p:
            context=await p.chromium.launch_persistent_context(str(tmp_path/'profile'),headless=False)
            try:
                page=context.pages[0]
                await page.set_content(FORM.replace('AUTOFILL','true'))
                @asynccontextmanager
                async def launch(*args,**kwargs):
                    yield context,object(),'local-cdp'
                monkeypatch.setattr(cart,'launch_browser',launch)
                monkeypatch.setattr(cart,'prepare_checkout_in_context',AsyncMock(return_value=({'status':'success'},page)))
                monkeypatch.setattr(cart,'checkout_page_binding',AsyncMock(return_value={'target':'unchanged'}))
                monkeypatch.setattr(capture,'extension_evidence',AsyncMock(return_value={'extension_id':'fixture'}))
                row=dict(id=1,company_name='Fixture',web='http://local/checkout',postcode='01067',city='Dresden',street='Hauptstraße',house_no='12a')
                cfg=SimpleNamespace(profile_dir=str(tmp_path/'profile'),video_dir=str(tmp_path),width=1280,height=720,
                    checkout_model='unused',max_steps=2,timeout=30,autofill_timeout=.8,suggestion_timeout=.5,
                    suggestion_selector='[role=option]',extension_dir='unused')
                result=capture.new_result(row)
                await capture.checkout_and_record(cfg,row,result,{})
                assert result['street_suggested'] and Path(result['video_path']).stat().st_size>1000
                for name in ('postcode','city','street[0]'):
                    assert await page.locator(f'input[name="{name}"]').input_value()==''
                assert not await page.evaluate('submitted')
            finally:
                await context.close()
    asyncio.run(run())


@pytest.mark.parametrize('reattach', [False, True])
def test_country_rerender_requires_qwfv_on_replacement_controls(tmp_path,monkeypatch,reattach):
    """Native fixture suggestions must not certify detached extension controls."""
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock
    from playwright.async_api import async_playwright
    import company_data as data
    import magento_cart_agent as cart
    import capture_address_video as capture

    monkeypatch.setenv('DEEPSEEK_API_KEY','fixture-not-a-real-key')

    async def run():
        async with async_playwright() as p:
            context=await p.chromium.launch_persistent_context(str(tmp_path/'profile'),headless=False)
            try:
                page=context.pages[0]
                await page.set_content(FORM.replace('AUTOFILL','true'))
                await page.locator('input').evaluate_all(
                    'es=>es.forEach(e=>e.setAttribute("qautocomplete","on"))')
                await page.locator('select').evaluate('''(e,reattach)=>e.addEventListener('change',()=>{
                    const form=document.querySelector('form');
                    const source=document.querySelector('script').textContent;
                    form.innerHTML=form.innerHTML;
                    form.querySelector('select').value='DE';
                    form.querySelectorAll('[qautocomplete]').forEach(e=>e.removeAttribute('qautocomplete'));
                    // Restore the shop's native autofill/dropdown, independently of QWFV.
                    new Function(source)();
                    if(reattach) setTimeout(()=>form.querySelectorAll('input').forEach(
                        e=>e.setAttribute('qautocomplete','on')),150);
                })''',reattach)

                @asynccontextmanager
                async def launch(*args,**kwargs):
                    yield context,object(),'local-cdp'

                observations=[]
                async def evidence(context,page,manifest,*,fields):
                    # Emulate only extension detection; use real replacement controls.
                    observations.append(await fields.country.input_value())
                    async with asyncio.timeout(1):
                        while True:
                            attached=all([await getattr(fields,name).get_attribute('qautocomplete')=='on'
                                          for name in ('postcode','city','street')])
                            if attached:
                                assert await fields.postcode.input_value()==''
                                return {'extension_id':'fixture','form_attached':True}
                            if not reattach:
                                raise capture.WorkflowError('extension_not_loaded','QWFV detached after country change')
                            await asyncio.sleep(.02)

                monkeypatch.setattr(cart,'launch_browser',launch)
                monkeypatch.setattr(cart,'prepare_checkout_in_context',AsyncMock(return_value=({'status':'success'},page)))
                monkeypatch.setattr(cart,'checkout_page_binding',AsyncMock(return_value={'target':'unchanged'}))
                monkeypatch.setattr(capture,'extension_evidence',evidence)
                monkeypatch.setattr(capture,'snapshot_current',AsyncMock(return_value=True))
                monkeypatch.setattr(data,'find_address_video',lambda *args:None)
                async def uploaded(config,db,row,result):
                    result.update(status='success',published=True)
                upload=AsyncMock(side_effect=uploaded)
                monkeypatch.setattr(capture,'upload_and_finish',upload)
                row=dict(id=1,company_name='Fixture',web='http://local/checkout',country='DE',
                         postcode='01067',city='Dresden',street='Hauptstraße',house_no='12a',updated_at='revision')
                cfg=SimpleNamespace(profile_dir=str(tmp_path/'profile'),video_dir=str(tmp_path),width=1280,height=720,
                    checkout_model='unused',max_steps=2,timeout=30,autofill_timeout=.8,suggestion_timeout=.5,
                    suggestion_selector='[role=option]',extension_dir='unused')
                result=capture.new_result(row)
                await capture.process_company(cfg,{},row,result,{})
                assert result['status']==('success' if reattach else 'extension_not_loaded')
                assert observations==['US','DE']
                assert Path(result['video_path']).stat().st_size>128
                assert not await page.evaluate('submitted')
                if reattach:
                    upload.assert_awaited_once()
                    assert result['street_suggested']
                else:
                    upload.assert_not_awaited()
                    assert not result['published']
                    assert not result['city_autofilled'] and not result['street_suggested']
                    assert not await page.evaluate('events.some(e=>e[0]==="postcode" && e[1])')
            finally:
                await context.close()
    asyncio.run(run())


@pytest.mark.parametrize('failure',['closed_page','zoom_sidecar','cancelled'])
def test_capture_failure_finalizes_without_certifying_file(tmp_path,monkeypatch,failure):
    from unittest.mock import AsyncMock
    from playwright.async_api import async_playwright
    from address_entry import resolve_fields
    import address_entry
    import capture_address_video as capture
    monkeypatch.setattr(capture.uuid,'uuid4',lambda:SimpleNamespace(hex='attempt'))
    async def run():
        async with async_playwright() as p:
            c=await p.chromium.launch_persistent_context(str(tmp_path/'profile'),headless=False)
            try:
                page=c.pages[0];await page.set_content(FORM.replace('AUTOFILL','true'))
                row=dict(id=1,company_name='Fixture',postcode='01067',city='Dresden',street='Hauptstraße',house_no='12a')
                cfg=SimpleNamespace(video_dir=str(tmp_path),width=1280,height=720,autofill_timeout=.5,
                                    suggestion_timeout=.5,suggestion_selector='[role=option]')
                result=capture.new_result(row)
                if failure=='closed_page':
                    async def close(*args,**kwargs):await page.close()
                    monkeypatch.setattr(address_entry,'enter_address',close)
                elif failure=='cancelled':
                    monkeypatch.setattr(address_entry,'enter_address',AsyncMock(side_effect=asyncio.CancelledError()))
                else:
                    (tmp_path/'1_Fixture_attempt.webm.zoom.json').write_text('{}')
                expected=asyncio.CancelledError if failure=='cancelled' else capture.WorkflowError
                with pytest.raises(expected):
                    await capture.record_address(page,await resolve_fields(page),row,cfg,result)
                assert not result['published']
                if failure!='closed_page':
                    assert Path(result['video_path']).is_file()
            finally:await c.close()
    asyncio.run(run())


def test_busy_profile_does_not_close_or_delete_its_owner(tmp_path):
    import magento_cart_agent as cart
    from tests.test_magento_cart_browser import browser_config
    async def run():
        cfg=browser_config(tmp_path,persistent=True)
        cfg.headless=False
        async with cart.launch_browser(cfg) as (owner,_,endpoint):
            page=owner.pages[0]
            with pytest.raises(Exception,match='(?i)profile|processsingleton|already in use|target.*closed'):
                async with cart.launch_browser(cfg):
                    pytest.fail('a busy persistent profile must not be shared')
            assert not page.is_closed()
            assert Path(cfg.profile_dir).is_dir()
    asyncio.run(run())
