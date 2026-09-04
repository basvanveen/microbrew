import sys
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

# Initialize the hardware watchdog timer (60 seconds timeout)
wdt = WDT(timeout=60000)

app = Microdot()
controller = MicroBrewery("microbrew", debugmode )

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
        if controller.getControlProfile()['temperatureSensor'] == 'raptpill':
            print(f"[{unix_time()}] currentTemperature: {controller.getTemperature()}")
            wdt.feed()
            await asyncio.sleep(5)
        else:
            print(f"[{unix_time()}] pill not set")
            await asyncio.sleep(5)

async def thermalLoop():
    print(f"[{unix_time()}] entering thermalLoop")
    while True:
        print(f"[{unix_time()}] Internal thermalState: {controller.update_temperature()}")
        wdt.feed()
        await asyncio.sleep(5)

async def thermalExtLoop():
    print(f"[{unix_time()}] entering External thermalLoop")
    while True:
        print(f"[{unix_time()}] External thermal Temperature: {controller.poll_external_temperature()}")
        await asyncio.sleep(5)

async def pressureLoop():
    print(f"[{unix_time()}] entering pressureLoop")
    while True:
        try:
            print(f"[{unix_time()}] Pressure: {controller.update_pressure_reading()}")
            wdt.feed()
        except Exception as e:
            print(f"[{unix_time()}] Pressure loop error: {e}")
        await asyncio.sleep(5)

async def displayLoop():
    print(f"[{unix_time()}] entering displayLoop")
    while True:
        try:
          print(f"[{unix_time()}] displayState: {controller.update_display()}")
        except OSError:
          print(f"[{unix_time()}] displayState: disconnected sleeping 5 seconds ZzzZZ...")
          asyncio.sleep(5)
     
        await asyncio.sleep(5)

async def buttonLoop():
    print(f"[{unix_time()}] entering buttonLoop")
    while True:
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
        await asyncio.sleep(0.01)

async def main():
    sensor     = asyncio.create_task(sensorLoop())
    thermal    = asyncio.create_task(thermalLoop())
    buttons    = asyncio.create_task(buttonLoop())
    thermalExt = asyncio.create_task(thermalExtLoop())
    pressure   = asyncio.create_task(pressureLoop())

    if not debugmode:
        display = asyncio.create_task(displayLoop())
    server  = asyncio.create_task(app.run(port=80))

    # Keep the event loop alive; these tasks are long-running.
    while True:
        await asyncio.sleep(60)

asyncio.run(main())
