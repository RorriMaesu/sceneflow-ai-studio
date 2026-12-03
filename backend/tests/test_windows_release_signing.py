"""A failed signature must never replace an earlier local or public release."""
import argparse
import hashlib
import json
from pathlib import Path
from subprocess import CalledProcessError
from zipfile import ZipFile

import pytest


@pytest.fixture
def release(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / 'scripts'))
    import windows_release
    return windows_release


def signing_options(release, *args):
    parser = argparse.ArgumentParser()
    release.add_signing_options(parser)
    return release.from_options(parser.parse_args(args))


def test_signing_requires_explicit_identity(release):
    assert signing_options(release) is None
    with pytest.raises(ValueError, match='Choose a publisher identity'):
        signing_options(release, '--sign')
    with pytest.raises(ValueError, match='40 hexadecimal'):
        signing_options(release, '--certificate-sha1', '0')


def test_sign_and_verify_arguments(release, tmp_path, monkeypatch):
    tool = tmp_path / 'signtool.exe'
    tool.touch()
    calls = []
    monkeypatch.setattr(release.subprocess, 'run', lambda cmd, check: calls.append(cmd) if check else pytest.fail())
    binary = tmp_path / 'SceneFlow Studio.exe'
    signer = signing_options(release, '--certificate-sha1', 'a' * 40, '--machine-certificate', '--signtool', str(tool))
    signer.sign_and_verify(binary)
    assert calls == [[tool, 'sign', '/fd', 'SHA256', '/tr', 'http://timestamp.digicert.com', '/td', 'SHA256',
                      '/s', 'My', '/sha1', 'A'*40, '/sm', str(binary)],
                     [tool, 'verify', '/pa', '/all', '/tw', str(binary)]]
    calls.clear()
    plugin = tmp_path / 'Azure.CodeSigning.Dlib.dll'
    plugin.touch()
    profile = tmp_path / 'metadata.json'
    profile.write_text(json.dumps({'Endpoint':'https://example.invalid', 'CodeSigningAccountName':'sample',
                                   'CertificateProfileName':'release'}), encoding='utf-8')
    signer = signing_options(release, '--artifact-metadata', str(profile), '--artifact-dlib', str(plugin),
                             '--signtool', str(tool))
    signer.sign_and_verify(binary)
    assert signer.method == 'artifact-signing'
    assert calls[0][-5:] == ['/dlib', str(plugin), '/dmdf', str(profile), str(binary)]
    assert calls[1] == [tool, 'verify', '/pa', '/all', '/tw', str(binary)]


@pytest.mark.parametrize('reject_at', [None, 'SceneFlowSetup.exe', 'SceneFlow-Setup.exe'])
def test_sign_before_packaging_and_preserve_existing_on_failure(release, tmp_path, monkeypatch, reject_at):
    app, stage = tmp_path / 'app', tmp_path / 'stage'
    stage.mkdir()
    inputs = {'START_STUDIO.bat':'', 'SETUP_STUDIO.bat':'', 'backend/run.py':'', 'backend/bootstrap-lock.txt':'',
              'backend/studio/config.py':"VERSION = '1.2.3'", 'backend/runtime-locks/windows-studio-cp313.txt':'',
              'frontend/dist/index.html':'', 'frontend/package.json':'{"version":"1.2.3"}',
              'frontend/package-lock.json':'{"version":"1.2.3","packages":{"":{"version":"1.2.3"}}}'}
    for name, content in inputs.items():
        p = app / name
        p.parent.mkdir(exist_ok=True, parents=True)
        p.write_text(content, encoding='utf-8')
    for name, prefix, members in [('runtime.zip', release.BASE, ['DEPENDENCIES.txt','python.exe','python313.dll','python313._pth','LICENSE.txt']),
                                  ('media.zip', release.MEDIA, ['bin/ffmpeg.exe','bin/ffprobe.exe','LICENSE','README.txt'])]:
        with ZipFile(stage / name, 'w') as out:
            for member in members:
                out.writestr(prefix + member, '')
    protected = [stage / 'SceneFlow-1.2.3-Windows.zip', stage / 'SceneFlowSetup.exe', stage / 'installer-build.json',
                 tmp_path / 'SceneFlow-Setup.exe', tmp_path / 'SceneFlow-Setup.exe.sha256']
    for path in protected:
        path.write_bytes(b'previous')
    def compile_fixture(compiler, app, output, stage, resources=()):
        output.write_bytes(b'fixture')
        if resources:
            z = dict((role, p) for p, role in resources)['SceneFlow.application.zip']
            with ZipFile(z) as archive:
                assert archive.read('SceneFlowSetup.exe') == b'fixture-after-sign'
    monkeypatch.setattr(release, 'compile_setup', compile_fixture)
    class TestSigner:
        method = 'test'
        def sign_and_verify(self, path):
            if path.name == reject_at:
                raise CalledProcessError(2, ['test-verifier'])
            path.write_bytes(path.read_bytes() + b'-after-sign')
    destination = tmp_path / 'SceneFlow-Setup.exe'
    if reject_at:
        with pytest.raises(CalledProcessError):
            release.build(app, stage, destination, None, TestSigner())
        assert all(path.read_bytes() == b'previous' for path in protected)
        return
    release.build(app, stage, destination, None, TestSigner())
    expected = hashlib.sha256(b'fixture-after-sign').hexdigest()
    assert destination.with_suffix('.exe.sha256').read_text().split()[0] == expected
    assert json.loads((stage / 'installer-build.json').read_text())['sha256'] == expected
    with ZipFile(stage / 'SceneFlow-1.2.3-Windows.zip') as archive:
        files = json.loads(archive.read('release-manifest.json'))['files']
        assert next(row['sha256'] for row in files if row['path'] == 'SceneFlowSetup.exe') == expected
