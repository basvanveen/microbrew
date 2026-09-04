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

class MicroBrewery:

    def __init__(self, name, debugmode):
        self.debugmode = debugmode
        self.bootstrap = True
        self.currentTemperature = -1 # default
        self.batteryPercentage = None
        self.xAxis = 0
        self.yAxis = 0
        self.zAxis = 0
        self.rssi = None
        self.psi = 0
        self.currentGravity = None
        self.externalTemperature = None
        print(f"[{unix_time()}] Instantiating MicroBrewery: {name}")
        with open('settings/profile.json', 'r') as f:
            self.controlProfile = json.load(f)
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

    def update_display(self):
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

    def update_temperature(self):
        if self.currentTemperature == -1:
             return "None received"
        if self.currentTemperature < self.controlProfile['targetTemperature'] - self.controlProfile['hysteresis']:
            self.controlProfile['thermalState'] = "HEATING"
            machine.Pin(self.controlProfile['coolingPin'], machine.Pin.OUT).value(1)
            machine.Pin(self.controlProfile['heatingPin'], machine.Pin.OUT).value(0)
        elif self.currentTemperature > self.controlProfile['targetTemperature'] + self.controlProfile['hysteresis']:
            self.controlProfile['thermalState'] = "COOLING"
            machine.Pin(self.controlProfile['heatingPin'], machine.Pin.OUT).value(1)
            machine.Pin(self.controlProfile['coolingPin'], machine.Pin.OUT).value(0)
        else:
            self.controlProfile['thermalState'] = "OFF"  # Keeps the system stable within range
            machine.Pin(self.controlProfile['heatingPin'], machine.Pin.OUT).value(1)
            machine.Pin(self.controlProfile['coolingPin'], machine.Pin.OUT).value(1)

        return self.controlProfile['thermalState']

    def poll_external_temperature(self):
        self.ds.convert_temp()
        # Possibly add sleep here but already happens outside loop
        self.externalTemperature = self.ds.read_temp(self.ds_sensor[0])
        return self.externalTemperature

    def update_pressure_reading(self):
        adc = machine.ADC(machine.Pin(self.controlProfile['pressurePin']))
        adc.atten(machine.ADC.ATTN_11DB)
        micro_volts = adc.read_uv()
        volts = micro_volts / 1000000
        self.psi = ((68 * volts) - 11.55) * 2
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
        _, _, _, rssi, adv_data = data # fetch data and received signal strength ignore the rest
        if "RAPT" in bytearray(adv_data):
            try:
                pilldata = unpack(">BfHfhhhH",bytearray(adv_data)[11:])
                if(self.controlProfile['temperatureUnit'] == "celsius"):
                    # Kelvin to Celsius
                    self.currentTemperature    = (pilldata[2] / 128) - 273.15
                else:
                    # Kelvin Fahrenheit
                    self.currentTemperature    = ((pilldata[2] / 128) - 273.15) * 9/5 +32
                self.batteryPercentage     = pilldata[7] / 256
                self.zAxis                 = pilldata[6] / 16
                self.yAxis                 = pilldata[5] / 16
                self.xAxis                 = pilldata[4] / 16
                self.currentGravity        = round(pilldata[3]/1000,5)
                self.rssi                  = rssi
            except ValueError as e:
                # Quick "fix", we sometimes get "buffer too small" we can ignore this
                print(f"[{unix_time()}] Error unpacking data: {e}")

    def getTime(self):
        return f"{(time.localtime()[3]+self.offset)%24:02d}:{time.localtime()[4]:02d}"
    
    def getMetrics(self):
          metrics = self.controlProfile.copy()
          metrics['currentTemperature']      = self.currentTemperature
          metrics['batteryPercentage']       = self.batteryPercentage
          metrics['externalTemperature']     = self.externalTemperature  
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
                self.controlProfile['temperatureSensor'] = value
        elif name   == 'pressurePin':
                self.controlProfile['pressurePin'] = int(value)
        elif name == 'maxTemperature':
                self.controlProfile['maxTemperature'] = float(value)
        elif name == 'minTemperature':
                self.controlProfile['minTemperature'] = float(value)
        else:
            return f"{{'message': '{name} unknown parameter'"
        
        # Persist changes to file
        self.save_control_profile()
        return self.controlProfile
