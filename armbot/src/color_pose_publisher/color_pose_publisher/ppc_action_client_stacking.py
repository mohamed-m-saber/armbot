import os
import time

import cv2
import rclpy
from rclpy.node import Node
from rclpy.action import ActionClient
from ament_index_python.packages import get_package_share_directory
from rclpy.qos import QoSProfile, ReliabilityPolicy, HistoryPolicy, DurabilityPolicy

from cube_msgs.action import PickAndPlace
from geometry_msgs.msg import Pose
from sensor_msgs.msg import Image
from cv_bridge import CvBridge

from color_pose_publisher.calibration_utils import load_calibration, undistort_image
from color_pose_publisher.color_detection import detect_single_closest_cube
from color_pose_publisher.vision_utils import find_workspace


class ColorPoseClient(Node):
    def __init__(self):
        super().__init__('color_pose_client')
       
        self.pick_order = ["Red", "Blue", "Green"]
        self.processed_colors = []
        self.successful_detections = 0
        self._current_color = None

        self._action_client = ActionClient(self, PickAndPlace, 'pick_and_place')

        self.declare_parameter("red_priority", 1)
        self.declare_parameter("green_priority", 2)
        self.declare_parameter("blue_priority", 3)

        package_dir      = get_package_share_directory('color_pose_publisher')
        calibration_file = os.path.join(package_dir, 'assets', 'camera_calibration_data.npz')
        self.camera_matrix, self.dist_coeffs = load_calibration(calibration_file)

        self.cap = cv2.VideoCapture(0, cv2.CAP_V4L2)
        time.sleep(0.5)
        if not self.cap.isOpened():
            self.get_logger().error("❌ Could not open camera.")
            raise RuntimeError("Failed to open camera")

        self.cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG'))
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH,  2560)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 1440)

        qos = QoSProfile(
            reliability=ReliabilityPolicy.BEST_EFFORT,
            history=HistoryPolicy.KEEP_LAST,
            depth=1,
            durability=DurabilityPolicy.VOLATILE,
        )
        self.image_pub = self.create_publisher(Image, 'detection_feed', qos)
        self.bridge    = CvBridge()

        self.busy                 = False
        self.last_sent_pose       = None
        self.debug                = False

        self.create_timer(0.033, self.detect_and_process)

    def get_next_color(self):
        for color in self.pick_order:
            if color not in self.processed_colors:
                return color
        return None

    # ── Main loop ──────────────────────────────────────────────────────────────

    def detect_and_process(self):
        if self.successful_detections >= 3:
            self.shutdown("✅ Reached 3 unique color detections")
            return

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
            # Push already-processed colors to the back
            for color in self.processed_colors:
                color_priorities[color] = 9999

            result = detect_single_closest_cube(roi_display, px_per_mm, 0, 0, color_priorities)

            # ── Thumbnail ─────────────────────────────────────────────────────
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

                # Progress
                cv2.putText(display,
                            f"Progress: {self.successful_detections}/3  Done: {', '.join(self.processed_colors) or 'none'}",
                            (10, 290 + 5 * 28),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.55, (200, 200, 0), 2)

                # Status badge
                if self.busy:
                    status_text  = "Status: EXECUTING"
                    status_color = (0, 140, 255)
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

        # ── Action logic ──────────────────────────────────────────────────────
        if not self.busy and result:

            x_mm, y_mm, theta_deg, color = result

            target_color = self.get_next_color()

            if color == target_color:

                if self.last_sent_pose != (x_mm, y_mm, color):

                    # ── Red exception: mark as processed on detection, not on placement ──
                    if color == "Red" and "Red" not in self.processed_colors:
                        self.processed_colors.append("Red")
                        self.successful_detections += 1
                        self.get_logger().info("🔴 Red detected — marked as processed immediately.")

                    self.send_pick_and_place_goal(
                        x_mm,
                        y_mm,
                        theta_deg,
                        color
                    )

                    self.last_sent_pose = (x_mm, y_mm, color)

                    self.get_logger().info(
                        f"📤 Sent {color} goal: "
                        f"X={x_mm:.1f}mm "
                        f"Y={y_mm:.1f}mm "
                        f"θ={theta_deg:.1f}°"
                    )

        # ── Publish annotated feed ────────────────────────────────────────────
        try:
            image_msg = self.bridge.cv2_to_imgmsg(display, encoding='bgr8')
            self.image_pub.publish(image_msg)
        except Exception as e:
            self.get_logger().warning(f"⚠️ Could not publish image: {str(e)}")

    # ── Helpers ───────────────────────────────────────────────────────────────

    def send_pick_and_place_goal(self, x_mm, y_mm, theta_deg, color):

        goal_msg = PickAndPlace.Goal()

        pose = Pose()

        pose.position.x = round(y_mm / 1000.0, 5)
        pose.position.y = round(x_mm / 1000.0, 5)

        pose.position.z = theta_deg
        pose.orientation.w = 1.0

        goal_msg.target_pose = pose
        goal_msg.color = color

        if not self._action_client.wait_for_server(timeout_sec=0.5):
            self.get_logger().warning("⚠️ Action server unavailable.")
            self.last_sent_pose = None
            return

        self.busy = True
        self._current_color = color

        self._action_client.send_goal_async(
            goal_msg,
            feedback_callback=self.feedback_callback
        ).add_done_callback(self.goal_response_callback)

    def result_callback(self, future):

        result = future.result().result

        if result.success:

            if self._current_color not in self.processed_colors:

                self.processed_colors.append(self._current_color)

                self.successful_detections += 1

                self.get_logger().info(
                    f"✅ {self._current_color} stacked successfully "
                    f"({self.successful_detections}/3)"
                )

            if self.successful_detections >= 3:
                self.shutdown("✅ Red + Blue + Green stacked successfully")

        else:

            self.get_logger().warning(
                f"❌ Failed to place {self._current_color}"
            )

        self.busy = False
        self.last_sent_pose = None
        self._current_color = None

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

    def shutdown(self, message="Program ended"):
        self.cap.release()
        self.get_logger().info(message)
        if rclpy.ok():
            rclpy.shutdown()


def main(args=None):
    rclpy.init(args=args)
    try:
        node = ColorPoseClient()
        rclpy.spin(node)
    except RuntimeError as e:
        print(str(e))
    finally:
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
