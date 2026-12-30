"""Build a flat Python application bundle for MQTT or optional HTTPS delivery."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import slot_wifi


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--base-url', help='Optional HTTPS location; omit for MQTT uploads')
    parser.add_argument('--version', required=True)
    parser.add_argument('--wifi-config', type=Path, help='Private JSON with new Wi-Fi settings; MQTT delivery only')
    args = parser.parse_args()
    if args.base_url and not args.base_url.startswith('https://'):
        parser.error('--base-url must use HTTPS')
    if args.wifi_config and args.base_url:
        parser.error('Wi-Fi settings require MQTT delivery; do not host credentials on HTTP servers')
    files = sorted(args.source.glob('*.py'))
    if not (args.source / 'application.py').is_file():
        parser.error('source must contain application.py with async main()')
    reserved = {'main.py', 'boot.py', 'credentials.py', 'mqtt.py', 'wlan.py',
                'remote_console.py', 'app_update.py', 'lib_mqtt_as.py', 'slot_wifi.py'}
    if any(p.name in reserved for p in files):
        parser.error('source contains stable runtime files or credentials')
    if not 1 <= len(files) <= 63 or sum(p.stat().st_size for p in files) + 1024 > 512 * 1024:
        parser.error('bundle exceeds file count or size limit')
    for path in files:
        if not path.stem.isascii() or not path.stem.isidentifier() or path.stat().st_size > 65536:
            parser.error('invalid filename or file larger than 64 KiB')
        compile(path.read_text(), str(path), 'exec')
    if args.wifi_config:
        try:
            slot_wifi.read_file(args.wifi_config)
        except (OSError, ValueError):
            parser.error('Unable to read valid Wi-Fi settings; contents omitted')
        if len(files) >= 64 or sum(p.stat().st_size for p in files) + args.wifi_config.stat().st_size > 512 * 1024:
            parser.error('bundle exceeds file count or size limit')
    args.destination.mkdir(parents=True, exist_ok=False)
    manifest = {'version': args.version, 'files': []}
    for path in files:
        content = path.read_bytes()
        shutil.copyfile(path, args.destination / path.name)
        item = {'path': path.name, 'size': len(content),
                'sha256': hashlib.sha256(content).hexdigest()}
        if args.base_url:
            item['url'] = args.base_url.rstrip('/') + '/' + path.name
        manifest['files'].append(item)
    if args.wifi_config:
        args.destination.chmod(0o700)
        target = args.destination / slot_wifi.FILENAME
        content = args.wifi_config.read_bytes()
        target.touch(mode=0o600)
        target.write_bytes(content)
        manifest['files'].append({'path': slot_wifi.FILENAME, 'size': len(content),
                                  'sha256': hashlib.sha256(content).hexdigest()})
    content = (json.dumps(manifest, indent=2) + '\n').encode()
    (args.destination / 'manifest.json').write_bytes(content)
    if args.base_url:
        print('Manifest URL:', args.base_url.rstrip('/') + '/manifest.json')
    else:
        print('MQTT bundle:', args.destination)
    print('Manifest SHA-256:', hashlib.sha256(content).hexdigest())


if __name__ == '__main__':
    main()
