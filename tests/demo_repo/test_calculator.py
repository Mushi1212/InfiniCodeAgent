import unittest

from calculator import add, sub, mul, div, evaluate_expr


class TestBasicOps(unittest.TestCase):
    def test_add(self):
        self.assertEqual(add(2, 3), 5)
        self.assertEqual(add(-1, 1), 0)

    def test_sub(self):
        self.assertEqual(sub(5, 3), 2)

    def test_mul(self):
        self.assertEqual(mul(4, 6), 24)

    def test_div(self):
        self.assertEqual(div(8, 2), 4)
        with self.assertRaises(ValueError):
            div(1, 0)


class TestEvaluateExpr(unittest.TestCase):
    def test_simple(self):
        self.assertEqual(evaluate_expr("1 + 2"), 3)
        self.assertEqual(evaluate_expr("10 - 4"), 6)

    def test_precedence(self):
        self.assertEqual(evaluate_expr("2 + 3 * 4"), 14)
        self.assertEqual(evaluate_expr("10 / 2 - 3"), 2)

    def test_unary_minus(self):
        self.assertEqual(evaluate_expr("-3 + 5"), 2)

    def test_errors(self):
        with self.assertRaises(ValueError):
            evaluate_expr("")
        with self.assertRaises(ValueError):
            evaluate_expr("1 / 0")
        with self.assertRaises(ValueError):
            evaluate_expr("1 + @")


if __name__ == "__main__":
    unittest.main()
