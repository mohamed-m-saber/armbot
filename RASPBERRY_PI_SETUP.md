# Raspberry Pi OS Setup — Running the `armbot` Image

This is a from-scratch checklist for getting a fresh [Raspberry Pi OS](https://www.raspberrypi.com/software/operating-systems/)
install ready to build/run the `armbot` container with GUI, camera, serial,
and audio all working via `build.sh` / `run.sh` (and optionally a
double-click desktop shortcut).

## 0. Requirements

- **Raspberry Pi OS (64-bit)**, based on Debian Bookworm or newer. The
  32-bit ("armhf") image will not work — ROS 2 Jazzy and the pinned PyTorch
  wheels require a 64-bit ("arm64") userspace.
- A Pi with a desktop environment set up (this stack relies on the Pi's own
  X server for the GUI and its own PulseAudio session for audio). Headless
  setups can still build/run the container, but should skip the X11/audio
  bind mounts in `run.sh`.
- Physically connected hardware (USB serial adapter, camera, USB mic/speaker)
  should already be plugged in before running `run.sh`, since it detects
  devices at container-start time.

## 1. Flash and boot Raspberry Pi OS

Use [Raspberry Pi Imager](https://www.raspberrypi.com/software/) and select
**Raspberry Pi OS (64-bit)**. In the imager's advanced options, enable SSH
and set your username/password/Wi-Fi up front if you'll be doing this
headless.

After first boot, update the system:

```bash
sudo apt-get update && sudo apt-get full-upgrade -y
sudo reboot
```

## 2. Enable hardware interfaces

If the robotic arm or peripherals use the Pi's own GPIO serial (UART),
camera connector, or I2C, enable them via `raspi-config`:

```bash
sudo raspi-config
```

Go to **Interface Options** and enable whichever of the following apply:
- **Camera** (if using the Pi camera module, as opposed to a USB webcam)
- **Serial Port** (enable the hardware, disable the login shell over serial)
- **I2C** (if any peripheral boards use it)

Reboot after making changes.

## 3. Install Docker Engine

```bash
curl -fsSL https://get.docker.com -o get-docker.sh
sudo sh get-docker.sh
rm get-docker.sh
```

Add your user to the `docker` group — **required**, since `config.sh` runs
plain `docker` (no `sudo`):

```bash
sudo usermod -aG docker $USER
```

Log out and back in (or reboot) for the group change to take effect. You can
confirm it worked with `docker info` — if that fails with a permission
error, the group change hasn't taken effect yet (re-login again, or reboot).

Enable Docker to start automatically on boot, so the container (which is
started with `--restart unless-stopped`) comes back up after a power cycle:

```bash
sudo systemctl enable --now docker
```

## 4. Install X11 and audio utilities

The `run.sh` script uses `xhost` to grant the container access to the host's
X server, and mounts the host's PulseAudio socket for audio.

```bash
sudo apt-get install -y x11-xserver-utils pulseaudio pulseaudio-utils
```

Raspberry Pi OS's desktop image usually ships PulseAudio and X11 utilities
already; this step is mainly needed on **Raspberry Pi OS Lite** or a minimal
install.

Confirm you have a PulseAudio user session running:

```bash
systemctl --user status pulseaudio
```

If it's not running and you need audio, enable it:

```bash
systemctl --user enable --now pulseaudio
```

## 5. Install tmux and git (host-side convenience)

`tmux` itself only needs to exist *inside* the container (already handled by
the Dockerfile), but it's useful to have on the host too for debugging, and
you'll need `git` to pull the project:

```bash
sudo apt-get install -y git tmux
```

## 6. Get the project onto the Pi

```bash
git clone <your-repo-url> ~/armbot_docker
cd ~/armbot_docker
chmod +x build.sh run.sh push.sh config.sh entrypoint.sh install-shortcut.sh
```

Make sure `Dockerfile`, `armbot.sh`, `entrypoint.sh`, `config.sh`,
`build.sh`, `run.sh`, and the `armbot/` workspace folder (containing `src/`)
are all present in the same directory — they're the build context.
`push.sh`, `armbot.desktop`, `robox_icon.png`, and `install-shortcut.sh` are
used later (steps 7 and 9) and don't need to be in the build context, but
it's simplest to keep everything together.

> **Note:** the executable bit set above doesn't always survive file
> transfers (downloads, re-cloning, copying from another machine). If you
> ever hit `bash: ./build.sh: Permission denied`, just re-run the `chmod +x`
> line. To make it stick in git itself:
> `git update-index --chmod=+x build.sh run.sh push.sh config.sh entrypoint.sh install-shortcut.sh`

## 7. Get the image onto the Pi

Pick one:

**Option A — build directly on the Pi (recommended, avoids cross-arch issues):**

```bash
./build.sh
```

This can take a while the first time (ROS desktop + PyTorch are large), but
guarantees a native arm64 image.

**Option B — pull a pre-built image from Docker Hub:**

```bash
docker pull <dockerhub_user>/armbot:latest
docker tag <dockerhub_user>/armbot:latest armbot:latest
```

The `docker tag` step matches it to the local name `run.sh` expects
(`armbot:latest`, from `config.sh`). Make sure the pushed image was built
for `linux/arm64` — if it was built on an x86_64 machine, it must have been
built with `docker buildx build --platform linux/arm64 ...`, or it won't run
on the Pi.

## 8. Run the container

```bash
./run.sh
```

This creates and starts `armbot_container`, which (via `entrypoint.sh`)
automatically launches `main.py` inside a detached tmux session called
`armbot_app`.

To view the running GUI app's terminal output:

```bash
docker exec -it armbot_container tmux attach -t armbot_app
```

(Detach from tmux without stopping it with `Ctrl+b` then `d`.)

## 9. Install the desktop shortcut (optional)

If you want a double-click icon instead of running `./run.sh` from a
terminal each time, install the provided `.desktop` shortcut:

```bash
./install-shortcut.sh
```

This copies `robox_icon.png` next to `run.sh`, installs `armbot.desktop` to
both `~/Desktop/` and the applications menu (`~/.local/share/applications/`)
with the correct project path filled in automatically, and marks it trusted
if `gio` is available. If your desktop still refuses to launch it,
right-click the icon and choose **"Allow Launching"** once.

`install-shortcut.sh` finds the project directory automatically: it uses
its own folder if `run.sh` is right next to it (the normal case if you run
it from inside the cloned repo), otherwise falls back to `~/armbot_docker`.
If your project lives somewhere else entirely, point at it explicitly:

```bash
PROJECT_DIR=/path/to/armbot_docker ./install-shortcut.sh
```

## 10. Verify hardware access

Once the container is running, sanity-check that devices came through:

```bash
docker exec -it armbot_container ls -l /dev/ttyUSB* /dev/ttyACM* /dev/video* /dev/snd 2>/dev/null
```

If a device is missing, confirm it's plugged in and re-run `./run.sh`
(devices are detected fresh each time the container is recreated).

## 11. Use the robot without a monitor (remote screen)

The GUI must keep running on the Pi: it starts `ros2 launch` processes and uses
the Pi's camera and serial port. Other computers view and control the Pi's
screen remotely. Run these over SSH (`ssh <user>@<robot-ip>`).

**a. Keep a screen when no monitor is plugged in.** Raspberry Pi OS (labwc
desktop) creates no screen without a monitor, and raspi-config's "VNC
Resolution" option has no effect there. Force the HDMI port on instead (use
the port your monitor normally uses; on the Pi 5 here it is `HDMI-A-2`):

```bash
grep -q "video=HDMI-A-2" /boot/firmware/cmdline.txt || \
  sudo sed -i "1 s/\$/ video=HDMI-A-2:1280x1024@60D/" /boot/firmware/cmdline.txt
```

Also make sure the Pi boots to the desktop with auto-login
(`sudo raspi-config nonint do_boot_behaviour B4`).

**b. Browser page (recommended — works on any computer, nothing to install).**

```bash
cd ~/armbot_docker/web-access
./install.sh armbot-robox      # installs noVNC, renames the robot, prints the password
sudo reboot
# after the reboot — only needed when the robot was renamed:
cd ~/armbot_docker && DISPLAY=:0 ./run.sh
```

> **Why `run.sh` again after a rename:** the X display's login cookie is
> stored under the hostname, and a container started with `--network host`
> keeps the hostname it was created with. With the old name the GUI fails with
> `Authorization required` / `couldn't connect to display ":0"` (see
> `docker exec -it armbot_container tmux attach -t armbot_app`). Recreating
> the container fixes it for good.

Then, on any computer or tablet **on the same network**, open
`http://armbot-robox.local:6080` and enter the password. If `.local` names
don't resolve on that device, use the robot's IP instead
(`http://<robot-ip>:6080`; `hostname -I` on the Pi, or the router's device
list). Change the password any time with `./set-password.sh <new-password>`
(no restart needed).

How it works: a second, local-only VNC server (`127.0.0.1:5901`) feeds the
noVNC page that websockify serves on port 6080; the password is checked by
websockify. Both run as user services (`systemctl --user status
robox-web-vnc robox-web`) and start with the desktop login.

**c. Regular VNC client (optional).** `sudo raspi-config nonint do_vnc 0`
enables the standard VNC server on port 5900; connect with e.g. TigerVNC
(`vncviewer armbot-robox.local`) using the Pi's username and password.

**Moving to another router / Wi-Fi network:** the robot can only be reached
once it is on the new network. Either plug in an Ethernet cable, or add the new
Wi-Fi *before* moving (it is used automatically when in range):

```bash
sudo nmcli connection add type wifi ifname wlan0 con-name "<new-wifi>" \
  ssid "<new-wifi>" wifi-sec.key-mgmt wpa-psk wifi-sec.psk "<wifi-password>"
```

## 12. Game controller, speaker and microphone

**Pair once** (on the Pi, in a terminal or over SSH). Put the device in pairing
mode first (PS4 controller: hold **SHARE + PS** until the light flashes fast):

```bash
bluetoothctl scan on          # wait until the device appears, note its address
bluetoothctl pair    <address>
bluetoothctl trust   <address>   # "trust" = it may reconnect by itself later
bluetoothctl connect <address>
```

**After that it works at any time:**

- **Controller:** press the **PS** button; it reconnects by itself. It can be
  switched on before or after the robot app starts, because `run.sh` shares the
  whole `/dev/input` folder with the container (a controller that appears later
  is still seen). If you change `run.sh`, recreate the container with
  `DISPLAY=:0 ./run.sh`.
- **Speaker:** the user service `robox-bt-reconnect` (in `bt-reconnect/`) tries
  every 30 seconds to reconnect any trusted Bluetooth speaker that is switched
  on. The robot's sound goes to the speaker automatically when it's connected.
  Install it once:

  ```bash
  mkdir -p ~/.config/systemd/user
  cp ~/armbot_docker/bt-reconnect/robox-bt-reconnect.service ~/.config/systemd/user/
  systemctl --user daemon-reload
  systemctl --user enable --now robox-bt-reconnect.service
  ```

  Check it with `systemctl --user status robox-bt-reconnect`.

**USB microphone:** plug it in at any time. The robot software records from the
Pi's default mic through the sound system (ALSA `default` is routed to PipeWire
inside the container), so a mic plugged in later is used without restarting.
To choose which mic is the default (it is remembered):

