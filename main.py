"""
main.py - soldering iron automatic shut-off: main loop + state machine.

Hardware code lives in separate files, one per part; main.py only calls them:
    plug.py, heartbeat.py   smart plug control and the heartbeat to its watchdog script
    heartbeat_watchdog.js   runs on the plug itself, cuts power if the heartbeats stop
    config.py               plug IP and heartbeat settings
    object_detect.py        camera presence (PresenceMonitor), needs models/detect.tflite
    thermal.py              8x8 thermal camera, how hot the iron is
    buttons.py              kill and reset buttons
    display.py              TFT screen
    indicators.py           LEDs and buzzer
    pins.py                 GPIO pin numbers for the parts above

Run on the Pi with:  python3 main.py
"""

import importlib
import math
import time
from datetime import datetime

import heartbeat
import plug
from object_detect import PresenceMonitor, CameraError

LEAVE_AFTER = 2 # seconds without a detection before someone counts as gone (smooths missed frames)
AWAY_TIMEOUT = 30 # seconds gone before the iron's power is cut
WARN_TIME = 15 # buzzer warns for this many seconds before the cut-off (the end of AWAY_TIMEOUT)
HOT_TEMPERATURE = 50 # °C, if anything the thermal camera sees is this hot, the iron counts as hot
MAX_TEMPERATURE = 380 # °C, far past what the thermal camera can measure, so a reading this high can't be trusted
CHECK_INTERVAL = 0.2 # seconds between camera checks
PLUG_STARTUP_GRACE = 30 # seconds after start before a missing heartbeat counts as a plug fault (plug rejoining Wi-Fi)
IRON_ON_CURRENT = 0.02 # amps; the iron counts as on while the plug measures at least this (the screen shows the reading)
CURRENT_CHECK_EVERY = 2 # seconds between current readings from the plug
IRON_OFF_AFTER = 6 # seconds with no current during the countdown before the iron counts as switched off
RESUME_WITHIN = 30 # seconds; if current comes back this soon (a heater pause), the countdown carries on instead of restarting

IDLE, ACTIVE, STANDBY, AWAY, COOLING, FAULT, STOPPED = "IDLE", "ACTIVE", "STANDBY", "AWAY", "COOLING", "FAULT", "STOPPED"

SCREEN_COLOURS = { # background colour for each state, as (red, green, blue)
    IDLE: (0, 110, 0),
    ACTIVE: (170, 90, 0),
    STANDBY: (0, 70, 140),
    AWAY: (170, 90, 0),
    COOLING: (150, 0, 0),
    STOPPED: (90, 0, 0),
    FAULT: (200, 0, 0),
}

# Set up in main(). Each stays None if that part can't be started, and the system carries on without it.
screen = None
indicators = None
buttons = None
thermal = None # started by read_heat(); without it the system stays in FAULT


def log(message):
    print(f"[{datetime.now():%H:%M:%S}] {message}")


# ----- Hardware -----

def set_iron_power(on):
    """Switch the smart plug, trying twice. Returns True if the plug accepted the command,
    False if it couldn't be reached (the caller treats that as a fault)."""
    log("Iron power ON" if on else "Iron power OFF")
    for attempt in (1, 2):
        try:
            if on:
                plug.turn_on()
            else:
                plug.turn_off()
            return True
        except plug.PlugError as error:
            log(f"Plug error (try {attempt} of 2): {error}")
            if attempt == 1:
                time.sleep(0.5) # one dropped request shouldn't count as a fault
    return False


def read_current():
    """Current flowing through the plug to the iron, in amps. None if the plug didn't answer."""
    try:
        return plug.get_current()
    except plug.PlugError as error:
        log(f"Plug error: {error}")
        return None


def read_heat():
    """Hottest spot the thermal camera sees, in °C. None if it isn't working."""
    global thermal
    if thermal is None:
        thermal = start("Thermal camera", "thermal", "ThermalCamera") # try again, e.g. after a reset
        if thermal is None:
            return None

    hottest = thermal.hottest()
    if hottest is None:
        thermal.close()
        thermal = None # start it fresh next time
    return hottest


def update_indicators(state, hot, line1, line2):
    log(f"{state:<8} Screen: {line1:<16} | {line2}")
    if screen:
        screen.show(line1, line2, background=SCREEN_COLOURS[state])
    if indicators:
        indicators.show(state, hot)


def beep(times=1, length=0.1):
    if indicators:
        indicators.beep(times, length)


def alarm(on):
    if indicators:
        if on:
            indicators.alarm()
        else:
            indicators.quiet()


def warning(on):
    if indicators:
        if on:
            indicators.warning()
        else:
            indicators.quiet()


