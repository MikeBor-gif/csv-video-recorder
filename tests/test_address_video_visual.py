"""Decode actual presentation WebM. Explicit --video-qa requires local ffmpeg/ffprobe."""
import asyncio
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from tests.test_address_entry_browser import FORM

pytestmark = [pytest.mark.browser, pytest.mark.encoding]


def decode_frames(path):
    probe=subprocess.run([shutil.which('ffprobe'),'-v','error','-show_streams','-of','json',str(path)],
                         capture_output=True,check=True,timeout=30)
    stream=json.loads(probe.stdout)['streams'][0]
    assert (stream['width'],stream['height'])==(1280,720)
    raw=subprocess.run([shutil.which('ffmpeg'),'-v','error','-i',str(path),'-vf','fps=8,scale=640:360',
                        '-threads','1','-f','rawvideo','-pix_fmt','rgb24','pipe:1'],
                       capture_output=True,check=True,timeout=30).stdout
    frame_bytes=640*360*3
    assert len(raw)%frame_bytes==0 and len(raw)>=frame_bytes*16
    return [raw[start:start+frame_bytes] for start in range(0,len(raw),frame_bytes)]


def count_pixels(frame,box,predicate,step=1):
    left,top,right,bottom=box
    return sum(predicate(*frame[(y*640+x)*3:(y*640+x)*3+3])
               for y in range(top,bottom,step) for x in range(left,right,step))


@pytest.mark.parametrize('tall_device_metrics',[False,True])
def test_decoded_video_contains_form_dropdown_cursor_click_and_final_address(tmp_path,monkeypatch,tall_device_metrics):
    assert shutil.which('ffmpeg') and shutil.which('ffprobe'), 'Install ffmpeg and ffprobe for --video-qa'
    from playwright.async_api import async_playwright
    import address_entry as entry
    import capture_address_video as capture
    original=entry.enter_address

    async def enter(*args,**kwargs):
        outcome=await original(*args,**kwargs)
        page=args[0]
        assert await page.locator('[name=city]').input_value()=='Dresden'
        assert await page.locator('input[name="street[0]"]').input_value()=='Hauptstraße 12a'
        # A known blank region isolates rendered effects from the shop's own pixels.
        await page.mouse.move(900,400,steps=12)
        await page.mouse.click(900,400)
        await asyncio.sleep(.35)
        await page.mouse.move(1000,400,steps=12)
        await asyncio.sleep(.4)
        return outcome
    monkeypatch.setattr(entry,'enter_address',enter)

    async def record():
        async with async_playwright() as p:
            context=await p.chromium.launch_persistent_context(str(tmp_path/'profile'),headless=False,
                viewport={'width':1280,'height':720})
            try:
                page=context.pages[0]
                await page.set_content('<body style="background:magenta">Earlier cart phase</body>')
                markup='''<style>body{margin:0;background:white}form{margin:100px 80px 0}
                  h2{margin:0 0 10px}input,select{display:block;width:350px;height:30px;margin:0 0 10px}
                  [role=listbox]{margin:0;padding:0;background:rgb(30,100,230);color:white;z-index:10}
                  [role=option]{display:block;min-height:32px}
                  #phase{position:fixed;left:0;top:0;width:60px;height:40px;background:cyan}
                </style><div id="phase"></div>'''+FORM.replace('AUTOFILL','true')
                markup=markup.replace('document.body.appendChild(box);','''
                  const r=input.getBoundingClientRect();
                  box.style.cssText=`position:fixed;top:${r.bottom+4}px;left:${r.left}px;width:${r.width}px`;
                  document.body.appendChild(box);''')
                await page.set_content(markup)
                if tall_device_metrics:
                    session=await context.new_cdp_session(page)
                    await session.send('Emulation.setDeviceMetricsOverride',
                        dict(width=1280,height=1400,deviceScaleFactor=1,mobile=False))
                    await session.detach()
                await page.locator('input[name="street[0]"]').evaluate('''e=>e.addEventListener('input',()=>{
                  if(e.value.endsWith('12a')) document.querySelector('#phase').style.background='rgb(0,204,68)';
                })''')
                cfg=SimpleNamespace(video_dir=str(tmp_path),width=1280,height=720,autofill_timeout=.8,
                    suggestion_timeout=.5,suggestion_selector='[role=option]')
                row=dict(id=1,company_name='Visual fixture',postcode='01067',city='Dresden',
                         street='Hauptstraße',house_no='12a')
                result=capture.new_result(row)
                await capture.record_address(page,await entry.resolve_fields(page),row,cfg,result)
                assert not await page.evaluate('submitted')
                assert await page.locator('#__task5_presentation').count()==0
                return Path(result['video_path'])
            finally:
                await context.close()
    frames=decode_frames(asyncio.run(record()))
    # Initial cyan form marker and final green marker are captured in actual frames.
    assert count_pixels(frames[0],(2,2,25,16),lambda r,g,b:r<40 and g>210 and b>210)>200
    assert count_pixels(frames[-1],(2,2,25,16),lambda r,g,b:r<40 and 170<g<230 and b<110)>200
    # No selector banner at the top: this band stays white through every action.
    assert all(count_pixels(f,(80,2,620,10),lambda r,g,b:min(r,g,b)>235)>4200 for f in frames)
    # Blue native fixture dropdown really appeared on screen, not just in the DOM.
    assert any(count_pixels(f,(30,50,260,230),lambda r,g,b:b>170 and b-r>90 and b-g>60,3)>100 for f in frames)
    # Gold halo, black pointer outline and orange ripple at the known blank click.
    region=(430,180,475,225)
    assert any(count_pixels(f,region,lambda r,g,b:r>220 and g>180 and b<215 and r-b>40)>80 for f in frames)
    assert any(count_pixels(f,region,lambda r,g,b:max(r,g,b)<80)>5 for f in frames)
    assert any(count_pixels(f,region,lambda r,g,b:r>210 and 50<g<190 and b<100)>20 for f in frames)
