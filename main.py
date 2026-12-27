import sys
import time
import machine
from machine import WDT
# adding microdot path for simpler import
sys.path.insert(1, 'microdot/')
# import display libs
sys.path.insert(1, 'libs')
import asyncio
import network
import ujson as json
from microdot import Microdot
from controller import MicroBrewery
from logger import log_buffer
from timeutils import unix_time

debugmode = False

# Hardware watchdog (60 seconds). Only watchdogLoop feeds it, and only while
# every loop below has checked in recently. If the whole event loop blocks,
# nothing feeds it and the hardware resets the device.
wdt = WDT(timeout=60000)

# A loop that hasn't checked in for this long counts as stuck -> reset.
HEARTBEAT_TIMEOUT_MS = 30000
heartbeats = {}

def heartbeat(name):
    heartbeats[name] = time.ticks_ms()

print(f"[{unix_time()}] reset cause: {machine.reset_cause()} (WDT={machine.WDT_RESET})")

app = Microdot()
controller = MicroBrewery("microbrew", debugmode )

if not debugmode:
    wdt.feed()
    try:
        controller.show_splash()
    except OSError as e:
        print(f"[{unix_time()}] Startup display error: {e}")
    wdt.feed()

@app.route('/logs')
async def logs(request):
    return log_buffer.get_logs() or 'No logs yet.'

@app.route('/')
async def index(request):
    return 'Hello, Brewery! 🍺'

@app.get('/metrics')
async def index(request):
    return controller.getMetrics()

@app.get('/prometheus')
async def index(request):
    return controller.json_to_prometheus(controller.getMetrics())

@app.post('/control')
async def control(request):
    # logic to set parameters go here
    for item, value in request.json.items():
        print(f"[{unix_time()}] key:{item}, value:{value}")
        controller.setControlValue(item,value)
    return controller.getControlProfile()

async def sensorLoop():
    print(f"[{unix_time()}] entering sensorloop")
    while True:
        try:
            sensor = controller.getControlProfile()['temperatureSensor']
            print(f"[{unix_time()}] control sensor: {sensor}, temperature: {controller.get_control_temperature()}")
        except Exception as e:
            print(f"[{unix_time()}] Sensor loop error: {e}")
        heartbeat('sensor')
        await asyncio.sleep(5)

async def thermalLoop():
    print(f"[{unix_time()}] entering thermalLoop")
    while True:
        try:
            print(f"[{unix_time()}] Internal thermalState: {controller.update_temperature()}")
            heartbeat('thermal')
        except Exception as e:
            # No heartbeat: if control keeps failing, the device resets
            print(f"[{unix_time()}] Thermal loop error: {e}")
        await asyncio.sleep(5)

async def thermalExtLoop():
    print(f"[{unix_time()}] entering External thermalLoop")
    while True:
        temperature = controller.poll_external_temperature()
        print(f"[{unix_time()}] External thermal Temperature: {temperature}")
        # When the external sensor controls heating/cooling, a sensor that keeps
        # failing counts as stuck, so the device resets and re-initialises it.
        if temperature is not None or controller.getControlProfile()['temperatureSensor'] != 'external':
            heartbeat('external')
        await asyncio.sleep(5)

async def pressureLoop():
    print(f"[{unix_time()}] entering pressureLoop")
    while True:
        try:
            print(f"[{unix_time()}] Pressure: {controller.update_pressure_reading()}")
        except Exception as e:
            print(f"[{unix_time()}] Pressure loop error: {e}")
        heartbeat('pressure')
        await asyncio.sleep(5)

async def displayLoop():
    print(f"[{unix_time()}] entering displayLoop")
    while True:
        try:
          print(f"[{unix_time()}] displayState: {controller.update_display()}")
        except OSError:
          print(f"[{unix_time()}] displayState: disconnected sleeping 5 seconds ZzzZZ...")
        except Exception as e:
          print(f"[{unix_time()}] Display loop error: {e}")
        heartbeat('display')
        await asyncio.sleep(5)

