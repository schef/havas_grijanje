"""Package the fermenter modules without stable runtime files or credentials."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

STABLE = {'main.py', 'boot.py', 'credentials.py', 'mqtt.py', 'wlan.py',
          'remote_console.py', 'app_update.py', 'lib_mqtt_as.py'}


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--version', required=True)
    parser.add_argument('--base-url', help='Optional HTTPS URL; MQTT needs no hosting')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='fermenter-build-') as temporary:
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
        subprocess.run(command, check=True)


if __name__ == '__main__':
    main()
