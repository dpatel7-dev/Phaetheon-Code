"""A small shop's cart: an example project to try Phaethon Code on. It has bugs, and the tests find them:

    python3 -m unittest -q
"""
TAX = 0.06625          # New Jersey sales tax

CODES = {'SAVE10': ('off', 10), 'HALF': ('percent', 50)}


class Cart:
    def __init__(self):
        self.lines = []

    def add(self, name, price, qty=1):
        if qty < 1:
            raise ValueError('qty must be at least 1')
        self.lines.append((name, price, qty))

    def subtotal(self):
        return sum(price * qty for _, price, qty in self.lines)

    def total(self, code=None):
        """What the customer pays: the subtotal, less any discount code, plus tax, in dollars and cents."""
        sub = self.subtotal()
        if code:
            kind, amount = CODES[code]
            if kind == 'off':
                sub -= amount
            else:
                sub -= sub * amount / 100
        return round(sub * (1 + TAX), 2)
