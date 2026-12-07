import unittest
from decimal import Decimal

from cart import Cart


def cart(*lines):
    c = Cart()
    for name, price, qty in lines:
        c.add(name, price, qty)
    return c


class TestCart(unittest.TestCase):
    def test_plain_total(self):
        self.assertEqual(Decimal(str(cart(('pen', 4.99, 2)).total())), Decimal('10.64'))

    def test_money_rounds_half_up(self):
        # $4.00 with tax is exactly $4.265: money rounds that up to $4.27
        self.assertEqual(Decimal(str(cart(('mug', 4.00, 1)).total())), Decimal('4.27'))

    def test_half_price_code(self):
        self.assertEqual(Decimal(str(cart(('lamp', 20.00, 1)).total('HALF'))), Decimal('10.66'))

    def test_save10_never_below_zero(self):
        self.assertEqual(Decimal(str(cart(('card', 8.00, 1)).total('SAVE10'))), Decimal('0.00'))

    def test_unknown_code_says_so(self):
        with self.assertRaises(ValueError):
            cart(('pen', 4.99, 1)).total('FREESTUFF')

    def test_needs_at_least_one(self):
        with self.assertRaises(ValueError):
            Cart().add('pen', 4.99, 0)


if __name__ == '__main__':
    unittest.main()
