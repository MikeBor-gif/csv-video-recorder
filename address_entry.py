"""Task 5 deterministic address entry. Owns no browser, database or LLM client."""

import asyncio
from dataclasses import dataclass
import logging
import random
import re
import time

LOG = logging.getLogger(__name__)
SUGGESTION_SELECTOR = '.q-autocomplete-suggestions .q-autocomplete-suggestion'
GENERIC_SUGGESTIONS = '[role="listbox"] [role="option"], [role="listbox"] li, [role="option"]'
FIELD_SELECTORS = {
    'country': 'select[name="country_id"], select[name="country"], [autocomplete~="country"], '
               '[autocomplete~="country-name"], input[name="country_id"]',
    'postcode': 'input[name="postcode"], input[autocomplete~="postal-code"]',
    'city': 'input[name="city"], input[autocomplete~="address-level2"]',
    'street': 'input[name="street[]"], input[name="street[0]"], input[name="street"], '
              'input[autocomplete~="address-line1"], input[autocomplete~="street-address"]',
    'house_no': 'input[name="house_no"], input[name="house_number"], input[name="housenumber"]',
}
LABELS = {'country': r'country|land|pays', 'postcode': r'postcode|postal|zip|postleitzahl',
          'city': r'city|stadt|ort|ville', 'street': r'street|straße|strasse|rue',
          'house_no': r'house.?number|hausnummer'}


class AddressEntryError(RuntimeError):
    def __init__(self, stage, message):
        super().__init__(message)
        self.stage = stage


@dataclass(frozen=True)
class Address:
    postcode: str
    city: str
    street: str
    house_no: str

    @property
    def complete(self):
        return all(isinstance(v, str) and v.strip() for v in
                   (self.postcode, self.city, self.street, self.house_no))

    @classmethod
    def from_row(cls, row):
        return cls(*(row.get(k) or '' for k in ('postcode','city','street','house_no')))


@dataclass(frozen=True)
class EntryConfig:
    autofill_timeout: float = 3.0
    suggestion_timeout: float = 3.0
    suggestion_selector: str = SUGGESTION_SELECTOR
    letter_delay_min: int = 500
    letter_delay_max: int = 700

    def __post_init__(self):
        if not 500 <= self.letter_delay_min <= self.letter_delay_max <= 700:
            raise ValueError('letter pauses must remain within 500–700 ms')
        if self.autofill_timeout <= 0 or self.suggestion_timeout <= 0:
            raise ValueError('entry timeouts must be positive')


@dataclass
class AddressFields:
    scope: object
    country: object
    postcode: object
    city: object
    street: object
    house_no: object = None


def normalized(value):
    return value.strip().casefold()


def street_key(value):
    """QWFV's canonical German abbreviation, not general fuzzy matching."""
    return re.sub(r'(?:strasse|str\.)(?=$|\s+\d)', 'strasse', normalized(value))


async def _field(scope, name):
    import re
    candidates = scope.locator(FIELD_SELECTORS[name]).filter(visible=True)
    if await candidates.count() == 0:
        candidates = scope.get_by_label(re.compile(LABELS[name], re.I)).filter(visible=True)
    if name == 'street':
        original_count = await candidates.count()
        # A named street[] can be a continuation line, including when it is
        # the only visible line. Never treat address-line2/3 as the primary.
        candidates = candidates.and_(scope.locator(
            ':not([autocomplete~="address-line2"]):not([autocomplete~="address-line3"])'))
        if await candidates.count() > 1:
            primary = candidates.and_(scope.locator(
                '[autocomplete~="address-line1"], [autocomplete~="street-address"], input[name="street[0]"]'))
            if await primary.count() == 1:
                candidates = primary
        LOG.debug('[FIX:street-control] visible_candidates=%d eligible_candidates=%d',
                  original_count, await candidates.count())
    count = await candidates.count()
    if count != 1:
        if name == 'house_no' and count == 0:
            return None
        LOG.debug('[FIX:address-control] rejecting field=%s candidates=%d', name, count)
        raise AddressEntryError('form', f'{name}: expected one visible control, found {count}')
    control = candidates.first
    if not await control.is_enabled():
        raise AddressEntryError('form', f'{name}: disabled control')
    return control


