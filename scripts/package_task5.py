"""Build and verify a bounded Task 5 delivery ZIP using only the standard library."""
import argparse
import hashlib
import json
import logging
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tempfile
import zipfile

LOG = logging.getLogger('task5.delivery')
ROOT = Path(__file__).resolve().parents[1]
MANIFEST = 'TASK5-MANIFEST.json'
MAX_FILES = 1024
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_TOTAL_BYTES = 256 * 1024 * 1024
WINDOWS_RESERVED = {'CON', 'PRN', 'AUX', 'NUL'} | {
    prefix+str(number) for prefix in ('COM', 'LPT') for number in range(1, 10)
}
REQUIRED_FILES = (
    '.dockerignore', '.env.example', '.gitattributes', '.gitignore', 'Dockerfile',
    'README.md', 'LAB_EXPLANATION.md', 'docker-compose.yml', 'docker-compose.qwfv.yml',
    'requirements.txt', 'requirements-dev.txt', 'pytest.ini', 'input.csv', 'companies.csv',
    'task5_demo_companies.csv', 'urls.txt', 'apache/video-service.conf',
    'capture_video.py', 'qscript.py', 'zoom_events.py', 'apply_zoom.py', 'web_service.py',
    'web_service.wsgi', 'video_client.py', 'company_data.py', 'impressum.py',
    'enrich_companies.py', 'magento_cart_agent.py', 'capture_address_video.py',
    'address_entry.py', 'address_video_overlay.py',
    'scripts/verify_docker.py', 'scripts/verify_zoom.py', 'scripts/verify_companies.py',
    'scripts/verify_magento_cart.py', 'scripts/verify_address_video.py',
    'scripts/prepare_address_demo.py', 'scripts/setup_task5.ps1', 'scripts/package_task5.py',
    'docs/address-video.md', 'docs/cart-agent.md', 'docs/companies.md', 'docs/recorder.md',
    'docs/zoom.md', 'docs/LAB_EXPLANATION.md', 'docs/clean-install.md',
    'docs/demo/task5/manual-city.webm', 'docs/demo/task5/autofilled-city.webm',
    'docs/demo/task5/manual-city-preview.png', 'docs/demo/task5/autofilled-city-preview.png',
    'docs/demo/task5/results.example.json',
    'tests/__init__.py', 'tests/test_task5_delivery.py', 'tests/test_impressum.py',
    'tests/fixtures/impressum/legal.html',
)


class DeliveryError(ValueError):
    """The source or archive does not satisfy the release boundary."""


def _safe_name(name):
    if (not isinstance(name, str) or not name or '\\' in name or '\x00' in name
            or ':' in name or name.startswith('/') or name.endswith('/')
            or any(part in ('', '.', '..') for part in name.split('/'))):
        raise DeliveryError('unsafe archive member name')
    path = PurePosixPath(name)
    for part in path.parts:
        if (part.endswith((' ', '.')) or any(ord(character) < 32 for character in part)
                or any(character in '<>"|?*' for character in part)
                or part.split('.', 1)[0].rstrip(' ').upper() in WINDOWS_RESERVED):
            raise DeliveryError('unsafe Windows archive member name')
    return path


def _reject_case_aliases(names):
    if len(names) != len({name.casefold() for name in names}):
        raise DeliveryError('case-insensitive duplicate delivery paths')


def _allowed_name(name):
    path = _safe_name(name)
    if name in REQUIRED_FILES:
        return True
    parts = path.parts
    if parts[0] == 'tests' and '__pycache__' not in parts:
        return path.suffix == '.py' or (len(parts) > 2 and parts[1] == 'fixtures' and path.suffix == '.html')
    return len(parts) == 2 and parts[0] == 'docs' and path.suffix == '.md'


def delivery_paths(source_root):
    """Return required files plus bounded documentation and test trees."""
    root = Path(source_root).resolve()
    names = set(REQUIRED_FILES)
    names.update(p.relative_to(root).as_posix() for p in (root/'docs').glob('*.md'))
    names.update(p.relative_to(root).as_posix() for p in (root/'tests').rglob('*.py')
                 if '__pycache__' not in p.parts)
    names.update(p.relative_to(root).as_posix() for p in (root/'tests/fixtures').rglob('*.html'))
    _reject_case_aliases(names)
    for name in sorted(names):
        if not _allowed_name(name):
            raise DeliveryError('unsafe source inventory: '+name)
        path = root/name
        if not path.is_file():
            raise DeliveryError('missing required source file: '+name)
        if path.is_symlink() or any(parent.is_symlink() for parent in path.parents if parent != root):
            raise DeliveryError('source symlink is not allowed: '+name)
        if not path.resolve().is_relative_to(root):
            raise DeliveryError('source path is outside source root: '+name)
    if len(names) > MAX_FILES:
        raise DeliveryError('source inventory exceeds file limit')
    LOG.debug('[FIX:delivery] source inventory ready files=%d root=%s', len(names), root)
    return tuple(sorted(names))


def _digest(content):
    return hashlib.sha256(content).hexdigest()


def _known_api_keys(root):
    values = {os.getenv('DEEPSEEK_API_KEY', '').strip()}
    env = root/'.env'
    if env.is_file():
        # Read only the exact secret field; never emit its value or copy .env.
        for value in re.findall(r'^\s*(?:export\s+)?DEEPSEEK_API_KEY\s*=([^\r\n]*)',
                                env.read_text(encoding='utf-8-sig'), re.MULTILINE):
            values.add(value.strip().strip('"\''))
    return [value.encode('utf-8') for value in values if len(value) >= 8]


def _zip_write(archive, name, content):
    info = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | 0o644) << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    archive.writestr(info, content, compresslevel=9)


