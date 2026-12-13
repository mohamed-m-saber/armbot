import rclpy
from rclpy.node import Node
from cube_msgs.msg import ColorPoseStamped
from geometry_msgs.msg import Pose
import cv2
from color_pose_publisher.calibration_utils import load_calibration, undistort_image
from color_pose_publisher.vision_utils import find_workspace
from color_pose_publisher.color_detection import detect_single_closest_cube
from ament_index_python.packages import get_package_share_directory
import os
import time
from sensor_msgs.msg import Image
from cv_bridge import CvBridge


# Uncomment these if you want to publish images
# from cv_bridge import CvBridge
# from sensor_msgs.msg import Image


class ColorPosePublisher(Node):
    def __init__(self):
        super().__init__('color_tracking_pub')

        # Declare target_color parameter
        self.declare_parameter('target_color', 'Red')
        self.get_logger().info(f"🎛️ Tracking color param initialized to: {self.get_parameter('target_color').get_parameter_value().string_value}")

        # Pose publisher
        self.publisher_ = self.create_publisher(ColorPoseStamped, 'detected_color_pose', 10)


        # Load calibration data
        package_share_dir = get_package_share_directory('color_pose_publisher')
        calibration_file = os.path.join(package_share_dir, 'assets', 'camera_calibration_data.npz')

        if not os.path.isfile(calibration_file):
            self.get_logger().error(f"❌ Calibration file not found: {calibration_file}")
            raise RuntimeError(f"Calibration file not found: {calibration_file}")

        self.camera_matrix, self.dist_coeffs = load_calibration(calibration_file)

        # Open camera
        self.cap = cv2.VideoCapture(0,cv2.CAP_V4L2)
        time.sleep(3.0)
        if not self.cap.isOpened():
            self.get_logger().error("❌ Could not open camera.")
            raise RuntimeError("Could not open camera")
        self.cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG'))
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, 2560)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 1440)


        
        # Detect workspace
        self.detect_workspace()

        self.image_pub = self.create_publisher(Image, 'detection_feed', 10)
        self.bridge = CvBridge()

        # Start detection timer (30 FPS)
        self.create_timer(0.033, self.detect_and_process)

        # State flag
        self.tracking_cube = False

        # Register shutdown callback
        self.get_logger().info("✅ Node initialized.")
        rclpy.get_default_context().on_shutdown(self.shutdown)

    def detect_workspace(self):
        """Capture frame and detect workspace region."""
        ret, frame = self.cap.read()
        if not ret:
            self.get_logger().error("❌ Failed to read frame for workspace detection.")
            raise RuntimeError("Failed to read frame for workspace detection")

        undistorted, _, _ = undistort_image(frame, self.camera_matrix, self.dist_coeffs)
        ws_data = find_workspace(
            undistorted,
            real_width_mm=200,
            real_height_mm=170,
        )

        if ws_data:
            self.workspace_data = ws_data
            self.get_logger().info("✅ Workspace detected successfully.")
        else:
            self.get_logger().error("❌ Could not find workspace.")
            raise RuntimeError("Could not detect workspace - ensure workspace is visible to camera")

    def detect_and_process(self):
        """Capture frame, detect cube, and publish pose."""
        ret, frame = self.cap.read()
        if not ret:
            self.get_logger().warning("❌ Failed to read frame.")
            return

        undistorted, _, _ = undistort_image(frame, self.camera_matrix, self.dist_coeffs)

        if hasattr(self, 'workspace_data'):
            x, y, w, h, px_per_mm = self.workspace_data
            roi = undistorted[y:y + h, x:x + w]

            result = detect_single_closest_cube(roi, px_per_mm, 0, 0)

            if result:
                x_mm, y_mm, theta_deg, detected_color = result

                target_color = self.get_parameter('target_color').get_parameter_value().string_value

                if detected_color == target_color:
                    if not self.tracking_cube:
                        self.tracking_cube = True
                        self.get_logger().info(f"🎯 Started tracking {target_color} cube.")

                    self.publish_pose(x_mm, y_mm, theta_deg, detected_color)
            else:
                if self.tracking_cube:
                    self.get_logger().info("❌ Lost cube — stopped tracking.")
                    self.tracking_cube = False

            image_msg = self.bridge.cv2_to_imgmsg(undistorted, encoding="bgr8")
            self.image_pub.publish(image_msg)
        # Show detection window
        #cv2.imshow("Detection Output", undistorted)
        #try:
         #   image_msg = self.bridge.cv2_to_imgmsg(undistorted, encoding='bgr8')
          #  self.image_pub.publish(image_msg)
        #except Exception as e:
        #    self.get_logger().warning(f"⚠️ Could not publish image: {str(e)}")

        # Optional image topic publishing
        

         #key = cv2.waitKey(1) & 0xFF
         #if key == ord('q'):
         #    rclpy.shutdown()
         #elif key == ord('r'):
         #    self.get_logger().info("🔄 Recalibrating workspace...")
         #    self.detect_workspace()
         #elif key == ord('c'):
          #   self.get_logger().info("🔄 Resetting cube tracking.")
           #  self.tracking_cube = False

    def publish_pose(self, x_mm, y_mm, theta_deg, color):
        """Publish a detected cube position and color."""
        msg = ColorPoseStamped()
        msg.header.stamp = self.get_clock().now().to_msg()
        msg.header.frame_id = "world"

        msg.pose.position.x = round(y_mm / 1000.0, 5)
        msg.pose.position.y = round(x_mm / 1000.0, 5)
        msg.pose.position.z = 0.0

        msg.pose.orientation.x = 0.0
        msg.pose.orientation.y = 0.0
        msg.pose.orientation.z = 0.0
        msg.pose.orientation.w = 1.0

        msg.color = color
        self.publisher_.publish(msg)
        self.get_logger().info(f"📤 Published {color} cube at X={x_mm:.1f}mm Y={y_mm:.1f}mm")

    def shutdown(self):
        """Release camera and close program."""
        self.cap.release()
        cv2.destroyAllWindows()
        self.get_logger().info("✅ Program ended.")
     


def main(args=None):
    rclpy.init(args=args)
    node = None
    try:
        node = ColorPosePublisher()
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    except RuntimeError as e:
        print(f"❌ Node initialization failed: {str(e)}")
    finally:
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()



if __name__ == '__main__':
    main()
