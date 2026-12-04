"""Real input events and timing; fixtures emulate responses, not the QWFV service."""
import asyncio
import json

import pytest

pytestmark = pytest.mark.browser

FORM = '''<form id="shipping"><h2>Shipping address</h2>
<select name="country_id"><option value="US">USA</option><option value="DE">Deutschland</option></select>
<input name="postcode"><input name="city"><input name="street[0]">
<input name="email"><button type="submit">Place order</button></form>
<script>
window.events=[]; window.submitted=false;
document.querySelector('form').onsubmit=e=>{e.preventDefault();window.submitted=true};
for(const i of document.querySelectorAll('input,select')) {
 i.addEventListener('input',()=>events.push([i.name,i.value,performance.now()]));
}
const zip=document.querySelector('[name=postcode]'), city=document.querySelector('[name=city]');
const street=document.querySelector('[name="street[0]"]');
zip.addEventListener('input',()=>{if(zip.value==='01067' && AUTOFILL) setTimeout(()=>city.value='Dresden',250)});
for(const [input,target] of [[city,'Dresden'],[street,'Hauptstraße']]) {
 input.addEventListener('input',()=>{
  document.querySelectorAll('[role=listbox]').forEach(e=>e.remove());
  if(input.value.length>=2 && target.toLowerCase().startsWith(input.value.toLowerCase())) {
   const box=document.createElement('ul');box.setAttribute('role','listbox');
   const opt=document.createElement('li');opt.setAttribute('role','option');opt.textContent=target;
   opt.onclick=()=>{input.value=target;events.push(['selected',input.name,performance.now()]);box.remove()};
   box.appendChild(opt);document.body.appendChild(box);
  }
 });
}
</script>'''


@pytest.mark.parametrize('autofill', [True, False])
@pytest.mark.parametrize('decorated_city', [False, True])
def test_entry_obeys_order_timing_and_mouse_selection(tmp_path, autofill, decorated_city):
    from address_entry import Address, EntryConfig, resolve_fields, enter_address
    from playwright.async_api import async_playwright

    async def run():
        async with async_playwright() as p:
            context = await p.chromium.launch_persistent_context(str(tmp_path/'profile'), headless=False)
            try:
                page = context.pages[0]
                markup=FORM.replace('AUTOFILL', json.dumps(autofill))
                if decorated_city:
                    markup=markup.replace("opt.textContent=target;",'''opt.textContent=input===city?'01067 '+target:target;
                    opt.className='q-autocomplete-suggestion';opt.setAttribute('val',target);
                    box.className='q-autocomplete-suggestions';''')
                await page.set_content(markup)
                fields = await resolve_fields(page)
                result = await enter_address(page, fields, Address('01067','Dresden','Hauptstraße','12a'),
                                             EntryConfig(autofill_timeout=0.8))
                assert result['city_autofilled'] is autofill
                assert result['city_suggested'] is (not autofill)
                assert result['street_suggested'] is True
                assert await fields.country.input_value() == 'DE'
                assert await fields.street.input_value() == 'Hauptstraße 12a'
                assert await page.locator('[name=email]').input_value() == ''
                assert not await page.evaluate('submitted')
                events = await page.evaluate('events')
                typed_city = [e for e in events if e[0]=='city']
                assert bool(typed_city) is (not autofill)
                for name in ('city','street[0]'):
                    typed = [e for e in events if e[0]==name and e[1] and len(e[1])<=2]
                    if len(typed)>1:
                        assert typed[1][2]-typed[0][2] >= 490
                assert [e[1] for e in events if e[0]=='selected'] == (
                    ['street[0]'] if autofill else ['city','street[0]'])
            finally:
                await context.close()
    asyncio.run(run())


def test_late_autofill_change_prevents_success(tmp_path):
    from address_entry import Address, EntryConfig, resolve_fields, enter_address, AddressEntryError
    from playwright.async_api import async_playwright
    async def run():
        async with async_playwright() as p:
            context=await p.chromium.launch_persistent_context(str(tmp_path/'profile'),headless=False)
            try:
                page=context.pages[0]
                await page.set_content(FORM.replace('AUTOFILL','true'))
                await page.locator('[name="street[0]"]').evaluate('e=>e.addEventListener("input",()=>{if(e.value.endsWith("12a"))setTimeout(()=>document.querySelector("[name=city]").value="Wrong City",400)})')
                with pytest.raises(AddressEntryError,match='final address'):
                    await enter_address(page,await resolve_fields(page),Address('01067','Dresden','Hauptstraße','12a'),EntryConfig(autofill_timeout=.8))
            finally:
                await context.close()
    asyncio.run(run())


