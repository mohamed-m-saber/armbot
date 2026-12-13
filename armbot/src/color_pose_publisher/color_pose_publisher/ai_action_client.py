#!/usr/bin/env python3

import os
import json
import time
import rclpy
from rclpy.node import Node
from rclpy.action import ActionClient
from cube_msgs.action import PickAndPlace
from geometry_msgs.msg import Pose

class AIActionClient(Node):
    def __init__(self):
        super().__init__('ai_action_client')
        self._action_client = ActionClient(self, PickAndPlace, 'pick_and_place')
        self.busy = False
        
        # File paths
        self.actions_file = '/home/armbot/armbot/src/AI/robot_actions.json'
        self.objects_file = '/home/armbot/armbot/src/AI/workspace_objects.json'
        
        # Track last processed timestamp to avoid duplicates
        self.last_timestamp = None
        
        # Action queue for sequential execution
        self.action_queue = []
        self.current_action_index = 0
        self.total_actions = 0
        
        # Create timer to check for new actions (check every 0.5 seconds)
        self.create_timer(0.5, self.check_for_new_actions)
        
        self.get_logger().info("🤖 AI Action Client started (Multi-Action + Visual Target Support)")
        self.get_logger().info(f"📂 Monitoring: {self.actions_file}")
        self.get_logger().info(f"📂 Objects data: {self.objects_file}")
    
    def check_for_new_actions(self):
        """Check for new actions and queue them"""
        # CRITICAL: Don't check for new actions while busy
        if self.busy:
            return
        
        if not os.path.exists(self.actions_file):
            return
        
        try:
            # Read actions file
            with open(self.actions_file, 'r') as f:
                data = json.load(f)
            
            timestamp = data.get('timestamp')
            actions = data.get('actions', [])
            total_actions = data.get('total_actions', len(actions))
            
            # Skip if no timestamp or no actions
            if not timestamp or not actions:
                return
            
            # Skip if same timestamp (already processed)
            if timestamp == self.last_timestamp:
                return
            
            # NEW ACTIONS DETECTED!
            self.last_timestamp = timestamp
            self.action_queue = actions
            self.current_action_index = 0
            self.total_actions = total_actions
            
            self.get_logger().info(f"\n{'='*60}")
            self.get_logger().info(f"🆕 NEW ACTION BATCH DETECTED")
            self.get_logger().info(f"   Timestamp: {timestamp}")
            self.get_logger().info(f"   Total Actions: {total_actions}")
            self.get_logger().info(f"{'='*60}")
            
            # Mark as busy and start processing
            self.busy = True
            self.process_next_action()
            
        except json.JSONDecodeError:
            # File might be being written to
            pass
        except Exception as e:
            self.get_logger().error(f"❌ Error reading actions file: {e}")
            self.busy = False
    
    def process_next_action(self):
        """Process the next action in the queue"""
        if self.current_action_index >= len(self.action_queue):
            # All actions completed
            self.get_logger().info(f"\n{'='*60}")
            self.get_logger().info(f"🎉 ALL {self.total_actions} ACTIONS COMPLETED!")
            self.get_logger().info(f"{'='*60}\n")
            
            self.clear_actions_file()
            self.action_queue = []
            self.current_action_index = 0
            self.total_actions = 0
            self.busy = False
            
            self.get_logger().info(f"✅ READY FOR NEXT ACTION BATCH\n")
            return
        
        # Get current action
        action = self.action_queue[self.current_action_index]
        
        self.get_logger().info(f"\n{'─'*60}")
        self.get_logger().info(f"🔄 ACTION {self.current_action_index + 1}/{self.total_actions}")
        self.get_logger().info(f"{'─'*60}")
        
        # Process this action
        self.execute_action(action)
    
    def clear_actions_file(self):
        """Clear the actions file after processing"""
        try:
            with open(self.actions_file, 'w') as f:
                json.dump({
                    'timestamp': time.strftime('%Y-%m-%d %H:%M:%S'),
                    'total_actions': 0,
                    'actions': []
                }, f, indent=4)
            self.get_logger().info("🗑️  Actions file cleared - ready for new actions")
        except Exception as e:
            self.get_logger().error(f"❌ Error clearing file: {e}")
    
    def execute_action(self, action):
        """Execute a single action from the queue"""
        action_type = action.get('action')
        success = action.get('success', False)
        
        if not success:
            self.get_logger().warn(f"⚠️ Action marked as unsuccessful: {action.get('error')}")
            # Skip this action and move to next
            self.current_action_index += 1
            self.process_next_action()
            return
        
        # Extract information
        source_obj = action.get('source_object')
        source_pos = action.get('source_position')
        target_obj = action.get('target_object')
        target_pos = action.get('target_position')
        target_type = action.get('target_type', 'BIN')
        explanation = action.get('explanation', 'No description')
        
        self.get_logger().info(f"📝 {explanation}")
        self.get_logger().info(f"📦 Source: {source_obj}")
        self.get_logger().info(f"   Position: ({source_pos['x_mm']}mm, {source_pos['y_mm']}mm, {source_pos['theta_z']}°)")
        self.get_logger().info(f"🎯 Target: {target_obj} ({target_type})")
        
        if target_pos:
            self.get_logger().info(f"   Position: ({target_pos['x_mm']}mm, {target_pos['y_mm']}mm, {target_pos['theta_z']}°)")
        
        if action_type == 'PICK_AND_PLACE':
            if not source_pos:
                self.get_logger().error("❌ Missing source position data")
                # Skip this action and move to next
                self.current_action_index += 1
                self.process_next_action()
                return
            
            # Check target_type to decide how to encode the message
            if target_type == 'BIN':
                # Target is a bin - send bin name only
                self.send_pick_and_place_to_bin(source_pos, target_obj, source_obj)
            
            elif target_type == 'CUBE' or target_type == 'POSITION' or target_type == 'VISUAL_TARGET':
                # Target is a specific position (cube, position, or visual target)
                if not target_pos:
                    self.get_logger().error("❌ Missing target position")
                    # Skip this action and move to next
                    self.current_action_index += 1
                    self.process_next_action()
                    return
                self.send_pick_and_place_to_position(source_pos, target_pos, source_obj, target_obj, target_type)
            
            else:
                self.get_logger().error(f"❌ Unknown target type: {target_type}")
                # Skip this action and move to next
                self.current_action_index += 1
                self.process_next_action()
        else:
            self.get_logger().warn(f"⚠️ Unknown action type: {action_type}")
            # Skip this action and move to next
            self.current_action_index += 1
            self.process_next_action()
    
    def send_pick_and_place_to_bin(self, source_pos, target_bin, source_obj):
        """Send pick and place action to a bin"""
        bin_color = self.map_object_to_bin(target_bin)
        
        if not bin_color:
            self.get_logger().error(f"❌ Could not map {target_bin} to a bin color")
            # Skip this action and move to next
            self.current_action_index += 1
            self.process_next_action()
            return
        
        goal_msg = PickAndPlace.Goal()
        pose = Pose()
        
        # Convert mm to meters and swap X/Y for PICK position
        pose.position.x = round(source_pos['y_mm'] / 1000.0, 5)
        pose.position.y = round(source_pos['x_mm'] / 1000.0, 5)
        pose.position.z = source_pos['theta_z']
        pose.orientation.w = 1.0
        
        goal_msg.target_pose = pose
        goal_msg.color = bin_color
        
        self.get_logger().info(f"\n📤 Sending to ROS2 Action Server:")
        self.get_logger().info(f"   Pick: {source_obj} at X={pose.position.x:.3f}m Y={pose.position.y:.3f}m θ={pose.position.z:.1f}°")
        self.get_logger().info(f"   Place: {bin_color} BIN (using predefined position)")
        
        if not self._action_client.wait_for_server(timeout_sec=5.0):
            self.get_logger().error("❌ Action server not available!")
            # Skip this action and move to next
            self.current_action_index += 1
            self.process_next_action()
            return
        
        # Send goal with callbacks
        send_goal_future = self._action_client.send_goal_async(
            goal_msg, 
            feedback_callback=self.feedback_callback
        )
        send_goal_future.add_done_callback(self.goal_response_callback)
    
    def send_pick_and_place_to_position(self, source_pos, target_pos, source_obj, target_obj, target_type):
        """Send pick and place action to specific position"""
        
        goal_msg = PickAndPlace.Goal()
        pose = Pose()
        
        # Convert mm to meters and swap X/Y for PICK position
        pose.position.x = round(source_pos['y_mm'] / 1000.0, 5)
        pose.position.y = round(source_pos['x_mm'] / 1000.0, 5)
        pose.position.z = source_pos['theta_z']
        pose.orientation.w = 1.0
        
        goal_msg.target_pose = pose
        
        # Encode target position in color field with "custom_" prefix
        goal_msg.color = f"custom_{target_pos['x_mm']}_{target_pos['y_mm']}_{target_pos['theta_z']}"
        
        # Log appropriate message based on target type
        self.get_logger().info(f"\n📤 Sending to ROS2 Action Server:")
        self.get_logger().info(f"   Pick: {source_obj} at X={pose.position.x:.3f}m Y={pose.position.y:.3f}m θ={pose.position.z:.1f}°")
        
        if target_type == 'VISUAL_TARGET':
            self.get_logger().info(f"   Place: VISUAL TARGET '{target_obj}' at ({target_pos['x_mm']}mm, {target_pos['y_mm']}mm)")
        elif target_type == 'CUBE':
            self.get_logger().info(f"   Place: Stack on {target_obj} at ({target_pos['x_mm']}mm, {target_pos['y_mm']}mm)")
        else:
            self.get_logger().info(f"   Place: CUSTOM POSITION at ({target_pos['x_mm']}mm, {target_pos['y_mm']}mm)")
        
        if not self._action_client.wait_for_server(timeout_sec=5.0):
            self.get_logger().error("❌ Action server not available!")
            # Skip this action and move to next
            self.current_action_index += 1
            self.process_next_action()
            return
        
        # Send goal with callbacks
        send_goal_future = self._action_client.send_goal_async(
            goal_msg, 
            feedback_callback=self.feedback_callback
        )
        send_goal_future.add_done_callback(self.goal_response_callback)
    
    def map_object_to_bin(self, object_name):
        """Map object name to bin color"""
        obj_lower = object_name.lower()
        color_map = {
            'red': 'red', 
            'green': 'green', 
            'blue': 'blue',
            'bina': 'bina', 
            'binb': 'binb', 
            'binc': 'binc'
        }
        
        for key, value in color_map.items():
            if key in obj_lower:
                return value
        return None
    
    def feedback_callback(self, feedback_msg):
        """Handle feedback from action server"""
        self.get_logger().info(f"📣 {feedback_msg.feedback.status}")
    
    def goal_response_callback(self, future):
        """Handle goal acceptance/rejection"""
        goal_handle = future.result()
        if not goal_handle.accepted:
            self.get_logger().error("❌ Goal rejected")
            # Skip this action and move to next
            self.current_action_index += 1
            self.process_next_action()
            return
        
        self.get_logger().info("✅ Goal accepted by server")
        
        # Wait for result
        result_future = goal_handle.get_result_async()
        result_future.add_done_callback(self.result_callback)
    
    def result_callback(self, future):
        """Handle final result and move to next action"""
        try:
            result = future.result().result
            
            self.get_logger().info("\n" + "─"*60)
            if result.success:
                self.get_logger().info(f"✅ Action {self.current_action_index + 1}/{self.total_actions} SUCCESS: {result.message}")
            else:
                self.get_logger().error(f"❌ Action {self.current_action_index + 1}/{self.total_actions} FAILED: {result.message}")
            self.get_logger().info("─"*60)
            
        except Exception as e:
            self.get_logger().error(f"❌ Result error: {e}")
        finally:
            # Move to next action
            self.current_action_index += 1
            
            # Small delay between actions for stability
            time.sleep(0.5)
            
            # Process next action in queue
            self.process_next_action()


def main(args=None):
    rclpy.init(args=args)
    
    try:
        node = AIActionClient()
        
        print("\n" + "="*60)
        print("🤖 AI ACTION CLIENT READY (Multi-Action + Visual Target)")
        print("="*60)
        print("Features:")
        print("  ✓ Sequential execution of multiple actions")
        print("  ✓ Automatic action queuing")
        print("  ✓ Progress tracking (Action X/Y)")
        print("  ✓ Error recovery (skip failed actions)")
        print("  ✓ Visual target support (cards, images, etc.)")
        print("\nSupported Target Types:")
        print("  • BIN - Place in predefined bins")
        print("  • CUBE - Stack on another cube")
        print("  • POSITION - Place at specific coordinates")
        print("  • VISUAL_TARGET - Place on visual targets (NEW)")
        print("\nMonitoring: robot_actions.json")
        print("File will be cleared after all actions complete")
        print("\nPress Ctrl+C to stop")
        print("="*60 + "\n")
        
        rclpy.spin(node)
        
    except KeyboardInterrupt:
        print("\n\n👋 Shutting down...")
    except Exception as e:
        print(f"❌ Error: {e}")
    finally:
        rclpy.shutdown()


if __name__ == '__main__':
    main()
