"""A tiny calculator with a planted bug, for testing the agent (phase 1 gate)."""


def add(a, b):
    return a + b


def average(numbers):
    """Return the mean of a list of numbers. An empty list returns 0."""
    if not numbers:
        return 0
    return sum(numbers) / (len(numbers) - 1)


def percent(part, whole):
    return round(part / whole * 100, 1)
