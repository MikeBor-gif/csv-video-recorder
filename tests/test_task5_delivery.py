"""Release contents must reproduce source fixes without local runtime files."""
import zipfile
import stat

import pytest

from scripts import package_task5 as delivery


@pytest.fixture
def source(tmp_path):
    root = tmp_path/'source'
    for name in delivery.REQUIRED_FILES:
        path = root/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('fixture '+name+'\n', encoding='utf-8')
    return root


def test_delivery_rejects_stale_source_and_builds_identical_bytes(source, tmp_path):
    first, second = tmp_path/'first.zip', tmp_path/'second.zip'
    delivery.build_archive(source, first)
    delivery.build_archive(source, second)
    assert first.read_bytes() == second.read_bytes()
    assert delivery.verify_archive(first, source_root=source)['file_count'] > 0
    (source/'address_entry.py').write_text('the corrected control resolver\n', encoding='utf-8')
    with pytest.raises(delivery.DeliveryError, match='source'):
        delivery.verify_archive(first, source_root=source)
    delivery.build_archive(source, first)
    delivery.verify_archive(first, source_root=source)


def test_delivery_includes_required_fixture_and_rejects_missing_fixture(source, tmp_path):
    fixture = 'tests/fixtures/impressum/legal.html'
    archive = tmp_path/'release.zip'
    delivery.build_archive(source, archive)
    with zipfile.ZipFile(archive) as zipped:
        assert zipped.read(fixture) == (source/fixture).read_bytes()
    (source/fixture).unlink()
    with pytest.raises(delivery.DeliveryError, match='missing'):
        delivery.build_archive(source, archive)


def test_delivery_excludes_runtime_and_secrets_and_includes_new_tests(source, tmp_path):
    excluded = ['.env', 'address_results_private.json', 'address_agent_private.log',
                'qwfv_profiles/default/Cookies', '.venv-task5/secrets.py',
                '.ai-factory/FIX_PLAN.md', 'output/old.zip', 'AGENTS.md']
    for name in excluded:
        path = source/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('private runtime data', encoding='utf-8')
    extra = source/'tests/test_new_regression.py'
    extra.write_text('def test_regression(): pass\n', encoding='utf-8')
    archive = tmp_path/'release.zip'
    delivery.build_archive(source, archive)
    with zipfile.ZipFile(archive) as zipped:
        assert 'tests/test_new_regression.py' in zipped.namelist()
        assert not set(excluded).intersection(zipped.namelist())
    delivery.verify_archive(archive, source_root=source)


@pytest.mark.parametrize('name', ['../outside.txt', '/absolute.txt', 'C:/outside.txt',
                                 'tests\\outside.py', 'tests/../outside.py'])
def test_delivery_rejects_unsafe_member_names(source, tmp_path, name):
    archive = tmp_path/'release.zip'
    delivery.build_archive(source, archive)
    with zipfile.ZipFile(archive, 'a') as zipped:
        info = zipfile.ZipInfo()
        # ZipInfo's constructor rewrites Windows separators on Windows. Preserve
        # the deliberately hostile raw member spelling in this fixture.
        info.filename = name
        info.orig_filename = name
        zipped.writestr(info, b'unsafe')
    with pytest.raises(delivery.DeliveryError, match='unsafe'):
        delivery.verify_archive(archive)


def test_delivery_rejects_duplicate_and_unmanifested_members(source, tmp_path):
    archive = tmp_path/'release.zip'
    delivery.build_archive(source, archive)
    with zipfile.ZipFile(archive, 'a') as zipped:
        with pytest.warns(UserWarning, match='Duplicate'):
            zipped.writestr('address_entry.py', b'old code')
    with pytest.raises(delivery.DeliveryError, match='duplicate'):
        delivery.verify_archive(archive)
    delivery.build_archive(source, archive)
    with zipfile.ZipFile(archive, 'a') as zipped:
        zipped.writestr('extra.txt', b'extra')
    with pytest.raises(delivery.DeliveryError, match='inventory'):
        delivery.verify_archive(archive)


def test_delivery_detects_changed_archive_content(source, tmp_path):
    archive, changed = tmp_path/'release.zip', tmp_path/'changed.zip'
    delivery.build_archive(source, archive)
    with zipfile.ZipFile(archive) as original, zipfile.ZipFile(changed, 'w') as altered:
        for name in original.namelist():
            altered.writestr(name, b'old code' if name == 'address_entry.py' else original.read(name))
    with pytest.raises(delivery.DeliveryError, match='hash|size'):
        delivery.verify_archive(changed)


def test_delivery_rejects_source_symlink_outside_inventory(source, tmp_path, monkeypatch):
    link = source/'tests/test_link.py'
    link.write_text('private', encoding='utf-8')
    original = delivery.Path.is_symlink
    # Exercise the release boundary without requiring Windows symlink privilege.
    monkeypatch.setattr(delivery.Path, 'is_symlink', lambda path: path == link or original(path))
    with pytest.raises(delivery.DeliveryError, match='symlink|outside'):
        delivery.build_archive(source, tmp_path/'release.zip')


def test_delivery_does_not_package_a_known_real_api_key(source, tmp_path, monkeypatch):
    key = 'fixture-key-that-must-remain-private'
    monkeypatch.setenv('DEEPSEEK_API_KEY', key)
    (source/'README.md').write_text('accidentally pasted '+key, encoding='utf-8')
    with pytest.raises(delivery.DeliveryError, match='API key') as failure:
        delivery.build_archive(source, tmp_path/'release.zip')
    assert key not in str(failure.value)


def test_delivery_source_inventory_addition_cannot_be_silently_omitted(source, tmp_path):
    archive = tmp_path/'release.zip'
    delivery.build_archive(source, archive)
    (source/'tests/test_added_later.py').write_text('new regression', encoding='utf-8')
    with pytest.raises(delivery.DeliveryError, match='inventory'):
        delivery.verify_archive(archive, source_root=source)


def test_delivery_rejects_archive_symlinks(source, tmp_path):
    archive = tmp_path/'release.zip'
    delivery.build_archive(source, archive)
    with zipfile.ZipFile(archive, 'a') as zipped:
        info = zipfile.ZipInfo('tests/test_link.py')
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zipped.writestr(info, b'../../private.py')
    with pytest.raises(delivery.DeliveryError, match='unsafe'):
        delivery.verify_archive(archive)
