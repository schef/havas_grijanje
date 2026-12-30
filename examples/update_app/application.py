"""Harmless OTA example: no hardware outputs are initialized."""
import asyncio

version = 'demo-1'
ticks = 0


async def main():
    global ticks
    while True:
        ticks += 1
        await asyncio.sleep(1)
