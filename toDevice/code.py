# SPDX-FileCopyrightText: 2026 Student Lab - COMP 4531 - HKUST
# SPDX-License-Identifier: MIT

import time
import struct
import math
import board
import busio
import digitalio
import audiobusio
import array
import gc
import adafruit_ble
from hardware import NRF52840SX1262Hardware

try:
    import ulab.numpy as np
    ULAB_AVAILABLE = True
except ImportError:
    ULAB_AVAILABLE = False
    print("Warning: ulab not found. FFT will not work.")

from adafruit_ble.advertising.standard import ProvideServicesAdvertisement
from adafruit_ble.services import Service
from adafruit_ble.uuid import VendorUUID
from adafruit_ble.characteristics import Characteristic
from adafruit_lsm6ds.lsm6ds3trc import LSM6DS3TRC
from adafruit_lsm6ds import Rate

# --- GROUP IDENTITY ---
GROUP_ID = 13 # <--- STUDENTS CHANGE THIS (1 to 30)

# --- AUDIO SETTINGS (LOW RAM) ---
HARDWARE_RATE = 16000
RECORD_CHUNK_S = 0.25 
TOTAL_DURATION = 5.0 
TOTAL_LOOPS    = int(TOTAL_DURATION / RECORD_CHUNK_S)

# --- DOPPLER SETTINGS ---
FFT_SAMPLES = 1024
TARGET_FREQ = 5000.0

# --- HARDWARE ---
hw = NRF52840SX1262Hardware(group_id=GROUP_ID, node_id=1)

# --- 1. SETUP ---
hw.setup()

class CustomPedometer:
    def __init__(self):
        self.ACCEL_RING_SIZE = 50
        self.VEL_RING_SIZE = 20
        self.STEP_THRESHOLD_HIGH = 12.0
        self.STEP_THRESHOLD_LOW = 0.05
        self.STEP_DELAY_S = 0.40
        self.reset()

    def reset(self):
        self.accel_ring_counter = 0
        self.accel_ring_x = [0.0] * self.ACCEL_RING_SIZE
        self.accel_ring_y = [0.0] * self.ACCEL_RING_SIZE
        self.accel_ring_z = [0.0] * self.ACCEL_RING_SIZE
        self.vel_ring_counter = 0
        self.vel_ring = [0.0] * self.VEL_RING_SIZE
        self.last_step_time = 0.0
        self.steps = 0
        self.ready_for_next_step = True

    def process(self, x, y, z):
        current_time = time.monotonic()
        idx = self.accel_ring_counter % self.ACCEL_RING_SIZE
        self.accel_ring_x[idx] = x
        self.accel_ring_y[idx] = y
        self.accel_ring_z[idx] = z
        self.accel_ring_counter += 1
        count = min(self.accel_ring_counter, self.ACCEL_RING_SIZE)
        world_z_x = sum(self.accel_ring_x) / count
        world_z_y = sum(self.accel_ring_y) / count
        world_z_z = sum(self.accel_ring_z) / count
        norm_factor = math.sqrt(world_z_x**2 + world_z_y**2 + world_z_z**2)
        if norm_factor < 0.001:
            unit_world_z = (0.0, 0.0, 0.0)
        else:
            unit_world_z = (world_z_x / norm_factor, world_z_y / norm_factor, world_z_z / norm_factor)
        current_z = (unit_world_z[0] * x) + (unit_world_z[1] * y) + (unit_world_z[2] * z) - norm_factor
        v_idx = self.vel_ring_counter % self.VEL_RING_SIZE
        self.vel_ring[v_idx] = current_z
        self.vel_ring_counter += 1
        velocity_estimate = sum(self.vel_ring)
        if self.ready_for_next_step:
            if (velocity_estimate > self.STEP_THRESHOLD_HIGH and (current_time - self.last_step_time > self.STEP_DELAY_S)):
                self.steps += 1
                self.last_step_time = current_time
                self.ready_for_next_step = False
        else:
            if velocity_estimate < self.STEP_THRESHOLD_LOW:
                self.ready_for_next_step = True
        return self.steps

pedometer = CustomPedometer()
# --- HELPERS ---

