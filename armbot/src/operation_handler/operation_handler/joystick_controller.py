import rclpy
from rclpy.node import Node
from sensor_msgs.msg import Joy, JointState
import time
import math
from operation_handler import ServoControl


class JoystickController(Node):
    def __init__(self):
        super().__init__('joystick_controller')

       

        # Initialize joint positions to zero
        self.joint_positions = [0.0] * 6
        self.speed=0.0
        
        # Joint names for publishing to RViz - UPDATE THESE TO MATCH YOUR URDF
        self.joint_names = ['joint_one', 'joint_two', 'joint_three', 
                           'joint_four', 'joint_five', 'joint_six']
        
      

        # Flag to control whether to use feedback from joint_states
        self.use_joint_feedback = False
        
        # Last command time to detect when joystick is active
        self.last_command_time = time.time()

        # Subscribe to joystick topic
        self.create_subscription(Joy, 'joy', self.joy_callback, 10)

        # Subscribe to robot joint states feedback (separate topic to avoid conflicts)
        self.create_subscription(JointState, 'robot_joint_states', self.robot_joint_state_callback, 10)
        
        # Publisher for joint states (for RViz visualization)
        self.joint_state_publisher = self.create_publisher(JointState, 'joint_states', 10)
        
        # Timer for regular joint state publishing
        self.create_timer(0.05, self.publish_joint_states)  # 20 Hz for smooth visualization

    def joy_callback(self, msg):
        self.last_command_time = time.time()
        


        # Get incremental changes from joystick

        speed=self.get_speed(msg.buttons[4], msg.buttons[5])


        delta_j1 = self.get_joint_from_buttons(msg.buttons[1], msg.buttons[3],speed)
        delta_j2 = self.get_joint_from_buttons(msg.buttons[0], msg.buttons[2],speed)
        delta_j3 = self.axis_to_command(msg.axes[7], self.speed)
        delta_j4 = self.axis_to_command(msg.axes[4], self.speed)
        delta_j5 = self.axis_to_command(msg.axes[0], self.speed)
        delta_j6 = self.axis_to_command(msg.axes[6], self.speed)
        # Apply incremental changes to current positions
        new_positions = [
            self.joint_positions[0] + delta_j1,
            self.joint_positions[1] + delta_j2,
            self.joint_positions[2] + delta_j3,
            self.joint_positions[3] + delta_j4,
            self.joint_positions[4] + delta_j5,
            self.joint_positions[5] + delta_j6
        ]

       
        # ---------------- JOINT CONFIG ----------------
        self.joint_limits = [
            {'name': 'joint_one', 'lower': -1.57, 'upper': 1.57, 'reverse': False},
            {'name': 'joint_two', 'lower': -1.12, 'upper': 1.57, 'reverse': False},
            {'name': 'joint_three', 'lower': -1.57, 'upper': 1.57, 'reverse': True},
            {'name': 'joint_four', 'lower': -1.57, 'upper': 1.57, 'reverse': True},
            {'name': 'joint_five', 'lower': -1.57, 'upper': 1.57, 'reverse': False},
            {'name': 'joint_six', 'lower': -0.2, 'upper': 1, 'reverse': False},  # gripper pulse range
        ]

        self.pulse_per_degree = 1000.0 / 240.0
        
        # Clamp positions to joint limits
        for i, (pos, limits) in enumerate(zip(new_positions, self.joint_limits)):
            new_positions[i] = max(limits['lower'], min(limits['upper'], pos))

        # Update internal joint positions
        self.joint_positions = new_positions

        joint_map = {
            'joint_one': self.joint_positions[0], 
            'joint_two': self.joint_positions[1], 
            'joint_three': self.joint_positions[2],
            'joint_four': self.joint_positions[3], 
            'joint_five': self.joint_positions[4], 
            'joint_six': self.joint_positions[5]
        }
        
        self.send_to_servos(joint_map,self.joint_positions,0)
        
        # Log the command for debugging
        self.get_logger().info(f'🎮 Joystick command: {[f"{pos:.3f}" for pos in self.joint_positions]}')

    def robot_joint_state_callback(self, msg):
        """Handle joint state feedback from the actual robot (optional)"""
        # Only use robot feedback if we haven't received joystick commands recently
        time_since_last_command = time.time() - self.last_command_time
        
        if self.use_joint_feedback and time_since_last_command > 1.0:  # 1 second timeout
            if len(msg.position) >= 6:
                self.joint_positions = list(msg.position[:6])
                self.get_logger().info(f"🤖 Using robot feedback: {[f'{pos:.3f}' for pos in self.joint_positions]}")

    def publish_joint_states(self):
        """Publish current joint positions to RViz"""
        joint_state_msg = JointState()
        joint_state_msg.header.stamp = self.get_clock().now().to_msg()
        joint_state_msg.header.frame_id = 'base_link'  # Use your robot's base frame
        joint_state_msg.name = self.joint_names
        joint_state_msg.position = self.joint_positions
        joint_state_msg.velocity = [0.0] * 6  # No velocity info
        joint_state_msg.effort = [0.0] * 6    # No effort info
        
        self.joint_state_publisher.publish(joint_state_msg)


    def get_speed(self,forward,backward):
        if forward == 1 and backward == 0:
            if self.speed<0.03:
                self.speed+=0.01
        elif backward == 1 and forward == 0:
            if self.speed>0.0:
                self.speed-=0.01
        return self.speed    
      
    def get_joint_from_buttons(self, backward, forward,speed):
        """Returns 0.01 for forward, -0.01 for backward, 0 for stop"""
        if forward == 1 and backward == 0:
            return  speed
        elif backward == 1 and forward == 0:
            return -speed
        else:
            return 0.0

    def axis_to_command(self, val,speed):
        """Converts analog axis to incremental command"""
        if val ==1:
            return speed
        elif val ==-1:
            return -speed
        else:
            return 0.0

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
        radians=round(radians,2)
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
            
            # if name == 'joint_six':
            #     # Gripper - use direct pulse value
            #     pulse = self.gripper_value
            # elif name == 'joint_five':
            #     # Wrist rotation - wrist_angle is in DEGREES, convert to pulse
            #     pulse = self.radians_to_pulse(wrist_angle)
            if name in joint_map:
                # Regular joint - joint angles are in RADIANS, convert to pulse
                rad_val = joint_map[name]
                
                # Apply reversal if needed
                if joint['reverse']:
                    rad_val = -rad_val
                
                # Convert radians to pulse
                pulse = self.radians_to_pulse(rad_val)
            # else:
            #     # Default to center position (500 = 120 degrees)
            #     pulse = 500
            
            servo_positions.append((i + 1, pulse))  # Servo IDs are 1-indexed

        try:
            ServoControl.setMoreBusServoMove(servo_positions,50)  # 100 ms move time
            pulses = [p[1] for p in servo_positions]
            self.get_logger().info(f"Sent servo pulses: {pulses}")
        except Exception as e:
            self.get_logger().error(f"Failed to send servo positions: {e}")



def main(args=None):
    rclpy.init(args=args)
    node = JoystickController()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
       
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
    
    
    

  
     
