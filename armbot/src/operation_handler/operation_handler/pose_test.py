#!/usr/bin/env python3

import math
import rclpy
from rclpy.node import Node
import time
import threading

from geometry_msgs.msg import PoseStamped, Pose, Quaternion
from moveit_msgs.msg import MotionPlanRequest, Constraints, PositionConstraint, PlanningScene, CollisionObject
from moveit_msgs.action import MoveGroup
from cube_msgs.action import PickAndPlace
from rclpy.action import ActionServer, ActionClient
from shape_msgs.msg import SolidPrimitive
from tf2_ros import Buffer, TransformListener, LookupException, ConnectivityException, ExtrapolationException
from operation_handler import ServoControl


class PickAndPlaceServer(Node):
    def __init__(self):
        super().__init__('pick_and_place_server')

        self.move_group_client = ActionClient(self, MoveGroup, '/move_action')
        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(self.tf_buffer, self)

        
        self.move_group_client.wait_for_server()

        self.scene_publisher = self.create_publisher(PlanningScene, '/planning_scene', 10)

        self.gripper_value = 330
        self.pick_z = 0.015
        self.approach_z = 0.20
        self.place_z = 0.15

        self.predefined_xyz_poses = {
            'red':   {'x': -0.083, 'y':  0.330},
            'green': {'x':  0.151, 'y':  0.330},
            'blue':  {'x':  0.033, 'y':  0.330},
            'bina':  {'x':  0.033, 'y': -0.130},
            'binb':  {'x':  0.151, 'y': -0.130},
        }

        self.joint_limits = [
            {'name': 'joint_one',   'lower': -1.57, 'upper': 1.57, 'reverse': False},
            {'name': 'joint_two',   'lower': -1.12, 'upper': 1.12, 'reverse': False},
            {'name': 'joint_three', 'lower': -1.57, 'upper': 1.57, 'reverse': True},
            {'name': 'joint_four',  'lower': -1.57, 'upper': 1.57, 'reverse': True},
            {'name': 'joint_five',  'lower': -1.57, 'upper': 1.57, 'reverse': False},
            {'name': 'joint_six',   'lower':     0, 'upper': 1000, 'reverse': False},
        ]

        self.pulse_per_degree = 1000.0 / 240.0

        self.get_logger().info(
            "PickAndPlaceServer initialized – using BusServoControl with 0-1000 pulse range"
        )

    # ------------------------------------------------------------------ #
    #  MANUAL MOVE  –  call this from outside the node, e.g. __main__    #
    # ------------------------------------------------------------------ #

    async def _plan_and_execute(self, x, y, z, wrist_angle):
        """Internal helper: plan to (x, y, z) and stream joint positions to servos."""
        pose_target = PoseStamped()
        pose_target.header.frame_id = 'world'
        pose_target.pose.position.x = x 
        pose_target.pose.position.y = y
        pose_target.pose.position.z = z

        plan_request = MotionPlanRequest()
        plan_request.group_name = 'arm'
        plan_request.allowed_planning_time = 0.5
        plan_request.num_planning_attempts = 2000
        plan_request.goal_constraints.append(self.create_pose_constraint(pose_target))
        plan_request.max_velocity_scaling_factor = 1.0
        plan_request.max_acceleration_scaling_factor = 1.0

        move_goal = MoveGroup.Goal()
        move_goal.request = plan_request
        move_goal.planning_options.plan_only = False

        goal_handle_future = await self.move_group_client.send_goal_async(move_goal)
        if not goal_handle_future.accepted:
            raise RuntimeError("MoveGroup goal rejected.")

        result = await goal_handle_future.get_result_async()
        if result.result.error_code.val != 1:
            raise RuntimeError("MoveGroup planning failed.")

        trajectory = result.result.planned_trajectory.joint_trajectory
        if not trajectory.points:
            raise RuntimeError("Planned trajectory has no points.")

        joint_names = trajectory.joint_names
        for point in trajectory.points:
            self.send_to_servos(joint_names, point.positions, wrist_angle)

    async def manual_move(self, x: float, y: float, z: float):
        """
        Go to home (0, 0, approach_z) first, then move to the requested (x, y, z).
        Safe to call from asyncio (e.g. inside rclpy executor thread).
        """
        home_wrist  = self.compute_wrist_angle(0.0, 0.0, 0.0)
        target_wrist = self.compute_wrist_angle(x, y, z)

       # self.get_logger().info("▶  Moving to HOME position (0, 0, approach_z) …")
        #await self._plan_and_execute(0.0, 0.0, self.approach_z, home_wrist)
        #self.get_logger().info(f"▶  Moving to target ({x:.4f}, {y:.4f}, {z:.4f}) …")
        await self._plan_and_execute(x, y, z, target_wrist)
        self.get_logger().info("✔  Reached target.")



    # ------------------------------------------------------------------ #
    #  Servo helpers                                                       #
    # ------------------------------------------------------------------ #

    def send_gripper_command(self, value):
        self.gripper_value = value
        self.get_logger().info(f'Gripper command value set: {value}')

    def radians_to_pulse(self, radians: float) -> int:
        degrees = math.degrees(radians)
        center_pulse = 500
        pulse = center_pulse + (degrees * self.pulse_per_degree)
        return int(max(0, min(1000, pulse)))

    def degrees_to_pulse(self, degrees: float) -> int:
        pulse = degrees * self.pulse_per_degree
        return int(max(0, min(1000, pulse)))

    def send_to_servos(self, joint_names, positions, wrist_angle):
        joint_map = dict(zip(joint_names, positions))
        servo_positions = []

        for i, joint in enumerate(self.joint_limits):
            name = joint['name']

            if name == 'joint_six':
                pulse = self.gripper_value
            elif name == 'joint_five':
                pulse = self.radians_to_pulse(wrist_angle)
            
            elif name in joint_map:
                rad_val = joint_map[name]
                if joint['reverse']:
                    rad_val = -rad_val
                if name ==   'joint_four': 
                    rad_val = rad_val*(1.48/1.57)   
                pulse = self.radians_to_pulse(rad_val)
            else:
                pulse = 500

            servo_positions.append((i + 1, pulse))

        try:
            ServoControl.setMoreBusServoMove(servo_positions)
            pulses = [p[1] for p in servo_positions]
            self.get_logger().info(f"Sent servo pulses: {pulses}")
        except Exception as e:
            self.get_logger().error(f"Failed to send servo positions: {e}")

    def compute_wrist_angle(self, x, y, z):
        base_x, base_y = 0.0, 0.0
        try:
            trans = self.tf_buffer.lookup_transform(
                'world', 'base_link', rclpy.time.Time()
            )
            base_x = trans.transform.translation.x
            base_y = trans.transform.translation.y
        except (LookupException, ConnectivityException, ExtrapolationException):
            pass

        dx, dy = x - base_x, y - base_y
        cube_rotation = z

        if cube_rotation >= 45:
            cube_rotation -= 90

        return math.atan2(dy, dx) + math.radians(cube_rotation)

    def create_pose_constraint(self, pose_stamped):
        constraints = Constraints()
        pos_constraint = PositionConstraint()
        pos_constraint.header = pose_stamped.header
        pos_constraint.link_name = 'ik_frame'

        primitive = SolidPrimitive()
        primitive.type = SolidPrimitive.BOX
        primitive.dimensions = [0.001, 0.001, 0.001]

        pos_constraint.constraint_region.primitives.append(primitive)
        pos_constraint.constraint_region.primitive_poses.append(pose_stamped.pose)
        pos_constraint.weight = 1.0
        constraints.position_constraints.append(pos_constraint)
        return constraints

    def add_workspace_obstacles(self):
        planning_scene = PlanningScene()
        planning_scene.is_diff = True

        boxes = [
            {'id': 'restricted_area_1', 'size': [1.0, 0.3, 1.0], 'pos': [ 0.72,  0.125, 0.5]},
            {'id': 'restricted_area_2', 'size': [1.0, 1.0, 0.1], 'pos': [-0.711, 0.1,   0.05]},
            {'id': 'restricted_area_3', 'size': [0.4, 0.2, 0.1], 'pos': [ 0.05, -0.14,  0.05]},
            {'id': 'restricted_area_4', 'size': [0.4, 0.2, 0.1], 'pos': [ 0.05,  0.39,  0.05]},
        ]

        for box_info in boxes:
            box = CollisionObject()
            box.id = box_info['id']
            box.header.frame_id = 'world'

            primitive = SolidPrimitive()
            primitive.type = SolidPrimitive.BOX
            primitive.dimensions = box_info['size']

            box_pose = Pose()
            box_pose.position.x = box_info['pos'][0]
            box_pose.position.y = box_info['pos'][1]
            box_pose.position.z = box_info['pos'][2]

            box.primitives.append(primitive)
            box.primitive_poses.append(box_pose)
            box.operation = CollisionObject.ADD
            planning_scene.world.collision_objects.append(box)

        self.scene_publisher.publish(planning_scene)
        self.get_logger().info("Added 4 restricted areas to the planning scene.")


