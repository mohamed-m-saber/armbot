from setuptools import find_packages, setup

package_name = 'operation_handler'

setup(
    name=package_name,
    version='0.0.1',
    packages=find_packages(exclude=['test']),
    package_data={
        'operation_handler': [
            'keypoint_classifier/*.tflite',
            'keypoint_classifier/*.csv',
            'point_history_classifier/*.tflite',
            'point_history_classifier/*.csv',
        ],
    },
    data_files=[
        ('share/ament_index/resource_index/packages',
         ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
    ],
    install_requires=['setuptools'],
    zip_safe=True,
    maintainer='saber',
    maintainer_email='saber@todo.todo',
    description='Python examples for Arduino-based robot using ROS 2',
    license='MIT',
    tests_require=['pytest'],
    entry_points={
        'console_scripts': [
            'ppc_action_server = operation_handler.ppc_action_server:main',
            'ppc_action_server_stacking = operation_handler.ppc_action_server_stacking:main',
            'color_tracking_sub = operation_handler.color_tracking_sub:main',
            'qr_action_server = operation_handler.qr_action_server:main',
            'joystick_controller = operation_handler.joystick_controller:main',
            'ai_action = operation_handler.ai_action:main',
            'gesture_controller = operation_handler.gesture_controller:main',
            'hand_gesture = operation_handler.hand_gesture:main',
            'pose_test = operation_handler.pose_test:main',
        ],
    },
)
