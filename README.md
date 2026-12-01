# Soldering Iron Automatic Shut-Off

ELEC 290 group project (Queen's University, Fall 2026).

A Raspberry Pi 4B watches one soldering workstation. A USB camera checks whether someone is at the bench and an 8×8 thermal camera checks whether the iron is hot. When the person walks away, the Pi counts down 30 seconds, warning with a buzzer for the last 15, then cuts power to the iron through a Shelly smart plug. A script running on the plug itself is the last line of defence: if the Pi crashes, hangs or drops off Wi-Fi, the plug switches the iron off within about 20 seconds.

The shut-off only runs while the iron is actually on. The plug measures the current flowing to the iron; if none is flowing when the person walks away, the system goes to standby instead, with the outlet left on and no countdown or warning, even if the iron is still hot.

## Contents

- [How it works](#how-it-works)
- [Hardware](#hardware)
- [Wiring](#wiring)
- [Software requirements](#software-requirements)
- [Repository layout](#repository-layout)
- [Configuration](#configuration)
- [Setup](#setup)
- [Running and maintenance](#running-and-maintenance)
- [What the screen, LEDs and buzzer mean](#what-the-screen-leds-and-buzzer-mean)
- [Final implementation decisions](#final-implementation-decisions)
- [Requirements traceability](#requirements-traceability)
- [Safety notes and known limitations](#safety-notes-and-known-limitations)
- [Troubleshooting](#troubleshooting)

## How it works

```
 USB camera ──── person detection (TFLite, on the Pi) ──┐
 thermal camera ─ hottest spot in view ─────────────────┤
 kill / reset buttons ──────────────────────────────────┤
                                                        ▼
                                              state machine (main.py)
                                                        │
               ┌────────────────────┬───────────────────┼───────────────────┐
               ▼                    ▼                   ▼                   ▼
        screen (SPI)        LEDs + buzzer       Shelly plug on/off    heartbeat every 5 s
                                                 (local HTTP RPC)              │
                                                                               ▼
                                           heartbeat_watchdog.js on the plug: no heartbeat
                                           for 20 s -> outlet off
```

The main loop runs about five times a second. Each pass it sends a heartbeat to the plug (every 5 s), takes the newest camera frame, checks the buttons, reads the thermal camera and steps the state machine. While the outlet is on, it also reads the current through the plug every 2 s.

The camera is read in its own background thread. A camera that hangs or drops off USB (which can take it about 10 s to recover from) never holds up the main loop, so heartbeats, buttons and the plug carry on while it reconnects. If the main loop itself hangs, the heartbeats still stop and the plug's watchdog still cuts the power.

The iron counts as **on** when the plug measures at least 0.02 A flowing to it; heat doesn't count. The current is read the moment the person leaves: if it's flowing, the countdown starts (AWAY); if not, the system goes to STANDBY. In STANDBY the current is read every 2 s and the countdown starts as soon as any flows, which also catches a temperature-controlled iron that was between heating pulses when the person left. If no current flows for 6 s during the countdown (someone switched the iron off), the countdown stops and the system goes to STANDBY. If current comes back within 30 s, as it does when a temperature-controlled iron pauses its heater, the countdown carries on from where it was instead of restarting, so heater pauses can't put off the cut. If the plug can't be read, the iron counts as on.

```mermaid
stateDiagram-v2
    [*] --> IDLE: start, plug forced OFF
    IDLE --> ACTIVE: person seen
    IDLE --> COOLING: hot with nobody there
    ACTIVE --> AWAY: nobody for 2 s, current flowing
    ACTIVE --> STANDBY: nobody for 2 s, no current
    STANDBY --> ACTIVE: person seen
    STANDBY --> AWAY: current flowing
    AWAY --> STANDBY: no current for 6 s
    AWAY --> ACTIVE: person back
    AWAY --> COOLING: 30 s away, power cut
    COOLING --> ACTIVE: person seen
    COOLING --> IDLE: cooled below 50 C
    STOPPED --> IDLE: reset button
    FAULT --> IDLE: reset button
```

From any state, the kill button goes to **STOPPED** and a problem with the plug, thermal camera, camera or model goes to **FAULT**. Both cut the power and stay there until the reset button is pressed.

| State | Meaning | Iron power |
|---|---|---|
| IDLE | Nobody there, iron cool | Off |
| ACTIVE | Someone at the bench | On |
| STANDBY | Nobody there, and no current is flowing to the iron (switched off) | On |
| AWAY | Person left, 30 s countdown (quiet for 15 s, then buzzer warning) | On |
| COOLING | Power cut but the iron is still hot (50 °C or more) | Off |
| STOPPED | Kill button pressed | Off |
| FAULT | Something the system depends on isn't working | Off |

## Hardware

| Part | Role | Interface |
|---|---|---|
| Raspberry Pi 4B, Raspberry Pi OS (trixie) | Controller; hosts the private `solder-net` Wi-Fi | Python 3 service under systemd |
| USB webcam (UVC, "USB Camera", USB ID 32e6:9221) | Presence: is someone at the bench | USB, OpenCV |
| 8×8 thermal camera (AMG88xx / Grid-EYE type) | Is the iron hot (hottest pixel in view) | I²C bus 1, address 0x69 |
| GMT020-02 2.0" 320×240 colour TFT (ST7789-type) | Status screen | SPI0 |
| Shelly Plug US Gen4 | Switches the iron; runs the watchdog script | Wi-Fi, local HTTP RPC |
| 3 LEDs (green, amber, red) + 330 Ω resistors | Status | GPIO |
| Passive buzzer module (3-pin) | Warnings and alarms | GPIO, PWM tone at 2500 Hz |
| 2 push buttons (kill, reset) | Stop the system / clear a stop or fault | GPIO to GND, internal pull-ups |
| 5.1 V 3 A USB-C supply (official one recommended) | Pi power, on an outlet the plug doesn't switch | |

## Wiring

All GPIO numbers are BCM numbers, as used in `pins.py`. Physical pins are the 40-pin header positions.

| Part | Signal | GPIO | Physical pin |
|---|---|---|---|
| Screen | MOSI (SDA/DIN) | GPIO10 | 19 |
| Screen | SCLK (SCL/CLK) | GPIO11 | 23 |
| Screen | CS | GPIO8 (CE0) | 24 |
| Screen | DC | GPIO25 | 22 |
| Screen | RESET | GPIO5 | 29 |
| Thermal camera | SDA | GPIO2 | 3 |
| Thermal camera | SCL | GPIO3 | 5 |
| Green LED | anode, via 330 Ω | GPIO17 | 11 |
| Amber LED | anode, via 330 Ω | GPIO27 | 13 |
| Red LED | anode, via 330 Ω | GPIO22 | 15 |
| Kill button | to GND | GPIO23 | 16 |
| Reset button | to GND | GPIO24 | 18 |
| Buzzer module | S / I/O | GPIO26 | 37 |
| Buzzer module | GND | | 39 |

Power pins: 3.3 V on pins 1 and 17, 5 V on pins 2 and 4, GND on pins 6, 9, 14, 20, 25, 30, 34 and 39. The screen, thermal camera and buzzer module run from 3.3 V; share a 3.3 V pin through a breadboard rail if needed. Keep 5 V off any module whose output connects to a GPIO pin.

Pins that are reserved and shouldn't be used for anything else: GPIO7 (pin 26, SPI CE1), GPIO9 (pin 21, SPI MISO), GPIO0/1 (pins 27/28), GPIO14/15 (pins 8/10, serial).

## Software requirements

**Raspberry Pi OS settings**
- SPI and I²C turned on (`sudo raspi-config` → Interface Options, or the commands in [Setup](#setup)).
- Wi-Fi country set (`CA`), or the Pi keeps Wi-Fi switched off.
- DejaVu fonts (`fonts-dejavu-core`, installed by default) for the screen.

**Python 3 packages**

| Package | Used by | Install |
|---|---|---|
| gpiozero + lgpio | LEDs, buzzer (PWM tone), buttons, screen control pins | `apt`: python3-gpiozero python3-lgpio (preinstalled) |
| spidev | Screen | `apt`: python3-spidev |
| Pillow | Drawing the screen | `apt`: python3-pil |
| numpy | Screen, thermal camera, detection | `apt`: python3-numpy |
| OpenCV (cv2) | USB camera | `apt`: python3-opencv |
| ai-edge-litert (or tflite-runtime) | Person detection | `pip` |
| smbus2 | Thermal camera | `pip` |
| requests | Plug and heartbeat | `apt`: python3-requests |

**Model file (not in git):** `models/detect.tflite`, an SSD-style TensorFlow Lite object detector trained on COCO, where class 0 is "person" and the outputs are boxes, classes and scores. Copy it from the team's Pi into a `models/` folder next to `main.py`.

**Shelly plug:** firmware with scripting (Gen4), with `heartbeat_watchdog.js` installed as script 1, enabled to run on startup.

## Repository layout

```
main.py                 main loop and state machine; run this
config.py               plug address and heartbeat settings
plug.py                 Shelly plug control: turn_on, turn_off, get_status, get_power ...
heartbeat.py            "I'm alive" heartbeat to the plug every 5 s
heartbeat_watchdog.js   runs ON the plug: outlet off if heartbeats stop for 20 s
object_detect.py        USB camera (read in a background thread) + TFLite person detection, reconnects after USB dropouts
thermal.py              8x8 thermal camera driver
display.py              GMT020-02 screen driver
indicators.py           LEDs and buzzer (tone for a passive buzzer)
buttons.py              kill and reset buttons
pins.py                 every GPIO pin number
models/detect.tflite    person detection model (add by hand, not in git)
```

Every hardware file has a self-test: run it on its own (for example `python3 thermal.py`) to check that part.

## Configuration

All settings are constants at the top of each file. Change them, commit, then `git pull` and restart the service on the Pi.

**`config.py`: plug and heartbeat**

| Setting | Value | Meaning |
|---|---|---|
| `PLUG_IP` | `"10.43.0.5"` | Plug's static IP on `solder-net` |
| `PLUG_SWITCH_ID` | `0` | The plug's only switch |
| `PLUG_SCRIPT_ID` | `1` | ID of `heartbeat_watchdog.js` in the plug's Scripts page |
| `HTTP_TIMEOUT_S` | `2.0` | Give up on a plug request after this many seconds |
| `HEARTBEAT_PERIOD_S` | `5.0` | Heartbeat interval |
| `HEARTBEAT_OK_WINDOW_S` | `10.0` | No answered heartbeat for this long → FAULT: plug |
| `PLUG_WATCHDOG_S` | `20` | For reference only; the real value is `WATCHDOG_S` in `heartbeat_watchdog.js` |

**`main.py`: behaviour**

| Setting | Value | Meaning |
|---|---|---|
| `LEAVE_AFTER` | `2` | Seconds without a detection before someone counts as gone |
| `AWAY_TIMEOUT` | `30` | Seconds away before the power is cut |
| `WARN_TIME` | `15` | Buzzer warns for the last this-many seconds of the countdown |
| `HOT_TEMPERATURE` | `50` | °C; the iron counts as hot if anything in view is this hot |
| `MAX_TEMPERATURE` | `380` | °C; a reading above this is treated as a sensor fault |
| `CHECK_INTERVAL` | `0.2` | Seconds between loop passes |
| `PLUG_STARTUP_GRACE` | `30` | Seconds after start before a missing heartbeat counts as a fault |
| `IRON_ON_CURRENT` | `0.02` | Amps; the iron counts as on while the plug measures at least this |
| `CURRENT_CHECK_EVERY` | `2` | Seconds between current readings from the plug |
| `IRON_OFF_AFTER` | `6` | Seconds with no current during the countdown before it stops (iron switched off) |
| `RESUME_WITHIN` | `30` | Seconds; current coming back this soon carries on with the paused countdown instead of restarting it |

**`object_detect.py`: camera and detection**

| Setting | Value | Meaning |
|---|---|---|
| `MODEL_PATH` | `models/detect.tflite` | Detection model, next to the code |
| `PERSON_CLASS_ID` | `0` | Model class that means "person" |
| `MIN_CONFIDENCE` | `0.5` | Ignore detections below this score |
| `CAMERA_TIMEOUT` | `15` | Seconds with no picture (while the camera reconnects in the background) before FAULT: camera |
| `DROPOUT_AFTER` | `1` | Seconds with no new picture before a dropout is logged |
| `FRAME_WAIT` | `0.2` | Longest the main loop waits for a new picture |
| `RECONNECT_EVERY` | `1` | Seconds between reconnect attempts during a dropout |
| `CAMERA_NAMES` | `/dev/v4l/by-id` | Where to find the camera's fixed name |

**`pins.py`: wiring and buzzer type** (pin numbers are in [Wiring](#wiring))

| Setting | Value | Meaning |
|---|---|---|
| `BUZZER_ACTIVE_HIGH` | `True` | Set `False` if the buzzer sounds when it should be quiet |
| `BUZZER_PASSIVE` | `True` | Passive buzzer: play a tone. `False` for an active buzzer |
| `BUZZER_TONE_HZ` | `2500` | Tone pitch; 2000 to 4000 Hz, whichever is loudest |

**Other files**

| File | Setting | Value | Meaning |
|---|---|---|---|
| `display.py` | `ROTATION` | `0xA0` | Landscape; `0x60` if the picture is upside down |
| `display.py` | `INVERT_COLOURS` | `True` | Set `False` if colours look inverted |
| `display.py` | `SPI_SPEED` | `32000000` | SPI clock in Hz |
| `thermal.py` | `ADDRESS` | `0x69` | Some boards use `0x68`; check with `i2cdetect -y 1` |
| `heartbeat_watchdog.js` | `WATCHDOG_S` | `20` | Plug cuts the outlet after this many seconds without a heartbeat |

## Setup

These steps set up a Pi from scratch. On the team's Pi (hostname `iron`, user `admin`) the code is in `~/soldering_iron_safety_1` and the Python environment is `~/soldering_iron_safety/venv`.

**1. Raspberry Pi OS.** Flash Raspberry Pi OS (trixie) with Raspberry Pi Imager, setting the hostname, user and SSH there. Then:

```bash
sudo raspi-config nonint do_spi 0
sudo raspi-config nonint do_i2c 0
sudo raspi-config nonint do_wifi_country CA
sudo apt install -y python3-venv python3-gpiozero python3-lgpio python3-spidev python3-pil python3-numpy python3-opencv python3-requests fonts-dejavu-core
```

**2. Code, Python environment and model.**

```bash
git clone https://github.com/3a7121/ELEC290-soldering-iron-shutoff-system.git ~/soldering_iron_safety_1
python3 -m venv --system-site-packages ~/soldering-venv
~/soldering-venv/bin/pip install ai-edge-litert smbus2
mkdir -p ~/soldering_iron_safety_1/models    # then copy detect.tflite into it
```

**3. The Pi's Wi-Fi network.** The Pi broadcasts `solder-net` (2.4 GHz, because the plug can't use 5 GHz) and shares addresses on `10.43.0.x`. The password is asked for, not stored in this repo:

```bash
read -rsp "solder-net password (8+ characters): " SOLDER_NET_PASSWORD; echo
sudo nmcli connection add type wifi ifname wlan0 con-name solder-net autoconnect yes ssid solder-net \
  802-11-wireless.mode ap 802-11-wireless.band bg ipv4.method shared ipv4.addresses 10.43.0.1/24 ipv6.method disabled \
  wifi-sec.key-mgmt wpa-psk wifi-sec.psk "$SOLDER_NET_PASSWORD" wifi-sec.proto rsn wifi-sec.pairwise ccmp wifi-sec.group ccmp wifi-sec.pmf disable
sudo nmcli connection modify solder-net connection.autoconnect-priority 100
sudo nmcli connection up solder-net
```

**4. The plug.** Join the plug's own setup Wi-Fi (`ShellyPlugUSG4-…`) and open `http://192.168.33.1`. The Shelly app can also set the Wi-Fi over Bluetooth. Then:
1. **Scripts → Create script:** paste in `heartbeat_watchdog.js`, save, start it and turn on **Run on startup**. It should get ID 1 (`PLUG_SCRIPT_ID`).
2. **Settings → Wi-Fi → Wi-Fi 1:** network `solder-net`, static IP `10.43.0.5`, netmask `255.255.255.0`, gateway and DNS `10.43.0.1`.

Check it from the Pi:

```bash
ping -c 3 10.43.0.5
curl -s http://10.43.0.5/rpc/Script.List        # want "enable":true,"running":true
curl -s http://10.43.0.5/script/1/heartbeat     # want ok
```

**5. Test each part.**

```bash
cd ~/soldering_iron_safety_1
source ~/soldering-venv/bin/activate
python3 thermal.py        # 8x8 grid of temperatures
python3 display.py        # colour test, then a counter
python3 indicators.py     # each LED pattern with a beep
python3 buttons.py        # prints each press
python3 object_detect.py  # prints when a person arrives or leaves
python3 heartbeat.py      # "heartbeat ok" every 5 s
python3 plug.py           # turns the outlet on, then off
```

**6. Run at boot.** Save this as `/etc/systemd/system/soldering-iron.service`, adjusting the user and paths:

```ini
[Unit]
Description=Soldering iron automatic shut-off
After=NetworkManager.service network-online.target
Wants=network-online.target

[Service]
User=admin
WorkingDirectory=/home/admin/soldering_iron_safety_1
ExecStart=/home/admin/soldering-venv/bin/python3 -u main.py
KillSignal=SIGINT
TimeoutStopSec=15
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now soldering-iron
```

`KillSignal=SIGINT` makes stopping the service act like Ctrl+C, so `main.py` switches the plug off on the way out. `Restart=always` restarts it 5 s after a crash.

**Connecting to the Pi from a Linux laptop over Ethernet:** set the laptop's wired connection to share its connection (`nmcli connection modify "Wired connection 1" ipv4.method shared`, then `nmcli connection up "Wired connection 1"`). The Pi gets a `10.42.0.x` address and internet through the laptop; connect with `ssh admin@iron.local`.

## Running and maintenance

| What | Command |
|---|---|
| Watch the log live | `journalctl -u soldering-iron -f` (Ctrl+C stops watching, not the program) |
| Is it running? | `systemctl status soldering-iron --no-pager` |
| Update to the latest code | `cd ~/soldering_iron_safety_1 && git pull && sudo systemctl restart soldering-iron` |
| Run by hand instead | `sudo systemctl stop soldering-iron`, then `python3 main.py` in the venv |
| Hand back to the service | `sudo systemctl start soldering-iron` |
| Turn off autostart | `sudo systemctl disable --now soldering-iron` |

Stop the service before running `main.py` or any self-test by hand; two copies would fight over the camera and GPIO pins.

## What the screen, LEDs and buzzer mean

| State | Screen | LEDs | Buzzer |
|---|---|---|---|
| IDLE | "Ready" on green | Green | |
| ACTIVE | "Power ON" on orange | Amber | |
| STANDBY | "Standby: iron off" on blue | Amber | |
| AWAY | "Away: off in Ns" on orange | Amber blinking | 1 beep when it starts; fast beeps for the last 15 s |
| COOLING | "HOT! Don't touch" on dark red | Red while hot | 2 beeps when the power is cut |
| STOPPED | "STOPPED / Press reset" | Red slow blink | 1 long beep |
| FAULT | "FAULT: *reason* / Fix, then reset" on red | Red fast blink | Slow repeating beeps until reset |

The red LED is on whenever the thermal camera sees 50 °C or more. Pressing reset after a stop or fault gives one short beep. The second line of the screen shows the hottest temperature in view ("Heat 25C") and, while the outlet is on, the current flowing to the iron ("0.33A").

| Fault | Cause |
|---|---|
| `FAULT: plug` | No heartbeat answer for 10 s (after the 30 s start-up grace), or the plug refused a command twice in a row |
| `FAULT: thermal` | Thermal camera not answering on I²C |
| `FAULT: overheat` | Reading above 380 °C, which the sensor can't really measure, so it's treated as faulty |
| `FAULT: camera` | No picture for 15 s even after reconnecting, or the camera can't be opened |
| `FAULT: model` | `models/detect.tflite` is missing; the program shows this and exits |

## Final implementation decisions

What was built, compared with the CP2 architecture.

| Area | CP2 design | Final implementation |
|---|---|---|
| Is the iron on | K-type thermocouple + MAX31855 on the iron stand, OR plug power above P_on (30 s average) | The plug's measured current only: at least 0.02 A means on. Leaving with no current flowing puts the system in STANDBY instead of starting the countdown, even if the iron is still hot. Switching the iron off during the countdown cancels it. The thermal camera drives the hot warnings (COOLING screen, red LED) |
| Presence | USB webcam, HC-SR04 ultrasonic backup | USB webcam only, TFLite person detection on the Pi. No ultrasonic backup |
| Camera loss | Ultrasonic backup after 5 s, FAULT after 15 min | Camera read in a background thread so a stuck camera can't delay the heartbeats; it reconnects by itself (USB dropouts and ~10 s stalls were seen in testing); FAULT if no picture for 15 s |
| States and timing | Idle, Attended, Grace (3 min), Warning (2 min), Cut Off, Fault | IDLE, ACTIVE, STANDBY, AWAY (30 s: 15 s quiet + 15 s warning), COOLING, STOPPED, FAULT |
| Buttons | Reset only | Kill button (STOPPED) and reset button (clears STOPPED or FAULT) |
| After a restart | Start in Cut Off | Start in IDLE with the plug forced OFF; goes to COOLING if the iron is still hot |
| Cut-off check | Switch.GetStatus after switching off; FAULT if still on | Not implemented; relies on Switch.Set and the plug watchdog |
| Plug link | 5 s heartbeat, 20 s plug watchdog | Same: 5 s heartbeat, 20 s plug watchdog, FAULT on the Pi after 10 s without an answer. On/off commands are retried once before FAULT |
| Network | Private Pi-hosted 2.4 GHz network | `solder-net` hosted by the Pi (NetworkManager), plug on static IP 10.43.0.5 |
| Status output | 3 LEDs and a buzzer | Plus a 2.0" colour screen showing the state, countdown and temperature |
| LEDs | Green GPIO16, yellow GPIO20, red GPIO21 | Green GPIO17, amber GPIO27, red GPIO22 |
| Buzzer | Piezo on GPIO18 through an NPN transistor | Passive buzzer module on GPIO26, driven with a 2500 Hz PWM tone |
| Service | systemd with auto-restart and hardware watchdog | systemd with auto-restart; no hardware watchdog |

## Requirements traceability

Covers the requirements named in the CP2 architecture notes; the RTM owner should check the wording against the RTM.

| Req | How the final code meets it | Where |
|---|---|---|
| R2 | Buzzer warning for the last 15 s of the away countdown; stops when the person returns or the power is cut | `main.py` (AWAY, `WARN_TIME`), `indicators.py` |
| R3 | Iron power switched by the Shelly Plug US Gen4 over its local HTTP API | `plug.py`, `config.py` |
| R4 | Camera frames are processed in memory on the Pi; no frames are saved or sent anywhere, and the log holds only text | `object_detect.py` |
| R5 | Power cut 30 s after the person leaves while the iron is on; plug cuts power itself about 20 s after the Pi stops; camera loss cuts power after 15 s (FAULT) | `main.py`, `heartbeat.py`, `heartbeat_watchdog.js`, `object_detect.py` |

## Safety notes and known limitations

- **The plug watchdog is the last line of defence.** If `main.py` hangs, crashes or loses Wi-Fi, heartbeats stop and the plug switches the outlet off about 20 s after the last one. The plug also refuses to switch on while no heartbeats are arriving. Test this before relying on the system: stop the service with the outlet on and check that it goes off.
- **Every start begins with the plug off,** so a restart never turns the iron back on by itself.
- **Power the Pi from an outlet the plug doesn't switch.**
- **A welded relay isn't detected.** The code doesn't check that the outlet really turned off. `plug.get_status()` and `plug.get_power()` could be used to add that check.
- **Calibrate `IRON_ON_CURRENT` on the lab's irons.** While the outlet is on, the screen's second line shows the current flowing to the iron. Read it with the iron switched off, heating up, and idling at temperature, and set the threshold between the "off" reading and the lowest "on" reading. If it's too high, an idling iron could be treated as off and never be cut.
- **A hot iron that's switched off is left powered.** Only current decides, so leaving a switched-off hot iron goes to STANDBY with the outlet on. The red LED still shows it's hot.
- **The thermal camera sees everything in view.** Any object at 50 °C or more counts as a hot iron, and the 50 °C threshold should be checked against the lab's irons.
- **One workstation per system.** The camera and thermal camera watch a single bench.
- **No hardware watchdog.** systemd restarts the program if it crashes, but a frozen Pi relies on the plug watchdog.

## Troubleshooting

| Problem | Try |
|---|---|
| `FAULT: plug` right after a reboot | The plug took longer than 30 s to rejoin `solder-net`. Press reset; if it happens every boot, raise `PLUG_STARTUP_GRACE` |
| Plug not reachable | `nmcli connection show --active` should list `solder-net` on `wlan0`; check the plug is powered |
| `FAULT: thermal` | Check the I²C wiring; `i2cdetect -y 1` should show `69` (or `68`, then change `ADDRESS`) |
| Camera faults | `journalctl -u soldering-iron -b \| grep -i camera` shows dropouts and reconnects. `vcgencmd get_throttled` should say `0x0`; try another USB port or cable |
| Countdown doesn't start when leaving with the iron on | The iron's current is below `IRON_ON_CURRENT`; lower it (measure it as described in Safety notes) |
| Buzzer only clicks | Set `BUZZER_PASSIVE = True` |
| Buzzer sounds when it should be quiet | Set `BUZZER_ACTIVE_HIGH = False` |
| Screen upside down / colours wrong | Change `ROTATION` / `INVERT_COLOURS` in `display.py` |
| `externally-managed-environment` from pip | Install inside the venv: `source ~/soldering-venv/bin/activate` first |
