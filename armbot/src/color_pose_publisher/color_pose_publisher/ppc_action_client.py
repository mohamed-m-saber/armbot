import os
import time

import cv2
import rclpy
from rclpy.node import Node
from rclpy.action import ActionClient
from ament_index_python.packages import get_package_share_directory

from cube_msgs.action import PickAndPlace
from geometry_msgs.msg import Pose
from sensor_msgs.msg import Image
from cv_bridge import CvBridge

from color_pose_publisher.calibration_utils import load_calibration, undistort_image
from color_pose_publisher.color_detection import detect_single_closest_cube
from color_pose_publisher.vision_utils import find_workspace
from rclpy.qos import QoSProfile, ReliabilityPolicy, HistoryPolicy, DurabilityPolicy

class ColorPoseClient(Node):
    def __init__(self):
        super().__init__('color_pose_client')

        self._action_client = ActionClient(self, PickAndPlace, 'pick_and_place')

        self.declare_parameter("red_priority",   1)
        self.declare_parameter("blue_priority",  2)
        self.declare_parameter("green_priority", 3)

        # Calibration is per-camera, so it's NOT baked into the package —
        # check the per-robot config mount first (see robot-config/ mounted
        # by run.sh), and only fall back to the packaged default asset if
        # nothing's mounted there. Override the path with the
        # 'calibration_file' ROS parameter if you need something else.
        self.declare_parameter(
            "calibration_file",
            "/home/armbot/armbot/robot-config/camera_calibration_data.npz")
        calibration_file = self.get_parameter("calibration_file").get_parameter_value().string_value

        if not os.path.isfile(calibration_file):
            package_dir = get_package_share_directory('color_pose_publisher')
            fallback = os.path.join(package_dir, 'assets', 'camera_calibration_data.npz')
            self.get_logger().warn(
                f"No calibration file at {calibration_file} — falling back to the "
                f"packaged default at {fallback}. Mount this camera's calibration "
                f"file at the path above to use it instead.")
            calibration_file = fallback

        self.camera_matrix, self.dist_coeffs = load_calibration(calibration_file)

        self.cap = cv2.VideoCapture(0, cv2.CAP_V4L2)
        time.sleep(3.0)
        if not self.cap.isOpened():
            self.get_logger().error("❌ Could not open camera.")
            raise RuntimeError("Failed to open camera")

        self.cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG'))
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH,  2560)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 1440)

        qos = QoSProfile(
        reliability=ReliabilityPolicy.BEST_EFFORT,   # don't retry dropped frames
        history=HistoryPolicy.KEEP_LAST,
        depth=1,                                      # only latest frame matters
        durability=DurabilityPolicy.VOLATILE,
    )
        self.image_pub = self.create_publisher(Image, 'detection_feed', qos)
        self.bridge    = CvBridge()

        self.busy               = False
        self.last_cube_poses    = {}
        self.position_threshold = 0.5
        self.cooldown_until     = 0.0
        self.debug              = False

        self.create_timer(0.033, self.detect_and_process)

    def detect_and_process(self):
        current_time = self.get_clock().now().nanoseconds / 1e9

        ret, frame = self.cap.read()
        if not ret:
            self.get_logger().warning("❌ Failed to read frame.")
            return

        undistorted, _, _ = undistort_image(frame, self.camera_matrix, self.dist_coeffs)
        display = undistorted.copy()
        result  = None

        workspace_data = find_workspace(
            undistorted,
            debug=self.debug,
            real_width_mm=200,
            real_height_mm=170,
        )

        if workspace_data:
            wx, wy, ww, wh, px_per_mm = workspace_data

            workspace_roi = undistorted[wy:wy + wh, wx:wx + ww]
            roi_display   = workspace_roi.copy()

            color_priorities = {
                'Red':   self.get_parameter("red_priority").get_parameter_value().integer_value,
                'Green': self.get_parameter("green_priority").get_parameter_value().integer_value,
                'Blue':  self.get_parameter("blue_priority").get_parameter_value().integer_value,
            }

            result = detect_single_closest_cube(roi_display, px_per_mm, 0, 0, color_priorities)

            # ── Warped-ROI thumbnail (top-left corner) ────────────────────────
            thumb = cv2.resize(roi_display, (320, 270))
            display[0:270, 0:320] = thumb
            cv2.rectangle(display, (0, 0), (320, 270), (0, 255, 255), 1)
            cv2.putText(display, "Warped ROI", (5, 15),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1)

            # ── Detection info panel ──────────────────────────────────────────
            if result:
                x_mm, y_mm, theta_deg, color = result

                label_lines = [
                    f"Color : {color}",
                    f"X     : {x_mm:.1f} mm",
                    f"Y     : {y_mm:.1f} mm",
                    f"Theta : {theta_deg:.1f} deg",
                ]
                for i, line in enumerate(label_lines):
                    cv2.putText(display, line, (10, 290 + i * 28),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 0, 255), 2)

                if self.busy:
                    status_text  = "Status: EXECUTING"
                    status_color = (0, 140, 255)
                elif current_time < self.cooldown_until:
                    remaining    = self.cooldown_until - current_time
                    status_text  = f"Status: COOLDOWN ({remaining:.1f}s)"
                    status_color = (0, 200, 200)
                else:
                    status_text  = "Status: READY"
                    status_color = (0, 220, 0)

                cv2.putText(display, status_text, (10, 290 + 4 * 28),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.65, status_color, 2)

            else:
                cv2.putText(display, "No cube detected", (10, 290),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 100, 255), 2)

        else:
            cv2.putText(display, "Workspace not found", (20, 40),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 0, 255), 2)

        # cv2.imshow(self.WIN, cv2.resize(display, (1280, 720)))
        # cv2.waitKey(1)

        # ── Action logic ──────────────────────────────────────────────────────
        if not self.busy and current_time >= self.cooldown_until and result:
            x_mm, y_mm, theta_deg, color = result
            if self.should_process_cube(color, x_mm, y_mm, theta_deg):
                self.send_pick_and_place_goal(x_mm, y_mm, theta_deg, color)
                self.last_cube_poses[color] = (x_mm, y_mm, theta_deg)
                self.get_logger().info(f"🔵 Processing {color} cube at new position")
            else:
                self.get_logger().debug(
                    f"🔄 {color} cube hasn't moved enough (threshold: {self.position_threshold}mm)"
                )

        # ── Publish annotated display frame to GUI ────────────────────────────
        try:
            image_msg = self.bridge.cv2_to_imgmsg(display, encoding='bgr8')
            self.image_pub.publish(image_msg)
        except Exception as e:
            self.get_logger().warning(f"⚠️ Could not publish image: {str(e)}")

    def should_process_cube(self, color, x_mm, y_mm, theta_deg):
        if color not in self.last_cube_poses:
            return True
        last_x, last_y, _ = self.last_cube_poses[color]
        distance = ((x_mm - last_x) ** 2 + (y_mm - last_y) ** 2) ** 0.5
        if distance > self.position_threshold:
            self.get_logger().info(f"🔄 {color} cube moved {distance:.1f}mm from last position")
            return True
        return False

    def send_pick_and_place_goal(self, x_mm, y_mm, theta_deg, color):
        goal_msg = PickAndPlace.Goal()
        pose = Pose()
        pose.position.x = round(y_mm / 1000.0, 5)
        pose.position.y = round(x_mm / 1000.0, 5)
        pose.position.z = theta_deg
        pose.orientation.w = 1.0
        goal_msg.target_pose = pose
        goal_msg.color       = color

        if not self._action_client.wait_for_server(timeout_sec=0.5):
            self.get_logger().warning("⚠️ PickAndPlace action server not available.")
            return

        self.busy = True
        self._action_client.send_goal_async(
            goal_msg, feedback_callback=self.feedback_callback
        ).add_done_callback(self.goal_response_callback)
        self.get_logger().info(
            f"📤 Sent {color} cube goal at X={x_mm:.1f}mm Y={y_mm:.1f}mm θ={theta_deg:.1f}°"
        )

    def feedback_callback(self, feedback_msg):
        self.get_logger().info(f"📣 Feedback: {feedback_msg.feedback.status}")

    def goal_response_callback(self, future):
        goal_handle = future.result()
        if not goal_handle.accepted:
            self.get_logger().info("❌ Goal rejected.")
            self.busy = False
            return
        self.get_logger().info("✅ Goal accepted.")
        goal_handle.get_result_async().add_done_callback(self.result_callback)

    def result_callback(self, future):
        result = future.result().result
        if result.success:
            self.get_logger().info(f"🎉 Result: {result.message}")
        else:
            self.get_logger().info(f"⚠️ Failed: {result.message}")
        self.busy           = False
        self.cooldown_until = self.get_clock().now().nanoseconds / 1e9 + 2.0
        self.get_logger().info("⏳ Detection paused for 2.0 seconds")

    def reset_cube_memory(self):
        self.last_cube_poses.clear()
        self.get_logger().info("🔄 Cube position memory cleared.")

    def shutdown(self):
        self.cap.release()
        self.get_logger().info("✅ Program ended.")
        rclpy.shutdown()


def main(args=None):
    rclpy.init(args=args)
    try:
        node = ColorPoseClient()
        rclpy.spin(node)
    except RuntimeError as e:
        print(str(e))
    finally:
        rclpy.shutdown()


if __name__ == '__main__':
    main()
