import time

import numpy as np
import spidev
from gpiozero import DigitalOutputDevice
from PIL import Image, ImageDraw, ImageFont

import pins

WIDTH, HEIGHT = 320, 240
ROTATION = 0xA0        # landscape; use 0x60 if the picture is upside down
INVERT_COLOURS = True  # most of these screens need this; set False if colours look inverted
SPI_SPEED = 32_000_000
FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

BLACK = (0, 0, 0)
WHITE = (255, 255, 255)


class Display:
    def __init__(self):
        self.dc = DigitalOutputDevice(pins.SCREEN_DC)
        self.reset = DigitalOutputDevice(pins.SCREEN_RESET, initial_value=True)
        self.spi = spidev.SpiDev()
        self.spi.open(0, 0)  # SPI bus 0, chip select on GPIO 8
        self.spi.max_speed_hz = SPI_SPEED
        self.spi.mode = 0
        self.fonts = {}
        self.shown = None
        self._start()

    def show(self, line1, line2="", background=BLACK, colour=WHITE):
        """Shows two lines of text, centred. Long lines are shrunk to fit."""
        if (line1, line2, background, colour) == self.shown:
            return

        image = Image.new("RGB", (WIDTH, HEIGHT), background)
        draw = ImageDraw.Draw(image)
        self._draw_centred(draw, line1, y=HEIGHT * 0.36, size=40, colour=colour)
        self._draw_centred(draw, line2, y=HEIGHT * 0.70, size=32, colour=colour)
        self.draw_image(image)
        self.shown = (line1, line2, background, colour)

    def draw_image(self, image):
        """Sends a 320x240 Pillow image to the screen."""
        pixels = np.asarray(image.convert("RGB"), dtype=np.uint16)
        red, green, blue = pixels[..., 0], pixels[..., 1], pixels[..., 2]
        rgb565 = ((red & 0xF8) << 8) | ((green & 0xFC) << 3) | (blue >> 3)  # the screen's 16-bit colour format

        self._command(0x2A, [0, 0, (WIDTH - 1) >> 8, (WIDTH - 1) & 0xFF])    # columns to write
        self._command(0x2B, [0, 0, (HEIGHT - 1) >> 8, (HEIGHT - 1) & 0xFF])  # rows to write
        self._command(0x2C)                                                   # start writing pixels
        self._data(rgb565.astype(">u2").tobytes())

    def close(self):
        self.spi.close()
        self.dc.close()
        self.reset.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()

    def _start(self):
        self.reset.off()
        time.sleep(0.05)
        self.reset.on()
        time.sleep(0.15)

        self._command(0x01)               # software reset
        time.sleep(0.15)
        self._command(0x11)               # wake up
        time.sleep(0.12)
        self._command(0x3A, [0x55])       # 16-bit colour
        self._command(0x36, [ROTATION])   # orientation
        self._command(0x21 if INVERT_COLOURS else 0x20)
        self._command(0x13)               # normal display mode
        self._command(0x29)               # display on
        time.sleep(0.1)
        self.show("")                     # start from a blank screen

    def _command(self, command, data=None):
        self.dc.off()
        self.spi.writebytes([command])
        if data is not None:
            self._data(bytes(data))

    def _data(self, data):
        self.dc.on()
        self.spi.writebytes2(data)

    def _font(self, size):
        if size not in self.fonts:
            try:
                self.fonts[size] = ImageFont.truetype(FONT_PATH, size)
            except OSError:
                self.fonts[size] = ImageFont.load_default(size=size)
        return self.fonts[size]

    def _draw_centred(self, draw, text, y, size, colour):
        font = self._font(size)
        while draw.textlength(text, font=font) > WIDTH - 16 and size > 12:
            size -= 2
            font = self._font(size)
        draw.text((WIDTH / 2, y), text, font=font, fill=colour, anchor="mm")


if __name__ == "__main__":
    with Display() as screen:
        print("Showing colour test screens, then counting. Press Ctrl+C to stop.")
        for line1, background in [("Red", (200, 0, 0)), ("Green", (0, 150, 0)), ("Blue", (0, 0, 200))]:
            screen.show(line1, "colour test", background=background)
            time.sleep(1.5)
        try:
            count = 0
            while True:
                screen.show("Hello from iron", f"{count} seconds")
                count += 1
                time.sleep(1)
        except KeyboardInterrupt:
            screen.show("Test finished")
            print("\nStopped.")
