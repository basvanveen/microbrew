import ujson as json
import time
import machine
import bluetooth
from struct import unpack
import ssd1306
import font
from timeutils import unix_time

import onewire
import ds18x20

validTemperatureModes = ['target', 'manual']
validThermalStates = ["HEATING","COOLING","OFF"]
validtemperatureUnits = ['celsius','fahrenheit']
validStates     = ['on','off']
validTemperatureSensors = ['raptpill', 'external']

class MicroBrewery:

    def __init__(self, name, debugmode):
        self.debugmode = debugmode
        self.bootstrap = True
        self.currentTemperature = -1 # default
        self.batteryPercentage = None
        self.xAxis = 0
        self.yAxis = 0
        self.zAxis = 0
        self.tiltAngle = 0
        self.rssi = None
        self.psi = 0
        self.currentGravity = None
        self.externalTemperature = None
        self.raptTemperature = None   # Pill's own temperature (Celsius), independent of the active control sensor
        print(f"[{unix_time()}] Instantiating MicroBrewery: {name}")
        with open('settings/profile.json', 'r') as f:
            self.controlProfile = json.load(f)
            self.controlProfile.setdefault('displayMode', 'default')
            # Reboot when currentTemperature stays identical this long (0 = off)
            self.controlProfile.setdefault('staleTemperatureMinutes', 20)
            print(f"[{unix_time()}] {json.dumps(self.controlProfile)}")
        self.ble = bluetooth.BLE()
        print(f"[{unix_time()}] enabling bluetooth")
        print(f"[{unix_time()}] bluetooth active: {self.ble.active(True)}")
        self.doBluetoothScan()
        if not self.debugmode:
            self.displayWidth = 128
            self.displayHeight = 64
            self.display = ssd1306.SSD1306_I2C(self.displayWidth, self.displayHeight, machine.SoftI2C(scl=machine.Pin(self.controlProfile['sclPin']), sda=machine.Pin(self.controlProfile['sdaPin'])) )
            self.ds = ds18x20.DS18X20(onewire.OneWire(machine.Pin(self.controlProfile['dsPin'])))
            self.ds_sensor = self.ds.scan()
            print(f"[{unix_time()}] Found DS sensor: {self.ds_sensor[0]}")
        # Initialize control pins to avoid stuck thermal states on boot
        print(f"[{unix_time()}] Resetting control pins to safe state")
        machine.Pin(self.controlProfile['heatingPin'], machine.Pin.OUT).value(1)
        machine.Pin(self.controlProfile['coolingPin'], machine.Pin.OUT).value(1)

    def update_buttons(self):
        """ Update button states and return a dict with the current state of each button """
        button_states = {}
        for button_name, pin_number in self.controlProfile['buttons'].items():
            pin = machine.Pin(pin_number, machine.Pin.IN, machine.Pin.PULL_UP)
            button_states[button_name] = not pin.value()  # Assuming active low buttons
        return button_states

    def show_splash(self):
        d = self.display
        started = time.ticks_ms()
        while True:
            elapsed = min(5000, time.ticks_diff(time.ticks_ms(), started))
            frame = elapsed // 80
            d.fill(0)
            d.text('MICROBREW', 28, 5, 1)
            d.hline(8, 16, 112, 1)
            d.fill_rect(8, 7, 3, 3, 1)
            d.fill_rect(117, 7, 3, 3, 1)
            d.text('STARTING', 56, 31, 1)
            d.text('...', 76, 43, 1)
            d.rect(9, 28, 29, 28, 1)
            d.rect(37, 33, 9, 17, 1)
            d.rect(38, 36, 5, 11, 1)
            level = min(22, elapsed * 22 // 3500)
            surface = 54 - level
            if level:
                d.fill_rect(11, surface, 25, level, 1)
                for bubble in range(6):
                    bx = 14 + (bubble * 7) % 19
                    by = 53 - ((frame + bubble * 5) % max(1, level))
                    if by > surface + 1:
                        d.pixel(bx, by, 0)
                        if bubble % 2 == 0 and by < 53:
                            d.pixel(bx, by + 1, 0)
                for foam in range(5):
                    fx = 11 + foam * 5
                    fy = surface - 2 - ((frame // 3 + foam) % 2)
                    d.fill_rect(fx, fy, 5, 3, 1)
            for bubble in range(3):
                bx = 15 + bubble * 8
                by = 26 - (frame + bubble * 3) % 8
                d.pixel(bx, by, 1)
                d.pixel(bx + 1, by, 1)
            d.rect(8, 60, 112, 3, 1)
            d.hline(9, 61, elapsed * 110 // 5000, 1)
            d.show()
            if elapsed >= 5000:
                break
            # Include drawing and I2C transfer time in the five-second duration.
            time.sleep_ms(min(60, max(0, 5000 - time.ticks_diff(time.ticks_ms(), started))))

    def update_display(self):
        if self.controlProfile['displayMode'] == 'dashboard':
            return self.update_dashboard_display()
        self.display.fill(0)
        if self.controlProfile['thermalState'] != "COOLING":
          font.Font(self.display).text(f"{self.currentTemperature:.2f}C   {self.controlProfile['thermalState']}", 0, 0, 16)
        else:
          font.Font(self.display).text(f"{self.currentTemperature:.2f}   ", 0, 0, 16)
        if self.controlProfile['thermalState'] == "COOLING":
          font.Font(self.display).text(f"         {self.controlProfile['thermalState']}", 0, 16)

        self.display.text(f"GRAVITY: {self.currentGravity}", 0, 32)
        self.display.text(f"BATTERY: {self.batteryPercentage}", 0, 40)
        self.display.text(f"TARGET : {self.controlProfile['targetTemperature']}C", 0, 48)
        self.display.text(f"PRESSURE:{self.psi:.1f}psi",0, 56)
        self.display.show()
        return "updated"

    def update_dashboard_display(self):
        d = self.display
        profile = self.controlProfile
        unit = 'F' if profile['temperatureUnit'] == 'fahrenheit' else 'C'
        temperature = '--' if self.currentTemperature == -1 else '{:.2f}'.format(self.currentTemperature)
        target = '{:.1f}'.format(profile['targetTemperature'])
        gravity = '--' if self.currentGravity is None else '{:.3f}'.format(self.currentGravity)
        pressure = '{:.1f}psi'.format(self.psi)
        external = '--' if self.externalTemperature is None else '{:.1f}C'.format(self.externalTemperature)
        battery = '--' if self.batteryPercentage is None else '{:.0f}%'.format(self.batteryPercentage)
        state = profile['thermalState']

        d.fill(0)
        # Beer mug beside the primary temperature reading.
        d.rect(2, 5, 11, 13, 1)
        d.rect(12, 7, 5, 8, 1)
        d.fill_rect(4, 9, 7, 7, 1)
        d.vline(6, 11, 4, 0)
        d.vline(9, 10, 4, 0)
        d.fill_rect(2, 3, 11, 3, 1)
        d.fill_rect(4, 1, 3, 3, 1)
        d.fill_rect(9, 2, 3, 2, 1)
        headline = font.Font(d)
        try:
            headline.text(temperature + unit, 20, 0, 16)
            headline.text(state, 22, 48, 16)
        finally:
            headline.file16.close()

        d.text('TARGET', 76, 0, 1)
        d.text(target + unit, 76, 11, 1)
        d.hline(0, 21, 128, 1)
        d.text('SG ' + gravity, 0, 25, 1)
        d.text(pressure, 128 - len(pressure) * 8, 25, 1)
        d.text('EXT ' + external, 0, 36, 1)
        d.rect(82, 37, 11, 6, 1)
        d.vline(93, 39, 2, 1)
        if self.batteryPercentage is not None:
            charge = max(0, min(7, round(self.batteryPercentage * 7 / 100)))
            d.fill_rect(84, 39, charge, 2, 1)
        d.text(battery, 128 - len(battery) * 8, 36, 1)

        icon = ()
        if state == 'HEATING':
            icon = (
                '......#.....',
                '.....##.....',
                '....###.....',
                '....####....',
                '..#.#####...',
                '..#######...',
                '.#########..',
                '.####.####..',
                '####...####.',
                '###....####.',
                '###.....###.',
                '.###...###..',
                '..#######...',
                '...#####....',
            )
        elif state == 'COOLING':
            icon = (
                '......##......',
                '...#..##..#...',
                '...##.##.##...',
                '.#..######..#.',
                '.##..####..##.',
                '..##########..',
                '##############',
                '##############',
                '..##########..',
                '.##..####..##.',
                '.#..######..#.',
                '...##.##.##...',
                '...#..##..#...',
                '......##......',
            )
        else:
            d.rect(5, 52, 11, 9, 1)
            d.fill_rect(8, 51, 5, 4, 0)
            d.vline(10, 50, 7, 1)
        for y, row in enumerate(icon):
            for x, pixel in enumerate(row):
                if pixel == '#':
                    d.pixel(4 + x, 49 + y, 1)

        d.vline(82, 50, 12, 1)
        strength = '--' if self.rssi is None else str(self.rssi)
        d.text(strength, 128 - len(strength) * 8, 53, 1)
        bars = 0 if self.rssi is None else (3 if self.rssi >= -60 else 2 if self.rssi >= -75 else 1)
        for bar in range(3):
            height = 3 + bar * 3
            if bar < bars:
                d.fill_rect(86 + bar * 4, 62 - height, 2, height, 1)
            else:
                d.hline(86 + bar * 4, 61, 2, 1)
        # Invert the status strip for a prominent, high-contrast banner.
        for y in range(48, 64):
            for x in range(128):
                d.pixel(x, y, 1 - d.pixel(x, y))
        d.show()
        return "updated"

    def uses_external_sensor(self):
        return self.controlProfile.get('temperatureSensor') == 'external'

    def get_control_temperature(self):
        """Temperature used for heating/cooling. currentTemperature always holds the
        reading of the selected sensor (Pill or external). None = no reading yet."""
        if self.currentTemperature == -1:
            return None
        return self.currentTemperature

    def update_temperature(self):
        temperature = self.get_control_temperature()
        if temperature is None:
            # No reading from the selected sensor: make sure nothing keeps heating or cooling
            self.controlProfile['thermalState'] = "OFF"
            machine.Pin(self.controlProfile['heatingPin'], machine.Pin.OUT).value(1)
            machine.Pin(self.controlProfile['coolingPin'], machine.Pin.OUT).value(1)
            return "None received"
        if temperature < self.controlProfile['targetTemperature'] - self.controlProfile['hysteresis']:
            self.controlProfile['thermalState'] = "HEATING"
            machine.Pin(self.controlProfile['coolingPin'], machine.Pin.OUT).value(1)
            machine.Pin(self.controlProfile['heatingPin'], machine.Pin.OUT).value(0)
        elif temperature > self.controlProfile['targetTemperature'] + self.controlProfile['hysteresis']:
            self.controlProfile['thermalState'] = "COOLING"
            machine.Pin(self.controlProfile['heatingPin'], machine.Pin.OUT).value(1)
            machine.Pin(self.controlProfile['coolingPin'], machine.Pin.OUT).value(0)
        else:
            self.controlProfile['thermalState'] = "OFF"  # Keeps the system stable within range
            machine.Pin(self.controlProfile['heatingPin'], machine.Pin.OUT).value(1)
            machine.Pin(self.controlProfile['coolingPin'], machine.Pin.OUT).value(1)

        return self.controlProfile['thermalState']

    def poll_external_temperature(self):
        try:
            self.ds.convert_temp()
            # Possibly add sleep here but already happens outside loop
            self.externalTemperature = self.ds.read_temp(self.ds_sensor[0])
        except Exception as e:
            # CRC error or disconnected sensor: drop the reading so it isn't used for control
            print(f"[{unix_time()}] External sensor read error: {e}")
            self.externalTemperature = None
        if self.uses_external_sensor():
            if self.externalTemperature is None:
                self.currentTemperature = -1
            elif self.controlProfile['temperatureUnit'] == 'fahrenheit':
                # DS18B20 always reports Celsius
                self.currentTemperature = self.externalTemperature * 9/5 + 32
            else:
                self.currentTemperature = self.externalTemperature
        return self.externalTemperature

    def update_pressure_reading(self):
        adc = machine.ADC(machine.Pin(self.controlProfile['pressurePin']))
        adc.atten(machine.ADC.ATTN_11DB)
        micro_volts = adc.read_uv()
        volts = micro_volts / 1000000
        # Two-point calibration at 3.3 V with divider: old 16/48.6 PSI -> actual 16/39 PSI.
        self.psi = 95.95092 * volts - 11.58589
        return self.psi

    def doBluetoothScan(self):
          """ Point to handler and start
              bluetooth GAP scan loop
          """
          self.ble.irq(self.raptHandler)
          self.ble.gap_scan(0, 3000, 3000)

    def getControlProfile(self):
        return self.controlProfile

    def save_control_profile(self):
        """Persist the current control profile back to settings/profile.json"""
        try:
            with open('settings/profile.json', 'w') as f:
                json.dump(self.controlProfile, f)
            print(f"[{unix_time()}] Control profile saved successfully")
            return True
        except Exception as e:
            print(f"[{unix_time()}] Error saving control profile: {e}")
            return False

    def getTemperature(self):
        if self.debugmode and (self.currentTemperature == -1):
              return 123456 # running in debug just output a value 
        return self.currentTemperature
    
    def raptHandler(self, event, data):
        """ IRQ Handler fetching Bluetooth very simple
            approach where we check if advertised data
            contains RAPT string which is enough to unpack
            and parse the data. See rapt repo for more details:
            https://gitlab.com/rapt.io/public/-/wikis/Pill-Hydrometer-Bluetooth-Transmissions
        """
        _, _, _, rssi, adv_data = data # fetch data + RSSI, ignore the rest
        buf = bytes(adv_data)
        i = buf.find(b"RAPT")
        if i < 0:
            return
        # Advertisement payload begins at "PT"; payload[2] is the packet type/version.
        # The Pill broadcasts more than one layout. Since a firmware update it mainly sends
        # a NEW integer layout (type 0xB7); older firmware used a float layout (version
        # 0x01/0x02). Parsing the wrong layout caused the -270C / 0% / -bignumber readings.
        # Detect the type, parse accordingly, then sanity-check before using anything.
        payload = buf[i + 2:]
        if len(payload) < 18:
            return
        ptype = payload[2]

        gravity = temp_c = battery = tilt = None
        try:
            if ptype == 0xB7:
                # New layout (verified against live data + RAPT app):
                #   [10:12] gravity x10000, [12:14] tilt x100,
                #   [14:16] temperature(C) x100, [16:18] battery(%) x100
                gravity = unpack(">H", payload[10:12])[0] / 10000
                tilt    = unpack(">H", payload[12:14])[0] / 100
                temp_c  = unpack(">H", payload[14:16])[0] / 100
                battery = unpack(">H", payload[16:18])[0] / 100
            elif ptype in (0x01, 0x02):
                # Legacy float layout (as parsed before the update)
                pd = unpack(">BfHfhhhH", buf[11:11 + 19])
                temp_c  = (pd[2] / 128) - 273.15
                gravity = round(pd[3] / 1000, 5)
                battery = pd[7] / 256
                self.xAxis = pd[4] / 16
                self.yAxis = pd[5] / 16
                self.zAxis = pd[6] / 16
            else:
                return  # version/hardware beacon or unknown layout -> ignore
        except (ValueError, IndexError) as e:
            # short buffer or malformed packet: ignore this advertisement
            print(f"[{unix_time()}] Error unpacking data: {e}")
            return

        # Sanity guard: never let a mis-parse reach the display or fermentation control.
        if gravity is None or not (0.90 <= gravity <= 1.20):
            return
        if battery is None or not (0 <= battery <= 100):
            return
        if temp_c is None or not (-5 <= temp_c <= 60):
            return

        # Always expose the Pill's own temperature (Celsius), regardless of which sensor
        # is driving control. currentTemperature below reflects the active control sensor.
        self.raptTemperature = temp_c
        # With the external sensor selected, currentTemperature comes from the DS18B20
        if not self.uses_external_sensor():
            if self.controlProfile['temperatureUnit'] == "celsius":
                self.currentTemperature = temp_c
            else:
                self.currentTemperature = temp_c * 9 / 5 + 32
        self.currentGravity    = round(gravity, 5)
        self.batteryPercentage = battery
        if tilt is not None:
            self.tiltAngle = tilt
        self.rssi = rssi

    def getTime(self):
        return f"{(time.localtime()[3]+self.offset)%24:02d}:{time.localtime()[4]:02d}"
    
    def getMetrics(self):
          metrics = self.controlProfile.copy()
          metrics['currentTemperature']      = self.currentTemperature
          metrics['batteryPercentage']       = self.batteryPercentage
          metrics['externalTemperature']     = self.externalTemperature
          metrics['raptTemperature']         = self.raptTemperature
          metrics['xAxis']      = self.xAxis
          metrics['yAxis']      = self.yAxis
          metrics['zAxis']      = self.zAxis
          metrics['currentGravity']      = self.currentGravity
          metrics['ReceivedSignalStrength']      = self.rssi
          metrics['pressure']      = self.psi
          
          return metrics

    def json_to_prometheus(self, metrics):
        prometheus_output = []
    
        def camel_to_snake(name):
            result = []
            for char in name:
                if char.isupper():
                    result.append('_')
                    result.append(char.lower())
                else:
                    result.append(char)
            return ''.join(result).lstrip('_')
    
        # Mapping string values to numerical representations
        state_mapping = {
            "OFF": 0,
            "HEATING": 1,
            "COOLING": 2
        }
    
        for key, value in metrics.items():
            prometheus_key = camel_to_snake(key)
    
            if key == "thermalState" and value in state_mapping:
                prometheus_output.append(f"{prometheus_key} {state_mapping[value]}")  # Convert string to mapped number
            else:
                prometheus_output.append(f"{prometheus_key} {value}")
    
        return "\n".join(prometheus_output)

    def setControlValue(self,name, value):
        """ set parameters for controller I/O
            lots of if statements due to lack of 
            schema validation or using enum or even
            case switch in micropython atm...
        """
        print(f"[{unix_time()}] name: {name} value: {value}")
        if   name   == 'temperatureMode':
                if value in validTemperatureModes:
                    self.controlProfile['temperatureMode'] = value
        elif name   == 'coolingPin':
                self.controlProfile['coolingPin'] = int(value)
        elif name   == 'heatingPin':
                self.controlProfile['heatingPin'] = int(value)
        elif name   == 'temperatureUnit':
                if value in validtemperatureUnits:
                    self.controlProfile['temperatureUnit'] = value
        elif name   == 'displayMode':
                if value not in ('default', 'dashboard'):
                    return self.controlProfile
                self.controlProfile['displayMode'] = value
        elif name   == 'hysteresis':
                self.controlProfile['hysteresis'] = float(value)
        elif name   == 'targetTemperature':
                target_temp = float(value)
                # Ensure target temperature stays within min/max bounds
                if target_temp > self.controlProfile['maxTemperature']:
                    target_temp = self.controlProfile['maxTemperature']
                elif target_temp < self.controlProfile['minTemperature']:
                    target_temp = self.controlProfile['minTemperature']
                self.controlProfile['targetTemperature'] = target_temp
        elif name   == 'temperatureSensor':
                if value not in validTemperatureSensors:
                    return self.controlProfile
                if value != self.controlProfile.get('temperatureSensor'):
                    # Drop the old sensor's reading; the new one fills it in on its next update
                    self.currentTemperature = -1
                self.controlProfile['temperatureSensor'] = value
        elif name   == 'pressurePin':
                self.controlProfile['pressurePin'] = int(value)
        elif name == 'maxTemperature':
                self.controlProfile['maxTemperature'] = float(value)
        elif name == 'minTemperature':
                self.controlProfile['minTemperature'] = float(value)
        elif name == 'staleTemperatureMinutes':
                self.controlProfile['staleTemperatureMinutes'] = max(0.0, float(value))
        else:
            return f"{{'message': '{name} unknown parameter'"
        
        # Persist changes to file
        self.save_control_profile()
        return self.controlProfile
