try:
    from typing import override
except ImportError:
    def override(func):
        return func
    
from adafruit_ble import BLERadio
from adafruit_ble.advertising.standard import Advertisement
from hardware.base import HardwarePlatform


class ESP32SX1262Hardware(HardwarePlatform):
    """Hardware profile mapped from ESP32"""
    def __init__(self, group_id, node_id):
        super().__init__(group_id, node_id)

    @property
    @override
    def board_name(self):
        return "esp32_sx1262"

# ======= SETUPS ============

    @override
    def setup_pins(self):
        import board
        import microcontroller

        self._pins = {
            "sck": board.D8,
            "miso": board.D9,
            "mosi": board.D10,
            "rst": board.D1,
            "nss": microcontroller.pin.GPIO41,
            "busy": microcontroller.pin.GPIO40,
            "dio1": microcontroller.pin.GPIO39,
            "rf_sw": microcontroller.pin.GPIO38,
        }
        return True

    @override
    def setup_ble(self):
        self.ble = BLERadio()
        self.ble.name = self.ble_name
        self.advertisement = Advertisement()
        self.advertisement.short_name = self.ble_name
        return True
    
# ====== COMMUNICATION ========


# ===== MISCELLANEOUS ========    