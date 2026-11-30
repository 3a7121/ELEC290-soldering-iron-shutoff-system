import threading
import time

from gpiozero import Button

import pins


class Buttons:
    def __init__(self):
        self._kill = Button(pins.KILL_BUTTON, bounce_time=0.05)
        self._reset = Button(pins.RESET_BUTTON, bounce_time=0.05)
        self._kill_pressed = threading.Event()
        self._reset_pressed = threading.Event()
        self._kill.when_pressed = self._kill_pressed.set
        self._reset.when_pressed = self._reset_pressed.set

    def kill_pressed(self):
        """True if the kill switch was pressed since the last check."""
        return self._take(self._kill_pressed)

    def reset_pressed(self):
        """True if the reset button was pressed since the last check."""
        return self._take(self._reset_pressed)

    def close(self):
        self._kill.close()
        self._reset.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()

    @staticmethod
    def _take(event):
        if event.is_set():
            event.clear()
            return True
        return False


if __name__ == "__main__":
    with Buttons() as buttons:
        print("Press the buttons... Ctrl+C to stop.")
        try:
            while True:
                if buttons.kill_pressed():
                    print("KILL pressed")
                if buttons.reset_pressed():
                    print("RESET pressed")
                time.sleep(0.1)
        except KeyboardInterrupt:
            print("\nStopped.")
