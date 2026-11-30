import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

try:
    from ai_edge_litert.interpreter import Interpreter
except ImportError:
    from tflite_runtime.interpreter import Interpreter


MODEL_PATH = Path(__file__).resolve().parent / "models" / "detect.tflite"
PERSON_CLASS_ID = 0
MIN_CONFIDENCE = 0.5
CAMERA_TIMEOUT = 5  # seconds the camera can drop out (while reconnecting) before it counts as a fault
RECONNECT_EVERY = 1  # seconds between attempts to reopen the camera during a dropout
CAMERA_NAMES = Path("/dev/v4l/by-id")  # fixed camera names that survive a USB dropout

ARRIVED = "arrived"
LEFT = "left"


class CameraError(RuntimeError):
    pass


def log(message):
    print(f"[{datetime.now():%H:%M:%S}] {message}", flush=True)


class PersonDetector:
    def __init__(self, model_path=MODEL_PATH):
        if not Path(model_path).exists():
            raise FileNotFoundError(f"Model not found at {model_path}")

        self.model = Interpreter(model_path=str(model_path), num_threads=4)
        self.model.allocate_tensors()

        model_input = self.model.get_input_details()[0]
        self.input_index = model_input["index"]
        self.input_size = (int(model_input["shape"][2]), int(model_input["shape"][1]))

        # boxes, class IDs, scores
        self.output_indexes = [output["index"] for output in self.model.get_output_details()[:3]]

    def find_people(self, frame):
        """Returns a box (x1, y1, x2, y2) for each person in the frame."""
        image = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB), self.input_size)
        self.model.set_tensor(self.input_index, np.expand_dims(image, axis=0))
        self.model.invoke()
        boxes, class_ids, scores = (self.model.get_tensor(i)[0] for i in self.output_indexes)

        height, width = frame.shape[:2]
        people = []
        for box, class_id, score in zip(boxes, class_ids, scores):
            if int(class_id) == PERSON_CLASS_ID and score >= MIN_CONFIDENCE:
                top, left, bottom, right = np.clip(box, 0, 1)
                people.append((int(left * width), int(top * height), int(right * width), int(bottom * height)))
        return people


class PresenceMonitor:
    """Tracks whether someone is in front of the camera. Call update() in a loop."""

    def __init__(self, camera_index=0, leave_after=2.0):
        self.leave_after = leave_after
        self.detector = PersonDetector()

        self.camera_index = camera_index
        self.camera = None
        if not self._open_camera():
            raise CameraError(f"Couldn't open camera {camera_index}")

        self.person_present = False
        self.frame = None
        self.people = []
        self.last_seen = 0.0
        self.last_frame_time = time.monotonic()
        self.dropped_since = None  # when the current dropout started, None while frames arrive
        self.last_reconnect = 0.0

    def _open_camera(self):
        """Opens the camera, True if it worked. Tries its fixed name first, because after a
        USB dropout the camera comes back as a new device and may get a different /dev/videoN."""
        sources = [(str(name), cv2.CAP_V4L2) for name in sorted(CAMERA_NAMES.glob("*-video-index0"))]
        sources.append((self.camera_index, cv2.CAP_ANY))
        for source, backend in sources:
            camera = cv2.VideoCapture(source, backend)
            if camera.isOpened():
                camera.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                camera.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                self.camera = camera
                return True
            camera.release()
        return False

    def _reconnect(self):
        """Closes the camera and opens it again (it may have dropped off USB and come straight back)."""
        if self.camera is not None:
            self.camera.release()
            self.camera = None
        if self._open_camera():
            log("Camera reopened")

    def _read(self):
        return self.camera.read() if self.camera is not None else (False, None)

    def update(self):
        """Checks one frame. Returns ARRIVED, LEFT, or None."""
        got_frame, frame = self._read()
        now = time.monotonic()

        if not got_frame:
            if self.dropped_since is None:
                self.dropped_since = now
                log("Camera feed dropped, reconnecting")
            if now - self.last_reconnect < RECONNECT_EVERY:
                time.sleep(0.05)
                return None
            self.last_reconnect = now
            self._reconnect()
            got_frame, frame = self._read()
            if not got_frame:
                if now - self.dropped_since >= CAMERA_TIMEOUT:
                    raise CameraError("Lost the camera feed")  # still gone after trying for CAMERA_TIMEOUT
                time.sleep(0.05)
                return None

        if self.dropped_since is not None:
            log(f"Camera feed back after {now - self.dropped_since:.1f} s")
            self.dropped_since = None
        self.last_frame_time = now
        self.frame = frame
        self.people = self.detector.find_people(frame)

        if self.people:
            self.last_seen = now
            if not self.person_present:
                self.person_present = True
                return ARRIVED
        elif self.person_present and now - self.last_seen > self.leave_after:
            self.person_present = False
            return LEFT

        return None

    def close(self):
        if self.camera is not None:
            self.camera.release()
            self.camera = None

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()


if __name__ == "__main__":
    try:
        with PresenceMonitor() as monitor:
            print("Watching for people... press Ctrl+C to stop.")
            while True:
                event = monitor.update()
                if event == ARRIVED:
                    print(f"[{datetime.now():%H:%M:%S}] Person present")
                elif event == LEFT:
                    print(f"[{datetime.now():%H:%M:%S}] No one present")
    except KeyboardInterrupt:
        print("\nStopped.")
    except (CameraError, FileNotFoundError) as error:
        print(f"Error: {error}")
