import unittest

from calc import add, multiply


class TestCalculator(unittest.TestCase):
    def test_add_adds(self):
        self.assertEqual(add(2, 3), 5)

    def test_multiply_multiplies(self):
        self.assertEqual(multiply(2, 3), 6)