```bash
pactl list short sources              # find the mic's name (alsa_input....)
pactl set-default-source <name>
```

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| GUI window doesn't appear | `xhost +local:docker` not applied, or `$DISPLAY` mismatch — confirm you're running `run.sh` from a logged-in desktop session |
| No audio | PulseAudio not running on host, or `/run/user/$(id -u)/pulse` missing — see step 4 |
| Serial/camera device not found in container | Device wasn't plugged in when `run.sh` ran, or `raspi-config` interface not enabled — see step 2 |
| `Error: image armbot:latest not found` | Run `./build.sh` first, or pull/tag an image per step 7 |
| Container doesn't survive a reboot | Confirm `docker` service is enabled (step 3) — the container itself has `--restart unless-stopped` already set |
| `bash: ./build.sh: Permission denied` | Executable bit missing — `chmod +x build.sh run.sh push.sh config.sh entrypoint.sh install-shortcut.sh` |
| `docker: permission denied` / `Error: can't talk to the Docker daemon` | Your user isn't in the `docker` group yet, or hasn't re-logged-in since being added — see step 3 |
| Speaker paired but silent / won't reconnect | Switch the speaker off and on, wait up to 30 s. If `pactl get-default-sink` still shows `auto_null` (or other devices see the speaker as "not set up"), the speaker forgot the pairing: put it in pairing mode, then `bluetoothctl remove <address>` and pair/trust/connect again (step 12) |
| Controller connected but arm doesn't react | Container was created with an old `run.sh` (`--device=/dev/input`) — re-run `DISPLAY=:0 ./run.sh`, or `docker restart armbot_container` as a quick fix |
| AI mode: `Error code: 401 ... User not found` | The OpenRouter API key is wrong or was revoked. Create a new key at openrouter.ai/keys and put it (only the key, one line) in `~/armbot_docker/robot-config/openrouter_api_key` on the robot, `chmod 600` it, then restart AI mode. The key is never stored in the code or the image |
| Desktop shortcut does nothing / greyed out | Not marked trusted — right-click it and choose "Allow Launching", or re-run `install-shortcut.sh` (it does this automatically via `gio`) |
