from spring import Fade, Spring, SpringGroup


def run(s, seconds, fps=60):
    for _ in range(int(seconds * fps)):
        s.step(1 / fps)


def test_reaches_target_with_slight_overshoot():
    s = Spring(0)
    s.set_target(100)
    peak = 0
    for _ in range(120):
        s.step(1 / 60)
        peak = max(peak, s.value)
    assert abs(s.value - 100) < 0.5
    assert 100.5 < peak < 115  # slight overshoot, not wobbly


def test_settles_quickly():
    s = Spring(0)
    s.set_target(100)
    run(s, 0.6)
    assert abs(s.value - 100) < 2
    run(s, 1.0)
    assert s.at_rest()


def test_interrupt_keeps_position_and_velocity():
    s = Spring(0)
    s.set_target(100)
    run(s, 0.1)
    v, x = s.velocity, s.value
    s.set_target(20)  # retarget mid-flight
    assert s.value == x and s.velocity == v  # no jump
    s.step(1 / 60)
    assert abs(s.value - x) < 10  # continues smoothly
    run(s, 2)
    assert abs(s.value - 20) < 0.1


def test_frame_rate_independent():
    a, b = Spring(0), Spring(0)
    a.set_target(50)
    b.set_target(50)
    run(a, 0.25, fps=60)
    run(b, 0.25, fps=144)
    assert abs(a.value - b.value) < 1.0


def test_long_stall_is_clamped():
    s = Spring(0)
    s.set_target(100)
    s.step(5.0)
    assert -50 < s.value < 200


def test_snap_and_group():
    g = SpringGroup(w=10, h=5)
    g.set_targets(w=100)
    assert not g.at_rest()
    g.snap(w=100, h=5)
    assert g.at_rest() and g["w"] == 100


def test_fade():
    f = Fade(0)
    f.to(1, 0.2)
    f.step(0.1)
    assert 0.45 < f.value < 0.55
    f.step(0.2)
    assert f.value == 1 and f.at_rest()
    f.to(0, 0)
    assert f.value == 0
