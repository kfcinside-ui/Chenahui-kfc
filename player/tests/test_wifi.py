"""Wi-Fi bursts: on for work, off when idle, patient after failures."""

from pocketplayer.net.wifi import Burst


def test_burst_on_work_off_when_idle():
    b = Burst(idle_off_s=20)
    assert b.step(0, has_work=False, connected=False) is None and b.state == "off"
    assert b.step(1, True, False) == "on" and b.radio
    assert b.step(2, True, False) is None
    assert b.step(5, True, True) == "online"
    assert b.step(6, True, True) is None
    b.worked(10)
    assert b.step(29, False, True) is None
    assert b.step(30, False, True) == "off" and not b.radio


def test_connect_timeout_backs_off_1_2_5_10_minutes():
    b = Burst(connect_s=20)
    t, waits = 0.0, []
    for _ in range(5):
        assert b.step(t, True, False) == "on"
        assert b.step(t + 19, True, False) is None
        assert b.step(t + 20, True, False) == "failed"
        assert b.offline(t + 21)
        waits.append(b.retry_at - (t + 20))
        assert b.step(b.retry_at - 1, True, False) is None       # still waiting
        t = b.retry_at
    assert waits == [60, 120, 300, 600, 600]


def test_success_resets_the_backoff():
    b = Burst(connect_s=20)
    b.step(0, True, False)
    b.step(20, True, False)
    b.step(80, True, False)
    assert b.step(81, True, True) == "online" and b.fails == 0


def test_kick_retries_at_once():
    b = Burst(connect_s=20)
    b.step(0, True, False)
    b.step(20, True, False)
    assert b.offline(30)
    b.kick()
    assert not b.offline(30)
    assert b.step(30, True, False) == "on"


def test_network_trouble_while_online():
    b = Burst()
    b.step(0, True, False)
    b.step(1, True, True)
    assert b.broke(5) == "failed" and b.state == "backoff" and b.retry_at == 65
    b2 = Burst()
    b2.step(0, True, False)
    b2.step(1, True, True)
    assert b2.step(2, True, False) == "failed"       # the access point went away


def test_hold_keeps_the_radio_on():
    b = Burst(idle_off_s=20, connect_s=20)
    assert b.step(0, False, False, hold=True) == "on"
    assert b.step(100, False, False, hold=True) is None      # no timeout while held
    assert b.step(101, False, True, hold=True) == "online"
    assert b.step(500, False, True, hold=True) is None       # never idles off
    b.release(500)
    assert b.step(519, False, True) is None
    assert b.step(520, False, True) == "off"