async def resolve_fields(page):
    """Resolve one shipping group; never mix billing controls or different frames."""
    LOG.debug('[FIX:task5] resolve shipping controls frames=%d', len(page.frames))
    groups = []
    for frame in page.frames:
        preferred = frame.locator('#shipping-new-address-form, #shipping, [data-role="shipping-address"]')
        roots = preferred.filter(visible=True)
        if await roots.count() == 0:
            roots = frame.locator('form').filter(visible=True)
        resolved = []
        for root in await roots.all():
            try:
                fields = {name: await _field(root, name) for name in FIELD_SELECTORS}
                # Nested shipping containers may expose exactly the same controls.
                identity = await fields['postcode'].evaluate(
                    'e=>Array.from(e.ownerDocument.querySelectorAll("input")).indexOf(e)')
                # querySelectorAll on Document excludes shadow-tree inputs.
                # A negative index is not an identity shared by unrelated forms.
                if identity >= 0 and any(key == identity for key, _ in resolved):
                    continue
                resolved.append((identity, AddressFields(root, **fields)))
            except AddressEntryError:
                continue
        groups.extend(fields for _, fields in resolved)
    if len(groups) != 1:
        raise AddressEntryError('form', f'expected one supported shipping group, found {len(groups)}')
    for name in ('postcode','city','street'):
        if not await getattr(groups[0], name).is_editable():
            raise AddressEntryError('form', f'{name}: not editable')
    await groups[0].postcode.scroll_into_view_if_needed()
    LOG.info('[FIX:task5] shipping controls ready')
    return groups[0]


async def clear_address(fields):
    """Remove persisted profile values with real user input before capture."""
    for name in ('postcode','city','street','house_no'):
        field = getattr(fields, name)
        if field is not None and await field.input_value():
            await field.click()
            await field.press('ControlOrMeta+a')
            await field.press('Backspace')


async def present_control(field):
    """Place the active control below the header, leaving room for its dropdown."""
    await field.scroll_into_view_if_needed()
    await field.evaluate('''e => {
        e.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});
        const top=e.getBoundingClientRect().top;
        const target=Math.max(100,Math.min(window.innerHeight/3,240));
        window.scrollBy({top:top-target,left:0,behavior:'instant'});
    }''')
    LOG.debug('[task5.presentation] active control placed in viewport')


async def _clear(field):
    await present_control(field)
    await field.click()
    if await field.input_value():
        await field.press('ControlOrMeta+a')
        await field.press('Backspace')


async def choose_germany(fields, config=None):
    config = config or EntryConfig()
    country = fields.country
    await present_control(country)
    tag = await country.evaluate('e=>e.tagName.toLowerCase()')
    await country.click()
    if tag == 'select':
        options = await country.locator('option').evaluate_all(
            'es=>es.map(e=>({value:e.value,text:e.textContent.trim()}))')
        matches = [o for o in options if o['value'].upper() == 'DE' or
                   normalized(o['text']) in ('deutschland','germany')]
        if len(matches) != 1:
            raise AddressEntryError('country', 'no unambiguous Germany option')
        await country.select_option(value=matches[0]['value'])
        selected = matches[0]['value']
        if await country.input_value() != selected:
            raise AddressEntryError('country', 'country selection did not persist')
    else:
        await _clear(country)
        await country.press_sequentially('Deutschland')
        LOG.debug('[FIX:country-autocomplete] waiting for associated option timeout=%s', config.suggestion_timeout)
        try:
            async with asyncio.timeout(config.suggestion_timeout):
                while True:
                    options = []
                    for label in ('Deutschland', 'Germany'):
                        match = await find_suggestion(country, label, config)
                        if match is not None:
                            options.append(match)
                    if len(options) > 1:
                        raise AddressEntryError('country', 'ambiguous Germany options for country input')
                    if options:
                        option = options[0]
                        break
                    await asyncio.sleep(.1)
        except TimeoutError as exc:
            LOG.warning('[FIX:country-autocomplete] no associated Germany option within deadline')
            raise AddressEntryError('country', 'country suggestion not available before deadline') from exc
        except AddressEntryError as exc:
            LOG.warning('[FIX:country-autocomplete] rejecting country suggestions: %s', exc)
            raise AddressEntryError('country', str(exc)) from exc
        await option.click()
        selected = await country.input_value()
        if normalized(selected) not in ('de','deutschland','germany'):
            LOG.warning('[FIX:country-autocomplete] suggestion click did not select Germany')
            raise AddressEntryError('country', 'Germany not confirmed')
        LOG.info('[FIX:country-autocomplete] Germany selected by mouse')
    LOG.info('[FIX:task5] country confirmed DE')
    return selected


