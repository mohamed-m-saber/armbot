#!/usr/bin/env python3

import rclpy
from rclpy.node import Node
import time
import math

from geometry_msgs.msg import PoseStamped
from moveit_msgs.srv import GetPositionIK
from cube_msgs.msg import ColorPoseStamped
from operation_handler import ServoControl


class FastIKPickAndPlace(Node):
    def __init__(self):
        super().__init__('fast_ik_pick_and_place')

        # ---------------- IK CLIENT ----------------
        self.ik_client = self.create_client(GetPositionIK, '/compute_ik')
        while not self.ik_client.wait_for_service(timeout_sec=1.0):
            self.get_logger().info('Waiting for /compute_ik service...')

        # ---------------- PARAMETERS ----------------
        self.approach_z = 0.20
        self.gripper_value = 430
        self.wrist_value =500

        self.pose_eps = 0.005        # 5 mm pose deadband
        self.ik_interval = 0.5       # seconds (IK cooldown)
        self.pulse_eps = 5           # servo deadband (pulse)

        self.last_pose = None
        self.last_ik_time = 0.0
        self.last_joint_names = None
        self.last_joint_positions = None
        self.last_pulses = None

        # ---------------- JOINT CONFIG ----------------
        self.joint_limits = [
            {'name': 'joint_one',   'reverse': False},
            {'name': 'joint_two',   'reverse': False},
            {'name': 'joint_three', 'reverse': True},
            {'name': 'joint_four',  'reverse': True},
            {'name': 'joint_five',  'reverse': False},
            {'name': 'joint_six',   'reverse': False},  # gripper
        ]

        self.pulse_per_degree = 1000.0 / 240.0

        # ---------------- SUBSCRIBER ----------------
        self.create_subscription(
            ColorPoseStamped,
            'detected_color_pose',
            self.color_pose_callback,
            10
        )

        self.get_logger().info('✅ FastIKPickAndPlace READY (stable mode)')

    # =====================================================
    # CALLBACK
    # =====================================================
    def color_pose_callback(self, msg):
        x, y = msg.pose.position.x, msg.pose.position.y

        # ---- Pose deadband ----
        if self.last_pose:
            dx = abs(x - self.last_pose[0])
            dy = abs(y - self.last_pose[1])
            if dx < self.pose_eps and dy < self.pose_eps:
                return

        # ---- IK cooldown ----
        now = time.time()
        if now - self.last_ik_time < self.ik_interval:
            return
        self.last_ik_time = now

        self.last_pose = (x, y)
        self.get_logger().info(f'📦 IK request @ ({x:.3f}, {y:.3f}, {self.approach_z:.3f})')

        ik_request = GetPositionIK.Request()
        ik_request.ik_request.group_name = 'arm'
        ik_request.ik_request.ik_link_name = 'ik_frame'
        ik_request.ik_request.timeout.sec = 1

        # ---- Seed IK with last solution (CRITICAL) ----
        if self.last_joint_names:
            ik_request.ik_request.robot_state.joint_state.name = self.last_joint_names
            ik_request.ik_request.robot_state.joint_state.position = self.last_joint_positions

        pose = PoseStamped()
        pose.header.frame_id = 'world'
        pose.pose.position.x = x
        pose.pose.position.y = y
        pose.pose.position.z = self.approach_z
        pose.pose.orientation.w = 1.0

        ik_request.ik_request.pose_stamped = pose

        future = self.ik_client.call_async(ik_request)
        future.add_done_callback(self.handle_ik_result)

    # =====================================================
    # IK RESULT
    # =====================================================
    def handle_ik_result(self, future):
        try:
            response = future.result()
            if response.error_code.val != 1:
                self.get_logger().error(f'❌ IK failed: {response.error_code.val}')
                return

            joint_state = response.solution.joint_state

            self.last_joint_names = joint_state.name
            self.last_joint_positions = joint_state.position

            self.send_to_servos(joint_state.name, joint_state.position)

        except Exception as e:
            self.get_logger().error(f'IK error: {e}')

    # =====================================================
    # SERVO UTILITIES
    # =====================================================
    def radians_to_pulse(self, rad):
        deg = math.degrees(rad)
        pulse = 500 + deg * self.pulse_per_degree
        return int(max(0, min(1000, pulse)))

    def send_to_servos(self, joint_names, positions):
        joint_map = dict(zip(joint_names, positions))
        servo_positions = []
        pulses = []

        for i, joint in enumerate(self.joint_limits):
            name = joint['name']

            if name == 'joint_six':
                pulse = self.gripper_value
            elif name == 'joint_five':
                pulse = self.wrist_value    
            elif name in joint_map:
                rad = joint_map[name]
                if joint['reverse']:
                    rad = -rad
                pulse = self.radians_to_pulse(rad)
            else:
                pulse = 500

            # ---- Servo deadband ----
            if self.last_pulses:
                if abs(pulse - self.last_pulses[i]) < self.pulse_eps:
                    pulse = self.last_pulses[i]

            servo_positions.append((i + 1, pulse))
            pulses.append(pulse)

        try:
            ServoControl.setMoreBusServoMove(servo_positions, 150)
            self.last_pulses = pulses
            self.get_logger().info(f'🟢 Servo pulses: {pulses}')
        except Exception as e:
            self.get_logger().error(f'Servo send failed: {e}')


# =====================================================
# MAIN
# =====================================================
def main(args=None):
    rclpy.init(args=args)
    node = FastIKPickAndPlace()
    rclpy.spin(node)
    node.destroy_node()
    rclpy.shutdown()


if __name__ == '__main__':
    main()
