"""Build the offline x64 Windows installer using reviewed local dependencies.

Run `payloads` to prepare the runtime and media resources. Run `build` after
building the frontend. Stage on the drive that should hold release intermediates.
The existing ZIP update format stays separate from the offline installer.
"""
import argparse
import base64
import csv
import hashlib
import io
import json
import os
from importlib import metadata
from pathlib import Path, PurePosixPath
import re
import subprocess
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

from package_release import package, release_version
from windows_signing import add_signing_options, from_options


APP = Path(__file__).resolve().parents[1]
BASE = 'tools/sceneflow-base/'
MEDIA = 'tools/ffmpeg/portable/sceneflow-windows/'
EMBED_FILES = """
    python.exe pythonw.exe python3.dll python313.dll python313.zip LICENSE.txt
    _asyncio.pyd _bz2.pyd _ctypes.pyd _decimal.pyd _elementtree.pyd _hashlib.pyd
    _lzma.pyd _multiprocessing.pyd _overlapped.pyd _queue.pyd _socket.pyd
    _sqlite3.pyd _ssl.pyd _uuid.pyd _wmi.pyd _zoneinfo.pyd pyexpat.pyd select.pyd
    unicodedata.pyd winsound.pyd sqlite3.dll libcrypto-3.dll libffi-8.dll
    libssl-3.dll vcruntime140.dll vcruntime140_1.dll
""".split()


def checksum(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def wheel_source(name, version, libraries):
    # Only inspect the requested distribution. The supplied site-packages may
    # belong to a complete AI environment with unrelated, operator-local data.
    folder = re.sub(r'[-_.]+', '_', name)
    for library in libraries:
        for distinfo in sorted(library.glob(f'{folder}-{version}.dist-info')):
            dist = metadata.PathDistribution(distinfo)
            if dist.version != version:
                continue
            tags = re.findall(r'^Tag: (.+)$', dist.read_text('WHEEL') or '', re.M)
            for tag in tags:
                python, abi, target = tag.strip().split('-')
                if target == 'any' and abi == 'none' and 'py3' in python.split('.'):
                    return library, dist, distinfo.name
                if target != 'win_amd64':
                    continue
                if python == 'cp313' and abi in {'cp313', 'abi3'}:
                    return library, dist, distinfo.name
                if abi == 'abi3' and re.fullmatch('cp3[0-9]+', python) and int(python[3:]) <= 13:
                    return library, dist, distinfo.name
    raise ValueError(f'Missing matching installed win_amd64 CPython 3.13 wheel for {name}=={version}')


def add_wheel(archive, library, dist, dist_name, owned):
    record_data = io.StringIO(newline='')
    writer = csv.writer(record_data, lineterminator='\n')
    for item in sorted(dist.files or [], key=str):
        sub = PurePosixPath(str(item).replace('\\', '/'))
        # Skip the source environment's launchers, caches and install metadata.
        if sub.is_absolute() or '..' in sub.parts or '__pycache__' in sub.parts or sub.suffix == '.pyc':
            continue
        if sub.parent.name == dist_name and sub.name in {'RECORD', 'direct_url.json', 'INSTALLER', 'REQUESTED'}:
            continue
        target = sub.as_posix()
        if not item.hash or item.hash.mode != 'sha256':
            raise ValueError(f'Wheel has no SHA-256 for {target}')
        src = (library / target).resolve(strict=True)
        if not src.is_relative_to(library.resolve()):
            raise ValueError(f'Wheel file points outside its library: {target}')
        raw = src.read_bytes()
        digest = base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).decode().rstrip('=')
        if digest != item.hash.value or len(raw) != item.size:
            raise ValueError(f'Installed file differs from the wheel manifest: {target}')
        if target in owned:
            if owned[target] != digest:
                raise ValueError(f'Wheel file conflict: {target}')
        else:
            archive.writestr(BASE + 'Lib/site-packages/' + target, raw)
            owned[target] = digest
        writer.writerow([target, 'sha256=' + digest, len(raw)])
    relative_record = dist_name + '/RECORD'
    writer.writerow([relative_record, '', ''])
    archive.writestr(BASE + 'Lib/site-packages/' + relative_record, record_data.getvalue())


