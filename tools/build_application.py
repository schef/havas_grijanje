"""Package application modules without stable runtime files or credentials."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

STABLE = {'main.py', 'boot.py', 'credentials.py', 'mqtt.py', 'wlan.py',
          'remote_console.py', 'app_update.py', 'lib_mqtt_as.py', 'slot_wifi.py'}


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--version', required=True)
    parser.add_argument('--base-url', help='Optional HTTPS URL; MQTT needs no hosting')
    parser.add_argument('--wifi-config', type=Path, help='Private JSON with new ssid/password; omit to inherit on device')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='application-build-') as temporary:
        source = Path(temporary)
        for path in (root / 'src').glob('*.py'):
            if path.name not in STABLE:
                shutil.copyfile(path, source / path.name)
        version_file = source / 'version.py'
        lines = version_file.read_text().splitlines()
        lines[0] = 'VERSION = ' + repr(args.version)
        version_file.write_text('\n'.join(lines) + '\n')
        command = [sys.executable, str(root / 'tools/prepare_update.py'), str(source),
                   str(args.destination), '--version', args.version]
        if args.base_url:
            command.extend(['--base-url', args.base_url])
        if args.wifi_config:
            command.extend(['--wifi-config', str(args.wifi_config.resolve())])
        subprocess.run(command, check=True)


if __name__ == '__main__':
    main()