async def find_suggestion(field, target, config, *, postcode=None, street_city=None):
    """Visible exact option associated by aria-controls or physical proximity."""
    frame = await field.element_handle()
    owner = await frame.owner_frame()
    box = await field.bounding_box()
    if not box:
        return None
    ids = ((await field.get_attribute('aria-controls')) or
           (await field.get_attribute('aria-owns')) or '').split()
    selectors = [config.suggestion_selector, GENERIC_SUGGESTIONS]
    for selector in selectors:
        matches = []
        for option in await owner.locator(selector).filter(visible=True).all():
            text = normalized(await option.inner_text())
            exact = text == normalized(target)
            # Real QWFV 1.0 decorates city labels as "55234 Framersheim" but
            # stores the exact selected city in val. Only accept the CURRENT
            # postcode plus the exact city, never arbitrary substring matches.
            decorated = (postcode is not None and
                await option.evaluate('e=>e.classList.contains("q-autocomplete-suggestion")') and
                normalized((await option.get_attribute('val')) or '') == normalized(target) and
                text == normalized(postcode.strip()+' '+target.strip()))
            canonical_street = False
            if street_city is not None and await option.evaluate('e=>e.classList.contains("q-autocomplete-suggestion")'):
                value = (await option.get_attribute('val')) or ''
                canonical_street = (street_key(value) == street_key(target) and
                    text in (normalized(value),normalized(value+', '+street_city.strip())))
            if not exact and not decorated and not canonical_street:
                continue
            associated = await option.evaluate('(e,ids)=>ids.some(id=>e.closest("#"+CSS.escape(id)))', ids) if ids else False
            rect = await option.bounding_box()
            near = rect and rect['x'] < box['x']+box['width'] and rect['x']+rect['width'] > box['x'] and (
                -5 <= rect['y']-(box['y']+box['height']) <= 450)
            if associated or (near and not ids):
                matches.append(option)
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise AddressEntryError('suggestions', 'ambiguous exact suggestions for active input')
    return None


async def select_by_letters(field, target, config, stage, *, postcode=None, accepted_value=None, street_city=None):
    await _clear(field)
    key = street_key if street_city is not None else normalized
    accepted = {key(target)}
    if accepted_value is not None:
        accepted.add(key(accepted_value))
    LOG.debug('[FIX:task5] letter entry stage=%s characters=%d', stage, len(target))
    for index, character in enumerate(target):
        await field.press_sequentially(character)
        delay = random.randint(config.letter_delay_min, config.letter_delay_max)
        await asyncio.sleep(delay/1000)
        LOG.debug('[FIX:task5] stage=%s index=%d pause_ms=%d', stage, index, delay)
        option = await find_suggestion(field, target, config, postcode=postcode,street_city=street_city)
        if option is not None:
            await option.click()
            if key(await field.input_value()) not in accepted:
                raise AddressEntryError(stage, 'suggestion click did not select target')
            LOG.info('[FIX:task5] suggestion selected by mouse stage=%s', stage)
            return
    deadline = time.monotonic()+config.suggestion_timeout
    while time.monotonic() < deadline:
        option = await find_suggestion(field, target, config, postcode=postcode,street_city=street_city)
        if option is not None:
            await option.click()
            if key(await field.input_value()) in accepted:
                return
            raise AddressEntryError(stage, 'suggestion click did not select target')
        await asyncio.sleep(.1)
    raise AddressEntryError(stage, 'target suggestion not available; plain typing is not autocomplete')


