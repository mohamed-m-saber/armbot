#!/usr/bin/env python3

import math
import rclpy
from rclpy.node import Node
import time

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

        self.pick_and_place_action_server = ActionServer(
            self,
            PickAndPlace,
            'pick_and_place',
            self.execute_callback)

        self.move_group_client.wait_for_server()

        self.scene_publisher = self.create_publisher(PlanningScene, '/planning_scene', 10)
        self.add_workspace_obstacles()

        self.gripper_value = 430
        self.pick_z = 0.01
        self.approach_z = 0.20
        self.place_z = 0.15

        self.predefined_xyz_poses = {
            'red': {'x': -0.083, 'y': 0.330},
            'green': {'x': 0.151, 'y': 0.330},
            'blue': {'x': 0.033, 'y': 0.330},
            'bina': {'x': 0.033, 'y': -0.130},
            'binb': {'x': 0.151, 'y': -0.130},
        }


        # Joint limits in radians
        self.joint_limits = [
            {'name': 'joint_one', 'lower': -1.57, 'upper': 1.57, 'reverse': False},
            {'name': 'joint_two', 'lower': -1.12, 'upper': 1.12, 'reverse': False},
            {'name': 'joint_three', 'lower': -1.57, 'upper': 1.57, 'reverse': True},
            {'name': 'joint_four', 'lower': -1.57, 'upper': 1.57, 'reverse': True},
            {'name': 'joint_five', 'lower': -1.57, 'upper': 1.57, 'reverse': False},
            {'name': 'joint_six', 'lower': 0, 'upper': 1000, 'reverse': False},  # gripper pulse range
        ]

        # Servo pulse range: 0-1000 where 1000 = 240 degrees
        self.pulse_per_degree = 1000.0 / 240.0  # ~4.167 pulses per degree
        
        self.get_logger().info("PickAndPlaceServer initialized – using BusServoControl with 0-1000 pulse range")

    def add_workspace_obstacles(self):

        planning_scene = PlanningScene()
        planning_scene.is_diff = True

        #Define boxes: each with unique size [x, y, z] and position [x, y, z] (center in world frame)
        boxes = [
            {'id': 'restricted_area_1', 'size': [1.0, 0.3, 1.0], 'pos': [0.72, 0.125, 0.5]},
            {'id': 'restricted_area_2', 'size': [1.0, 1.0, 0.1], 'pos': [-0.711, 0.1, 0.05]},
            {'id': 'restricted_area_3', 'size': [0.4, 0.2, 0.1], 'pos': [0.05, -0.14, 0.05]},
            {'id': 'restricted_area_4', 'size': [0.4, 0.2, 0.1], 'pos': [0.05, 0.39, 0.05]},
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

    async def execute_callback(self, goal_handle):
        color = goal_handle.request.color.lower()
        if color not in self.predefined_xyz_poses:
            msg = f"No predefined bin pose for {color}"
            self.get_logger().warn(msg)
            goal_handle.abort()
            return PickAndPlace.Result(success=False, message=msg)

        x, y,z = goal_handle.request.target_pose.position.x, goal_handle.request.target_pose.position.y,goal_handle.request.target_pose.position.z
        bin_pose = self.predefined_xyz_poses[color]

        home_wrist_angle = self.compute_wrist_angle(0.0, 0.0,0.0)
        pick_wrist_angle = self.compute_wrist_angle(x, y,z)
        place_wrist_angle = 0

        feedback = PickAndPlace.Feedback()

        def send_feedback(status):
            feedback.status = status
            goal_handle.publish_feedback(feedback)
            self.get_logger().info(f'📣 {status}')

        send_feedback(f'Planning pick for {color} cube at ({x:.3f}, {y:.3f})')

        # FIXED: Changed to async function
        async def plan_and_wait(x, y, z, wrist_angle):
            pose_target = PoseStamped()
            pose_target.header.frame_id = 'world'
            pose_target.pose.position.x = x
            pose_target.pose.position.y = y
            pose_target.pose.position.z = z

            plan_request = MotionPlanRequest()
            plan_request.group_name = 'arm'
            plan_request.allowed_planning_time = 0.3  # increased for reliability
            plan_request.num_planning_attempts = 2000
            plan_request.goal_constraints.append(self.create_pose_constraint(pose_target))
            plan_request.max_velocity_scaling_factor = 1.0
            plan_request.max_acceleration_scaling_factor = 1.0

            move_goal = MoveGroup.Goal()
            move_goal.request = plan_request
            move_goal.planning_options.plan_only = True  # ✅ CHANGED: Plan only, execute manually

            # ✅ FIXED: Use await instead of rclpy.spin_until_future_complete
            goal_handle_future = await self.move_group_client.send_goal_async(move_goal)
            
            if not goal_handle_future.accepted:
                raise RuntimeError("MoveGroup goal rejected.")

            # ✅ FIXED: Use await instead of rclpy.spin_until_future_complete
            result = await goal_handle_future.get_result_async()
            
            if result.result.error_code.val != 1:
                raise RuntimeError("MoveGroup planning failed.")

            trajectory = result.result.planned_trajectory.joint_trajectory
            joint_names = trajectory.joint_names

            if not trajectory.points:
                raise RuntimeError("Planned trajectory has no points.")

            # ✅ Execute all trajectory points with timing
            for point in trajectory.points:
                positions = point.positions
                self.send_to_servos(joint_names, positions, wrist_angle)
                #time.sleep(0.02)  # Small delay between waypoints for smooth motion


        try:
            send_feedback("Moving to home position")
            await plan_and_wait(0.0, 0.0, self.approach_z, home_wrist_angle)

            send_feedback("Approaching pick position")
            await plan_and_wait(x, y, self.approach_z-0.16, pick_wrist_angle)

            send_feedback("Descending to pick")
            await plan_and_wait(x, y, self.pick_z, pick_wrist_angle)

            send_feedback("Grasping cube")
            self.send_gripper_command(550)
            await plan_and_wait(x, y, self.pick_z, pick_wrist_angle)

            send_feedback("Lifting cube")
            await plan_and_wait(x, y, self.approach_z+0.05, pick_wrist_angle)

            if (y<=0.125 and bin_pose['y']>0):
                send_feedback("Centering Cube")
                await plan_and_wait(0.105,0.125, self.approach_z+0.05, pick_wrist_angle)

            elif (y>0.125 and bin_pose['y']<0):
                send_feedback("Centering Cube")
                await plan_and_wait(0.105,0.125, self.approach_z+0.05, pick_wrist_angle)

            send_feedback("Moving to bin")
            await plan_and_wait(bin_pose['x'], bin_pose['y'], self.approach_z, place_wrist_angle)

            send_feedback("Lowering to bin")
            await plan_and_wait(bin_pose['x'], bin_pose['y'], self.place_z, place_wrist_angle)

            send_feedback("Releasing cube")
            self.send_gripper_command(430)
            await plan_and_wait(bin_pose['x'], bin_pose['y'], self.place_z, place_wrist_angle)

            send_feedback("Retracting")
            await plan_and_wait(bin_pose['x'], bin_pose['y'], self.approach_z, place_wrist_angle)

            send_feedback("Returning to home")
            await plan_and_wait(0.0, 0.0, self.approach_z, home_wrist_angle)

            goal_handle.succeed()
            return PickAndPlace.Result(success=True, message=f"{color.capitalize()} cube placed successfully.")

        except Exception as e:
            msg = f'❌ Pick and place failed: {str(e)}'
            self.get_logger().error(msg)
            goal_handle.abort()
            return PickAndPlace.Result(success=False, message=msg)

        

    def send_gripper_command(self, value):
        self.gripper_value = value
        self.get_logger().info(f'Gripper command value set: {value}')



    def radians_to_pulse(self, radians: float) -> int:
        """
        Convert radians to pulse value.
        0-1000 pulse range corresponds to 0-240 degrees
        Center position (500 pulse) = 120 degrees = 0 radians reference
        """
        # Convert radians to degrees
        degrees = math.degrees(radians)
        
        # Map to pulse (0-1000 = 0-240 degrees)
        # Center position: 500 pulse = 120 degrees = 0 radians reference
        center_pulse = 500
        pulse = center_pulse + (degrees * self.pulse_per_degree)
        
        # Clamp to valid range
        return int(max(0, min(1000, pulse)))

    def degrees_to_pulse(self, degrees: float) -> int:
        """
        Convert degrees to pulse value.
        0-1000 pulse range corresponds to 0-240 degrees
        Center position (500 pulse) = 120 degrees
        """
        # Direct mapping: 0 degrees = 0 pulse, 240 degrees = 1000 pulse
        pulse = degrees * self.pulse_per_degree
        
        # Clamp to valid range
        return int(max(0, min(1000, pulse)))

    def send_to_servos(self, joint_names, positions, wrist_angle):
        """Map joint positions (radians) directly to servo pulses (0-1000) and send via ServoControl"""
        joint_map = dict(zip(joint_names, positions))
        
        servo_positions = []
        
        for i, joint in enumerate(self.joint_limits):
            name = joint['name']
            
            if name == 'joint_six':
                # Gripper - use direct pulse value
                pulse = self.gripper_value
            elif name == 'joint_five':
                # Wrist rotation - wrist_angle is in DEGREES, convert to pulse
                pulse = self.radians_to_pulse(wrist_angle)
            elif name in joint_map:
                # Regular joint - joint angles are in RADIANS, convert to pulse
                rad_val = joint_map[name]
                
                # Apply reversal if needed
                if joint['reverse']:
                    rad_val = -rad_val
                
                # Convert radians to pulse
                pulse = self.radians_to_pulse(rad_val)
            else:
                # Default to center position (500 = 120 degrees)
                pulse = 500
            
            servo_positions.append((i + 1, pulse))  # Servo IDs are 1-indexed

        try:
            ServoControl.setMoreBusServoMove(servo_positions)  
            pulses = [p[1] for p in servo_positions]
            self.get_logger().info(f"Sent servo pulses: {pulses}")
        except Exception as e:
            self.get_logger().error(f"Failed to send servo positions: {e}")

    def compute_wrist_angle(self, x, y, z):
        base_x, base_y = 0.0, 0.0
        try:
            trans = self.tf_buffer.lookup_transform('world', 'base_link', rclpy.time.Time())
            base_x, base_y = trans.transform.translation.x, trans.transform.translation.y
        except (LookupException, ConnectivityException, ExtrapolationException):
            pass
        dx, dy = x - base_x, y - base_y
        cube_rotation = z

        if cube_rotation >= 45:
            cube_rotation = cube_rotation - 90
            angle = math.atan2(dy, dx) + math.radians(cube_rotation)
        else:
            angle = math.atan2(dy, dx) + math.radians(cube_rotation)
        return angle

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


def main(args=None):
    rclpy.init(args=args)
    node = PickAndPlaceServer()
    rclpy.spin(node)
    node.destroy_node()
    rclpy.shutdown()


if __name__ == '__main__':
    main()
