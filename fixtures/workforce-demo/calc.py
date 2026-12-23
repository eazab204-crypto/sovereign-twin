"""A tiny calculator, with one defect deliberately in it."""


def add(a, b):
    # The defect: subtraction where the name says addition. The test below
    # catches it, which is the whole point of the fixture.
    return a - b


def multiply(a, b):
    return a * b
