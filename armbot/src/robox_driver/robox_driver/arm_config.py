"""Per-robot arm configuration and joint-angle -> servo-pulse conversion.

Reads the same robot-config/arm_params.yaml as the pick-and-place servers and
converts angles exactly like they do (operation_handler/ppc_action_server.py),
so the arm moves identically in SDK mode and in the built-in modes.

SDK-only keys (all optional, defaults below):
    gripper_open_pulse:   330   # servo 6 pulse for "fully open"
    gripper_closed_pulse: 550   # servo 6 pulse for "fully closed"
    max_joint_speed:      1.0   # rad/s at speed = 1.0 (matches MoveIt joint_limits.yaml)
    default_speed:        0.5   # used when a command gives speed = 0
    workspace_z_min:      0.0   # lowest allowed target height for move_to (metres, world frame)
"""
import copy
import math
import os

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

# Servo IDs are 1-based in this order (servo 6 = gripper).
ARM_JOINTS = ['joint_one', 'joint_two', 'joint_three', 'joint_four', 'joint_five']
GRIPPER_SERVO_ID = 6

DEFAULT_CONFIG = {
    'pulse_per_degree': 1000.0 / 240.0,
    'joints': {
        'joint_one':   {'lower': -1.57, 'upper': 1.57, 'reverse': False, 'correction': 1.0},
        'joint_two':   {'lower': -1.12, 'upper': 1.12, 'reverse': False, 'correction': 1.0},
        'joint_three': {'lower': -1.57, 'upper': 1.57, 'reverse': True,  'correction': 1.0},
        'joint_four':  {'lower': -1.57, 'upper': 1.57, 'reverse': True,  'correction': 1.48 / 1.57},
        'joint_five':  {'lower': -1.57, 'upper': 1.57, 'reverse': False, 'correction': 1.0},
    },
    'gripper_open_pulse': 330,
    'gripper_closed_pulse': 550,
    'max_joint_speed': 1.0,
    'default_speed': 0.5,
    'workspace_z_min': 0.0,
}


def _deep_merge(base, override):
    result = dict(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


class ArmConfig:
    def __init__(self, data):
        self.data = data
        self.pulse_per_degree = float(data['pulse_per_degree'])
        self.joints = {name: data['joints'][name] for name in ARM_JOINTS}
        self.gripper_open_pulse = int(data['gripper_open_pulse'])
        self.gripper_closed_pulse = int(data['gripper_closed_pulse'])
        self.max_joint_speed = float(data['max_joint_speed'])
        self.default_speed = float(data['default_speed'])
        self.workspace_z_min = float(data['workspace_z_min'])

    @classmethod
    def load(cls, path, logger=None):
        """Load path over the defaults. A missing/broken file falls back to defaults (with a warning)."""
        data = copy.deepcopy(DEFAULT_CONFIG)
        if yaml is None:
            if logger:
                logger.warn('PyYAML not installed - using built-in arm defaults')
        elif not os.path.isfile(path):
            if logger:
                logger.warn(f'No arm config at {path} - using built-in arm defaults')
        else:
            try:
                with open(path, 'r') as f:
                    data = _deep_merge(data, yaml.safe_load(f) or {})
                if logger:
                    logger.info(f'Loaded arm config from {path}')
            except Exception as e:  # noqa: BLE001
                if logger:
                    logger.error(f'Failed to parse {path} ({e}) - using built-in arm defaults')
        return cls(data)

    def joint_limits(self, name):
        j = self.joints[name]
        return float(j['lower']), float(j['upper'])

    def joint_to_pulse(self, name, radians):
        """Same mapping as PickAndPlaceServer.send_to_servos: 500 = 0 rad."""
        j = self.joints[name]
        rad = -radians if j.get('reverse', False) else radians
        rad *= float(j.get('correction', 1.0))
        pulse = 500 + math.degrees(rad) * self.pulse_per_degree
        return int(max(0, min(1000, pulse)))

    def gripper_to_pulse(self, position):
        """position 0.0 (open) ... 1.0 (closed)."""
        position = max(0.0, min(1.0, position))
        return int(round(self.gripper_open_pulse
                         + position * (self.gripper_closed_pulse - self.gripper_open_pulse)))