@pytest.mark.parametrize('scenario',['separate_house','already_house','trailing_separator','canonical_street','wrong_autofill','missing_street_suggestion','billing_duplicates','wrong_postcode_suggestion'])
def test_entry_handles_variants_without_false_success(tmp_path,scenario):
    from address_entry import Address, EntryConfig, resolve_fields, enter_address, AddressEntryError
    from playwright.async_api import async_playwright
    async def run():
        markup=FORM.replace('AUTOFILL','true')
        if scenario=='separate_house':
            markup=markup.replace('<input name="email">','<input name="house_no"><input name="email">')
        elif scenario=='already_house':
            markup=markup.replace('input.value=target;events.push',"input.value=input===street?target+' 12a':target;events.push")
        elif scenario=='trailing_separator':
            markup=markup.replace('input.value=target;events.push',"input.value=input===street?target+' ':target;events.push")
        elif scenario=='canonical_street':
            markup=markup.replace('opt.textContent=target;', '''opt.textContent=input===street?'Hauptstr., Dresden':target;
            opt.className='q-autocomplete-suggestion';opt.setAttribute('val',input===street?'Hauptstr.':target);box.className='q-autocomplete-suggestions';''')
            markup=markup.replace('input.value=target;events.push',"input.value=input===street?'Hauptstr.':target;events.push")
        elif scenario=='wrong_autofill':
            markup=markup.replace("city.value='Dresden'","city.value='Wrong City'")
        elif scenario=='missing_street_suggestion':
            markup=markup.replace("[[city,'Dresden'],[street,'Hauptstraße']]","[[city,'Dresden']]")
        elif scenario=='billing_duplicates':
            markup+='<form id="billing"><input name="city"><input name="postcode"><input name="street[0]"><select name="country_id"><option>US</option></select></form>'
        else:
            markup=markup.replace("city.value='Dresden'","city.value='Wrong City'").replace("opt.textContent=target;",'''opt.textContent=input===city?'99999 '+target:target;
             opt.className='q-autocomplete-suggestion';opt.setAttribute('val',target);box.className='q-autocomplete-suggestions';''')
        async with async_playwright() as p:
            c=await p.chromium.launch_persistent_context(str(tmp_path/'profile'),headless=False)
            try:
                page=c.pages[0]
                await page.set_content(markup)
                fields=await resolve_fields(page)
                if scenario in ('missing_street_suggestion','wrong_postcode_suggestion'):
                    with pytest.raises(AddressEntryError,match='target suggestion'):
                        await enter_address(page,fields,Address('01067','Dresden','Hauptstraße','12a'),
                                            EntryConfig(autofill_timeout=.5,suggestion_timeout=.2))
                else:
                    result=await enter_address(page,fields,Address('01067','Dresden','Hauptstraße','12a'),
                                               EntryConfig(autofill_timeout=.5))
                    assert result['street_suggested']
                    if scenario=='separate_house':
                        assert await fields.house_no.input_value()=='12a'
                        assert await fields.street.input_value()=='Hauptstraße'
                    if scenario=='wrong_autofill':
                        assert not result['city_autofilled'] and result['city_suggested']
                    if scenario=='already_house':
                        assert await fields.street.input_value()=='Hauptstraße 12a'
                    if scenario=='trailing_separator':
                        assert await fields.street.input_value()=='Hauptstraße 12a'
                    if scenario=='canonical_street':
                        assert await fields.street.input_value()=='Hauptstr. 12a'
                assert not await page.evaluate('submitted')
            finally:
                await c.close()
    asyncio.run(run())


def test_aria_controlled_suggestions_ignore_stale_visible_list(tmp_path):
    from address_entry import Address, EntryConfig, resolve_fields, enter_address
    from playwright.async_api import async_playwright
    async def run():
        markup=FORM.replace('AUTOFILL','false').replace('<input name="city">','<input name="city" aria-controls="active-list">')
        markup=markup.replace("box.setAttribute('role','listbox');","box.setAttribute('role','listbox');box.id='active-list';")
        markup=markup.replace('<script>','<ul role="listbox" id="stale"><li role="option">Dresden</li></ul><script>')
        markup=markup.replace("document.querySelectorAll('[role=listbox]').forEach(e=>e.remove());", "document.querySelectorAll('[role=listbox]:not(#stale)').forEach(e=>e.remove());")
        async with async_playwright() as p:
            c=await p.chromium.launch_persistent_context(str(tmp_path/'profile'),headless=False)
            try:
                page=c.pages[0];await page.set_content(markup)
                result=await enter_address(page,await resolve_fields(page),Address('01067','Dresden','Hauptstraße','12a'),EntryConfig(autofill_timeout=.2))
                assert result['city_suggested'] and result['street_suggested']
                assert await page.locator('#stale').is_visible()
            finally:await c.close()
    asyncio.run(run())


