# GPIO pin numbers (BCM numbering) for everything wired to the Pi.
#
# Fixed by the Pi's hardware, so they aren't set here:
#   SPI0 for the screen: MOSI GPIO10 (pin 19), SCLK GPIO11 (pin 23), CS CE0 GPIO8 (pin 24)
#   I2C1 for the thermal camera: SDA GPIO2 (pin 3), SCL GPIO3 (pin 5)

# GMT020-02 colour screen (the rest of its pins are the SPI pins above)
SCREEN_DC = 25      # physical pin 22
SCREEN_RESET = 5    # physical pin 29

# LEDs, each through a 330 ohm resistor
GREEN_LED = 17   # physical pin 11
AMBER_LED = 27   # physical pin 13
RED_LED = 22     # physical pin 15

# Buzzer module signal pin
BUZZER = 26                 # physical pin 37
BUZZER_ACTIVE_HIGH = True   # set to False if the buzzer sounds when it should be quiet
BUZZER_PASSIVE = True       # passive buzzer: needs a tone or it only clicks (False for an active buzzer)
BUZZER_TONE_HZ = 2500       # pitch of that tone; try between 2000 and 4000 for the loudest

# Buttons, each wired between the pin and ground
KILL_BUTTON = 23    # physical pin 16
RESET_BUTTON = 24   # physical pin 18