def payloads(source, libraries, ffdir, stage, app):
    stage.mkdir(parents=True, exist_ok=True)
    pins = (app / 'backend/runtime-locks/windows-studio-cp313.txt').read_text(encoding='utf-8')
    versions = []
    with ZipFile(stage / 'runtime.partial', 'w', ZIP_DEFLATED, compresslevel=6) as archive:
        for name in EMBED_FILES:
            archive.write(source / name, BASE + name)
        # Embedded CPython ignores system Python/user site and PYTHONPATH.
        # Explicitly list the installed backend for launch.py and its workers.
        archive.writestr(BASE + 'python313._pth', 'python313.zip\n.\nLib/site-packages\n../../backend\n')
        owned = {}
        for line in pins.splitlines():
            if not line.strip() or line.startswith('#'):
                continue
            name, version = line.split('==')
            library, dist, dist_name = wheel_source(name, version, libraries)
            add_wheel(archive, library, dist, dist_name, owned)
            versions.append(line)
        archive.writestr(BASE + 'DEPENDENCIES.txt', '\n'.join(versions) + '\n')
    (stage / 'runtime.partial').replace(stage / 'runtime.zip')
    with ZipFile(stage / 'media.partial', 'w', ZIP_DEFLATED, compresslevel=6) as archive:
        for name in ('bin/ffmpeg.exe', 'bin/ffprobe.exe', 'LICENSE', 'README.txt'):
            archive.write(ffdir / name, MEDIA + name)
    (stage / 'media.partial').replace(stage / 'media.zip')
    print(f'Prepared portable CPython, {len(versions)} verified distributions and FFmpeg/FFprobe.', flush=True)


def compile_setup(compiler, app, output, stage, resources=()):
    args = [str(compiler), '/nologo', '/optimize+', '/target:winexe', '/platform:x64',
            '/out:' + str(output), '/win32icon:' + str(app / 'frontend/public/sceneflow.ico')]
    args.extend('/r:' + name + '.dll' for name in (
        'System.Drawing', 'System.Windows.Forms', 'System.IO.Compression',
        'System.IO.Compression.FileSystem', 'System.Web.Extensions'))
    args.extend('/resource:' + str(path) + ',' + name for path, name in resources)
    args.extend(str(app / 'scripts' / name) for name in (
        'SceneFlowSetup.cs', 'WindowsSetupPayload.cs', 'WindowsSetupForm.cs', 'WindowsSetupRepair.cs'))
    temp = stage / 'compiler-temp'
    temp.mkdir(exist_ok=True)
    version = release_version(app)
    title = 'SceneFlow Studio Installer' if resources else 'Open SceneFlow Studio'
    assembly_info = temp / 'ReleaseInfo.cs'
    assembly_info.write_text(
        f'using System.Reflection;\n[assembly: AssemblyTitle("{title}")]\n'
        f'[assembly: AssemblyProduct("SceneFlow AI Studio")]\n'
        f'[assembly: AssemblyVersion("{version}.0")]\n'
        f'[assembly: AssemblyFileVersion("{version}.0")]\n'
        f'[assembly: AssemblyInformationalVersion("{version}")]\n',
        encoding='utf-8')
    args.append(str(assembly_info))
    subprocess.run(args, cwd=stage, env={**os.environ, 'TEMP':str(temp), 'TMP':str(temp)}, check=True)


