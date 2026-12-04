"""Task 5: companies -> QWFV checkout address video -> existing upload service.

Python 3.11+, async Playwright. --help performs no network or browser operations.
"""

import argparse
import asyncio
import importlib.metadata
import hashlib
import json
import logging
import math
import multiprocessing
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from types import SimpleNamespace
from urllib.parse import urlsplit
import uuid

LOG = logging.getLogger('capture_address_video')
RECORDING_STOP_TIMEOUT = 5.0
RECORDING_ANNOTATIONS_TIMEOUT = 1.0
NETWORK_EXTRACTION_TIMEOUT = 240.0
NETWORK_UPLOAD_TIMEOUT = 300.0
NETWORK_RESULT_LIMIT = 1024*1024


class WorkflowError(RuntimeError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class NetworkOperationError(RuntimeError):
    def __init__(self, message, *, ambiguous=False):
        super().__init__(message)
        self.ambiguous = ambiguous


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError('must be positive')
    return number


def positive_float(value):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError('must be finite and positive')
    return number


def parse_config(argv=None):
    # Parse help before dotenv or any third-party import; usable on a clean machine.
    parser = argparse.ArgumentParser(description=__doc__)
    strings = {'company':None, 'extension-dir':'extensions/qwfv-integration-chrome-extension-1.0.0',
               'profile-dir':'qwfv_profiles/default', 'server':'http://127.0.0.1:8000',
               'video-dir':'address_videos', 'output':'address_results.json',
               'env-file':'.env', 'checkout-model':'deepseek-flash',
               'suggestion-selector':'.q-autocomplete-suggestions .q-autocomplete-suggestion'}
    for name in strings:
        parser.add_argument('--'+name)
    for name in ('limit','width','height','max-steps'):
        parser.add_argument('--'+name, type=positive_int)
    for name in ('timeout','autofill-timeout','suggestion-timeout'):
        parser.add_argument('--'+name,type=positive_float)
    parser.add_argument('--stop-on-first',action=argparse.BooleanOptionalAction,default=None)
    parser.add_argument('--check-config',action='store_true',
                        help='check runtime, extension, DB and server without browser, DeepSeek or data writes')
    args = parser.parse_args(argv)
    if sys.version_info < (3,11):
        parser.error('Task 5 Browser-Use backend requires Python 3.11+')
    from dotenv import load_dotenv
    env_file = args.env_file or os.getenv('QWFV_ENV_FILE','.env')
    if env_file != '.env' and not Path(env_file).is_file():
        parser.error('explicit env file does not exist')
    load_dotenv(env_file, override=False)
    args.env_file = env_file
    defaults = dict(strings, limit=None,width=1280,height=720,max_steps=50,timeout=240.0,
                    autofill_timeout=3.0,suggestion_timeout=3.0)
    for key, default in defaults.items():
        attr = key.replace('-','_')
        if getattr(args,attr,None) is None:
            value = os.getenv('QWFV_'+attr.upper(),default)
            try:
                if attr in ('limit','width','height','max_steps') and value is not None:
                    value = positive_int(value)
                elif attr in ('timeout','autofill_timeout','suggestion_timeout'):
                    value = positive_float(value)
            except (ValueError,argparse.ArgumentTypeError):
                parser.error('invalid QWFV_'+attr.upper())
            setattr(args,attr,value)
    if args.stop_on_first is None:
        value = os.getenv('QWFV_STOP_ON_FIRST','false').casefold()
        if value not in ('true','false','1','0','yes','no'):
            parser.error('invalid QWFV_STOP_ON_FIRST')
        args.stop_on_first = value in ('true','1','yes')
    parts = urlsplit(args.server)
    if (parts.scheme not in ('http','https') or not parts.hostname or parts.username or parts.password
            or parts.query or parts.fragment or any(c.isspace() for c in args.server)):
        parser.error('--server must be an http(s) URL without credentials')
    try:
        parts.port
    except ValueError:
        parser.error('invalid --server port')
    for key in ('extension_dir','profile_dir','video_dir','output'):
        setattr(args,key,str(Path(getattr(args,key)).resolve()))
    return args


def safe_error(error):
    text = str(error)
    for name in ('DEEPSEEK_API_KEY','DB_PASSWORD'):
        value = os.getenv(name)
        if value:
            text = text.replace(value,'***')
    text = re.sub(r'(https?://)[^/@\s]+:[^/@\s]+@',r'\1***@',text)
    return text[:1600]


class SafeFormatter(logging.Formatter):
    def format(self, record):
        return safe_error(super().format(record))


def configure_logging():
    handler = logging.StreamHandler()
    handler.setFormatter(SafeFormatter('%(asctime)s %(levelname)s %(name)s: %(message)s'))
    logging.basicConfig(handlers=[handler],level=getattr(logging,os.getenv('QWFV_LOG_LEVEL','INFO').upper(),logging.INFO),
                        force=True)
    logging.getLogger('urllib3').setLevel(logging.WARNING)
    logging.getLogger('httpx').setLevel(logging.WARNING)


def write_results(path, results):
    target = Path(path)
    target.parent.mkdir(parents=True,exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=target.name+'.',suffix='.tmp',dir=target.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as stream:
            json.dump(results,stream,ensure_ascii=False,indent=2,allow_nan=False)
            stream.write('\n')
        os.replace(temporary,target)
    finally:
        if Path(temporary).exists():
            Path(temporary).unlink()
    LOG.debug('[FIX:task5] JSON checkpoint rows=%d',len(results))


def read_manifest(extension_dir):
    path = Path(extension_dir)/'manifest.json'
    try:
        manifest = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError,ValueError) as exc:
        raise WorkflowError('configuration_error','extension-dir must contain valid manifest.json') from exc
    if manifest.get('manifest_version') != 3 or not manifest.get('content_scripts'):
        raise WorkflowError('configuration_error','expected QWFV Manifest V3 with content scripts')
    for item in manifest['content_scripts']:
        for script in item.get('js',[]):
            candidate = (Path(extension_dir)/script).resolve()
            if not candidate.is_relative_to(Path(extension_dir).resolve()) or not candidate.is_file():
                raise WorkflowError('configuration_error','extension script missing or outside extension folder')
    LOG.info('[FIX:extension] manifest name=%s version=%s worker=%s sha256=%s',manifest.get('name'),
             manifest.get('version'), bool(manifest.get('background',{}).get('service_worker')),
             hashlib.sha256(path.read_bytes()).hexdigest())
    return manifest


async def extension_evidence(context, page, manifest, timeout=8, fields=None):
    """Bound session creation, all observations and independent best-effort cleanup."""
    session = None
    worlds = {}
    def created(event):
        worlds[event['context']['id']] = event['context']
    LOG.debug('[FIX:extension] detection budget_seconds=%s',timeout)
    try:
        async with asyncio.timeout(timeout):
            session = await context.new_cdp_session(page)
            session.on('Runtime.executionContextCreated',created)
            return await _observe_extension(context,session,worlds,manifest,fields)
    except TimeoutError as exc:
        LOG.warning('[FIX:extension] detection deadline exceeded')
        raise WorkflowError('extension_not_loaded','QWFV detection deadline exceeded') from exc
    finally:
        if session is not None:
            try:
                session.remove_listener('Runtime.executionContextCreated',created)
                async with asyncio.timeout(.5):
                    await session.detach()
            except Exception as exc:
                LOG.warning('[FIX:extension] bounded CDP cleanup failed: %s',safe_error(exc))


async def _observe_extension(context, session, worlds, manifest, fields):
    """Observe actual isolated content-script execution, including content-only MV3.

    Runtime.enable emits existing execution contexts. Evaluation is in the extension
    world, not the site's world, so the site cannot supply chrome.runtime evidence.
    """
    await session.send('Runtime.enable')
    while True:
        for identity, world in list(worlds.items()):
            if world.get('auxData',{}).get('isDefault',True):
                continue
            try:
                result = await session.send('Runtime.evaluate',dict(contextId=identity,
                    expression='JSON.stringify({id:chrome.runtime.id,manifest:chrome.runtime.getManifest()})',
                    returnByValue=True))
                raw = result.get('result',{}).get('value')
                data = json.loads(raw) if isinstance(raw,str) else {}
                actual = data.get('manifest',{})
                if actual.get('name') != manifest.get('name') or actual.get('version') != manifest.get('version'):
                    continue
                extension_id = data.get('id')
                if not extension_id:
                    continue
                if fields is not None:
                    attached = all([await getattr(fields,name).get_attribute('qautocomplete') == 'on'
                                    for name in ('postcode','city','street')])
                    resources = await fields.scope.evaluate('e=>Array.from(e.ownerDocument.querySelectorAll("link[href]"),l=>l.href)')
                    resource = f'chrome-extension://{extension_id}/css/qAutocomplete.css'
                    if not attached or resource not in resources:
                        continue
                worker_url = None
                if manifest.get('background',{}).get('service_worker'):
                    workers = [w for w in context.service_workers if w.url.startswith('chrome-extension://'+extension_id+'/')]
                    if not workers:
                        continue
                    worker_url = workers[0].url
                evidence = dict(extension_id=extension_id,mode='isolated_content_script',
                                manifest_version=actual.get('version'),worker_url=worker_url)
                if fields is not None:
                    evidence.update(form_attached=True,stylesheet=resource)
                LOG.info('[FIX:extension] loaded id=%s worker=%s',extension_id,worker_url is not None)
                return evidence
            except Exception:
                # Navigating frames may invalidate individual worlds; use a bounded retry.
                continue
        await asyncio.sleep(.1)


def validate_runtime():
    """Validate dependencies without starting a driver or creating directories."""
    LOG.debug('[task5.config] checking runtime dependencies python=%s',sys.version.split()[0])
    from playwright.async_api import Page
    if not hasattr(Page,'screencast'):
        raise WorkflowError('configuration_error','install the pinned Playwright with Page.screencast')
    version = tuple(int(v) for v in importlib.metadata.version('playwright').split('.')[:2])
    if version < (1,59):
        raise WorkflowError('configuration_error','per-page Screencast requires Playwright >=1.59')
    if importlib.metadata.version('browser-use') != '1.0.6':
        raise WorkflowError('configuration_error','Task 4 requires browser-use==1.0.6')
    if any((os.getenv(name) or '').lower().startswith(('socks5:','socks5h:'))
           for name in ('HTTPS_PROXY','https_proxy','HTTP_PROXY','http_proxy','ALL_PROXY','all_proxy')):
        try:
            importlib.metadata.version('socksio')
        except importlib.metadata.PackageNotFoundError as exc:
            raise WorkflowError('configuration_error','SOCKS proxy requires the transport extra: '
                                'python -m pip install -r requirements.txt') from exc


def runtime_preflight(config):
    validate_runtime()
    for path in (config.video_dir,config.profile_dir,str(Path(config.output).parent)):
        Path(path).mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryFile(dir=path):
            pass
    return read_manifest(config.extension_dir)


def check_config(config):
    """Read-only diagnostics. No browser/LLM, schema migration, upload or directory creation."""
    errors = []
    def check(name, action, remedy):
        LOG.debug('[task5.config] begin check=%s',name)
        try:
            action()
        except Exception as exc:
            errors.append(name)
            LOG.error('[task5.config] %s: %s. %s',name,safe_error(exc),remedy)
        else:
            LOG.info('[task5.config] OK %s',name)

    LOG.info('[task5.config] env file=%s; process environment takes precedence',config.env_file)
    check('runtime',validate_runtime,
          'Use Python 3.11+; python -m pip install -r requirements.txt; python -m playwright install chromium')
    check('extension',lambda: read_manifest(config.extension_dir),
          'Extract the QWFV ZIP and set QWFV_EXTENSION_DIR to the folder containing manifest.json')
    def check_key():
        if not os.getenv('DEEPSEEK_API_KEY','').strip():
            raise ValueError('DEEPSEEK_API_KEY is missing/empty')
    check('DeepSeek key presence (no API call)',check_key,'Set DEEPSEEK_API_KEY in your local .env')

    def check_database():
        import company_data as data
        db_config = data.db_config_from_env()
        if db_config['host'] == 'db':
            LOG.warning('[task5.config] DB_HOST=db is the Compose internal hostname; for a host CLI '
                        'use DB_HOST=127.0.0.1 and DB_PORT=55432 with docker-compose.qwfv.yml')
        data.check_address_video_storage(db_config)
    check('database',check_database,
          'Set DB_HOST/DB_PORT/DB_NAME/DB_USER/DB_PASSWORD to match Compose; '
          'docker compose -f docker-compose.yml -f docker-compose.qwfv.yml up -d --build')

    def check_server():
        import requests
        with requests.Session() as session:
            if urlsplit(config.server).hostname in ('localhost','127.0.0.1','::1'):
                session.trust_env = False
            with session.get(config.server.rstrip('/')+'/health',timeout=(3,5),allow_redirects=False) as response:
                if response.status_code != 200 or response.json().get('status') != 'ok':
                    raise ValueError('GET /health did not confirm a healthy video service')
    check('upload service',check_server,
          'Start docker compose; verify QWFV_SERVER (default http://127.0.0.1:8000); '
          'cmd: curl.exe --noproxy "*" http://127.0.0.1:8000/health')
    LOG.info('[task5.config] %s checks=%d failed=%d; no browser, DeepSeek or data writes',
             'READY' if not errors else 'NOT READY',5,len(errors))
    return 2 if errors else 0


def agent_config(config):
    # Deliberately do not inherit MAGENTO_CHANNEL, HEADLESS or executable settings.
    return SimpleNamespace(profile_dir=config.profile_dir,headless=False,channel=None,executable_path=None,
        cdp_port=0,proxy=None,user_agent=None,stealth_js=None,cookies=None,
        model=config.checkout_model,max_steps=config.max_steps,timeout=config.timeout,
        screenshot_dir=str(Path(config.video_dir)/'checkout_previews'),
        checkout_instructions='\nThe next phase records address entry. If this persistent profile '
        'restores old street/postcode/city/house-number values, clear those text inputs through '
        'normal UI actions (click, Control+A, Backspace) before reviewing the empty form. '
        'Do not type any new address/contact data and do not change the country. '
        'Leave the shipping address form visible and finish immediately after its clean PNG review.\n')


def new_result(row):
    return dict(company_id=row['id'],company_name=row['company_name'],status='error',
        company_status=row.get('status'),phase='address',video_path=None,video_url=None,
        address_source='DB',country=None,city_autofilled=False,city_suggested=False,
        street_suggested=False,error=None,cleanup_error=None,extension_id=None,
        extension_evidence=None,impressum_api_called=False,checkout_agent_used=False,
        published=False,timings={})


def _extract_address(row):
    import requests
    from enrich_companies import enrich_one
    from impressum import normalize_extraction, EnrichmentConfigError, extract_company_data, _fetch_html_bounded
    changes, reason = {}, None
    called = False
    def extract(text,company_name):
        nonlocal called
        called = bool(os.getenv('DEEPSEEK_API_KEY','').strip())
        return extract_company_data(text,company_name)
    with requests.Session() as session:
        session.max_redirects = 5
        try:
            # This entire phase already has an owned process and hard deadline.
            # Inline the same pinned/SSRF-safe fetch; do not create grandchildren.
            changes = enrich_one(row,session,extractor=extract,fetcher=_fetch_html_bounded)
        except EnrichmentConfigError as exc:
            reason = safe_error(exc)
    raw = changes.get('raw_json')
    address = normalize_extraction(raw)['postal_address'] if isinstance(raw,dict) else {}
    changes['_api_called'] = called
    return changes,address,reason


def _network_worker(operation, arguments, result_path):
    configure_logging()
    LOG.debug('[FIX:network-worker] dispatch operation=%s',operation)
    try:
        if operation == 'extract':
            value = _extract_address(*arguments)
        elif operation == 'upload':
            from video_client import UploadVideo
            if urlsplit(arguments[0]).hostname in ('127.0.0.1','localhost','::1'):
                bypass = os.environ.get('no_proxy',os.environ.get('NO_PROXY',''))
                bypass = ','.join(dict.fromkeys(v.strip() for v in
                    (bypass+',127.0.0.1,localhost,::1').split(',') if v.strip()))
                os.environ['NO_PROXY'] = os.environ['no_proxy'] = bypass
            value = UploadVideo(*arguments)
        else:
            raise ValueError('unsupported network operation')
        envelope = dict(ok=True,value=value)
    except Exception as exc:
        envelope = dict(ok=False,message=safe_error(exc),ambiguous=ambiguous_upload_error(exc))
    payload = json.dumps(envelope,ensure_ascii=False,allow_nan=False).encode('utf-8')
    if len(payload) > NETWORK_RESULT_LIMIT:
        payload = b'{"ok":false,"message":"network result exceeds byte limit","ambiguous":false}'
    # Read only after successful process exit: no pipe recv can block the event
    # loop on a partial or large message, and a crashed writer cannot certify it.
    Path(result_path).write_bytes(payload)


async def _run_network_operation(operation, arguments, *, timeout):
    if operation not in ('extract','upload') or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError('invalid network operation or deadline')
    deadline = time.monotonic()+timeout
    ctx = multiprocessing.get_context('spawn')
    with tempfile.TemporaryDirectory(prefix='address-network-') as directory:
        result_path = Path(directory)/'result.json'
        worker = ctx.Process(target=_network_worker,args=(operation,arguments,str(result_path)),daemon=True)
        try:
            LOG.debug('[FIX:network-worker] start operation=%s budget_seconds=%s',operation,timeout)
            worker.start()
            LOG.debug('[FIX:network-worker] running operation=%s pid=%s',operation,worker.pid)
            while worker.is_alive():
                if time.monotonic() >= deadline:
                    LOG.warning('[FIX:network-worker] total deadline exceeded operation=%s',operation)
                    raise TimeoutError(operation+' overall network deadline exceeded')
                await asyncio.sleep(.05)
            if time.monotonic() >= deadline:
                raise TimeoutError(operation+' overall network deadline exceeded')
            if worker.exitcode != 0 or not result_path.is_file():
                raise NetworkOperationError(operation+' worker terminated without result',ambiguous=operation=='upload')
            try:
                with result_path.open('rb') as stream:
                    payload = stream.read(NETWORK_RESULT_LIMIT+1)
                if len(payload) > NETWORK_RESULT_LIMIT:
                    raise ValueError('oversize result')
                envelope = json.loads(payload)
                if not isinstance(envelope,dict) or type(envelope.get('ok')) is not bool:
                    raise ValueError('invalid envelope')
                if not envelope['ok']:
                    if not isinstance(envelope.get('message'),str) or type(envelope.get('ambiguous')) is not bool:
                        raise ValueError('invalid error envelope')
                    raise NetworkOperationError(envelope['message'],ambiguous=envelope['ambiguous'])
                value = envelope['value']
                if operation == 'upload':
                    if not isinstance(value,str) or not value:
                        raise ValueError('invalid upload result')
                elif (not isinstance(value,list) or len(value)!=3 or not isinstance(value[0],dict)
                      or not isinstance(value[1],dict) or (value[2] is not None and not isinstance(value[2],str))):
                    raise ValueError('invalid extraction result')
            except (OSError,ValueError,KeyError,TypeError) as exc:
                raise NetworkOperationError(operation+' worker returned invalid result',ambiguous=operation=='upload') from exc
            if time.monotonic() >= deadline:
                raise TimeoutError(operation+' overall network deadline exceeded')
            LOG.info('[FIX:network-worker] completed operation=%s',operation)
            return value
        except asyncio.CancelledError:
            LOG.info('[FIX:network-worker] cancelled operation=%s',operation)
            raise
        except Exception as exc:
            LOG.warning('[FIX:network-worker] failed operation=%s error=%s',operation,safe_error(exc))
            raise
        finally:
            if worker.pid is not None:
                if worker.is_alive():
                    worker.terminate()
                worker.join(timeout=.2)
                if worker.is_alive():
                    worker.kill()
                    worker.join(timeout=.5)
                if worker.is_alive():
                    LOG.error('[FIX:network-worker] worker did not stop operation=%s pid=%s',operation,worker.pid)
                else:
                    worker.close()


async def _extract_address_async(row):
    return await _run_network_operation('extract',(row,),timeout=NETWORK_EXTRACTION_TIMEOUT)


async def _upload_video_async(server, path, company_name):
    return await _run_network_operation('upload',(server,str(path),company_name),timeout=NETWORK_UPLOAD_TIMEOUT)


async def ensure_address(db_config,row,result):
    import company_data as data
    from address_entry import Address
    check_address_country(row.get('country'))
    if Address.from_row(row).complete:
        LOG.info('[FIX:address-merge] complete DB address id=%s',row['id'])
        return row
    result.update(address_source='Impressum',impressum_api_called=None)
    changes,address,reason = await _extract_address_async(row)
    result['impressum_api_called'] = changes.pop('_api_called','raw_json' in changes)
    check_address_country(address.get('country'))
    updated = await asyncio.to_thread(data.save_missing_address,db_config,row,address,changes)
    if updated is None:
        raise WorkflowError('conflict','company changed during Impressum extraction')
    result['company_status'] = updated['status']
    if not Address.from_row(updated).complete:
        raise WorkflowError('address_incomplete',reason or 'Impressum did not complete the four address fields')
    return updated


def check_address_country(country):
    source_country = (country or '').strip().casefold()
    LOG.debug('[FIX:address-country] validating country=%s',source_country or '<unspecified>')
    german = {'de','deu','germany','deutschland','german','allemagne'}
    if source_country and source_country not in german:
        LOG.warning('[FIX:address-country] rejecting non-German source before address persistence')
        raise WorkflowError('address_entry_failed','source address country is not Germany')
    LOG.debug('[FIX:address-country] country accepted')


async def snapshot_current(db_config,row):
    import company_data as data
    current = await asyncio.to_thread(data.get_company_snapshot,db_config,row['id'])
    return current is not None and current['updated_at'] == row['updated_at']


def _record_cleanup_error(result, operation, error):
    detail = operation+': '+(safe_error(error) or type(error).__name__)
    result['cleanup_error'] = '; '.join(filter(None,(result.get('cleanup_error'),detail)))
    LOG.warning('[FIX:recording-cleanup] %s',detail)


async def record_address(page, fields, row, config, result, *, validate_fields=None):
    from address_entry import Address, EntryConfig, clear_address, enter_address, present_control
    from address_video_overlay import install_overlay, remove_overlay
    # Other CDP clients can override device metrics without updating Playwright's
    # cached viewport_size (e.g. an agent's full-page preview). Reassert the actual
    # viewport before encoding; setting only Screencast.size would letterbox it.
    viewport=dict(width=config.width,height=config.height)
    # Playwright's server can skip a same-size update using its own stale cache.
    # An intermediate one-pixel change forces both updates through the public API.
    await page.set_viewport_size(dict(width=config.width,height=config.height+1))
    await page.set_viewport_size(viewport)
    actual=await page.evaluate('''() => new Promise(resolve=>requestAnimationFrame(()=>
        requestAnimationFrame(()=>resolve({width:innerWidth,height:innerHeight}))))''')
    if actual != viewport:
        raise WorkflowError('recording_failed','checkout viewport does not match requested recording size')
    result['recording_viewport']=actual
    LOG.info('[task5.presentation] recording viewport confirmed width=%d height=%d',config.width,config.height)
    await clear_address(fields)
    await present_control(fields.country)
    filename = re.sub(r'[^\w.-]+','_',row['company_name'],flags=re.UNICODE)[:70]
    path = Path(config.video_dir)/f"{row['id']}_{filename}_{uuid.uuid4().hex}.webm"
    result['video_path'] = str(path)
    started = False
    decorations = None
    try:
        # Mark before installation so partially installed frames are cleaned too.
        decorations = True
        await install_overlay(page)
        await page.screencast.start(path=str(path),size=dict(width=config.width,height=config.height))
        started = True
        LOG.info('[FIX:recording] started company=%s path=%s',row['id'],path)
        result['phase'] = 'entry'
        entry = EntryConfig(autofill_timeout=config.autofill_timeout,
                            suggestion_timeout=config.suggestion_timeout,
                            suggestion_selector=config.suggestion_selector)
        await enter_address(page,fields,Address.from_row(row),entry,result,validate_fields=validate_fields)
    finally:
        original_error = sys.exc_info()[0] is not None
        stop_error = None
        try:
            if started:
                try:
                    LOG.debug('[FIX:recording-cleanup] stop budget_seconds=%s',RECORDING_STOP_TIMEOUT)
                    async with asyncio.timeout(RECORDING_STOP_TIMEOUT):
                        await page.screencast.stop()
                    LOG.info('[FIX:recording] stopped company=%s',row['id'])
                except Exception as exc:
                    stop_error = exc
                    _record_cleanup_error(result,'screencast stop',exc)
        finally:
            if decorations is not None:
                try:
                    LOG.debug('[FIX:recording-cleanup] annotations budget_seconds=%s',RECORDING_ANNOTATIONS_TIMEOUT)
                    async with asyncio.timeout(RECORDING_ANNOTATIONS_TIMEOUT):
                        await remove_overlay(page)
                    LOG.debug('[FIX:recording-cleanup] annotations removed')
                except Exception as exc:
                    _record_cleanup_error(result,'presentation overlay',exc)
        if stop_error is not None and not original_error:
            raise WorkflowError('recording_failed','could not finalize screencast') from stop_error
    if not path.is_file() or path.stat().st_size < 128:
        raise WorkflowError('recording_failed','recording file is missing or empty')
    if Path(str(path)+'.zoom.json').exists():
        raise WorkflowError('recording_failed','unexpected zoom sidecar; refusing upload')
    return str(path)


async def checkout_and_record(config,row,result,manifest):
    import magento_cart_agent as cart
    from address_entry import resolve_fields, clear_address
    if not os.getenv('DEEPSEEK_API_KEY','').strip():
        raise WorkflowError('configuration_error','DEEPSEEK_API_KEY required by the Task 4 checkout agent')
    cfg = agent_config(config)
    async with cart.launch_browser(cfg,extension_dir=config.extension_dir,
                                   viewport=dict(width=config.width,height=config.height)) as (context,bridge,endpoint):
        result['phase'] = 'checkout'
        result['checkout_agent_used'] = True
        checkout,page = await cart.prepare_checkout_in_context(cfg,row['web'],row['id'],context,bridge,endpoint)
        result['checkout'] = checkout
        if checkout['status'] != 'success' or page is None:
            status = checkout['status'] if checkout['status'] in ('blocked','platform_mismatch') else 'checkout_not_reached'
            raise WorkflowError(status,checkout.get('handoff_error') or checkout.get('error') or status)
        fields = await resolve_fields(page)
        evidence = await extension_evidence(context,page,manifest,fields=fields)
        result.update(extension_id=evidence['extension_id'],extension_evidence=evidence)
        async def validate_fields(current_fields):
            LOG.debug('[FIX:extension-rebind] checking controls after country change company=%s',row['id'])
            result['extension_evidence'] = None
            try:
                current = await extension_evidence(context,page,manifest,fields=current_fields)
                if current['extension_id'] != evidence['extension_id']:
                    raise WorkflowError('extension_not_loaded','QWFV identity changed after country selection')
            except Exception as exc:
                LOG.warning('[FIX:extension-rebind] validation failed company=%s error=%s',row['id'],safe_error(exc))
                raise
            result['extension_evidence'] = current
            LOG.info('[FIX:extension-rebind] QWFV attached to current controls company=%s',row['id'])
        # Cart receipt is finalized before address mutation; never re-certify its old PNG afterward.
        binding = await cart.checkout_page_binding(context,page)
        result['phase'] = 'recording'
        page.set_default_timeout(10000)
        try:
            async with asyncio.timeout(config.timeout):
                await record_address(page,fields,row,config,result,validate_fields=validate_fields)
        finally:
            # Restore a reusable blank form after the camera stops, including a
            # failed attempt. Never alter Magento storage directly to do this.
            try:
                async with asyncio.timeout(10):
                    await clear_address(fields)
            except Exception as exc:
                _record_cleanup_error(result,'post-capture form cleanup',exc)
        if await cart.checkout_page_binding(context,page) != binding:
            raise WorkflowError('address_entry_failed','checkout document changed during address entry')


async def upload_and_finish(config,db_config,row,result):
    import company_data as data
    validate_company_identity(row)
    if not await snapshot_current(db_config,row):
        raise WorkflowError('conflict','company changed before upload')
    existing = await asyncio.to_thread(data.find_address_video,db_config,row['company_name'])
    if existing:
        result.update(status='skipped_existing',video_url=existing,published=True)
        return
    result['phase'] = 'upload'
    try:
        url = await _upload_video_async(config.server,result['video_path'],row['company_name'])
    except asyncio.CancelledError:
        result['upload_warning'] = 'upload interrupted; server may already have committed; no automatic retry'
        raise
    except Exception as exc:
        # A timeout may follow the server's successful commit. Never blindly retry.
        if not ambiguous_upload_error(exc):
            raise WorkflowError('upload_failed',safe_error(exc)) from exc
        url = await asyncio.to_thread(data.find_address_video,db_config,row['company_name'])
        if not url or not await published_video_matches(url,result['video_path'],config.server):
            raise WorkflowError('upload_failed',safe_error(exc)) from exc
        result['upload_warning'] = safe_error(exc)
    result.update(video_url=url,published=True)
    if not url or await asyncio.to_thread(data.find_address_video,db_config,row['company_name']) != url:
        raise WorkflowError('db_update_failed','upload server and configured DB do not confirm the same video URL')
    result['phase'] = 'database'
    try:
        updated = await asyncio.to_thread(data.finish_address_video,db_config,row)
    except Exception as exc:
        raise WorkflowError('db_update_failed',safe_error(exc)) from exc
    if updated is None:
        raise WorkflowError('db_update_failed','published video retained; company snapshot changed')
    result.update(company_status=updated['status'],status='success',phase='done')
    LOG.info('[FIX:upload] published company=%s url=%s',row['id'],url)


def ambiguous_upload_error(error):
    import requests
    while error is not None:
        if isinstance(error,NetworkOperationError):
            return error.ambiguous
        if isinstance(error,(TimeoutError,requests.Timeout,requests.ConnectionError)):
            return True
        error = error.__cause__
    return False


def _video_proof_worker(sender, url, path):
    """Keep blocking file/network IO in a process the owner can stop."""
    try:
        sender.send_bytes(b'\x01' if _download_matches(url,path) else b'\x00')
    except Exception:
        # A worker crash or closed owner pipe is treated as failed proof.
        pass
    finally:
        sender.close()


def _download_matches(url, path):
    import requests
    expected = hashlib.sha256()
    size = Path(path).stat().st_size
    with open(path,'rb') as stream:
        for chunk in iter(lambda: stream.read(65536),b''):
            expected.update(chunk)
    try:
        actual = hashlib.sha256()
        received = 0
        with requests.Session() as session:
            if urlsplit(url).hostname in ('127.0.0.1','localhost','::1'):
                session.trust_env = False
            with session.get(url,stream=True,timeout=(5,20),allow_redirects=False) as response:
                if response.status_code != 200:
                    return False
                for chunk in response.iter_content(65536):
                    received += len(chunk)
                    if received > size:
                        return False
                    actual.update(chunk)
        return received == size and actual.digest() == expected.digest()
    except (requests.RequestException,OSError):
        return False


async def published_video_matches(url, path, server, *, timeout=30):
    """Prove THIS upload within a total budget, even with a trickling server."""
    origin = lambda value: (urlsplit(value).scheme,urlsplit(value).netloc)
    if origin(url) != origin(server) or not math.isfinite(timeout) or timeout <= 0:
        return False
    deadline = time.monotonic()+timeout
    ctx = multiprocessing.get_context('spawn')
    receiver, sender = ctx.Pipe(duplex=False)
    worker = ctx.Process(target=_video_proof_worker,args=(sender,url,str(path)),daemon=True)
    LOG.debug('[FIX:video-proof] starting total budget_seconds=%s',timeout)
    try:
        worker.start()
        sender.close()
        while time.monotonic() < deadline:
            if receiver.poll():
                proved = receiver.recv_bytes(maxlength=1) == b'\x01'
                LOG.info('[FIX:video-proof] content confirmed=%s',proved)
                return proved and time.monotonic() < deadline
            if not worker.is_alive():
                return False
            await asyncio.sleep(.05)
        LOG.warning('[FIX:video-proof] total deadline exceeded')
        return False
    except (EOFError,OSError,ValueError):
        LOG.warning('[FIX:video-proof] worker failed to provide proof')
        return False
    finally:
        sender.close()
        receiver.close()
        if worker.pid is not None:
            if worker.is_alive():
                worker.terminate()
            worker.join(timeout=.2)
            if worker.is_alive():
                worker.kill()
                worker.join(timeout=.5)
            if not worker.is_alive():
                worker.close()


def validate_company_identity(row):
    name = row.get('company_name')
    if not isinstance(name,str) or not name or name != name.strip():
        LOG.warning('[FIX:identity] unsupported company name company_id=%s',row.get('id'))
        raise WorkflowError('configuration_error','company_name must be nonempty without outer whitespace; correct the source row')


async def process_company(config,db_config,row,result,manifest):
    import company_data as data
    from address_entry import AddressEntryError
    started = time.monotonic()
    try:
        validate_company_identity(row)
        if not (row.get('web') or '').strip():
            raise WorkflowError('no_website','company has no website')
        row = await ensure_address(db_config,row,result)
        if not await snapshot_current(db_config,row):
            raise WorkflowError('conflict','company changed before checkout')
        existing = await asyncio.to_thread(data.find_address_video,db_config,row['company_name'])
        if existing:
            result.update(status='skipped_existing',video_url=existing,published=True)
            return
        await checkout_and_record(config,row,result,manifest)
        await upload_and_finish(config,db_config,row,result)
    except AddressEntryError as exc:
        result.update(status='address_form_not_supported' if exc.stage=='form' else 'address_entry_failed',
                      error=safe_error(exc),phase=exc.stage)
    except WorkflowError as exc:
        result.update(status=exc.status,error=safe_error(exc))
    except asyncio.CancelledError:
        result.update(status='cancelled',error='interrupted')
        raise
    except Exception as exc:
        status = {'upload':'upload_failed','database':'db_update_failed','recording':'recording_failed',
                  'entry':'address_entry_failed'}.get(
            result['phase'],'error')
        result.update(status=status,error=safe_error(exc))
    finally:
        result['timings']['total_seconds'] = round(time.monotonic()-started,3)
        LOG.info('[FIX:task5] company=%s status=%s phase=%s error=%s',
                 row['id'],result['status'],result['phase'],result['error'])


async def run_batch(config):
    import company_data as data
    db_config = data.db_config_from_env()
    rows = await asyncio.to_thread(data.select_for_address_video,db_config,config.company,config.limit)
    results = []
    if not rows:
        write_results(config.output,results)
        LOG.info('[FIX:task5] no companies need a video')
        return 0
    manifest = runtime_preflight(config)
    for row in rows:
        result = new_result(row)
        results.append(result)
        try:
            await process_company(config,db_config,row,result,manifest)
        finally:
            write_results(config.output,results)
        if config.stop_on_first and result['status']=='success':
            break
    return int(any(r['status'] not in ('success','skipped_existing') for r in results))


def main(argv=None):
    try:
        config = parse_config(argv)
        configure_logging()
        if config.check_config:
            return check_config(config)
        return asyncio.run(run_batch(config))
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        LOG.error('[FIX:task5] cannot run: %s',safe_error(exc))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