async def buttonLoop():
    print(f"[{unix_time()}] entering buttonLoop")
    while True:
        try:
            if(controller.update_buttons()['up'] == True and
               (controller.controlProfile['targetTemperature'] < controller.controlProfile['maxTemperature']) ):
                controller.controlProfile['targetTemperature'] = round(
                controller.controlProfile['targetTemperature'] + 0.1, 1)
                print(f"[{unix_time()}] targetTemperature increased to: {controller.controlProfile['targetTemperature']}")
                controller.update_display()
                controller.save_control_profile()
            if(controller.update_buttons()['down'] == True and
               (controller.controlProfile['targetTemperature'] > controller.controlProfile['minTemperature'])):
                controller.controlProfile['targetTemperature'] = round(
                controller.controlProfile['targetTemperature'] - 0.1, 1)
                print(f"[{unix_time()}] targetTemperature decreased to: {controller.controlProfile['targetTemperature']}")
                controller.update_display()
                controller.save_control_profile()
        except Exception as e:
            print(f"[{unix_time()}] Button loop error: {e}")
        heartbeat('buttons')
        await asyncio.sleep(0.01)

async def staleTemperatureLoop():
    """Reboot when currentTemperature hasn't changed for staleTemperatureMinutes
    (0 disables). A frozen value usually means a dead sensor or Bluetooth stack;
    after a reboot no reading is used until the sensor reports a fresh one."""
    print(f"[{unix_time()}] entering staleTemperatureLoop")
    last_value = controller.currentTemperature
    last_change = time.ticks_ms()
    while True:
        value = controller.currentTemperature
        now = time.ticks_ms()
        if value != last_value:
            last_value = value
            last_change = now
        limit_ms = int(float(controller.controlProfile.get('staleTemperatureMinutes', 20)) * 60000)
        if limit_ms > 0 and time.ticks_diff(now, last_change) > limit_ms:
            print(f"[{unix_time()}] currentTemperature stuck at {value} for "
                  f"{time.ticks_diff(now, last_change) / 60000:.1f} min, rebooting")
            machine.Pin(controller.controlProfile['heatingPin'], machine.Pin.OUT).value(1)
            machine.Pin(controller.controlProfile['coolingPin'], machine.Pin.OUT).value(1)
            await asyncio.sleep(1)  # give the log a moment
            machine.reset()
        heartbeat('stale')
        await asyncio.sleep(10)

async def watchdogLoop():
    print(f"[{unix_time()}] entering watchdogLoop")
    while True:
        now = time.ticks_ms()
        stuck = [name for name, seen in heartbeats.items()
                 if time.ticks_diff(now, seen) > HEARTBEAT_TIMEOUT_MS]
        if stuck:
            print(f"[{unix_time()}] Watchdog: loops stuck {stuck}, resetting device")
            machine.Pin(controller.controlProfile['heatingPin'], machine.Pin.OUT).value(1)
            machine.Pin(controller.controlProfile['coolingPin'], machine.Pin.OUT).value(1)
            await asyncio.sleep(1)  # give the serial log a moment
            machine.reset()
        wdt.feed()
        await asyncio.sleep(5)

async def main():
    # Register every loop up front, so a loop that never starts is caught too
    names = ['sensor', 'thermal', 'external', 'pressure', 'buttons', 'stale']
    if not debugmode:
        names.append('display')
    for name in names:
        heartbeat(name)

    sensor     = asyncio.create_task(sensorLoop())
    thermal    = asyncio.create_task(thermalLoop())
    buttons    = asyncio.create_task(buttonLoop())
    thermalExt = asyncio.create_task(thermalExtLoop())
    pressure   = asyncio.create_task(pressureLoop())
    watchdog   = asyncio.create_task(watchdogLoop())
    stale      = asyncio.create_task(staleTemperatureLoop())

    if not debugmode:
        display = asyncio.create_task(displayLoop())
    server  = asyncio.create_task(app.run(port=80))

    # Keep the event loop alive; these tasks are long-running.
    while True:
        await asyncio.sleep(60)

asyncio.run(main())