def build(app, stage, output, compiler, signer=None):
    stage.mkdir(parents=True, exist_ok=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    lock = (app / 'backend/runtime-locks/windows-studio-cp313.txt').read_text(encoding='utf-8')
    required_packages = [line.strip() for line in lock.splitlines() if line.strip() and not line.startswith('#')]
    with ZipFile(stage / 'runtime.zip') as runtime:
        bundled_packages = runtime.read(BASE + 'DEPENDENCIES.txt').decode('utf-8').splitlines()
        if bundled_packages != required_packages:
            raise ValueError('Rebuild the offline runtime to match this release’s dependency lock.')
        for name in ('python.exe', 'python313.dll', 'python313._pth', 'LICENSE.txt'):
            runtime.getinfo(BASE + name)
    with ZipFile(stage / 'media.zip') as media:
        for name in ('bin/ffmpeg.exe', 'bin/ffprobe.exe', 'LICENSE', 'README.txt'):
            media.getinfo(MEDIA + name)
    # Keep the previous release and its checksums usable if signing or verification fails.
    with tempfile.TemporaryDirectory(prefix='release-draft-', dir=stage) as workspace, \
            tempfile.TemporaryDirectory(prefix='sceneflow-build-', dir=output.parent) as directory:
        draft = Path(workspace)
        helper = draft / 'SceneFlowSetup.exe'
        compile_setup(compiler, app, helper, draft)
        if signer:
            signer.sign_and_verify(helper)
        rel = package(app, draft, helper=helper)
        app_zip = Path(rel['file'])
        resources = [(app_zip, 'SceneFlow.application.zip'), (stage / 'runtime.zip', 'SceneFlow.runtime.zip'),
                     (stage / 'media.zip', 'SceneFlow.media.zip')]
        summary = {name: checksum(path) for path, name in resources}
        manifest = draft / 'payloads.json'
        manifest.write_text(json.dumps(summary, indent=2), encoding='utf-8')
        from update_package import extract
        extract(app_zip, draft / 'verify-release')
        # Windows Explorer takes OriginalFilename from the compiler's output name.
        partial = Path(directory) / output.name
        compile_setup(compiler, app, partial, draft, resources + [(manifest, 'SceneFlow.payloads.json')])
        if signer:
            signer.sign_and_verify(partial)
        digest = checksum(partial)
        sidecar = partial.with_suffix('.exe.sha256')
        sidecar.write_text(digest + '  ' + output.name + '\n', encoding='ascii')
        result = {'file':str(output), 'bytes':partial.stat().st_size, 'sha256':digest,
                  'app_version':release_version(app), 'app_files':rel['files'], 'embedded_sha256':summary,
                  'authenticode':signer.method if signer else 'unsigned'}
        receipt = draft / 'installer-build.json'
        receipt.write_text(json.dumps(result,indent=2), encoding='utf-8')
        for staged in (helper, app_zip, app_zip.with_name(app_zip.name + '.sha256'), manifest):
            staged.replace(stage / staged.name)
        partial.replace(output)
        sidecar.replace(output.with_suffix('.exe.sha256'))
        receipt.replace(stage / receipt.name)
    print(json.dumps(result,indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app', type=Path, default=APP)
    sub = parser.add_subparsers(dest='command', required=True)
    sources = sub.add_parser('payloads', help='Build from x64 embedded CPython 3.13, installed wheels and FFmpeg')
    sources.add_argument('--python-embed', type=Path, required=True)
    sources.add_argument('--packages', action='append', type=Path, required=True)
    sources.add_argument('--ffmpeg-dir', type=Path, required=True)
    sources.add_argument('--stage', type=Path, required=True)
    release = sub.add_parser('build', help='Compile and package the finished application')
    release.add_argument('--stage', type=Path, required=True)
    release.add_argument('--output', type=Path, required=True)
    release.add_argument('--compiler', type=Path, default=Path(os.getenv('WINDIR','C:/Windows'))/'Microsoft.NET/Framework64/v4.0.30319/csc.exe')
    add_signing_options(release)
    args = parser.parse_args()
    if args.command == 'payloads':
        payloads(args.python_embed,args.packages,args.ffmpeg_dir,args.stage.resolve(),args.app.resolve())
    else:
        try:
            signer = from_options(args)
        except (ValueError, OSError) as error:
            parser.error(str(error))
        build(args.app.resolve(),args.stage.resolve(),args.output.resolve(),args.compiler,signer)