def build_archive(source_root, output):
    root, output = Path(source_root).resolve(), Path(output).resolve()
    names = delivery_paths(root)
    if output.is_relative_to(root) and output.relative_to(root).as_posix() in names:
        raise DeliveryError('archive output would overwrite a source file')
    LOG.info('[FIX:delivery] building files=%d output=%s', len(names), output)
    payloads, records, total = {}, {}, 0
    secrets = _known_api_keys(root)
    for name in names:
        path = root/name
        if path.stat().st_size > MAX_FILE_BYTES:
            raise DeliveryError('source file exceeds byte limit: '+name)
        content = path.read_bytes()
        total += len(content)
        if total > MAX_TOTAL_BYTES:
            raise DeliveryError('source inventory exceeds byte limit')
        if any(key in content for key in secrets):
            raise DeliveryError('real API key found in delivery source: '+name)
        payloads[name] = content
        records[name] = dict(sha256=_digest(content), size=len(content))
    manifest = json.dumps(dict(schema_version=1, files=records), ensure_ascii=False,
                          sort_keys=True, indent=2).encode('utf-8')+b'\n'
    output.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=output.name+'.', suffix='.tmp', dir=output.parent)
    os.close(descriptor)
    try:
        with zipfile.ZipFile(temporary, 'w') as archive:
            for name in names:
                _zip_write(archive, name, payloads[name])
            _zip_write(archive, MANIFEST, manifest)
        result = verify_archive(temporary, source_root=root)
        os.replace(temporary, output)
    finally:
        Path(temporary).unlink(missing_ok=True)
    LOG.info('[FIX:delivery] built and verified files=%d bytes=%d', len(names), total)
    return result


def verify_archive(archive_path, source_root=None):
    """Validate the ZIP without extraction; optionally bind every byte to source."""
    LOG.info('[FIX:delivery] verifying archive=%s source_comparison=%s', archive_path, source_root is not None)
    try:
        with zipfile.ZipFile(archive_path) as archive:
            infos = archive.infolist()
            names = [info.filename for info in infos]
            if len(names) != len(set(names)):
                raise DeliveryError('duplicate archive members')
            if len(names) > MAX_FILES+1 or sum(info.file_size for info in infos) > MAX_TOTAL_BYTES:
                raise DeliveryError('archive exceeds inventory byte/file limit')
            for info in infos:
                # ZipInfo normalizes Windows separators while loading; validate
                # the original central-directory spelling before that transform.
                _safe_name(info.orig_filename)
                _safe_name(info.filename)
                if info.file_size > MAX_FILE_BYTES or stat.S_ISLNK(info.external_attr >> 16):
                    raise DeliveryError('unsafe archive member type or size')
            _reject_case_aliases(names)
            if MANIFEST not in names:
                raise DeliveryError('missing delivery manifest')
            manifest = json.loads(archive.read(MANIFEST))
            if (not isinstance(manifest, dict) or set(manifest) != {'schema_version', 'files'}
                    or type(manifest.get('schema_version')) is not int or manifest['schema_version'] != 1):
                raise DeliveryError('invalid delivery manifest schema')
            records = manifest.get('files')
            if not isinstance(records, dict) or not records:
                raise DeliveryError('invalid delivery manifest inventory')
            if set(names) != set(records) | {MANIFEST}:
                raise DeliveryError('archive inventory differs from manifest')
            if not set(REQUIRED_FILES).issubset(records):
                raise DeliveryError('archive inventory omits required files')
            for name, record in records.items():
                if not _allowed_name(name):
                    raise DeliveryError('unsafe archive inventory: '+name)
                if (not isinstance(record, dict) or set(record) != {'sha256', 'size'}
                        or not isinstance(record['sha256'], str)
                        or not re.fullmatch(r'[0-9a-f]{64}', record['sha256'])
                        or type(record['size']) is not int or record['size'] < 0):
                    raise DeliveryError('invalid manifest file record')
                content = archive.read(name)
                if len(content) != record['size'] or _digest(content) != record['sha256']:
                    raise DeliveryError('archive hash or size mismatch: '+name)
            if archive.testzip() is not None:
                raise DeliveryError('archive CRC failure')
    except (zipfile.BadZipFile, OSError, ValueError, KeyError, RuntimeError) as exc:
        if isinstance(exc, DeliveryError):
            raise
        raise DeliveryError('invalid delivery archive: '+type(exc).__name__) from exc
    if source_root is not None:
        root = Path(source_root).resolve()
        if set(delivery_paths(root)) != set(records):
            raise DeliveryError('archive inventory differs from source inventory')
        for name, record in records.items():
            if _digest((root/name).read_bytes()) != record['sha256']:
                raise DeliveryError('archive differs from current source: '+name)
    result = dict(file_count=len(records), total_bytes=sum(record['size'] for record in records.values()))
    LOG.info('[FIX:delivery] verification passed files=%d bytes=%d', result['file_count'], result['total_bytes'])
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
    build = actions.add_parser('build', help='build from the explicit safe source inventory')
    build.add_argument('--source-root', type=Path, default=ROOT)
    build.add_argument('--output', type=Path, required=True)
    verify = actions.add_parser('verify', help='verify CRC, inventory, SHA256 and optional source equality')
    verify.add_argument('archive', type=Path)
    verify.add_argument('--source-root', type=Path)
    args = parser.parse_args(argv)
    logging.basicConfig(level=getattr(logging, os.getenv('QWFV_LOG_LEVEL', 'INFO').upper(), logging.INFO),
                        format='%(levelname)s %(message)s')
    try:
        result = build_archive(args.source_root, args.output) if args.action == 'build' else verify_archive(args.archive, args.source_root)
    except (DeliveryError, OSError) as exc:
        LOG.error('[FIX:delivery] failed: %s', exc)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
