"""
tests/test_camera.py
-----------------------
The camera over the gameplay: matching the camera file to a recording, where it lands on screen, and building the
copies in Resolve. The fake Resolve here behaves the way Resolve 21 was seen to behave when this was tried out.
"""

from __future__ import annotations

import os
import unittest

from data import camera
from data.config import AppConfig
from resolve.camera_overlay import LONG, SHORT, CameraOverlayError, build_camera_timeline
from tests import helpers

START = 216000                 # a Resolve timeline starts at 01:00:00:00


class FakeClip:
    def __init__(self, path: str, frames: int = 60000, fps: float = 60.0, resolution: str = "1920x1080"):
        self.properties = {"File Path": path, "FPS": fps, "Frames": str(frames), "Resolution": resolution}

    def GetClipProperty(self, name):
        return self.properties.get(name, "")


class FakeItem:
    def __init__(self, clip, start: int, duration: int, source_start: int, source_end: int = None):
        self.clip, self.start, self.duration, self.source_start = clip, start, duration, source_start
        self.source_end = source_start + duration if source_end is None else source_end
        self.properties = {"ZoomX": 1.0, "ZoomY": 1.0, "Pan": 0.0, "Tilt": 0.0}

    def GetMediaPoolItem(self):
        return self.clip

    def GetStart(self):
        return self.start

    def GetDuration(self):
        return self.duration

    def GetSourceStartFrame(self):
        return self.source_start

    def GetSourceEndFrame(self):
        return self.source_end

    def SetProperty(self, key, value):
        self.properties[key] = value
        return True

    def GetProperty(self, key):
        return self.properties.get(key)


class FakeTimeline:
    def __init__(self, project, name: str, width: int = 1920, height: int = 1080):
        self.project, self.name = project, name
        self.tracks = {1: []}
        self.settings = {
            "timelineResolutionWidth": str(width), "timelineResolutionHeight": str(height),
            "timelineFrameRate": 60.0, "useCustomSettings": "0", "timelineInputResMismatchBehavior": "scaleToFit",
        }
        self.markers: dict = {}
        self.playhead = "01:00:00:00"

    def GetName(self):
        return self.name

    def GetStartFrame(self):
        return START

    def GetMarkers(self):
        return {frame: dict(marker) for frame, marker in self.markers.items()}

    def AddMarker(self, frame, color, name, note, duration, custom=""):
        if frame in self.markers:
            return False
        self.markers[frame] = {"color": color, "name": name, "note": note, "customData": custom}
        return True

    def DeleteMarkerAtFrame(self, frame):
        self.markers.pop(frame, None)
        return True

    def SetCurrentTimecode(self, timecode):
        self.playhead = timecode
        return True

    def GetSetting(self, key):
        return self.settings.get(key, "")

    def SetSetting(self, key, value):
        self.settings[key] = value
        return True

    def GetTrackCount(self, kind):
        return len(self.tracks) if kind == "video" else 1

    def GetItemListInTrack(self, kind, track):
        return list(self.tracks.get(track, [])) if kind == "video" else []

    def AddTrack(self, kind):
        self.tracks[len(self.tracks) + 1] = []
        return True

    def DeleteClips(self, items, ripple):
        assert ripple is False, "removing the camera must never move the gameplay"
        for track in self.tracks.values():
            track[:] = [item for item in track if item not in items]
        return True

    def DuplicateTimeline(self, name):
        if any(t.name == name for t in self.project.timelines):
            return None
        copy = FakeTimeline(self.project, name)
        copy.settings = dict(self.settings)
        copy.markers = self.GetMarkers()
        copy.tracks = {
            number: [FakeItem(i.clip, i.start, i.duration, i.source_start, i.source_end) for i in items]
            for number, items in self.tracks.items()
        }
        for number, items in self.tracks.items():
            for old, new in zip(items, copy.tracks[number]):
                new.properties = dict(old.properties)
        self.project.timelines.append(copy)
        return copy


