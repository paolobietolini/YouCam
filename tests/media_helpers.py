import json
import math
import subprocess
from array import array

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst  # noqa: E402

Gst.init(None)

WIDTH, HEIGHT = 320, 180


def frame(red=0, green=0, blue=0, width=WIDTH, height=HEIGHT):
    return Gst.Buffer.new_wrapped(bytes((blue, green, red, 255)) * (width * height))


def tone(index, count=1600):
    return array("f", [math.sin((i + index * count) * 2 * math.pi * 440 / 48000) * 0.2 for i in range(count)])


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-of", "json", "-show_streams", "-show_format", str(path)],
                         check=True, capture_output=True, text=True).stdout
    data = json.loads(out)
    streams = {s["codec_type"]: s for s in data["streams"]}
    return float(data["format"]["duration"]), streams


def decode_video(path):
    """[(pts_seconds, (blue, green, red) at the centre)] for every frame."""
    pipeline = Gst.parse_launch("filesrc name=src ! qtdemux ! h264parse ! avdec_h264 ! videoconvert ! "
                                "video/x-raw,format=BGRx ! appsink name=sink sync=false")
    pipeline.get_by_name("src").set_property("location", str(path))
    sink = pipeline.get_by_name("sink")
    pipeline.set_state(Gst.State.PLAYING)
    frames = []
    while True:
        sample = sink.emit("try-pull-sample", 5 * Gst.SECOND)
        if sample is None:
            break
        structure = sample.get_caps().get_structure(0)
        width, height = structure.get_value("width"), structure.get_value("height")
        buffer = sample.get_buffer()
        offset = (height // 2) * width * 4 + (width // 2) * 4
        frames.append((buffer.pts / Gst.SECOND, tuple(buffer.extract_dup(offset, 3))))
    ended = sink.get_property("eos")
    pipeline.set_state(Gst.State.NULL)
    assert ended, "movie did not decode to the end"
    return frames
