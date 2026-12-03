"""Publisher signing for the local launcher and Windows release installer."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess


def add_signing_options(parser):
    group = parser.add_argument_group('Windows publisher signing')
    group.add_argument('--sign', action='store_true', help='Require a timestamped, verified signature on both executables')
    identity = group.add_mutually_exclusive_group()
    identity.add_argument('--certificate-sha1', help='Thumbprint of the publisher certificate in the Windows Personal store')
    identity.add_argument('--artifact-metadata', type=Path, help='Signing metadata JSON for your Azure Public Trust profile')
    group.add_argument('--machine-certificate', action='store_true', help='Look for the specified certificate in LocalMachine')
    group.add_argument('--artifact-dlib', type=Path, help='Path to the x64 Azure.CodeSigning.Dlib.dll client')
    group.add_argument('--signtool', type=Path, help='Path to Windows SDK x64 SignTool.exe')
    group.add_argument('--timestamp-url', help='RFC 3161 timestamp service to use for this release')


def find_signtool(override=None):
    if override:
        return override.expanduser().resolve(strict=True)
    sdk = Path(os.environ.get('ProgramFiles(x86)', 'C:/Program Files (x86)')) / 'Windows Kits/10/bin'
    tools = [p for p in sdk.glob('*/x64/signtool.exe') if re.fullmatch(r'\d+(?:\.\d+)+', p.parents[1].name)]
    if tools:
        return max(tools, key=lambda p: tuple(map(int, p.parents[1].name.split('.'))))
    on_path = shutil.which('signtool.exe')
    if on_path:
        return Path(on_path).resolve()
    raise ValueError('Install Windows SDK Signing Tools or supply --signtool.')


def from_options(options):
    local = options.certificate_sha1
    cloud = options.artifact_metadata
    if not (local or cloud):
        if any((options.sign, options.machine_certificate, options.artifact_dlib, options.signtool, options.timestamp_url)):
            raise ValueError('Choose a publisher identity with --certificate-sha1 or --artifact-metadata and --artifact-dlib.')
        return None
    if local:
        if options.artifact_dlib:
            raise ValueError('--artifact-dlib requires --artifact-metadata.')
        thumbprint = ''.join(local.split()).upper()
        if not re.fullmatch('[0-9A-F]{40}', thumbprint):
            raise ValueError('Enter the 40 hexadecimal characters of the publisher certificate thumbprint.')
        identity = ['/s', 'My', '/sha1', thumbprint]
        if options.machine_certificate:
            identity.append('/sm')
        return PublisherSigner(find_signtool(options.signtool), identity,
                               options.timestamp_url or 'http://timestamp.digicert.com', 'windows-store')
    if options.machine_certificate or not options.artifact_dlib:
        raise ValueError('For Azure signing, supply --artifact-metadata and --artifact-dlib together.')
    metadata = cloud.resolve(strict=True)
    data = json.loads(metadata.read_text(encoding='utf-8-sig'))
    required = ('Endpoint', 'CodeSigningAccountName', 'CertificateProfileName')
    if not isinstance(data, dict) or not all(isinstance(data.get(k), str) and data[k].strip() for k in required):
        raise ValueError('Azure signing metadata needs Endpoint, CodeSigningAccountName and CertificateProfileName.')
    plugin = options.artifact_dlib.resolve(strict=True)
    return PublisherSigner(find_signtool(options.signtool), ['/dlib', str(plugin), '/dmdf', str(metadata)],
                           options.timestamp_url or 'http://timestamp.acs.microsoft.com', 'artifact-signing')


class PublisherSigner:
    def __init__(self, tool, identity, timestamp, method):
        self.tool = tool
        self.identity = identity
        self.timestamp = timestamp
        self.method = method

    def sign_and_verify(self, path):
        # SignTool exit code 2 means a warning, including timestamp failure.
        # Treat it as a failure before these bytes enter an installer or checksum.
        subprocess.run([self.tool, 'sign', '/fd', 'SHA256', '/tr', self.timestamp, '/td', 'SHA256',
                        *self.identity, str(path)], check=True)
        subprocess.run([self.tool, 'verify', '/pa', '/all', '/tw', str(path)], check=True)
