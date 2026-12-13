import os
import cv2
import rclpy
from rclpy.node import Node
from rclpy.action import ActionClient
from ament_index_python.packages import get_package_share_directory

from cube_msgs.action import PickAndPlace
from geometry_msgs.msg import Pose

from sensor_msgs.msg import Image
from cv_bridge import CvBridge
from rclpy.qos import QoSProfile, ReliabilityPolicy, HistoryPolicy, DurabilityPolicy
import time
from color_pose_publisher.calibration_utils import load_calibration, undistort_image
from color_pose_publisher.QR_code_detection import detect_single_closest_qr
from color_pose_publisher.vision_utils import find_workspace


class QRPoseClient(Node):
    def __init__(self):
        super().__init__('qr_pose_client')

        # Action client for pick and place service
        self._action_client = ActionClient(self, PickAndPlace, 'pick_and_place')

        # Load camera calibration parameters
        package_dir = get_package_share_directory('color_pose_publisher')
        calibration_file = os.path.join(package_dir, 'assets', 'camera_calibration_data.npz')
        self.camera_matrix, self.dist_coeffs = load_calibration(calibration_file)

        # Initialize camera
        self.cap = cv2.VideoCapture(0, cv2.CAP_V4L2)
        time.sleep(3.0)
        if not self.cap.isOpened():
            self.get_logger().error("❌ Could not open camera.")
            rclpy.shutdown()

        self.cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG'))
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH,  2560)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 1440)  # was 1240

        # Publisher with BEST_EFFORT QoS (matches color client)
        qos = QoSProfile(
            reliability=ReliabilityPolicy.BEST_EFFORT,
            history=HistoryPolicy.KEEP_LAST,
            depth=1,
            durability=DurabilityPolicy.VOLATILE,
        )
        self.image_pub = self.create_publisher(Image, 'detection_feed', qos)
        self.bridge = CvBridge()

        # State variables
        self.busy = False
        self.last_cube_poses = {}  # Track last pose for each cube {qr: (x, y, theta)}
        self.position_threshold = 0.5  # mm - minimum distance change to process again
        self.cooldown_until = 0.0     # Timestamp when cooldown ends
        self.debug = False

        # Run detection loop at ~30 FPS
        self.create_timer(0.033, self.detect_and_process)

    def detect_and_process(self):
        """Capture frame, detect closest QR cube, publish annotated feed."""
        current_time = self.get_clock().now().nanoseconds / 1e9

        ret, frame = self.cap.read()
        if not ret:
            self.get_logger().warning("❌ Failed to read frame.")
            return

        undistorted, _, _ = undistort_image(frame, self.camera_matrix, self.dist_coeffs)
        display = undistorted.copy()
        result = None

        workspace_data = find_workspace(
        undistorted,
        debug=self.debug,
        real_width_mm=200,
        real_height_mm=170,
    )

        if workspace_data:
            x, y, w, h, px_per_mm = workspace_data
            roi = undistorted[y:y + h, x:x + w]
            roi_display = roi.copy()

            # Detect closest QR cube in ROI
            result = detect_single_closest_qr(roi_display, px_per_mm, 0, 0)

            # ── Warped-ROI thumbnail (top-left corner) ────────────────────────
            thumb = cv2.resize(roi_display, (320, 270))
            display[0:270, 0:320] = thumb
            cv2.rectangle(display, (0, 0), (320, 270), (0, 255, 255), 1)
            cv2.putText(display, "Warped ROI", (5, 15),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1)

            # ── Detection info panel ──────────────────────────────────────────
            if result:
                x_mm, y_mm, theta_deg, qr = result

                label_lines = [
                    f"QR    : {qr}",
                    f"X     : {x_mm:.1f} mm",
                    f"Y     : {y_mm:.1f} mm",
                    f"Theta : {theta_deg:.1f} deg",
                ]
                for i, line in enumerate(label_lines):
                    cv2.putText(display, line, (10, 290 + i * 28),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 0, 255), 2)

                # Status indicator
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
                cv2.putText(display, "No QR cube detected", (10, 290),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 100, 255), 2)

        else:
            cv2.putText(display, "Workspace not found", (20, 40),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 0, 255), 2)

        # ── Action logic ──────────────────────────────────────────────────────
        if not self.busy and current_time >= self.cooldown_until and result:
            x_mm, y_mm, theta_deg, qr = result
            if self.should_process_cube(qr, x_mm, y_mm, theta_deg):
                self.send_pick_and_place_goal(x_mm, y_mm, theta_deg, qr)
                self.last_cube_poses[qr] = (x_mm, y_mm, theta_deg)
                self.get_logger().info(f"🔵 Processing {qr} at new position")
            else:
                self.get_logger().debug(
                    f"🔄 {qr} hasn't moved enough (threshold: {self.position_threshold}mm)"
                )

        # ── Publish annotated display frame ───────────────────────────────────
        try:
            image_msg = self.bridge.cv2_to_imgmsg(display, encoding='bgr8')
            self.image_pub.publish(image_msg)
        except Exception as e:
            self.get_logger().warning(f"⚠️ Could not publish image: {str(e)}")

    def should_process_cube(self, qr, x_mm, y_mm, theta_deg):
        """
        Determine if a cube should be processed based on whether it has moved
        significantly from its last known position.
        """
        if qr not in self.last_cube_poses:
            return True

        last_x, last_y, _ = self.last_cube_poses[qr]
        distance = ((x_mm - last_x) ** 2 + (y_mm - last_y) ** 2) ** 0.5

        if distance > self.position_threshold:
            self.get_logger().info(
                f"🔄 {qr} moved {distance:.1f}mm from last position"
            )
            return True
        return False

    def send_pick_and_place_goal(self, x_mm, y_mm, theta_deg, qr):
        """Send a pick-and-place goal to the action server."""
        goal_msg = PickAndPlace.Goal()

        pose = Pose()
        pose.position.x = round(y_mm / 1000.0, 5)  # Y in image = X in robot
        pose.position.y = round(x_mm / 1000.0, 5)
        pose.position.z = theta_deg
        pose.orientation.w = 1.0

        goal_msg.target_pose = pose
        goal_msg.qr = qr

        if not self._action_client.wait_for_server(timeout_sec=0.5):
            self.get_logger().warning("⚠️ PickAndPlace action server not available.")
            return

        self.busy = True
        self._action_client.send_goal_async(
            goal_msg,
            feedback_callback=self.feedback_callback
        ).add_done_callback(self.goal_response_callback)

        self.get_logger().info(
            f"📤 Sent {qr} cube goal at X={x_mm:.1f}mm Y={y_mm:.1f}mm θ={theta_deg:.1f}°"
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

        self.busy = False
        self.cooldown_until = self.get_clock().now().nanoseconds / 1e9 + 2.0
        self.get_logger().info("⏳ Detection paused for 2.0 seconds")

    def reset_cube_memory(self):
        """Reset the cube position memory."""
        self.last_cube_poses.clear()
        self.get_logger().info("🔄 Cube position memory cleared.")

    def shutdown(self):
        """Release camera and close program."""
        self.cap.release()
        self.get_logger().info("✅ Program ended.")
        rclpy.shutdown()


def main(args=None):
    rclpy.init(args=args)
    try:
        node = QRPoseClient()
        rclpy.spin(node)
    except RuntimeError as e:
        print(str(e))
    finally:
        rclpy.shutdown()


if __name__ == '__main__':
    main()