async def enter_address(page, fields, address, config=None, outcome=None, *, validate_fields=None):
    """Enter deterministically; the owner can revalidate extension attachment after country changes."""
    config = config or EntryConfig()
    outcome = outcome if outcome is not None else {}
    outcome.update(country=None, city_autofilled=False, city_suggested=False, street_suggested=False)
    if not address.complete:
        raise AddressEntryError('address', 'incomplete address')
    selected_country = await choose_germany(fields, config)
    fields = await resolve_fields(page)  # country selection can re-render Magento controls
    if validate_fields is not None:
        await validate_fields(fields)
    if await fields.country.input_value() != selected_country:
        LOG.warning('[FIX:country] Germany selection changed during control resolution')
        raise AddressEntryError('country', 'Germany selection changed during control resolution')
    outcome['country'] = 'DE'
    if await fields.city.input_value():
        await _clear(fields.city)
    await _clear(fields.postcode)
    await fields.postcode.press_sequentially(address.postcode.strip(), delay=90)
    await fields.postcode.press('Tab')
    deadline = time.monotonic()+config.autofill_timeout
    while time.monotonic() < deadline:
        if normalized(await fields.city.input_value()) == normalized(address.city):
            outcome['city_autofilled'] = True
            break
        await asyncio.sleep(.1)
    LOG.info('[FIX:task5] city autofilled=%s', outcome['city_autofilled'])
    if not outcome['city_autofilled']:
        await select_by_letters(fields.city, address.city.strip(), config, 'city',postcode=address.postcode)
        outcome['city_suggested'] = True
    combined_street = address.street.strip()+' '+address.house_no.strip()
    await select_by_letters(fields.street, address.street.strip(), config, 'street',
                            accepted_value=combined_street if fields.house_no is None else None,
                            street_city=address.city)
    outcome['street_suggested'] = True
    selected_street = await fields.street.input_value()
    if fields.house_no is not None:
        await _clear(fields.house_no)
        await fields.house_no.press_sequentially(address.house_no.strip(), delay=100)
        expected_street = selected_street
    else:
        if street_key(selected_street) != street_key(combined_street):
            await fields.street.click()
            await fields.street.press('End')
            trailing = len(selected_street)-len(selected_street.rstrip())
            # QWFV may leave a separator after a selected street. Keep precisely
            # one blank, without replacing the selected suggestion via fill().
            for _ in range(max(0,trailing-1)):
                await fields.street.press('Backspace')
            suffix = ('' if trailing else ' ')+address.house_no.strip()
            await fields.street.press_sequentially(suffix, delay=100)
            expected_street = selected_street.rstrip()+' '+address.house_no.strip()
        else:
            expected_street = selected_street
    outcome['entered_street'] = expected_street
    checks = [('postcode',fields.postcode,address.postcode),('city',fields.city,address.city),
              ('street',fields.street,expected_street)]
    if fields.house_no is not None:
        checks.append(('house_no',fields.house_no,address.house_no))
    # QWFV may apply a dependent-field update after the last keystroke.
    # Hold the final frame first, then certify the address actually being saved.
    await present_control(fields.street)
    await asyncio.sleep(.8)
    if await fields.country.input_value() != selected_country:
        raise AddressEntryError('final', 'final address country changed')
    for name, control, expected in checks:
        if normalized(await control.input_value()) != normalized(expected):
            raise AddressEntryError('final', 'final address changed or does not match DB: '+name)
    LOG.info('[FIX:task5] address entered; order remains unsubmitted')
    return outcome