class FakePool:
    def __init__(self, project):
        self.project = project
        self.clips = []
        self.imported = []
        self.appends = []
        self.batch_limit = None          # how many of a batch Resolve really takes
        self.refuse_import = False

    def GetRootFolder(self):
        pool = self

        class Folder:
            def GetClipList(self):
                return list(pool.clips)

            def GetSubFolderList(self):
                return []

        return Folder()

    def ImportMedia(self, paths):
        if self.refuse_import:
            return []
        added = [FakeClip(path) for path in paths]
        self.clips += added
        self.imported += paths
        return added

    def CreateEmptyTimeline(self, name):
        if any(t.name == name for t in self.project.timelines):
            return None
        timeline = FakeTimeline(self.project, name)
        self.project.timelines.append(timeline)
        return timeline

    def AppendToTimeline(self, infos):
        taken = infos if self.batch_limit is None else infos[: self.batch_limit]
        self.appends.append(list(infos))
        timeline = self.project.current
        placed = []
        for info in taken:
            length = info["endFrame"] - info["startFrame"]
            if "trackIndex" in info:
                assert info["mediaType"] == 1, "picture only: the camera's sound is not wanted"
                track, start = info["trackIndex"], info["recordFrame"]
            else:                            # the pieces of a new timeline: one after the other, with their sound
                track, start = 1, START + sum(i.duration for i in timeline.tracks[1])
            item = FakeItem(info["mediaPoolItem"], start, length, info["startFrame"])
            timeline.tracks[track].append(item)
            placed.append(item)
        return placed


class FakeProject:
    def __init__(self):
        self.timelines = []
        self.current = None
        self.pool = FakePool(self)

    def GetName(self):
        return "Match project"

    def SetRenderSettings(self, settings):
        self.render_settings = dict(settings)
        return True

    def GetCurrentTimeline(self):
        return self.current

    def SetCurrentTimeline(self, timeline):
        self.current = timeline
        return True

    def GetTimelineCount(self):
        return len(self.timelines)

    def GetTimelineByIndex(self, index):
        return self.timelines[index - 1]

    def GetMediaPool(self):
        return self.pool


class Where(unittest.TestCase):
    """The numbers measured in Resolve 21: a Pan of P moves a clip P x (its width at zoom 1 / timeline width)."""

    def centre_resolve_would_use(self, layout, spot, camera_size=(1920, 1080)):
        fit = min(layout.width / camera_size[0], layout.height / camera_size[1])
        base_width, base_height = camera_size[0] * fit, camera_size[1] * fit
        return (layout.width / 2 + spot.pan * base_width / layout.width,
                layout.height / 2 - spot.tilt * base_height / layout.height)

    def test_long_video_bottom_right(self):
        layout = camera.Layout(1920, 1080, "bottom_right", 0.25, camera.LONG_MARGIN)
        spot = camera.place(layout, 1920, 1080)
        self.assertEqual([round(v) for v in spot.box], [1416, 786, 1896, 1056])
        self.assertAlmostEqual(spot.zoom, 0.25)
        self.assertAlmostEqual(spot.pan, 696.0)
        self.assertAlmostEqual(spot.tilt, -381.0)

    def test_short_bottom_left_fills_the_black_strip_under_the_gameplay(self):
        layout = camera.Layout(1080, 1920, "bottom_left", 0.25)
        spot = camera.place(layout, 1920, 1080)
        self.assertEqual([round(v) for v in spot.box], [0, 1768, 270, 1920])
        self.assertAlmostEqual(spot.zoom, 0.25)
        self.assertAlmostEqual(spot.pan, -405.0)
        self.assertAlmostEqual(spot.tilt, -2794.07, places=1)      # NOT -884: Resolve scales Tilt in a vertical video
        gameplay_bottom = 1920 / 2 + 1920 * 0.842 / 2
        self.assertGreaterEqual(spot.box[1], gameplay_bottom - 1)

    def test_every_corner_lands_where_resolve_will_draw_it(self):
        for width, height in ((1920, 1080), (1080, 1920), (2560, 1440)):
            for corner in camera.CORNERS:
                for camera_size in ((1920, 1080), (1280, 960)):
                    layout = camera.Layout(width, height, corner, 0.3, 10)
                    spot = camera.place(layout, *camera_size)
                    x, y = self.centre_resolve_would_use(layout, spot, camera_size)
                    self.assertAlmostEqual(x, (spot.box[0] + spot.box[2]) / 2)
                    self.assertAlmostEqual(y, (spot.box[1] + spot.box[3]) / 2)
                    self.assertAlmostEqual(spot.box[2] - spot.box[0], 0.3 * width)


