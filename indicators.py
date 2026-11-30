"""
Status LEDs and buzzer.
    green   on           idle, safe
    amber   on           iron powered, someone at the bench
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

import time

from gpiozero import LED, Buzzer

import pins


class Indicators:
    def __init__(self):
        self.green = LED(pins.GREEN_LED)
        self.amber = LED(pins.AMBER_LED)
        self.red = LED(pins.RED_LED)
        self.buzzer = Buzzer(pins.BUZZER, active_high=pins.BUZZER_ACTIVE_HIGH)
        self.shown = None

    def show(self, state, hot):
        if (state, hot) == self.shown:
            return  # calling blink() again would restart the blink
        self.shown = (state, hot)

        if state == "IDLE":
            self.green.on()
        else:
            self.green.off()

        if state == "ACTIVE":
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
