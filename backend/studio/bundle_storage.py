"""Space planning and verified transfers shared by project and production backups."""
import hashlib
import json
import shutil
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from . import media, storage
from .store import encode

MAX_BUNDLE_BYTES = 10 * 1024**3
MAX_MEMBERS = 15_000
MAX_MANIFEST_BYTES = 50 * 1024**2
SUFFIXES = {'.png', '.jpg', '.jpeg', '.webp', '.mp4', '.webm', '.mkv', '.mov', '.wav', '.mp3', '.flac', '.ogg', '.m4a'}


def check_limits(count, unpacked_bytes, archive_bytes, manifest_bytes):
    if count > MAX_MEMBERS or max(unpacked_bytes, archive_bytes) > MAX_BUNDLE_BYTES:
        raise ValueError('A backup supports up to 10 GiB and 15,000 files. Split this production into smaller backups.')
    if manifest_bytes > MAX_MANIFEST_BYTES:
        raise ValueError('The project index exceeds the supported 50 MiB backup limit.')


def check_archive_limits(path, archive):
    entries = archive.infolist()
    size = archive.getinfo('manifest.json').file_size if 'manifest.json' in archive.NameToInfo else 0
    check_limits(len(entries), sum(entry.file_size for entry in entries), Path(path).stat().st_size, size)


def check_space(folder, num_bytes):
    try:
        storage.require_space(folder, num_bytes)
    except ValueError as exc:
        raise ValueError(f'{folder} needs room for {num_bytes / 1024**2:,.1f} MiB plus the configured free-space reserve. '
                         'Choose a folder on another drive in Setup or free space and try again.') from exc


def write_archive(temporary, manifest, project_manifests):
    files = {}
    for project in project_manifests:
        for asset in project['tables']['assets']:
            source = media.asset_path(asset['id'])
            name = 'media/' + asset['id'] + source.suffix
            asset['bundle_path'] = name
            if name in files and files[name][1] != asset['sha256']:
                raise ValueError('Two records disagree about the contents of a shared asset.')
            files[name] = source, asset['sha256'], source.stat().st_size
    index = json.dumps(manifest, ensure_ascii=False).encode('utf-8')
    unpacked = len(index) + sum(size for _, _, size in files.values())
    # ZIP_STORED members have a local and central directory header, even for empty media.
    names = [*files, 'manifest.json']
    minimum_size = unpacked + 22 + sum(76 + 2 * len(name.encode('utf-8')) for name in names)
    check_limits(len(names), unpacked, minimum_size, len(index))
    check_space(temporary.parent, minimum_size + 64 * len(names) + 128)
    with zipfile.ZipFile(temporary, 'x', zipfile.ZIP_STORED, allowZip64=True) as archive:
        for name, (source, expected_digest, expected_size) in files.items():
            header = zipfile.ZipInfo.from_file(source, name)
            sha = hashlib.sha256()
            written = 0
            with source.open('rb') as src, archive.open(header, 'w') as dst:
                while block := src.read(1024 * 1024):
                    written += len(block)
                    if written > expected_size:
                        raise ValueError('A project asset changed size during backup. Try again after saving it.')
                    sha.update(block)
                    dst.write(block)
            if written != expected_size or sha.hexdigest() != expected_digest:
                raise ValueError('A project asset changed on disk. Repair it before backing up.')
        archive.writestr('manifest.json', index)
    with zipfile.ZipFile(temporary) as archive:
        check_archive_limits(temporary, archive)


@dataclass(frozen=True)
class RestoreFile:
    reference: str
    path: Path


def plan_media(archive, projects, *, preview=False, expected_volumes=None):
    """Group all sequence writes by physical volume before extracting the first asset."""
    plan = {}
    required = defaultdict(int)
    folders = {}
    destinations = defaultdict(set)
    # The uploaded archive already occupies its cache drive. Only the database index
    # and extracted media require additional space at this stage.
    database_folder = media.ROOT / 'database'
    database_parent = database_folder if database_folder.is_dir() else media.ROOT
    database_volume = storage.identity(database_parent)
    required[database_volume] = archive.getinfo('manifest.json').file_size
    folders[database_volume] = database_parent
    destinations[database_volume].add(str(database_folder))
    media_volumes = set()
    for assets, mapping, project_id in projects:
        for asset in assets:
            name = asset.get('bundle_path', '')
            suffix = Path(name).suffix.lower()
            if not name.startswith('media/') or name.count('/') != 1 or name not in archive.NameToInfo or suffix not in SUFFIXES:
                raise ValueError('Unsupported or missing bundled media.')
            if asset['kind'] not in {'image', 'video', 'audio', 'export'}:
                raise ValueError('Unsupported bundled asset type.')
            identifier = mapping[asset['id']]
            scene = asset.get('scene_id')
            if scene and scene not in mapping:
                raise ValueError('Invalid media ownership in bundle.')
            location = storage.media_location(project_id, mapping.get(scene), asset['kind'], identifier, suffix,
                                              json.loads(asset['metadata']), create=False)
            if location:
                reference, path = location
            else:
                reference = (Path('projects') / project_id / 'restored' / (identifier + suffix)).as_posix()
                path = media.managed_path(reference)
            folder = next(parent for parent in path.parents if parent.is_dir())
            volume = storage.identity(folder)
            required[volume] += archive.getinfo(name).file_size
            folders.setdefault(volume, folder)
            destinations[volume].add(str(path.parents[2]))
            media_volumes.add(volume)
            plan[project_id, asset['id']] = RestoreFile(reference, path)
    volumes = []
    for volume, size in required.items():
        paths = sorted(destinations[volume])
        free = shutil.disk_usage(folders[volume]).free
        reserve = int(storage.settings['disk_reserve_gb'] * 1024**3) if volume in media_volumes else 0
        enough = free >= size + reserve
        volumes.append({'volume': volume, 'folder': paths[0], 'folders': paths, 'required_bytes': size,
                        'free_bytes': free, 'reserve_bytes': reserve, 'available': True, 'enough_space': enough})
        if not preview and not enough:
            raise ValueError(f'{paths[0]} needs {size / 1024**2:,.1f} MiB plus its free-space reserve. '
                             'Free space or choose another drive in Setup, then review the backup again.')
    if expected_volumes is not None:
        def layout(rows):
            return sorted((row['volume'], sorted(row['folders']), row['required_bytes']) for row in rows)
        if layout(expected_volumes) != layout(volumes):
            raise ValueError('The destination folders changed. Review the backup again before restoring it.')
    return volumes if preview else plan


def restore_media(archive, asset, planned, created_files):
    path = media.managed_path(planned.reference)
    if path != planned.path:
        raise ValueError('A media drive changed while this backup was opening. Reconnect it and try again.')
    path.parent.mkdir(parents=True, exist_ok=True)
    with archive.open(asset['bundle_path']) as src, path.open('xb') as dst:
        if planned.reference.startswith('@'):
            created_files.append(planned)
        shutil.copyfileobj(src, dst, 1024 * 1024)
    with path.open('rb') as f:
        if hashlib.file_digest(f, 'sha256').hexdigest() != asset['sha256']:
            raise ValueError('A bundled media hash failed validation.')
    measured = media.verify(path, asset['kind'])
    asset.update(path=planned.reference, metadata=encode({**json.loads(asset['metadata']), **measured}))
    asset.pop('bundle_path')


def discard_routed_files(created_files):
    for planned in reversed(created_files):
        try:
            if storage.resolve_media(planned.reference) == planned.path:
                planned.path.unlink(missing_ok=True)
        except (OSError, ValueError):
            # A detached volume cannot be cleaned without risking a different drive.
            continue
