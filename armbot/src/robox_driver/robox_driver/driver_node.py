#!/usr/bin/env python3
"""Robox arm SDK driver.

The ONLY process that talks to the arm hardware (servo bus) and the camera
while SDK mode runs. It exposes the public API (package robox_interfaces):

  Actions   /robox/move_joints   robox_interfaces/action/MoveJoints
            /robox/move_to       robox_interfaces/action/MoveTo
  Services  /robox/set_gripper   robox_interfaces/srv/SetGripper
            /robox/home          std_srvs/srv/Trigger
            /robox/stop          std_srvs/srv/Trigger
  Topics    /robox/status                          robox_interfaces/msg/ArmStatus
            /robox/joint_states                    sensor_msgs/msg/JointState
            /robox/camera/image_raw/compressed     sensor_msgs/msg/CompressedImage
            detection_feed                         sensor_msgs/msg/Image (GUI camera panel)

How motion works: MoveIt runs with a simulated (mock) ros2_control arm. Every
motion - joint moves and MoveIt-planned moves alike - is executed on that
simulated arm_controller, and this node mirrors its /joint_states to the real
servos at `servo_rate_hz`. So MoveIt's idea of where the arm is always matches
what the servos were told, and the real arm follows the planned trajectory
over time at the planned speed.
"""
import math
import threading
import time

import rclpy
from rclpy.action import ActionClient, ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup, ReentrantCallbackGroup
from rclpy.executors import ExternalShutdownException, MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy

from builtin_interfaces.msg import Duration
from control_msgs.action import FollowJointTrajectory
from moveit_msgs.action import MoveGroup
from moveit_msgs.msg import (BoundingVolume, Constraints, JointConstraint,
                             MotionPlanRequest, MoveItErrorCodes, PositionConstraint)
from geometry_msgs.msg import Pose
from sensor_msgs.msg import CompressedImage, Image, JointState
from shape_msgs.msg import SolidPrimitive
from std_msgs.msg import String
from std_srvs.srv import Trigger
from trajectory_msgs.msg import JointTrajectory, JointTrajectoryPoint

from robox_interfaces.action import MoveJoints, MoveTo
from robox_interfaces.msg import ArmStatus
from robox_interfaces.srv import SetGripper

from robox_driver.arm_config import ARM_JOINTS, GRIPPER_SERVO_ID, ArmConfig

# MoveIt error codes -> readable messages for SDK users.
MOVEIT_ERRORS = {
    MoveItErrorCodes.PLANNING_FAILED: 'no path found to that position',
    MoveItErrorCodes.INVALID_MOTION_PLAN: 'invalid motion plan',
    MoveItErrorCodes.CONTROL_FAILED: 'execution failed',
    MoveItErrorCodes.TIMED_OUT: 'planning timed out',
    MoveItErrorCodes.PREEMPTED: 'stopped',
    MoveItErrorCodes.GOAL_IN_COLLISION: 'target is in collision',
    MoveItErrorCodes.GOAL_CONSTRAINTS_VIOLATED: 'target violates constraints',
    MoveItErrorCodes.NO_IK_SOLUTION: 'position is out of reach',
}


class MotionError(Exception):
    pass