def check_buttons():
    """Returns (kill pressed, reset pressed) since the last check."""
    if not buttons:
        return False, False
    return buttons.kill_pressed(), buttons.reset_pressed()


def start(name, module_name, class_name):
    """Starts one piece of hardware. Returns None if its library or the part itself is missing."""
    try:
        module = importlib.import_module(module_name)
        return getattr(module, class_name)()
    except Exception as error:
        log(f"{name} not available ({error}), carrying on without it")
        return None


# ----- State machine -----

class Controller:
    def __init__(self):
        self.state = IDLE
        self.power_on = False
        self.away_since = 0.0
        self.fault_reason = ""
        self.warning_on = False # True while the away warning is beeping
        self.current = None # latest reading of the current to the iron, in amps (None: no reading, or it failed)
        self.last_current_check = 0.0
        self.current_on_at = 0.0 # last time current was seen flowing to the iron
        self.countdown_paused_at = None # when the countdown was paused because the current stopped
        self.shown = None
        self.started = time.monotonic() # for the plug start-up grace period
        set_iron_power(False) # always start from a safe state

    def step(self, person_present, now, kill=False, reset=False):
        if kill and self.state != STOPPED:
            self.change_to(STOPPED, now)
        elif reset and self.state in (STOPPED, FAULT):
            self.change_to(IDLE, now)

        if self.state in (STOPPED, FAULT):
            self.show(None, False, now)
            return # stays here until the reset button is pressed

        # The plug has stopped answering heartbeats: it can't be controlled.
        # (It also cuts power by itself within ~20 s once heartbeats stop reaching it.)
        if not heartbeat.heartbeat_ok() and now - self.started > PLUG_STARTUP_GRACE:
            self.fault("plug", now)
            return

        temperature = read_heat()
        if temperature is None:
            self.fault("thermal", now) # without it there's no way to tell if the iron is hot
            return
        if temperature > MAX_TEMPERATURE:
            self.fault("overheat", now)
            return

        hot = temperature >= HOT_TEMPERATURE

        if self.state == IDLE:
            if person_present:
                self.change_to(ACTIVE, now)
            elif hot:
                self.change_to(COOLING, now) # hot with the power off, e.g. after a restart

        elif self.state == ACTIVE:
            self.read_iron_current(now) # every 2 s, for the screen
            if not person_present:
                self.read_iron_current(now, fresh=True) # decide on a reading taken right now
                self.change_to(AWAY if self.iron_drawing() else STANDBY, now)

        elif self.state == STANDBY:
            self.read_iron_current(now)
            if person_present:
                self.change_to(ACTIVE, now)
            elif self.iron_drawing():
                self.change_to(AWAY, now) # current flowing with nobody there: start the countdown, or carry on with a paused one

        elif self.state == AWAY:
            self.read_iron_current(now)
            if person_present:
                self.change_to(ACTIVE, now)
            elif now - self.current_on_at >= IRON_OFF_AFTER:
                self.change_to(STANDBY, now) # iron switched off during the countdown: nothing to cut
            elif now - self.away_since > AWAY_TIMEOUT:
                self.change_to(COOLING, now)
            elif now - self.away_since >= AWAY_TIMEOUT - WARN_TIME and not self.warning_on:
                self.warning_on = True
                warning(True) # keeps beeping until they come back or the power is cut

        elif self.state == COOLING:
            if person_present:
                self.change_to(ACTIVE, now)
            elif not hot:
                self.change_to(IDLE, now)

        self.show(temperature, hot, now)

    def fault(self, reason, now):
        if self.state != FAULT:
            self.fault_reason = reason
            self.change_to(FAULT, now)
        self.show(None, False, now)

    def read_iron_current(self, now, fresh=False):
        """Reads the current through the plug every CURRENT_CHECK_EVERY seconds, or now if fresh."""
        if self.power_on and (fresh or now - self.last_current_check >= CURRENT_CHECK_EVERY):
            self.last_current_check = now
            self.current = read_current()
            if self.iron_drawing():
                self.current_on_at = now

    def iron_drawing(self):
        """True if the latest reading shows current flowing to the iron. Heat doesn't count.
        If the plug couldn't be read, the iron counts as on, so a failed reading can't stop a shut-off."""
        return self.current is None or self.current >= IRON_ON_CURRENT

    def change_to(self, new_state, now):
        log(f"{self.state} -> {new_state}")
        old_state, self.state = self.state, new_state
        paused_at = self.countdown_paused_at
        self.countdown_paused_at = now if (old_state == AWAY and new_state == STANDBY) else None

        if self.warning_on: # leaving AWAY: stop the warning, the beeps below may start a new sound
            self.warning_on = False
            warning(False)

        if new_state == ACTIVE:
            self.set_power(True)
        elif new_state == AWAY: # power stays on during the countdown
            if paused_at is None or now - paused_at > RESUME_WITHIN:
                self.away_since = now # start the countdown
            # otherwise carry on with the paused countdown, so heater pauses can't put off the cut
        elif new_state == STANDBY:
            pass # power stays on: the iron isn't drawing current, so there's nothing to cut
        else:
            self.set_power(False)

        if self.state != new_state:
            return # set_power failed and moved us to FAULT; skip the beeps below

        if new_state == FAULT:
            alarm(True)
        elif new_state == STOPPED:
            alarm(False)
            beep(length=0.6) # kill switch pressed
        elif old_state in (FAULT, STOPPED):
            alarm(False)
            beep() # reset accepted
        elif new_state == AWAY and self.away_since == now:
            beep() # countdown started
        elif new_state == COOLING and old_state == AWAY:
            beep(times=2) # power has just been cut

    def set_power(self, on):
        if on != self.power_on:
            ok = set_iron_power(on)
            self.power_on = on
            self.current = None # no reading yet since the outlet switched
            self.last_current_check = 0.0
            if not ok:
                # Plug unreachable. If it can't be reached, heartbeats can't
                # reach it either, so the plug cuts power itself within ~20 s.
                self.fault("plug", time.monotonic())

    def show(self, temperature, hot, now):
        reading = f"Heat {temperature:.0f}C" if temperature is not None else "Heat ---C"
        if self.power_on and self.current is not None:
            reading += f" {self.current:.2f}A" # current to the iron, while the outlet is on

        if self.state == IDLE:
            lines = ("Ready", reading)
        elif self.state == ACTIVE:
            lines = ("Power ON", reading)
        elif self.state == STANDBY:
            lines = ("Standby: iron off", reading)
        elif self.state == AWAY:
            seconds_left = max(0, math.ceil(AWAY_TIMEOUT - (now - self.away_since)))
            lines = (f"Away: off in {seconds_left}s", reading)
        elif self.state == COOLING:
            lines = ("HOT! Don't touch", reading)
        elif self.state == STOPPED:
            lines = ("STOPPED", "Press reset")
        else:
            lines = (f"FAULT: {self.fault_reason}", "Fix, then reset")

        # Only update when something changed, so the screen isn't redrawn 5 times a second
        if (self.state, hot, lines) != self.shown:
            update_indicators(self.state, hot, *lines)
            self.shown = (self.state, hot, lines)


