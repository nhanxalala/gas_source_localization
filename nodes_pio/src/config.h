#pragma once
// ---------------- settings you may change ----------------

// Wi-Fi. Leave WIFI_SSID empty to use only the USB cables.
#define WIFI_SSID  "Vy Thanh"
#define WIFI_PASS  "0903931287"
#define LAPTOP_IP  "192.168.100.207"   // run_trials.py --wifi prints the right address

// Traffic light: the two signals give 4 combinations (0 to 3). Type t in the Monitor
// of node 2 to see each one, then write the right numbers here. From Nadine, 25 Dec: 1 yellow, 2 green, 3 red.
#define LIGHT_OFF     0
#define LIGHT_GREEN   1
#define LIGHT_YELLOW  2
#define LIGHT_RED     3

// Gas = the MQ-2 rises this far above clean air. GUESS, set it after the 14 trials.
#define GAS_RISE_MV  100

// The LCD shows the zone model's answer for this long after the last message.
#define RESULT_VALID_MS  15000

// ---------------- wiring ----------------
#define PIN_MQ2      1    // port A1-A0, signal A0
#define PIN_LIGHT_1  2    // port A2-A1, signal A1  (port A3-A2: use 4)
#define PIN_LIGHT_2  3    // port A2-A1, signal A2
#define PIN_SDA      11   // I2C ports
#define PIN_SCL      12