class RoboxDriver(Node):
    def __init__(self):
        super().__init__('robox_driver')

        p = self.declare_parameter
        self.config_file = p('config_file', '/home/armbot/armbot/robot-config/arm_params.yaml').value
        self.serial_port = p('serial_port', '/dev/ttyAMA0').value
        self.baudrate = p('baudrate', 9600).value
        self.servo_rate_hz = float(p('servo_rate_hz', 20.0).value)
        self.camera_device = p('camera_device', 0).value
        self.camera_width = p('camera_width', 1280).value
        self.camera_height = p('camera_height', 720).value
        self.camera_fps = float(p('camera_fps', 15.0).value)
        self.jpeg_quality = p('jpeg_quality', 80).value
        self.gui_feed = p('gui_feed', True).value
        self.enable_camera = p('enable_camera', True).value

        self.cfg = ArmConfig.load(self.config_file, self.get_logger())
        self.cb = ReentrantCallbackGroup()

        # --- state (guarded by self._lock) -------------------------------
        self._lock = threading.Lock()
        self._joints = {j: 0.0 for j in ARM_JOINTS}   # latest simulated arm state
        self._have_joint_states = False
        self._gripper = 0.0
        self._motion_active = False
        self._stop_requested = False
        self._client_goals = []                       # JTC / MoveGroup goal handles in flight
        self._state = 'starting'
        self._message = ''
        self._last_pulses = None
        self._camera_ready = False

        # --- hardware ------------------------------------------------------
        self.bus = None
        try:
            from robox_driver.servo_bus import ServoBus
            self.bus = ServoBus(self.serial_port, self.baudrate)
            self.get_logger().info(f'Servo bus open on {self.serial_port} @ {self.baudrate}')
        except Exception as e:  # noqa: BLE001
            self._set_error(f'Cannot open servo bus {self.serial_port}: {e}')

        # --- motion backends ------------------------------------------------
        self.jtc = ActionClient(self, FollowJointTrajectory,
                                '/arm_controller/follow_joint_trajectory', callback_group=self.cb)
        self.move_group = ActionClient(self, MoveGroup, '/move_action', callback_group=self.cb)
        self.exec_event_pub = self.create_publisher(String, '/trajectory_execution_event', 10)
        self.create_subscription(JointState, '/joint_states', self._on_joint_states, 20,
                                 callback_group=self.cb)

        # --- public API -----------------------------------------------------
        self._action_servers = [
            ActionServer(self, action_type, name, execute_callback=execute,
                         goal_callback=self._on_goal, cancel_callback=lambda _g: CancelResponse.ACCEPT,
                         callback_group=self.cb)
            for name, action_type, execute in (('/robox/move_joints', MoveJoints, self._exec_move_joints),
                                               ('/robox/move_to', MoveTo, self._exec_move_to))]
        self.create_service(SetGripper, '/robox/set_gripper', self._srv_set_gripper, callback_group=self.cb)
        self.create_service(Trigger, '/robox/home', self._srv_home, callback_group=self.cb)
        self.create_service(Trigger, '/robox/stop', self._srv_stop, callback_group=self.cb)

        self.status_pub = self.create_publisher(ArmStatus, '/robox/status', 10)
        self.joint_pub = self.create_publisher(JointState, '/robox/joint_states', 10)
        self.create_timer(1.0 / self.servo_rate_hz, self._servo_tick,
                          callback_group=MutuallyExclusiveCallbackGroup())
        self.create_timer(0.1, self._publish_state, callback_group=self.cb)

        # --- camera ----------------------------------------------------------
        cam_qos = QoSProfile(reliability=ReliabilityPolicy.BEST_EFFORT, history=HistoryPolicy.KEEP_LAST,
                             depth=1, durability=DurabilityPolicy.VOLATILE)
        self.jpeg_pub = self.create_publisher(CompressedImage, '/robox/camera/image_raw/compressed', cam_qos)
        self.gui_pub = self.create_publisher(Image, 'detection_feed', cam_qos) if self.gui_feed else None
        self._cam_stop = threading.Event()
        self._cam_thread = None
        if self.enable_camera:
            self._cam_thread = threading.Thread(target=self._camera_loop, daemon=True)
            self._cam_thread.start()

        # Open the gripper on start (the arm itself is synced on the first /joint_states).
        self._send_gripper(0.0, 1000)
        self.get_logger().info('Robox SDK driver started')

    # ======================================================================
    # Helpers
    # ======================================================================
    def _set_error(self, msg):
        self.get_logger().error(msg)
        with self._lock:
            self._state = 'error'
            self._message = msg

    def _motion_ready(self):
        return self._have_joint_states and self.jtc.server_is_ready() and self.move_group.server_is_ready()

    def _speed(self, speed):
        if not math.isfinite(speed) or speed <= 0.0:
            speed = self.cfg.default_speed
        return min(speed, 1.0)

    def _current_joints(self):
        with self._lock:
            return [self._joints[j] for j in ARM_JOINTS]

    def _wait(self, future, timeout, on_tick=None):
        """Block this (worker) thread until future is done; other executor threads keep running."""
        deadline = time.monotonic() + timeout
        while not future.done():
            if time.monotonic() > deadline:
                raise MotionError('timed out waiting for the motion system')
            if on_tick:
                on_tick()
            time.sleep(0.02)
        return future.result()

    def _begin_motion(self):
        with self._lock:
            if self._motion_active:
                raise MotionError('arm is busy with another motion (call stop first)')
            if self._state == 'error' and self.bus is None:
                raise MotionError(self._message)
            self._motion_active = True
            self._stop_requested = False
            self._state = 'moving'
            self._message = ''

    def _end_motion(self, ok, msg):
        with self._lock:
            self._motion_active = False
            self._client_goals.clear()
            if self._stop_requested:
                self._state = 'stopped'
            elif self._state != 'error' or self.bus is not None:
                self._state = 'idle'
            self._message = '' if ok else msg

    # ======================================================================
    # Servo mirroring
    # ======================================================================
    def _on_joint_states(self, msg):
        with self._lock:
            for name, pos in zip(msg.name, msg.position):
                if name in self._joints:
                    self._joints[name] = pos
            if not self._have_joint_states:
                self._have_joint_states = True
                self.get_logger().info('Receiving /joint_states - mirroring arm to servos')

    def _servo_tick(self):
        if self.bus is None or not self._have_joint_states:
            return
        joints = self._current_joints()
        pulses = [self.cfg.joint_to_pulse(name, rad) for name, rad in zip(ARM_JOINTS, joints)]
        if pulses == self._last_pulses:
            return
        # First command after start: move slowly to the synced pose.
        move_ms = 2000 if self._last_pulses is None else int(1500 / self.servo_rate_hz)
        try:
            self.bus.move(list(zip(range(1, len(pulses) + 1), pulses)), move_ms)
            self._last_pulses = pulses
        except Exception as e:  # noqa: BLE001
            self._set_error(f'Servo bus write failed: {e}')

    def _send_gripper(self, position, move_ms):
        if self.bus is None:
            raise MotionError('servo bus not available')
        self.bus.move([(GRIPPER_SERVO_ID, self.cfg.gripper_to_pulse(position))], move_ms)
        with self._lock:
            self._gripper = max(0.0, min(1.0, position))

    # ======================================================================
    # Motion primitives (blocking, run in executor worker threads)
    # ======================================================================
    def _check_joint_targets(self, positions):
        if len(positions) != len(ARM_JOINTS):
            raise MotionError(f'expected {len(ARM_JOINTS)} joint positions, got {len(positions)}')
        for name, value in zip(ARM_JOINTS, positions):
            lower, upper = self.cfg.joint_limits(name)
            if not math.isfinite(value) or not (lower - 1e-6 <= value <= upper + 1e-6):
                raise MotionError(f'{name} = {value:.3f} rad is outside its limits [{lower:.2f}, {upper:.2f}]')

    def _run_client_goal(self, client, goal, timeout, cancel_check, on_feedback=None, on_tick=None):
        if not client.wait_for_server(timeout_sec=2.0):
            raise MotionError('motion system is not ready yet (still starting?)')
        handle = self._wait(client.send_goal_async(goal, feedback_callback=on_feedback), 10.0)
        if not handle.accepted:
            raise MotionError('motion rejected by the controller')
        with self._lock:
            self._client_goals.append(handle)

        def tick():
            if on_tick:
                on_tick()
            if cancel_check():
                self._stop_motion()

        return self._wait(handle.get_result_async(), timeout, tick)

    def _move_joints(self, positions, speed, cancel_check, on_progress=None):
        self._check_joint_targets(positions)
        start = self._current_joints()
        travel = max(abs(t - s) for t, s in zip(positions, start))
        duration = max(travel / (self.cfg.max_joint_speed * self._speed(speed)), 0.5)

        traj = JointTrajectory(joint_names=list(ARM_JOINTS))
        secs = int(duration)
        traj.points = [JointTrajectoryPoint(
            positions=[float(x) for x in positions], velocities=[0.0] * len(ARM_JOINTS),
            time_from_start=Duration(sec=secs, nanosec=int((duration - secs) * 1e9)))]
        goal = FollowJointTrajectory.Goal(trajectory=traj)

        t0 = time.monotonic()

        def tick():
            if on_progress:
                on_progress(min((time.monotonic() - t0) / duration, 1.0))

        result = self._run_client_goal(self.jtc, goal, duration + 15.0, cancel_check, on_tick=tick)
        if self._stop_requested:
            raise MotionError('stopped')
        if result.result.error_code != FollowJointTrajectory.Result.SUCCESSFUL:
            raise MotionError(f'controller error {result.result.error_code}: {result.result.error_string}')

    def _move_to(self, position, wrist, speed, cancel_check, on_status=None):
        if not all(math.isfinite(v) for v in (position.x, position.y, position.z)):
            raise MotionError('position must be finite numbers')
        if position.z < self.cfg.workspace_z_min:
            raise MotionError(f'z = {position.z:.3f} m is below the allowed minimum {self.cfg.workspace_z_min:.3f} m')
        if not math.isfinite(wrist):
            wrist = self._current_joints()[ARM_JOINTS.index('joint_five')]
        lower, upper = self.cfg.joint_limits('joint_five')
        if not lower <= wrist <= upper:
            raise MotionError(f'wrist = {wrist:.3f} rad is outside its limits [{lower:.2f}, {upper:.2f}]')
        speed = self._speed(speed)

        # Same position-only goal as the pick-and-place servers, plus the wrist angle.
        region = BoundingVolume()
        region.primitives.append(SolidPrimitive(type=SolidPrimitive.BOX, dimensions=[0.001, 0.001, 0.001]))
        target = Pose()
        target.position = position
        target.orientation.w = 1.0
        region.primitive_poses.append(target)
        pc = PositionConstraint(link_name='ik_frame', constraint_region=region, weight=1.0)
        pc.header.frame_id = 'world'
        jc = JointConstraint(joint_name='joint_five', position=float(wrist),
                             tolerance_above=0.01, tolerance_below=0.01, weight=1.0)

        req = MotionPlanRequest(group_name='arm', num_planning_attempts=5, allowed_planning_time=2.0,
                                max_velocity_scaling_factor=speed, max_acceleration_scaling_factor=speed)
        req.goal_constraints.append(Constraints(position_constraints=[pc], joint_constraints=[jc]))
        goal = MoveGroup.Goal(request=req)
        goal.planning_options.plan_only = False

        def feedback(fb):
            if on_status and fb.feedback.state:
                on_status(fb.feedback.state)

        result = self._run_client_goal(self.move_group, goal, 60.0, cancel_check, on_feedback=feedback)
        if self._stop_requested:
            raise MotionError('stopped')
        code = result.result.error_code.val
        if code != MoveItErrorCodes.SUCCESS:
            where = f'({position.x:.3f}, {position.y:.3f}, {position.z:.3f})'
            if code in (MoveItErrorCodes.FAILURE, MoveItErrorCodes.PLANNING_FAILED,
                        MoveItErrorCodes.NO_IK_SOLUTION, MoveItErrorCodes.TIMED_OUT):
                raise MotionError(f'cannot reach {where}: out of reach for the arm, '
                                  f'or no path with this wrist angle')
            raise MotionError(MOVEIT_ERRORS.get(code, f'MoveIt error {code}') + f' {where}')

    def _stop_motion(self):
        with self._lock:
            self._stop_requested = True
            handles = list(self._client_goals)
        # MoveIt: stop trajectory execution; controller: cancel -> it holds its current position.
        self.exec_event_pub.publish(String(data='stop'))
        for handle in handles:
            handle.cancel_goal_async()

    # ======================================================================
    # Public API callbacks
    # ======================================================================
    def _on_goal(self, _goal_request):
        with self._lock:
            busy = self._motion_active
        if busy or not self._motion_ready() or self.bus is None:
            return GoalResponse.REJECT
        return GoalResponse.ACCEPT

    def _exec_move_joints(self, goal_handle):
        req = goal_handle.request
        fb = MoveJoints.Feedback()

        def progress(value):
            fb.progress = value
            goal_handle.publish_feedback(fb)

        return self._run_action(goal_handle, MoveJoints.Result(),
                                lambda: self._move_joints(list(req.positions), req.speed,
                                                          lambda: goal_handle.is_cancel_requested, progress))

    def _exec_move_to(self, goal_handle):
        req = goal_handle.request
        fb = MoveTo.Feedback()

        def status(text):
            fb.status = text
            goal_handle.publish_feedback(fb)

        return self._run_action(goal_handle, MoveTo.Result(),
                                lambda: self._move_to(req.position, req.wrist, req.speed,
                                                      lambda: goal_handle.is_cancel_requested, status))

    def _run_action(self, goal_handle, result, motion):
        try:
            self._begin_motion()
        except MotionError as e:
            goal_handle.abort()
            result.success, result.message = False, str(e)
            return result
        ok, msg = True, 'done'
        try:
            motion()
        except MotionError as e:
            ok, msg = False, str(e)
        except Exception as e:  # noqa: BLE001
            ok, msg = False, f'internal error: {e}'
            self.get_logger().error(msg)
        finally:
            self._end_motion(ok, msg)

        result.success, result.message = ok, msg
        result.joint_positions = self._current_joints()
        if ok:
            goal_handle.succeed()
        elif goal_handle.is_cancel_requested:
            goal_handle.canceled()
        else:
            goal_handle.abort()
        return result

    def _srv_set_gripper(self, request, response):
        position = request.position
        if not math.isfinite(position) or not 0.0 <= position <= 1.0:
            response.success, response.message = False, 'position must be between 0.0 (open) and 1.0 (closed)'
            return response
        duration = request.duration if math.isfinite(request.duration) and request.duration > 0 else 0.5
        duration = min(duration, 10.0)
        try:
            self._send_gripper(position, int(duration * 1000))
            time.sleep(duration)
            response.success, response.message = True, 'done'
        except Exception as e:  # noqa: BLE001
            response.success, response.message = False, str(e)
        return response

    def _srv_home(self, _request, response):
        if not self._motion_ready():
            response.success, response.message = False, 'motion system is not ready yet (still starting?)'
            return response
        try:
            self._begin_motion()
        except MotionError as e:
            response.success, response.message = False, str(e)
            return response
        ok, msg = True, 'done'
        try:
            self._move_joints([0.0] * len(ARM_JOINTS), 0.0, lambda: False)
        except MotionError as e:
            ok, msg = False, str(e)
        finally:
            self._end_motion(ok, msg)
        response.success, response.message = ok, msg
        return response

    def _srv_stop(self, _request, response):
        self._stop_motion()
        with self._lock:
            if not self._motion_active:
                self._state = 'stopped' if self._state != 'error' else self._state
        response.success, response.message = True, 'stop sent'
        return response

    # ======================================================================
    # State publishing
    # ======================================================================
    def _publish_state(self):
        now = self.get_clock().now().to_msg()
        with self._lock:
            joints = [self._joints[j] for j in ARM_JOINTS]
            gripper = self._gripper
            if self._state == 'starting' and self._motion_ready():
                self._state = 'idle'
            state, message = self._state, self._message

        js = JointState(name=list(ARM_JOINTS) + ['gripper'], position=joints + [gripper])
        js.header.stamp = now
        self.joint_pub.publish(js)

        st = ArmStatus(state=state, joint_names=list(ARM_JOINTS), joint_positions=joints,
                       gripper=gripper, motion_ready=self._motion_ready(),
                       camera_ready=self._camera_ready, message=message)
        st.header.stamp = now
        self.status_pub.publish(st)

    # ======================================================================
    # Camera
    # ======================================================================
    def _camera_loop(self):
        import cv2
        from cv_bridge import CvBridge
        bridge = CvBridge()
        period = 1.0 / max(self.camera_fps, 1.0)
        cap = None
        while not self._cam_stop.is_set():
            if cap is None or not cap.isOpened():
                cap = cv2.VideoCapture(self.camera_device, cv2.CAP_V4L2)
                if not cap.isOpened():
                    self._camera_ready = False
                    self.get_logger().warn(f'Cannot open camera {self.camera_device}, retrying in 5 s',
                                           throttle_duration_sec=60.0)
                    self._cam_stop.wait(5.0)
                    continue
                cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG'))
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.camera_width)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.camera_height)
                self.get_logger().info(f'Camera {self.camera_device} open at '
                                       f'{int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))}x'
                                       f'{int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))}')
            t0 = time.monotonic()
            ok, frame = cap.read()
            if not ok:
                self._camera_ready = False
                cap.release()
                cap = None
                self._cam_stop.wait(1.0)
                continue
            self._camera_ready = True
            stamp = self.get_clock().now().to_msg()
            try:
                if self.jpeg_pub.get_subscription_count() > 0:
                    ok, jpg = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, int(self.jpeg_quality)])
                    if ok:
                        msg = CompressedImage(format='jpeg', data=jpg.tobytes())
                        msg.header.stamp, msg.header.frame_id = stamp, 'camera'
                        self.jpeg_pub.publish(msg)
                if self.gui_pub is not None and self.gui_pub.get_subscription_count() > 0:
                    small = cv2.resize(frame, (640, int(640 * frame.shape[0] / frame.shape[1])))
                    msg = bridge.cv2_to_imgmsg(small, encoding='bgr8')
                    msg.header.stamp, msg.header.frame_id = stamp, 'camera'
                    self.gui_pub.publish(msg)
            except Exception as e:  # noqa: BLE001
                self.get_logger().warn(f'Camera publish failed: {e}', throttle_duration_sec=30.0)
            self._cam_stop.wait(max(0.0, period - (time.monotonic() - t0)))
        if cap is not None:
            cap.release()

    def shutdown(self):
        self._cam_stop.set()
        if self._cam_thread:
            self._cam_thread.join(timeout=2.0)
        if self.bus is not None:
            self.bus.close()


def main(args=None):
    rclpy.init(args=args)
    node = RoboxDriver()
    executor = MultiThreadedExecutor(num_threads=8)
    executor.add_node(node)
    try:
        executor.spin()
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.shutdown()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
