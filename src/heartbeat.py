import asyncio
import things


def indicator_code():
    import wlan
    import mqtt
    import sensors
    import heating_logic
    if wlan.wlan is None or not wlan.check_link():
        return 2
    if not mqtt.is_connected():
        return 3
    if any(sensors.get_temperature(name) is None for name in ('input', 'output')):
        return 4
    if not heating_logic.logic_enabled:
        return 5
    return 1


async def indicator_cycle(led, count):
    try:
        for _ in range(count):
            led.output.value(1)
            led.state = 1
            await asyncio.sleep_ms(100)
            led.output.value(0)
            led.state = 0
            await asyncio.sleep_ms(400)
        await asyncio.sleep_ms(5000 - count * 500)
    finally:
        led.output.value(0)
        led.state = 0


async def indicator():
    import leds
    import common_pins
    led = leds.get_led_by_name(common_pins.ONBOARD_LED.name)
    while True:
        # Snapshot one code for each complete cycle. Avoid MQTT per-blink traffic.
        await indicator_cycle(led, indicator_code())

async def action():
    t = things.get_thing_from_path("heartbeat")
    counter = 0
    while True:
        t.data = counter
        t.dirty_out = True
        counter += 1
        await asyncio.sleep_ms(60000)