# ----- Main loop -----

def run(controller):
    """Watches the camera until it fails (raises CameraError)."""
    with PresenceMonitor(leave_after=LEAVE_AFTER) as presence:
        log("System running. Press Ctrl+C to stop.")
        while True:
            # Heartbeat first, every loop: the plug refuses to turn on until it
            # has heard one, and if this loop ever hangs the heartbeats stop
            # and the plug cuts power by itself.
            heartbeat.update()
            presence.update()
            kill, reset = check_buttons()
            controller.step(presence.person_present, time.monotonic(), kill, reset)
            time.sleep(CHECK_INTERVAL)


def wait_for_reset(controller):
    """After a camera fault, waits for the reset button before trying the camera again."""
    log("Waiting for the reset button (or Ctrl+C to quit)")
    while controller.state in (FAULT, STOPPED):
        heartbeat.update() # keep the plug's watchdog fed while waiting
        kill, reset = check_buttons()
        if kill or reset:
            controller.step(False, time.monotonic(), kill, reset)
        time.sleep(0.1)


def shut_down(controller):
    set_iron_power(False) # whatever happened, leave the iron off
    if indicators:
        indicators.close()
    if buttons:
        buttons.close()
    if thermal:
        thermal.close()
    if screen:
        if controller.state not in (FAULT, STOPPED): # a fault or stop message stays on screen
            screen.show("System stopped", "Iron power OFF")
        screen.close()


def main():
    global screen, indicators, buttons
    screen = start("Screen", "display", "Display")
    indicators = start("LEDs and buzzer", "indicators", "Indicators")
    buttons = start("Buttons", "buttons", "Buttons")
    controller = Controller()

    try:
        while True:
            try:
                run(controller)
            except CameraError as error:
                log(f"Error: {error}")
                controller.fault("camera", time.monotonic())
                wait_for_reset(controller)
    except FileNotFoundError as error:
        log(f"Error: {error}")
        controller.fault("model", time.monotonic())
    except KeyboardInterrupt:
        log("Stopping")
    finally:
        shut_down(controller)


if __name__ == "__main__":
    main()
