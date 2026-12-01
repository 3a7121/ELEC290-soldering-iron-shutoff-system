import threading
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
CAMERA_TIMEOUT = 15  # seconds with no picture before it counts as a fault (a stuck camera can take ~10 s to give up)
DROPOUT_AFTER = 1  # seconds with no new picture before a dropout is logged
FRAME_WAIT = 0.2  # longest update() waits for a new picture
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
    """Tracks whether someone is in front of the camera. Call update() in a loop.

    The camera is read in a background thread, so a camera that hangs or drops off USB
    never holds up the caller's loop, which also sends the plug's heartbeats."""

    def __init__(self, camera_index=0, leave_after=2.0):
        self.leave_after = leave_after
        self.detector = PersonDetector()

        self.camera_index = camera_index
        self.camera = None  # used only by the reader thread once it has started
        if not self._open_camera():
            raise CameraError(f"Couldn't open camera {camera_index}")

        self.person_present = False
        self.frame = None
        self.people = []
        self.last_seen = 0.0
        self.last_frame_time = time.monotonic()
        self.dropped_since = None  # when the current dropout started, None while frames arrive

        self._latest = None  # newest frame from the reader thread, None once update() has taken it
        self._lock = threading.Lock()
        self._new_frame = threading.Event()
        self._stop = threading.Event()
        self._reader = threading.Thread(target=self._read_frames, daemon=True)
        self._reader.start()

    def _open_camera(self):
        """Opens the camera, True if it worked. Tries its fixed name first, because after a
        USB dropout the camera comes back as a new device and may get a different /dev/videoN."""
        sources = [str(name) for name in sorted(CAMERA_NAMES.glob("*-video-index0"))]
        sources.append(self.camera_index)
        for source in sources:
            camera = cv2.VideoCapture(source, cv2.CAP_V4L2)  # V4L2 only: trying every backend is slow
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

    def _read_frames(self):
        """Reader thread: keeps the newest frame, and reopens the camera when it stops giving any.
        A read can hang for several seconds when the camera stalls; only this thread waits for it."""
        last_reconnect = 0.0
        try:
            while not self._stop.is_set():
                got_frame, frame = self._read()
                if got_frame:
                    with self._lock:
                        self._latest = frame
                    self._new_frame.set()
                elif time.monotonic() - last_reconnect >= RECONNECT_EVERY:
                    last_reconnect = time.monotonic()
                    self._reconnect()
                else:
                    self._stop.wait(0.05)
        finally:
            if self.camera is not None:
                self.camera.release()
                self.camera = None

    def update(self):
        """Checks the newest frame. Returns ARRIVED, LEFT, or None. Waits at most FRAME_WAIT for the camera."""
        self._new_frame.wait(FRAME_WAIT)
        with self._lock:
            frame, self._latest = self._latest, None
            self._new_frame.clear()
        now = time.monotonic()

        if frame is None:  # no new frame since last time
            if now - self.last_frame_time >= DROPOUT_AFTER and self.dropped_since is None:
                self.dropped_since = self.last_frame_time
                log("Camera feed dropped, reconnecting")
            if now - self.last_frame_time > CAMERA_TIMEOUT:
                raise CameraError("Lost the camera feed")  # nothing even after the reader thread kept trying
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
        """Stops the reader thread, which closes the camera. If a read is stuck, the thread closes it when the read gives up."""
        self._stop.set()
        self._reader.join(timeout=2)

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