def test_country_rerender_removing_control_prevents_entry(tmp_path):
    from address_entry import Address, EntryConfig, resolve_fields, enter_address, AddressEntryError
    from playwright.async_api import async_playwright
    async def run():
        async with async_playwright() as p:
            c=await p.chromium.launch_persistent_context(str(tmp_path/'profile'),headless=False)
            try:
                page=c.pages[0];await page.set_content(FORM.replace('AUTOFILL','true'))
                fields=await resolve_fields(page)
                await fields.country.evaluate('e=>e.addEventListener("change",()=>document.querySelector("[name=city]").remove())')
                with pytest.raises(AddressEntryError,match='supported shipping'):
                    await enter_address(page,fields,Address('01067','Dresden','Hauptstraße','12a'),EntryConfig())
                assert not await page.evaluate('submitted')
            finally:await c.close()
    asyncio.run(run())


def test_distinct_shadow_shipping_forms_are_not_deduplicated(tmp_path):
    from address_entry import resolve_fields, AddressEntryError
    from playwright.async_api import async_playwright
    async def run():
        async with async_playwright() as p:
            c=await p.chromium.launch_persistent_context(str(tmp_path/'profile'),headless=False)
            try:
                page=c.pages[0]
                await page.set_content('<div id="one"></div><div id="two"></div>')
                for host in ('one','two'):
                    await page.locator('#'+host).evaluate('(e,html)=>e.attachShadow({mode:"open"}).innerHTML=html',FORM.split('<script>')[0])
                with pytest.raises(AddressEntryError,match='found 2'):
                    await resolve_fields(page)
            finally:await c.close()
    asyncio.run(run())


@pytest.mark.parametrize('autofill',[False,True])
def test_long_checkout_keeps_active_controls_below_sticky_header(tmp_path,autofill):
    from address_entry import Address,EntryConfig,resolve_fields,enter_address
    from playwright.async_api import async_playwright
    async def run():
        async with async_playwright() as p:
            context=await p.chromium.launch_persistent_context(str(tmp_path/'profile'),headless=False,
                viewport={'width':1280,'height':720})
            try:
                page=context.pages[0]
                markup='''<style>
                  header {position:fixed;top:0;left:0;right:0;height:120px;background:#234;z-index:99}
                  input,select {display:block;width:400px;margin-bottom:140px}
                  form {padding-top:500px;padding-bottom:600px}
                </style><header>Shop navigation</header>'''+FORM.replace('AUTOFILL',json.dumps(autofill))
                markup=markup.replace('document.body.appendChild(box);', '''
                  const r=input.getBoundingClientRect();
                  box.style.cssText=`position:fixed;top:${r.bottom+4}px;left:${r.left}px;width:${r.width}px;background:white;margin:0`;
                  document.body.appendChild(box);''')
                await page.set_content(markup)
                await page.evaluate('''() => {
                  window.controlViews=[];
                  document.addEventListener('keydown',e=>{
                    if(!['postcode','city','street[0]'].includes(e.target.name)) return;
                    const r=e.target.getBoundingClientRect();
                    const hit=document.elementFromPoint(r.left+10,r.top+r.height/2);
                    controlViews.push({top:r.top,bottom:r.bottom,uncovered:hit===e.target});
                  },true);
                }''')
                result=await enter_address(page,await resolve_fields(page),
                    Address('01067','Dresden','Hauptstraße','12a'),EntryConfig(autofill_timeout=.5))
                assert result['city_autofilled'] is autofill
                views=await page.evaluate('controlViews')
                assert views and all(v['top']>=120 and v['bottom']<=720 and v['uncovered'] for v in views)
                assert not await page.evaluate('submitted')
            finally:
                await context.close()
    asyncio.run(run())


