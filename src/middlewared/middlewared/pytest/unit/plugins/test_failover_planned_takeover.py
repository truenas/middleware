from middlewared.plugins.failover_.planned_takeover import PlannedTakeover


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_without_an_announcement_the_takeover_is_not_planned():
    assert PlannedTakeover(15, Clock()).take() is False


def test_an_announcement_covers_one_takeover():
    clock = Clock()
    planned = PlannedTakeover(15, clock)
    planned.announce()
    clock.now += 4
    assert planned.take() is True
    assert planned.take() is False


def test_an_old_announcement_covers_no_takeover():
    clock = Clock()
    planned = PlannedTakeover(15, clock)
    planned.announce()
    clock.now += 16
    assert planned.take() is False
