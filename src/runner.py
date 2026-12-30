import asyncio
import common
import buttons
import leds
import phy_interface
import sensors
import heating_logic
import cooling_logic
import auto_logic
import wlan
import mqtt
import heartbeat
import things
import oled_display
import version
import app_config
import control_safety

async def process_time_measure(timeout=20):
    print("[RUNNER]: start process_time_measure")
    timestamp = common.get_millis()
    bigest = 0
    while True:
        await asyncio.sleep(0)
        timepassed = common.millis_passed(timestamp)
        if timepassed >= timeout:
            if timepassed > bigest:
                bigest = timepassed
            print("[RUNNER]: timeout warning %d ms with bigest %d" % (timepassed, bigest))
        timestamp = common.get_millis()

def send_on_boot():
    print("[RUNNER]: send_on_boot")
    t = things.get_thing_from_path("version")
    t.data = version.VERSION
    t.dirty_out = True

def init():
    print("[RUNNER]: init")

    leds.init()
    if app_config.BUTTONS_ENABLED:
        buttons.init()
        buttons.action()
    phy_interface.init()
    sensors.init()
    heating_logic.init()
    cooling_logic.init()
    auto_logic.init()
    things.init()
    control_safety.disarm('Startup: explicit arming required')
    leds.force_advertise_states()
    if app_config.DISPLAY_ENABLED:
        oled_display.init()
    send_on_boot()

async def _watch(name, coroutine):
    await coroutine
    raise RuntimeError('Application task returned: ' + name)


async def control_main():
    init()
    tasks = []
    coroutines = [
        ('sensors', sensors.environment_sensors_action()),
        ('heating', heating_logic.loop()),
        ('cooling', cooling_logic.loop()),
        ('automatic', auto_logic.loop()),
        ('safety', control_safety.loop()),
        ('heartbeat', heartbeat.action()),
        ('commands', things.loop_async()),
    ]
    if app_config.BUTTONS_ENABLED:
        coroutines.append(('buttons', common.loop_async('BUTTONS', buttons.action)))
    try:
        for name, coroutine in coroutines:
            tasks.append(asyncio.create_task(_watch(name, coroutine)))
        await asyncio.gather(*tasks)
    finally:
        control_safety.disarm('Application task stopped')
        mqtt.register_on_message_received_callback(None)
        for task in tasks:
            task.cancel()


async def main():
    # Legacy root-level entry; update bundles use control_main() directly.
    wlan.init()
    mqtt.init()
    tasks = [control_main(), wlan.loop(), mqtt.loop_async()]
    import credentials
    if getattr(credentials, 'console_enabled', False):
        import remote_console
        tasks.append(remote_console.loop())
    await asyncio.gather(*tasks)

def run():
    asyncio.run(main())
