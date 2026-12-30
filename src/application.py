"""Updateable fermenter application, sharing the stable networking runtime."""
import runner
import control_safety
from version import VERSION as version


def prepare_update():
    control_safety.disarm('Update or reboot requested')


def shutdown():
    control_safety.disarm('Application stopped')


async def main():
    await runner.control_main()
