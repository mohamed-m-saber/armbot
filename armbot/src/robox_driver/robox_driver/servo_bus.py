"""Serial servo bus (same protocol as operation_handler/ServoControl.py).

Unlike ServoControl, nothing happens on import: the port is opened when a
ServoBus is created, and no servo moves until move() is called.
"""
import threading

import serial

CMD_SERVO_MOVE = 3


class ServoBus:
    def __init__(self, port='/dev/ttyAMA0', baudrate=9600):
        # serial_for_url accepts device paths and pyserial URLs; "loop://" is a
        # dry run: commands go nowhere, so nothing physically moves.
        self._serial = serial.serial_for_url(port, baudrate, timeout=0.1)
        self._lock = threading.Lock()

    def move(self, servos, move_ms):
        """servos: list of (servo_id, pulse 0..1000). move_ms: time to reach the target."""
        if not servos:
            return
        move_ms = int(max(0, min(move_ms, 30000)))
        buf = bytearray([0x55, 0x55, len(servos) * 3 + 5, CMD_SERVO_MOVE, len(servos)])
        buf += move_ms.to_bytes(2, 'little')
        for sid, pulse in servos:
            buf.append(int(max(1, min(sid, 254))))
            buf += int(max(0, min(pulse, 1000))).to_bytes(2, 'little')
        with self._lock:
            self._serial.write(buf)
            self._serial.flush()

    def close(self):
        with self._lock:
            self._serial.close()
