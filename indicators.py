"""
Status LEDs and buzzer.
    green   on           idle, safe
    amber   on           outlet on: someone at the bench, or standby (nobody there, iron switched off)
    amber   blinking     away countdown running
    red     on           iron is hot
    red     fast blink   fault
    red     slow blink   stopped by the kill switch
    buzzer  1 beep       away countdown started, or reset accepted
    buzzer  fast beeps   last WARN_TIME seconds of the away countdown
    buzzer  2 beeps      power has just been cut
    buzzer  long beep    kill switch pressed
    buzzer  slow beeps   fault, until reset
Usage:
    from indicators import Indicators
    with Indicators() as panel:
        panel.show("ACTIVE", hot=True)
        panel.beep(times=2)
Test it:  python indicators.py
"""

import threading
import time

from gpiozero import LED, Buzzer, PWMOutputDevice

import pins


class ToneBuzzer:
    """A passive buzzer only clicks when switched on and off; it needs a tone (a
    fast on/off square wave) to make a sound. Same beep()/off()/close() as
    gpiozero's Buzzer, so the rest of the code doesn't care which kind is fitted."""

    def __init__(self, pin, frequency, active_high=True):
        self._pwm = PWMOutputDevice(pin, active_high=active_high, frequency=frequency)
        self._stop = threading.Event()
        self._thread = None

    def beep(self, on_time=1, off_time=1, n=None):
        """Beeps n times (forever if n is None) in the background, like Buzzer.beep()."""
        self.off()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(on_time, off_time, n, self._stop), daemon=True)
        self._thread.start()

    def _run(self, on_time, off_time, n, stop):
        count = 0
        while n is None or count < n:
            self._pwm.value = 0.5  # half on, half off at the tone frequency: loudest for a passive buzzer
            if stop.wait(on_time):
                return
            self._pwm.value = 0
            count += 1
            if stop.wait(off_time):
                return

    def off(self):
        if self._thread:
            self._stop.set()
            self._thread.join()
            self._thread = None
        self._pwm.value = 0

    def close(self):
        self.off()
        self._pwm.close()


def make_buzzer():
    """A tone buzzer if pins.py says the buzzer is passive, otherwise a plain on/off one."""
    if pins.BUZZER_PASSIVE:
        try:
            return ToneBuzzer(pins.BUZZER, pins.BUZZER_TONE_HZ, active_high=pins.BUZZER_ACTIVE_HIGH)
        except Exception as error:  # e.g. the GPIO library can't make a tone
            print(f"Buzzer: can't play a tone ({error}), using plain on/off instead")
    return Buzzer(pins.BUZZER, active_high=pins.BUZZER_ACTIVE_HIGH)


class Indicators:
    def __init__(self):
        self.green = LED(pins.GREEN_LED)
        self.amber = LED(pins.AMBER_LED)
        self.red = LED(pins.RED_LED)
        self.buzzer = make_buzzer()
        self.shown = None

    def show(self, state, hot):
        if (state, hot) == self.shown:
            return  # calling blink() again would restart the blink
        self.shown = (state, hot)

        if state == "IDLE":
            self.green.on()
        else:
            self.green.off()

        if state in ("ACTIVE", "STANDBY"):
            self.amber.on()
        elif state == "AWAY":
            self.amber.blink(on_time=0.5, off_time=0.5)
        else:
            self.amber.off()

        if state == "FAULT":
            self.red.blink(on_time=0.15, off_time=0.15)
        elif state == "STOPPED":
            self.red.blink(on_time=0.6, off_time=0.6)
        elif hot:
            self.red.on()
        else:
            self.red.off()

    def beep(self, times=1, length=0.1):
        self.buzzer.beep(on_time=length, off_time=0.15, n=times)

    def alarm(self):
        self.buzzer.beep(on_time=0.2, off_time=0.8)  # keeps going until quiet()

    def warning(self):
        self.buzzer.beep(on_time=0.15, off_time=0.35)  # faster than the alarm, keeps going until quiet()

    def quiet(self):
        self.buzzer.off()

    def close(self):
        for device in (self.green, self.amber, self.red, self.buzzer):
            device.off()
            device.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()


if __name__ == "__main__":
    with Indicators() as panel:
        for state, hot in [("IDLE", False), ("ACTIVE", True), ("AWAY", True), ("STOPPED", False), ("FAULT", False)]:
            print(f"{state}{' (hot)' if hot else ''}")
            panel.show(state, hot)
            panel.beep()
            time.sleep(3)
        print("Done.")
