import time

import numpy as np
from smbus2 import SMBus, i2c_msg

ADDRESS = 0x69  # some boards use 0x68, check with: i2cdetect -y 1
POWER_CONTROL = 0x00
RESET = 0x01
FRAME_RATE = 0x02
THERMISTOR = 0x0E
PIXELS = 0x80


class ThermalCamera:
    def __init__(self, bus=1, address=ADDRESS):
        self.bus = SMBus(bus)
        self.address = address
        self.bus.write_byte_data(address, POWER_CONTROL, 0x00)  # normal mode
        self.bus.write_byte_data(address, RESET, 0x3F)          # start fresh
        self.bus.write_byte_data(address, FRAME_RATE, 0x00)     # 10 frames a second
        time.sleep(0.1)

    def read(self):
        """Returns the 8x8 grid of temperatures in °C, or None if the camera isn't working."""
        try:
            select = i2c_msg.write(self.address, [PIXELS])
            pixels = i2c_msg.read(self.address, 128)
            self.bus.i2c_rdwr(select, pixels)
        except OSError:
            return None

        # Each pixel is a 12-bit number that can be negative, in steps of 0.25 °C
        raw = np.frombuffer(bytes(list(pixels)), dtype="<u2").astype(np.int32) & 0x0FFF
        signed = np.where(raw & 0x800, raw - 0x1000, raw)
        return (signed * 0.25).reshape(8, 8)

    def hottest(self):
        """The hottest pixel in °C, or None if the camera isn't working."""
        grid = self.read()
        return None if grid is None else float(grid.max())

    def sensor_temperature(self):
        """Temperature of the camera board itself, in °C."""
        raw = self.bus.read_word_data(self.address, THERMISTOR) & 0x0FFF
        value = raw & 0x7FF
        return (-value if raw & 0x800 else value) * 0.0625

    def close(self):
        self.bus.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()


if __name__ == "__main__":
    with ThermalCamera() as camera:
        print("Thermal camera test, showing the 8x8 grid in °C. Press Ctrl+C to stop.\n")
        try:
            while True:
                grid = camera.read()
                if grid is None:
                    print("No reading - check the wiring")
                else:
                    print("\n".join(" ".join(f"{t:5.1f}" for t in row) for row in grid))
                    print(f"Hottest {grid.max():.1f} C   (camera board {camera.sensor_temperature():.1f} C)\n")
                time.sleep(1)
        except KeyboardInterrupt:
            print("Stopped.")
