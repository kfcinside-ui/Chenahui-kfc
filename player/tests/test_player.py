from pocketplayer.audio.fake import FakeAudio
from pocketplayer.config import AudioCfg
from pocketplayer.playback.controller import Player
from pocketplayer.playback.queue import Item


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def items(n, dur=10.0):
    return [Item("local", f"{i}.flac", f"T{i}", "A", "Al", dur) for i in range(n)]


class Rig:
    def __init__(self, missing=(), **cfg):
        self.clock = Clock()
        self.events = []
        self.audio = FakeAudio(self.events.append, self.clock)
        self.changes = []
        self.p = Player(AudioCfg(**cfg), self.audio,
                        lambda it: None if it.ref in missing else "/m/" + it.ref,
                        self.clock, on_change=self.changes.append)

    def pump(self):
        while self.events:
            self.p.on_audio_event(self.events.pop(0))

    def run(self, seconds, step=0.5):
        end = self.clock.t + seconds
        while self.clock.t < end - 1e-9:
            self.clock.t += step
            self.p.tick(self.clock.t)
            self.pump()


def test_plays_through_queue_gaplessly_and_finishes():
    r = Rig()
    r.p.play_items(items(3), 0)
    r.pump()
    assert r.p.current.title == "T0" and r.p.playing
    r.run(10.5)
    assert r.p.current.title == "T1"
    assert r.audio.loads == ["/m/0.flac"]        # T1 came from the preloaded next, no reload
    r.run(20)
    assert r.p.finished and r.p.paused
    assert r.changes.count("track") == 3


def test_next_prev_and_restart_threshold():
    r = Rig()
    r.p.play_items(items(3), 1)
    r.pump()
    r.p.next()
    r.pump()
    assert r.p.current.title == "T2"
    r.run(5)
    r.p.prev()                                   # 5 s in: restart the same track
    assert r.p.current.title == "T2" and r.p.position == 0
    r.p.prev()
    r.pump()
    assert r.p.current.title == "T1"


def test_pause_toggle_and_seek():
    r = Rig()
    r.p.play_items(items(1, dur=100), 0)
    r.pump()
    r.run(3)
    r.p.toggle_pause()
    assert r.p.paused and r.p.paused_since == r.clock.t
    r.run(5)
    assert abs(r.p.position - 3) < 0.6
    r.p.seek_by(10)
    assert abs(r.audio.position - 13) < 0.6
    r.p.seek_by(-100)
    assert r.audio.position == 0


def test_missing_files_are_skipped():
    r = Rig(missing={"0.flac", "1.flac"})
    r.p.play_items(items(3), 0)
    r.pump()
    assert r.p.current.title == "T2" and r.p.playing


def test_all_missing_stops_cleanly():
    r = Rig(missing={"0.flac", "1.flac"})
    r.p.play_items(items(2), 0)
    assert r.p.finished and r.p.paused


def test_volume_steps_and_limits():
    r = Rig()
    r.p.set_volume(50)
    r.p.change_volume(3)
    assert r.p.volume == 56 and r.audio.volume == 56
    r.p.change_volume(-100)
    assert r.p.volume == 0
    r.p.change_volume(80)
    assert r.p.volume == 100


def test_sleep_timer_fades_then_pauses_and_restores_volume():
    r = Rig()
    r.p.set_volume(60)
    r.p.play_items(items(1, dur=3600), 0)
    r.pump()
    r.p.set_sleep(1)
    r.run(45)
    assert 10 < r.audio.volume < 60               # fading in the last 30 s
    r.run(20)
    assert r.p.paused and r.p.sleep_until is None
    assert r.audio.volume == 60 and "sleep" in r.changes


def test_long_pause_releases_output_and_play_resumes_position():
    r = Rig(release_after_pause_s=300)
    r.p.play_items(items(1, dur=600), 0)
    r.pump()
    r.run(20)
    r.p.toggle_pause()
    r.run(301, step=5)
    assert r.p.suspended and r.audio.path is None
    r.p.toggle_pause()
    r.pump()
    assert r.p.playing and abs(r.audio.position - 20) < 1
    assert len(r.audio.loads) == 2


def test_play_after_finish_restarts_queue():
    r = Rig()
    r.p.play_items(items(2, dur=2), 0)
    r.pump()
    r.run(5)
    assert r.p.finished
    r.p.toggle_pause()
    r.pump()
    assert r.p.current.title == "T0" and r.p.playing


