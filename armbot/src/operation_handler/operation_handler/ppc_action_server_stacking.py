#!/usr/bin/env python3

import math
import rclpy
from rclpy.node import Node
import time

from geometry_msgs.msg import PoseStamped, Pose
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

        self.gripper_value = 330
        self.pick_z = 0.03
        self.approach_z = 0.22
        
        self.place_z = 0.02
        self.counter = 0.0
        self.stack_pose = None

        # Joint limits in radians. 'correction' is a per-joint multiplier
        # applied to the commanded radian value before it's converted to a
        # servo pulse — used to compensate for a joint whose linkage/servo
        # doesn't move 1:1 with the planned angle. Defaults to 1.0 (no
        # correction); only joint_four needs one on this robot, but any
        # joint can now have one without a code change.
        self.joint_limits = [
            {'name': 'joint_one', 'lower': -1.57, 'upper': 1.57, 'reverse': False, 'correction': 1.0},
            {'name': 'joint_two', 'lower': -1.12, 'upper': 1.12, 'reverse': False, 'correction': 1.0},
            {'name': 'joint_three', 'lower': -1.57, 'upper': 1.57, 'reverse': True, 'correction': 1.0},
            {'name': 'joint_four', 'lower': -1.57, 'upper': 1.57, 'reverse': True, 'correction': 1.48 / 1.57},
            {'name': 'joint_five', 'lower': -1.57, 'upper': 1.57, 'reverse': False, 'correction': 1.0},
            {'name': 'joint_six', 'lower': 0, 'upper': 1000, 'reverse': False, 'correction': 1.0},
        ]

        # Servo pulse range: 0-1000 where 1000 = 240 degrees
        self.pulse_per_degree = 1000.0 / 240.0
        
        self.get_logger().info("PickAndPlaceServer initialized - STACKING MODE")
        
    def add_workspace_obstacles(self):
        planning_scene = PlanningScene()
        planning_scene.is_diff = True

        boxes = [
            {'id': 'restricted_area_1', 'size': [1.0, 0.3, 1.0], 'pos': [0.82, 0.125, 0.5]},
            {'id': 'restricted_area_2', 'size': [1.0, 1.0, 0.1], 'pos': [-0.711, 0.1, 0.05]},
            {'id': 'restricted_area_3', 'size': [0.4, 0.2, 0.1], 'pos': [0.05, -0.70, 0.05]},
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
        self.get_logger().info("Added obstacles")

    async def execute_callback(self, goal_handle):
        color = goal_handle.request.color.lower()
        x, y, z = goal_handle.request.target_pose.position.x, goal_handle.request.target_pose.position.y, goal_handle.request.target_pose.position.z

        feedback = PickAndPlace.Feedback()

        def send_feedback(status):
            feedback.status = status
            goal_handle.publish_feedback(feedback)
            self.get_logger().info(f'📣 {status}')

        if self.counter == 0:
            self.stack_pose = {'x': x, 'y': y, 'rotation': z}
            send_feedback(f'Stack pose set: ({x:.3f}, {y:.3f})')
          

            self.counter += 1
            goal_handle.succeed()
            return PickAndPlace.Result(success=True, message=f"Stack pose set")

        if self.stack_pose is None:
            msg = "No stack pose"
            self.get_logger().warn(msg)
            goal_handle.abort()
            return PickAndPlace.Result(success=False, message=msg)
  
    
        home_wrist_angle = self.compute_wrist_angle(0.0, 0.0, 0.0)
        pick_wrist_angle = self.compute_wrist_angle(x, y, z)
        place_wrist_angle = self.compute_wrist_angle(self.stack_pose['x'], self.stack_pose['y'], self.stack_pose['rotation'])

        # PROPER ASYNC VERSION - uses await without spin_until_future_complete
        async def plan_and_wait(x, y, z, wrist_angle):
            pose_target = PoseStamped()
            pose_target.header.frame_id = 'world'
            pose_target.pose.position.x = x

            pose_target.pose.position.y = y
            pose_target.pose.position.z = z

            plan_request = MotionPlanRequest()
            plan_request.group_name = 'arm'
            # Raised from 0.3 -> 0.5 to match pick_and_place_server.py (the
            # color-sorting node), which is known to plan reliably. With
            # num_planning_attempts this high, 0.3s split across up to 2000
            # attempts leaves almost no time per attempt — too little for
            # the more constrained stacking poses (reaching down onto a
            # growing stack at a specific wrist angle), which is a likely
            # cause of "MoveGroup planning failed" on placement.
            plan_request.allowed_planning_time = 0.5
            plan_request.num_planning_attempts = 2000
            plan_request.goal_constraints.append(self.create_pose_constraint(pose_target))
            plan_request.max_velocity_scaling_factor = 1.0
            plan_request.max_acceleration_scaling_factor = 1.0

            move_goal = MoveGroup.Goal()
            move_goal.request = plan_request
            move_goal.planning_options.plan_only = False

            # Use await instead of spin_until_future_complete
            goal_handle_future = await self.move_group_client.send_goal_async(move_goal)
            
            if not goal_handle_future.accepted:
                raise RuntimeError("MoveGroup goal rejected.")

            result = await goal_handle_future.get_result_async()
            
            if result.result.error_code.val != 1:
                raise RuntimeError("MoveGroup planning failed.")

            trajectory = result.result.planned_trajectory.joint_trajectory
            joint_names = trajectory.joint_names

            if not trajectory.points:
                raise RuntimeError("Planned trajectory has no points.")

            for point in trajectory.points:
                positions = point.positions
                self.send_to_servos(joint_names, positions, wrist_angle)

        try:
            
            send_feedback("Home")
            await plan_and_wait(0.0, 0.0, self.approach_z, home_wrist_angle)

            send_feedback("Approach")
            await plan_and_wait(x, y, self.approach_z - 0.1, pick_wrist_angle)

            send_feedback("Descend")
            await plan_and_wait(x, y, self.pick_z, pick_wrist_angle)

            send_feedback("Grasp")
            time.sleep(0.5)
            self.send_gripper_command(540)
            await plan_and_wait(x, y, self.pick_z, pick_wrist_angle)

            send_feedback("Lift")
            await plan_and_wait(x, y, self.approach_z, pick_wrist_angle)

            if (x <= 0.085 and self.stack_pose['y'] > 0):
                send_feedback("Center")
                await plan_and_wait(0.085, 0.100, self.approach_z, pick_wrist_angle)
            #elif (x > 0.100 and self.stack_pose['y'] < 0):
                #send_feedback("Center")
                #await plan_and_wait(0.085, 0.100, self.approach_z , pick_wrist_angle)

            send_feedback("To stack")
            await plan_and_wait(self.stack_pose['x'], self.stack_pose['y'], self.approach_z, place_wrist_angle)
            
            
            send_feedback("To stack")
            await plan_and_wait(self.stack_pose['x'], self.stack_pose['y'], self.approach_z-0.10, place_wrist_angle)

            #self.stack_pose['x']=self.stack_pose['x']-(0.17-x)*1.8/0.17/100
        

            send_feedback("Lower")
            await plan_and_wait(self.stack_pose['x'], self.stack_pose['y'], self.place_z+0.04 + (self.counter * 0.03), place_wrist_angle)
            
            send_feedback("Lower")
            await plan_and_wait(self.stack_pose['x'], self.stack_pose['y'], self.place_z +0.02 + (self.counter * 0.03), place_wrist_angle)
            
            #if (x > 0):
            
            #self.place_z=self.place_z+0.005
                
            send_feedback("Lower")
            await plan_and_wait(self.stack_pose['x'], self.stack_pose['y'], self.place_z +0.01 + (self.counter * 0.03), place_wrist_angle)
          
                
            send_feedback("Lower")
            await plan_and_wait(self.stack_pose['x'], self.stack_pose['y'], self.place_z + (self.counter * 0.03), place_wrist_angle)

            send_feedback("Release")
            time.sleep(0.5)
            self.send_gripper_command(330)
            await plan_and_wait(self.stack_pose['x'], self.stack_pose['y'], self.place_z + (self.counter * 0.03), place_wrist_angle)

            send_feedback("Retract")
            await plan_and_wait(self.stack_pose['x'], self.stack_pose['y'], self.approach_z, place_wrist_angle)

            send_feedback("Return")
            await plan_and_wait(0.0, 0.0, self.approach_z, home_wrist_angle)

            self.counter += 1
            send_feedback(f'Done #{int(self.counter)}')

        except Exception as e:
            msg = f'❌ Failed: {str(e)}'
            self.get_logger().error(msg)
            goal_handle.abort()
            return PickAndPlace.Result(success=False, message=msg)

        goal_handle.succeed()
        return PickAndPlace.Result(success=True, message=f"{color} placed")

    def send_gripper_command(self, value):
        self.gripper_value = value
        self.get_logger().info(f'Gripper: {value}')

    def radians_to_pulse(self, radians: float) -> int:
        degrees = math.degrees(radians)
        center_pulse = 500
        pulse = center_pulse + (degrees * self.pulse_per_degree)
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
                # Per-joint mechanical correction factor (replaces the old
                # hardcoded `if name == 'joint_four': rad_val *= 1.48/1.57`)
                rad_val = rad_val * joint.get('correction', 1.0)
                pulse = self.radians_to_pulse(rad_val)
            else:
                pulse = 500
            
            servo_positions.append((i + 1, pulse))

        try:
            ServoControl.setMoreBusServoMove(servo_positions)
            pulses = [p[1] for p in servo_positions]
            self.get_logger().info(f"Servos: {pulses}")
        except Exception as e:
            self.get_logger().error(f"Servo error: {e}")

    def compute_wrist_angle(self, x, y, z):
        base_x, base_y = 0.0, 0.0
        try:
            trans = self.tf_buffer.lookup_transform('world', 'base_link', rclpy.time.Time())
            base_x, base_y = trans.transform.translation.x, trans.transform.translation.y
        except:
            pass
        dx, dy = x - base_x, y - base_y
        cube_rotation = z

        if cube_rotation >= 45:
            cube_rotation = cube_rotation - 90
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
