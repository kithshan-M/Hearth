from calc import add, average, percent


def test_add():
    assert add(2, 3) == 5


def test_average():
    assert average([2, 4, 6]) == 4
    assert average([]) == 0


def test_percent():
    assert percent(1, 4) == 25.0