# ---------------------------------------------------------------------- #
#  Terminal input loop (runs in its own thread)                           #
# ---------------------------------------------------------------------- #

def terminal_input_loop(node: PickAndPlaceServer, executor):
    """
    Reads 'x y z' from stdin and schedules node.manual_move() on the
    rclpy executor thread.  Type 'q' or 'quit' to exit.
    """
    print("\n" + "=" * 55)
    print("  Manual move mode")
    print("  Enter target pose as:  x  y  z  (metres)")
    print("  Example:  0.15 0.20 0.10")
    print("  Type 'q' or 'quit' to exit")
    print("=" * 55 + "\n")

    while True:
        try:
            raw = input(">> ").strip()
        except (EOFError, KeyboardInterrupt):
            break

        if raw.lower() in ('q', 'quit', 'exit'):
            print("Exiting manual move mode.")
            break

        parts = raw.split()
        if len(parts) != 3:
            print("  ✗  Please enter exactly three numbers: x y z")
            continue

        try:
            x, y, z = float(parts[0]), float(parts[1]), float(parts[2])
        except ValueError:
            print("  ✗  Could not parse numbers – try again.")
            continue

        print(f"  →  Sending robot to ({x:.4f}, {y:.4f}, {z:.4f}) …")

        # Schedule the async coroutine on the rclpy executor
        future = executor.create_task(node.manual_move(x, y, z))

        # Block until the move finishes (poll every 50 ms)
        while not future.done():
            time.sleep(0.05)

        try:
            future.result()          # re-raises any exception from the coroutine
            print("  ✔  Move complete.\n")
        except Exception as exc:
            print(f"  ✗  Move failed: {exc}\n")


# ---------------------------------------------------------------------- #
#  Entry point                                                            #
# ---------------------------------------------------------------------- #

def main(args=None):
    rclpy.init(args=args)
    node = PickAndPlaceServer()

    # Use a MultiThreadedExecutor so the terminal thread and the node
    # callbacks can run concurrently.
    executor = rclpy.executors.MultiThreadedExecutor()
    executor.add_node(node)

    # Start the terminal input loop in a background thread
    input_thread = threading.Thread(
        target=terminal_input_loop,
        args=(node, executor),
        daemon=True,
    )
    input_thread.start()

    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