class FindingTheCameraFile(unittest.TestCase):
    def setUp(self):
        self.root = helpers.make_temp_dir(self)
        self.recording = self.file("Matches", helpers.recording_name("10-20-30"))

    def file(self, *parts):
        path = os.path.join(self.root, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        helpers.write_text(path, "")
        return path

    def test_a_camera_folder_beside_the_recordings_or_one_level_up(self):
        self.assertIsNone(camera.find_camera_file(self.recording))
        above = self.file("Camera", helpers.recording_name("10-20-31", "mp4"))
        self.assertEqual(camera.find_camera_file(self.recording), above)
        beside = self.file("Matches", "Camera", helpers.recording_name("10-20-30"))
        self.assertEqual(camera.find_camera_file(self.recording), beside)

    def test_a_chosen_folder_comes_first(self):
        self.file("Camera", helpers.recording_name("10-20-30"))
        mine = self.file("webcam", helpers.recording_name("10-20-32", "mov"))
        self.assertEqual(camera.find_camera_file(self.recording, os.path.dirname(mine)), mine)

    def test_the_closest_start_time_wins_and_far_ones_do_not_count(self):
        self.file("Camera", helpers.recording_name("10-35-45"))
        self.assertIsNone(camera.find_camera_file(self.recording))
        self.file("Camera", helpers.recording_name("10-20-37"))
        near = self.file("Camera", helpers.recording_name("10-20-28"))
        self.assertEqual(camera.find_camera_file(self.recording), near)

    def test_in_the_recordings_own_folder_it_has_to_say_it_is_the_camera(self):
        self.file("Matches", helpers.recording_name("10-20-31"))
        self.assertIsNone(camera.find_camera_file(self.recording))
        named = self.file("Matches", "2026-01-02 10-20-30 cam.mkv")
        self.assertEqual(camera.find_camera_file(self.recording), named)

    def test_telling_camera_clips_from_gameplay(self):
        self.assertTrue(camera.is_camera_file(os.path.join(self.root, "Camera", "x.mkv")))
        self.assertTrue(camera.is_camera_file(os.path.join(self.root, "Matches", "2026-01-02 10-20-30 cam.mkv")))
        self.assertTrue(camera.is_camera_file(os.path.join(self.root, "webcam", "x.mkv"), os.path.join(self.root, "webcam")))
        self.assertFalse(camera.is_camera_file(self.recording))
        self.assertFalse(camera.is_camera_file(os.path.join(self.root, "Matches", "campaign.mkv")))
        self.assertFalse(camera.is_camera_file(""))


class Building(unittest.TestCase):
    def setUp(self):
        root = helpers.make_temp_dir(self)
        self.recording = os.path.join(root, helpers.recording_name("10-20-30"))
        os.makedirs(os.path.join(root, "Camera"))
        self.camera_file = os.path.join(root, "Camera", helpers.recording_name("10-20-30"))
        for path in (self.recording, self.camera_file):
            helpers.write_text(path, "")
        self.project = FakeProject()
        self.game = FakeClip(self.recording)
        self.project.pool.clips.append(self.game)
        self.timeline = FakeTimeline(self.project, "Timeline 1")
        self.timeline.tracks[1] = [FakeItem(self.game, START, 600, 1000), FakeItem(self.game, START + 600, 300, 9000)]
        self.project.timelines.append(self.timeline)
        self.project.current = self.timeline

    def build(self, kind=LONG, corner=None, size=0.25, lag=0.0, zoom=0.842, camera_for=None):
        corner = corner or ("bottom_right" if kind == LONG else "bottom_left")
        return build_camera_timeline(
            self.project, kind, corner, size, camera_for or camera.find_camera_file, camera.is_camera_file, lag, zoom,
        )

    def camera_pieces(self):
        timeline = self.project.current
        return timeline.tracks[len(timeline.tracks)]

    def test_the_long_video_gets_the_camera_cut_to_match_on_a_copy(self):
        result = self.build()
        self.assertEqual(result.timeline_name, "Timeline 1 - LONG with camera")
        self.assertIs(self.project.current.name, result.timeline_name)
        self.assertEqual([(i.start, i.duration, i.source_start) for i in self.camera_pieces()],
                         [(START, 600, 1000), (START + 600, 300, 9000)])
        self.assertEqual((result.camera_pieces, result.expected_camera_pieces, result.not_set), (2, 2, 0))
        for item in self.camera_pieces():
            self.assertEqual(item.properties["Scaling"], 2)
            self.assertAlmostEqual(item.properties["ZoomX"], 0.25)
            self.assertAlmostEqual(item.properties["Pan"], 696.0)
            self.assertAlmostEqual(item.properties["Tilt"], -381.0)
        self.assertEqual(len(self.timeline.tracks), 1, "the user's own timeline is not touched")
        self.assertEqual(self.timeline.tracks[1][0].properties["ZoomX"], 1.0)

    def test_the_short_is_vertical_with_the_gameplay_zoomed(self):
        result = self.build(SHORT)
        short = self.project.current
        self.assertEqual(result.timeline_name, "Timeline 1 - SHORT with camera")
        self.assertEqual((short.settings["timelineResolutionWidth"], short.settings["timelineResolutionHeight"]),
                         ("1080", "1920"))
        self.assertEqual(short.settings["timelineInputResMismatchBehavior"], "scaleToCrop")
        self.assertEqual([i.properties["ZoomX"] for i in short.tracks[1]], [0.842, 0.842])
        self.assertAlmostEqual(self.camera_pieces()[0].properties["Pan"], -405.0)
        self.assertEqual(self.timeline.settings["timelineResolutionWidth"], "1920")

    def test_pressing_again_on_a_copy_replaces_the_camera_instead_of_stacking_it(self):
        self.build()
        result = self.build(SHORT)
        self.assertEqual(result.timeline_name, "Timeline 1 - SHORT with camera")
        self.assertEqual(len(self.project.current.tracks), 2)
        self.assertEqual(len(self.camera_pieces()), 2)

    def test_a_second_copy_gets_its_own_name(self):
        self.build()
        self.project.current = self.timeline
        self.assertEqual(self.build().timeline_name, "Timeline 1 - LONG with camera (2)")
        self.assertEqual(self.project.pool.imported, [self.camera_file], "the camera file is not added twice")

    def test_the_long_video_is_refused_on_a_vertical_timeline(self):
        self.timeline.settings.update(timelineResolutionWidth="1080", timelineResolutionHeight="1920")
        with self.assertRaisesRegex(CameraOverlayError, "vertical"):
            self.build()
        self.assertEqual(len(self.project.timelines), 1)

    def test_without_camera_footage_the_long_video_says_so_and_the_short_is_still_made(self):
        os.remove(self.camera_file)
        with self.assertRaisesRegex(CameraOverlayError, "No camera footage"):
            self.build()
        self.assertEqual(len(self.project.timelines), 1)
        result = self.build(SHORT)
        self.assertEqual(result.timeline_name, "Timeline 1 - SHORT")
        self.assertEqual((result.camera_pieces, result.missing), (0, [helpers.recording_name("10-20-30")]))
        self.assertEqual(self.project.current.tracks[1][0].properties["ZoomX"], 0.842)

    def test_camera_lag_takes_later_camera_frames(self):
        self.build(lag=0.5)
        self.assertEqual([i.source_start for i in self.camera_pieces()], [1030, 9030])

    def test_a_camera_that_started_late_or_stopped_early_leaves_those_bits_empty(self):
        self.timeline.tracks[1][0].source_start, self.timeline.tracks[1][0].source_end = 0, 600
        self.build(lag=-1.0)
        first = self.camera_pieces()[0]
        self.assertEqual((first.start, first.duration, first.source_start), (START + 60, 540, 0))
        self.project.current = self.timeline
        self.project.pool.clips[-1].properties["Frames"] = "9100"
        result = self.build()
        self.assertEqual([i.duration for i in self.camera_pieces()], [600, 100])
        self.project.current = self.timeline
        self.project.pool.clips[-1].properties["Frames"] = "700"
        result = self.build()
        self.assertEqual((result.outside, result.camera_pieces), (1, 1))

    def test_slow_motion_pieces_are_pointed_out(self):
        self.timeline.tracks[1][1].source_end = 9150                       # 300 frames long, 150 of recording
        self.assertEqual(self.build().retimed, 1)

    def test_pieces_resolve_leaves_out_of_the_batch_are_added_one_by_one(self):
        self.project.pool.batch_limit = 1
        result = self.build()
        self.assertEqual((result.camera_pieces, result.expected_camera_pieces), (2, 2))

    def test_nothing_is_made_when_there_is_nothing_to_work_on(self):
        self.project.current = None
        with self.assertRaisesRegex(CameraOverlayError, "No timeline"):
            self.build()
        self.project.current = self.timeline
        self.timeline.tracks[1] = []
        with self.assertRaisesRegex(CameraOverlayError, "no gameplay"):
            self.build()
        self.assertEqual(len(self.project.timelines), 1)

    def test_a_camera_file_resolve_will_not_take_leaves_no_half_made_copy(self):
        self.project.pool.refuse_import = True
        with self.assertRaisesRegex(CameraOverlayError, "would not add"):
            self.build()
        self.assertEqual(len(self.project.timelines), 1)


class Settings(unittest.TestCase):
    def test_the_layouts_start_the_way_they_were_asked_for(self):
        config = AppConfig()
        self.assertEqual((config.camera_long_corner, config.camera_short_corner), ("bottom_right", "bottom_left"))
        self.assertEqual((config.camera_short_size, config.camera_short_zoom), (0.25, 0.842))

    def test_nonsense_in_the_file_is_put_right(self):
        config = AppConfig.from_dict({
            "camera_long_corner": "middle", "camera_long_size": 9, "camera_short_zoom": "big", "camera_folder": 7,
        })
        self.assertEqual((config.camera_long_corner, config.camera_long_size), ("bottom_right", 0.60))
        self.assertEqual((config.camera_short_zoom, config.camera_folder), (0.842, ""))


if __name__ == "__main__":
    unittest.main()