def record_and_send_audio():
    if not hw.has_mic or hw.raw_audio_buffer is None: return
    hw.blink(3)
    for _ in range(TOTAL_LOOPS):
        hw.mic.record(hw.raw_buffer, len(hw.raw_buffer))
        compressed = bytes([hw.raw_buffer[i] // 256 for i in range(0, len(hw.raw_buffer), 2)])
        offset = 0
        while offset < len(compressed):
            try:
                hw.lab_service.audio_data = compressed[offset : offset + 200]
                time.sleep(0.01)
            except: pass
            offset += 200
        del compressed
        gc.collect()
    try: hw.lab_service.audio_data = b'' 
    except: pass

# --- MAIN LOOP ---
mode = "IDLE"
enable_ble_scan = False
last_step_update_time = 0.0
gid_hex = f"{GROUP_ID:02x}"
print(f"Group {GROUP_ID} Ready (Hex: {gid_hex})")

while True:
    hw.advertise_ble()
    while not hw.ble.connected:
        hw.led.value = False; time.sleep(0.1); hw.led.value = True; time.sleep(0.9)
    hw.stop_advertise_ble()
    print("Connected.")
    hw.blink(5) 
    
    hw.lab_service.control = b''
    
    while hw.ble.connected:
        # --- Handle Web Commands ---
        try:
            val = hw.lab_service.control
            if val is not None and len(val) > 0:
                hw.blink(1)
                try: cmd = val.decode("utf-8").strip().replace('\x00', '')
                except: cmd = ""
                
                hw.lab_service.control = b'' 
                
                if cmd.startswith("SEND_LORA:") and hw.has_lora:
                    out_text = cmd.split(":", 1)[1]
                    print(f"TX: {out_text}")
                    hw.send_lora_text(out_text)
                    
                elif cmd == "BLE_SCAN:ON":
                    enable_ble_scan = True
                    print("BLE Linked Scan ON")
                elif cmd == "BLE_SCAN:OFF":
                    enable_ble_scan = False
                    print("BLE Linked Scan OFF")
                elif cmd == "REC_AUDIO":
                    mode = "IDLE"; record_and_send_audio()
                elif cmd == "START":
                    mode = "IMU"; pedometer.reset()
                elif cmd == "STOP":
                    mode = "IDLE"
                elif cmd == "DOPPLER":
                    mode = "DOPPLER"
        except: pass

        # --- IMU ---
        if mode == "IMU" and hw.has_imu:
            try:
                ax, ay, az = hw.imu.acceleration
                gx, gy, gz = hw.imu.gyro
                current_steps = pedometer.process(ax, ay, az)
                hw.lab_service.imu_data = struct.pack("<ffffff", ax, ay, az, gx, gy, gz)
                now = time.monotonic()
                if now - last_step_update_time > 1.0:
                    last_step_update_time = now
                    try: hw.lab_service.step_data = struct.pack("<H", current_steps % 65536)
                    except: pass
            except: pass
        
        # --- LORA RX & METRICS (THE FIX) ---
        
        msg = hw.receive_lora()
        if msg:
            p_snr = hw.lora.getSNR()
            p_rssi = hw.lora.getRSSI()
            ble_rssi_str = "N/A"

            if enable_ble_scan:
                target_name = f"G{GROUP_ID}_Cast"
                print(f"Scanning for {target_name}...")
                for adv in hw.ble.start_scan(timeout=1.0):
                    name = adv.complete_name or adv.short_name
                    if name and target_name in name:
                        ble_rssi_str = str(adv.rssi)
                        break
                hw.ble.stop_scan()

                print(f"BLE: {ble_rssi_str}")
                # Pack it up: LORA_RX:snr|rssi|ble_rssi|message
                rx_payload = f"LORA_RX:{p_snr}|{p_rssi}|{ble_rssi_str}|{msg}"

                try:
                    # Ensure we don't exceed the 200 char max length
                    hw.lab_service.control = rx_payload.encode('utf-8')[:200]
                except: pass

        
        # --- AUDIO DOPPLER ---
        if mode == "DOPPLER" and hw.has_mic and ULAB_AVAILABLE:
            try:
                hw.mic.record(hw.fft_buffer, len(hw.fft_buffer))
                audio_data = np.array(hw.fft_buffer, dtype=np.float)
                real, imag = np.fft.fft(audio_data)
                magnitudes = real**2 + imag**2
                bin_size = HARDWARE_RATE / FFT_SAMPLES
                min_bin = int(4500 / bin_size)
                max_bin = int(5500 / bin_size)
                roi = magnitudes[min_bin:max_bin]
                shift = (np.argmax(roi) + min_bin) * bin_size - TARGET_FREQ
                try: hw.lab_service.audio_data = f"Shift:{shift:.1f}".encode('utf-8')
                except: pass
                del audio_data, real, imag, magnitudes, roi
                gc.collect()
            except: 
                gc.collect()
             
        time.sleep(0.01) # Keeps USB Serial happy
    print("Disconnected.")