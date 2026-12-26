# Gas experiment: 3 nodes and 14 trials

## 1. Upload the nodes (folder `nodes_pio`)
Open `nodes_pio` in VS Code with PlatformIO. Plug in one board at a time.
In the blue bar at the bottom, choose the environment, then Upload:

| Board | Environment |
|---|---|
| Right side, 20 cm from the straws | `node1` |
| Left side, with the LCD and traffic light | `node2` |
| Middle, 33 cm from the straws | `node3` |

Wiring: MQ-2 on A1-A0, temperature/humidity on any I2C port, LCD on any I2C port,
traffic light on A2-A1. The fan board keeps its own code (`fan_control_pio`).

If the traffic light shows wrong colours: open the Monitor of node 2, type `t`, note the colour
of each combination, and correct the LIGHT_ numbers in `src/config.h`. If it does not work at
all, move it to port A3-A2 and set `PIN_LIGHT_1` to 4.

## 2. Prepare the laptop (folder `laptop`, once)
Open the folder in File Explorer, click the address bar, type `powershell`, press Enter:

    py -m venv .venv
    .venv\Scripts\python -m pip install -r requirements.txt

## 3. Check the readings
Connect all 3 nodes with USB cables (a USB hub is fine) and close every PlatformIO Monitor.

    .venv\Scripts\python run_trials.py --check

Hold alcohol near each sensor. The right node must rise. Ctrl+C stops it.

## 4. Run the trials
    .venv\Scripts\python run_trials.py

It waits for the warm-up (10 minutes after power-on) and then tells you what to do.
Positions are in `layout.png`. You can stop with Ctrl+C and continue later.
Results: `results\results.csv` and `results\raw.csv`.

## Wi-Fi instead of USB cables
1. Run `.venv\Scripts\python run_trials.py --wifi --check`. It prints LAPTOP_IP. Allow private
   networks if the Windows firewall asks.
2. Put the Wi-Fi name, password and that address in `nodes_pio/src/config.h`. The Wi-Fi must be
   2.4 GHz, and the laptop must be on the same network. Upload to all 3 nodes again.
3. Use `--wifi` in the commands above. The connection has no password, so use it at home only.
   Don't share `config.h` with your Wi-Fi password in it.
