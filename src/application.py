"""Updateable heating-pump application, sharing the stable networking runtime."""
import runner
import heating_logic
from version import VERSION as version


def prepare_update():
    heating_logic.stop('Update or reboot requested')


def shutdown():
    heating_logic.stop('Application stopped')


async def main():
    await runner.control_main()