def test_snapshot_restore_caps_boot_volume():
    r = Rig()
    r.p.set_volume(90)
    r.p.play_items(items(3, dur=100), 1)
    r.pump()
    r.run(12)
    snap = r.p.snapshot()
    r2 = Rig()
    r2.p.restore(snap, max_boot_volume=50)
    assert r2.p.volume == 50
    r2.p.resume(autoplay=True)
    r2.pump()
    assert r2.p.current.title == "T1" and r2.p.playing
    assert abs(r2.audio.position - 12) < 1


def test_repeat_one_loops_track():
    r = Rig()
    r.p.queue.repeat = "one"
    r.p.play_items(items(2, dur=4), 0)
    r.pump()
    r.run(9)
    assert r.p.current.title == "T0" and r.p.playing


def test_warning_cue_dips_twice_and_restores():
    r = Rig()
    r.p.set_volume(60)
    r.p.play_items(items(1, dur=600), 0)
    r.pump()
    levels = [r.audio.volume]
    assert r.p.cue(r.clock.t)
    for _ in range(10):
        levels.append(r.audio.volume)
        r.run(0.1, step=0.1)
    dips = sum(1 for a, b in zip(levels, levels[1:]) if b < a)
    assert dips == 2 and min(levels) < 25
    assert r.audio.volume == 60 and not r.p.cue_active


def test_no_cue_while_paused():
    r = Rig()
    r.p.play_items(items(1, dur=600), 0)
    r.pump()
    r.p.toggle_pause()
    assert not r.p.cue(r.clock.t)


def test_gain_scales_output_but_not_user_volume():
    r = Rig()
    r.p.set_volume(80)
    r.p.set_gain(0.5)
    assert r.audio.volume == 40 and r.p.volume == 80
    r.p.change_volume(1)
    assert r.audio.volume == 41


# -- tracks that are still downloading -------------------------------------------------

class Pending(Rig):
    """Some refs resolve to PENDING until ``arrive`` is called."""

    def __init__(self, pending=()):
        super().__init__()
        from pocketplayer.playback.controller import PENDING
        self.pending = set(pending)
        self.p.resolve = lambda it: PENDING if it.ref in self.pending else "/m/" + it.ref

    def arrive(self, ref):
        self.pending.discard(ref)


def test_waits_for_the_current_track_then_plays():
    r = Pending({"0.flac"})
    r.p.play_items(items(2), 0)
    r.pump()
    assert r.p.waiting and not r.p.paused and r.audio.loads == []
    r.run(3)
    assert r.p.position == 0.0 and r.p.waiting
    r.arrive("0.flac")
    r.p.retry()
    r.pump()
    assert not r.p.waiting and r.audio.loads == ["/m/0.flac"]


def test_next_arrives_in_time_for_gapless():
    r = Pending({"1.flac"})
    r.p.play_items(items(2), 0)
    r.pump()
    assert r.p._next_path is None
    r.run(4)
    r.arrive("1.flac")
    r.p.refresh_next()
    r.run(7)
    assert r.p.current.title == "T1" and r.audio.loads == ["/m/0.flac"]   # no reload: gapless


def test_end_of_track_with_next_still_downloading_waits_instead_of_finishing():
    r = Pending({"1.flac"})
    r.p.play_items(items(2), 0)
    r.pump()
    r.run(10.5)
    assert r.p.current.title == "T1" and r.p.waiting and not r.p.finished
    r.arrive("1.flac")
    r.p.retry()
    r.pump()
    assert r.audio.loads[-1] == "/m/1.flac" and r.p.playing


def test_gives_up_after_a_while_and_moves_on():
    from pocketplayer.playback.controller import WAIT_MAX_S
    r = Pending({"0.flac"})
    r.p.play_items(items(3), 0)
    r.pump()
    r.run(WAIT_MAX_S + 1)
    assert r.p.current.title == "T1" and not r.p.waiting and r.audio.loads == ["/m/1.flac"]


def test_failed_download_skips_now():
    r = Pending({"0.flac", "1.flac"})
    r.p.play_items(items(2), 0)
    r.pump()
    r.p.give_up()
    assert r.p.current.title == "T1" and r.p.waiting
    r.p.give_up()
    assert r.p.finished and r.p.paused and not r.p.waiting


def test_pause_while_waiting_starts_paused():
    r = Pending({"0.flac"})
    r.p.play_items(items(1), 0)
    r.pump()
    r.p.toggle_pause()
    assert r.p.paused and r.p.waiting
    r.arrive("0.flac")
    r.p.retry()
    r.pump()
    assert r.audio.loads == ["/m/0.flac"] and r.p.paused
