# ArmBot — ROS 2 educational robot arm with AI, vision and voice control

Software for the Robox ArmBot, a desktop servo robot arm for robotics education. It runs on a
Raspberry Pi inside a Docker container (ROS 2 Jazzy). A Tkinter control panel lets students drive
the arm by hand, by joystick, by hand gestures, by colour and QR-code vision, or by talking to it.

<p>
  <img src="docs/armbot.jpg" width="42%" alt="ArmBot robot arm">
  <img src="docs/armbot_sorting.jpg" width="56%" alt="ArmBot sorting coloured cubes into bins">
</p>

▶️ **Video:** [ArmBot: educational robot arm for ROS 2, computer vision and human-AI interaction](https://www.youtube.com/watch?v=SC0Frqn6KsY)
· [Product page](https://robox-industries.com/products/armbot-pi)

## Features

- **ROS 2 Jazzy workspace** ([armbot/src](armbot/src)):
  - `robox_driver`: driver node for the serial servo bus.
  - `robox_arm`: URDF and meshes.
  - `robox_moveit_config`: MoveIt 2 configuration.
  - `robox_interfaces` and `cube_msgs`: actions, messages and services.
  - `operation_handler`: pick-and-place and stacking action servers, joystick control, and hand-gesture control (MediaPipe keypoint classifier).
  - `color_pose_publisher`: camera calibration, colour-cube and QR-code detection, and pose estimation.
- **AI mode** ([armbot/src/AI](armbot/src/AI)):
  - Speak or type a command such as *"put the red cube in the blue bin"* or *"how many cubes do you see?"*.
  - The camera finds the workspace and objects, and an LLM (through OpenRouter) turns the request into robot actions or an answer.
  - Spoken replies use edge-tts. The API key is read from the robot's config, never from the code.
- **Control panel** ([robox_robotic_arm_GUI](armbot/src/robox_robotic_arm_GUI)): a Tkinter app with modes for manual control, joystick, gesture, vision and AI.
- **Docker deployment:**
  - [Dockerfile](Dockerfile) builds the image; [build.sh](build.sh), [run.sh](run.sh) and [push.sh](push.sh) build, run and publish it.
  - `run.sh` passes the X11 display, camera, serial port and audio into the container.
  - A desktop shortcut starts everything with one click.
- **Remote access** ([web-access](web-access)): the robot's desktop in a browser through VNC, with a password.
- **Bluetooth auto-reconnect** for the gamepad ([bt-reconnect](bt-reconnect)).

## Tech

ROS 2 Jazzy · MoveIt 2 · Python · OpenCV · MediaPipe · Tkinter · Docker · Raspberry Pi (arm64) ·
OpenRouter LLM API · SpeechRecognition · edge-tts

## Run

Full Raspberry Pi setup: [RASPBERRY_PI_SETUP.md](RASPBERRY_PI_SETUP.md).

```bash
./build.sh                 # build the image
./run.sh                   # start the container with GUI, camera, serial and audio
```

For AI mode, put an OpenRouter key in `robot-config/openrouter_api_key` on the robot (see
[api_key.py](armbot/src/AI/api_key.py)).
