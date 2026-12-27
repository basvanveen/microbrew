# MicroBrew: simple ESP32/MicroPython powered brew logic

As a hobby I like to brew beer every now and then, to mash/cook i rely on my BrewMonk 
and to keep temperature i used to have an InkBird to on/off my cooling chambre(fridge).

I thought it would be fun to make my own one and integrate hydrometer/gravity metrics with it
since i recently bought a "rapt pill" to measure real time specific gravity. The Rapt Pill normally
only operates with the companies cloud infra/dashboard, so I was also curious if i could figure out
how to capture and store this data myself using micropython and an esp32 specifically.

I scraped together some left over parts/power-outlets/relays and soldered 🪛 together the necessary 
components on a prototyping board. I ended up creating a simple API driven controller, and thought
it would be useful for others to use as well. This is by no means a fully fledged solution, but it
might be a good starting point to start tinkering yourself or save you the rapt pill reverse engineering
headaches 😅.

Third Party libraries like [microdot](https://github.com/miguelgrinberg/microdot) not written by me but were very useful! ❤️

<p align="center">
  <img src="images/relais_with_display_pill_connected.jpg" width="350" title="relais and esp">
  <img src="images/outlet_and_pill.jpg" width="350" title="outletbox">

</p>
<p align="center">

## Capabilities

- Control heating
- Control cooling
- Read current gravity realtime from Rapt using BLE
- Read external temperature using a DS18B20/OneWire sensor
- Specify target temperature
- Simple hysteresis control
- Configuration through API
- Read Metrics through API (grafana/prometheus)
- Bluetooth metrics exposing (gravity,temperature,battery-level and rssi)
- Read keg pressure through an ADC pressure sensor
- Debug mode capability / run without actual sensor input

-- <s>TODO</s> DONE Q4 '25  -- 
- Integrate Oled status screen (SSD1306)
- Create more minimal/nicer enclosure/casing

<a href="stl/square-5mm-edges-with-outerside-and-holes-and-display-hole-indented-with-display-holes.stl">OLED INLAY DESIGN 3D/STL FILE HERE</a>

## Configuration

### WIFI

Change `wireless.json` inside the `settings` directory, and specify your AP SSID and PASSWORD like this;

```json
{
    "SSID": "SSID_GOES_HERE",
    "PASSWORD": "PASSWORD_GOES_HERE"
}
```

### HARDWARE\SENSOR specific

Change `profile.json` inside the `settings` directory, and specify the needed values ;

```json
{
    "temperatureMode": "target",   
    "temperatureUnit": "celsius",
    "temperatureSensor": "raptpill",
    "displayMode": "dashboard",
    "thermalState": "OFF",
    "maxTemperature": 24,
    "minTemperature": 3,
    "targetTemperature": 20,
    "temperatureOffset": 1.1,
    "coolingPin": 3,
    "sclPin": 7,
    "dsPin": 0,
    "sdaPin": 6,
    "heatingPin": 2,
    "pressurePin": 5,
    "buttons": {
        "up": 4,
        "down": 1
    },
    "hysteresis": 0.5
}
```

This is pretty statically tied into my hardware setup but I will explain the configuration KEYs :

```yaml
temperatureMode : can be either `manual` or `target`
temperatureUnit : can be either `celsius` or `fahrenheit`
temperatureSensor : sensor used to control heating/cooling: `raptpill` (default) or `external` (DS18B20 on `dsPin`, read in Celsius and converted when `temperatureUnit` is `fahrenheit`). If the selected sensor has no reading, heating and cooling are switched off. With `external` selected, `currentTemperature` (display, metrics) also shows the external sensor reading
thermalState : can be either `ON` or `OFF`, default heating state adhered when using `manual` Mode
targetTemperature: fermentation temperature float(), uses `temperatureUnit`
maxTemperature : maximum allowed target temperature when using the API or hardware buttons
minTemperature : minimum allowed target temperature when using the API or hardware buttons
temperatureOffset : calibration offset used for temperature readings where applicable
staleTemperatureMinutes : reboot the device when `currentTemperature` stays exactly the same for this many minutes (default 20, `0` disables). Catches a frozen sensor or Bluetooth stack; after the reboot heating/cooling stay off until a fresh reading arrives
coolingPin : specific PIN.OUT on controller-relay to power on chambre/fridge
heatingPin : specific PIN.OUT on controller-relay to power on heating inside chambre/fridge
sclPin : I2C SCL pin for the SSD1306 OLED display
sdaPin : I2C SDA pin for the SSD1306 OLED display
dsPin : OneWire pin for the external DS18B20 temperature sensor
pressurePin : specific ADC input pin used to read keg pressure, currently GPIO 5 in my setup
displayMode : `dashboard` for the icon-based layout, or `default` for the original display
buttons : GPIO pins for hardware buttons used to increase/decrease the target temperature
hysteresis : Allowed deviation during cooling/warming, to avoid continual state changes.
```

The external temperature sensor uses a DS18B20 connected through OneWire on `dsPin`. It is polled in the external thermal loop and exposed as `externalTemperature` in the metrics output.

The pressure sensor is read from `pressurePin` using the ADC and converted to PSI with the current calibration formula:

```python
psi = 95.95092 * volts - 11.58589
```

The `5V`-rated sensor is powered at `3.3V`, with a voltage divider (`10k ohm` from sensor output to ADC, `20k ohm` from ADC to ground) reducing its output to two-thirds. The formula uses ADC voltage after the divider and is calibrated against reference readings at `16` and `39 PSI`. Verify accuracy across the operating range and recalibrate if the supply or wiring changes.

Switch OLED layouts with `POST /control` using `{"displayMode":"dashboard"}` or `{"displayMode":"default"}`. The choice is saved and takes effect on the next display refresh, without rebooting. Existing profiles without this setting retain the original layout.

## API

Currently I exposed `4` api routes, one where you can do a `POST` call to set/change specific key-values under `/control`, two
mainly to retrieve metrics under `/metrics` and `/prometheus` that last one specifically if you want to use Prometheus to Scrape the metrics,
and `/logs` to inspect recent runtime logs.

### examples

POST `/control`
```bash
curl -H "Content-Type: application/json" -X POST -d '{ "targetTemperature":22,"hysteresis":0.5}' http://CONTROLLER_IP/control
```

GET `/logs`
```bash
curl http://CONTROLLER_IP/logs
```

GET `/metrics`
```bash
curl http://CONTROLLER_IP/metrics | jq
```
example output:
```bash
➜  ~ curl --silent http://192.168.10.123/metrics | jq
{
  "heatingPin": 2,
  "currentGravity": 1.23873,
  "yAxis": -239.625,
  "ReceivedSignalStrength": -59,
  "coolingPin": 3,
  "sclPin": 7,
  "dsPin": 0,
  "sdaPin": 6,
  "zAxis": 1024.5,
  "targetTemperature": 20,
  "maxTemperature": 24,
  "minTemperature": 3,
  "temperatureOffset": 1.1,
  "temperatureUnit": "celsius",
  "batteryPercentage": 77.69922,
  "currentTemperature": 18.06094,
  "externalTemperature": 19.2,
  "thermalState": "HEATING",
  "xAxis": 67.75,
  "temperatureSensor": "raptpill",
  "pressurePin": 5,
  "pressure": 30.0,
  "buttons": {
    "up": 4,
    "down": 1
  },
  "hysteresis": 0.5,
  "temperatureMode": "target"
}
```

## HARDWARE/IMPRESSION PICS 📸

<p align="center">
  <img src="images/outlet_inside.jpg" width="350" title="esp inside box with relays">
  <img src="images/outlet_finished.jpg" width="350" title="esp inside box with relays">
<p align="center">
  <img src="images/sketchup_oled_design.jpg" width="350" title="sketchup mini oled frame design">
  <img src="images/raptdebug.jpg" width="350" title="pill debug in water">
<p align="center">
  <img src="images/kegpressuresensor.jpg" width="350" title="keg pressure sensor setup">
  <img src="images/grafanadash.png" width="350" height="467" title="grafana dash">  
</p>