def test_multiline_street_uses_explicit_primary_control(tmp_path):
    from address_entry import Address, EntryConfig, resolve_fields, enter_address
    from playwright.async_api import async_playwright

    async def run():
        async with async_playwright() as p:
            context = await p.chromium.launch_persistent_context(str(tmp_path/'profile'), headless=False)
            try:
                page = context.pages[0]
                markup = FORM.replace('AUTOFILL', 'true').replace(
                    '<input name="street[0]">',
                    '<input name="street[]" autocomplete="address-line2">'
                    '<input name="street[]" autocomplete="address-line1">')
                markup = markup.replace('[name="street[0]"]', '[autocomplete~="address-line1"]')
                await page.set_content(markup)
                fields = await resolve_fields(page)
                result = await enter_address(page, fields, Address('01067', 'Dresden', 'Hauptstraße', '12a'),
                                             EntryConfig(autofill_timeout=.8))
                assert result['street_suggested']
                assert await page.locator('[autocomplete="address-line1"]').input_value() == 'Hauptstraße 12a'
                assert await page.locator('[autocomplete="address-line2"]').input_value() == ''
                assert not await page.evaluate('submitted')
            finally:
                await context.close()
    asyncio.run(run())


@pytest.mark.parametrize('street_markup', [
    '<input name="street[]" autocomplete="address-line2">',
    '<input name="street[]" autocomplete="address-line1"><input name="street[]" autocomplete="address-line1">',
    '<input name="street[]"><input name="street[]">',
])
def test_multiline_street_keeps_unsupported_or_ambiguous_controls_rejected(tmp_path, street_markup):
    from address_entry import resolve_fields, AddressEntryError
    from playwright.async_api import async_playwright

    async def run():
        async with async_playwright() as p:
            context = await p.chromium.launch_persistent_context(str(tmp_path/'profile'), headless=False)
            try:
                page = context.pages[0]
                await page.set_content(FORM.split('<script>')[0].replace('<input name="street[0]">', street_markup))
                with pytest.raises(AddressEntryError, match='supported shipping'):
                    await resolve_fields(page)
            finally:
                await context.close()
    asyncio.run(run())


@pytest.mark.parametrize('scenario', ['portal', 'delayed', 'nearby', 'iframe', 'ambiguous', 'missing'])
def test_country_autocomplete_waits_for_associated_visible_option(tmp_path, scenario):
    from address_entry import choose_germany, resolve_fields, AddressEntryError
    from playwright.async_api import async_playwright

    async def run():
        async with async_playwright() as p:
            context = await p.chromium.launch_persistent_context(str(tmp_path/'profile'), headless=False)
            try:
                page = context.pages[0]
                scope = page
                if scenario == 'iframe':
                    await page.set_content('<iframe></iframe>')
                    scope = page.frames[1]
                await scope.set_content('''<form id="shipping">
                    <input name="country_id" aria-controls="countries">
                    <input name="postcode"><input name="city"><input name="street[0]">
                    <div role="option" hidden>Deutschland</div>
                  </form><div id="countries" role="listbox"></div>
                  <div id="unrelated" role="listbox"><div role="option">Deutschland</div></div>''')
                await scope.evaluate('''scenario => {
                    window.countryClicked = false;
                    window.unrelatedClicked = false;
                    const input = document.querySelector('[name=country_id]');
                    const list = document.querySelector('#countries');
                    const other = document.querySelector('#unrelated');
                    other.style.cssText = 'position:fixed;right:0;bottom:0';
                    other.onclick = () => window.unrelatedClicked = true;
                    if(scenario === 'nearby') input.removeAttribute('aria-controls');
                    if(scenario === 'delayed') input.after(list);
                    input.addEventListener('input', () => {
                        if(input.value !== 'Deutschland' || scenario === 'missing') return;
                        setTimeout(() => {
                            list.innerHTML = '<div role="option">Deutschland</div>';
                            if(scenario === 'ambiguous') list.innerHTML += '<div role="option">Germany</div>';
                            const r = input.getBoundingClientRect();
                            list.style.cssText = `position:fixed;left:${r.left}px;top:${r.bottom+2}px`;
                            list.onclick = () => {input.value='DE';window.countryClicked=true;list.remove()};
                        }, scenario === 'delayed' ? 200 : 0);
                    });
                }''', scenario)
                fields = await resolve_fields(page)
                if scenario in ('ambiguous', 'missing'):
                    with pytest.raises(AddressEntryError) as failure:
                        await asyncio.wait_for(choose_germany(fields), 4)
                    assert failure.value.stage == 'country'
                    assert not await scope.evaluate('countryClicked')
                else:
                    assert await asyncio.wait_for(choose_germany(fields), 4) == 'DE'
                    assert await scope.evaluate('countryClicked')
                assert not await scope.evaluate('unrelatedClicked')
                assert await fields.postcode.input_value() == ''
            finally:
                await context.close()
    asyncio.run(run())
