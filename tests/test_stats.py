import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from services.stats_service import compute_sales_summary
from utils.formatting import money, slugify


class StatsTests(unittest.TestCase):
    def test_windows(self):
        now = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)

        def order(hours_ago, amount, name="A"):
            return {
                "amount": amount,
                "product_name": name,
                "paid_at": (now - timedelta(hours=hours_ago)).isoformat(),
            }

        orders = [
            order(1, 100),            # 24h, 7d, 30d
            order(30, 50, "B"),       # 7d, 30d
            order(24 * 10, 25, "A"),  # 30d
            order(24 * 45, 10, "C"),  # só total
        ]
        s = compute_sales_summary(orders, now=now)
        self.assertEqual((s["24h"]["count"], s["24h"]["revenue"]), (1, Decimal("100")))
        self.assertEqual((s["7d"]["count"], s["7d"]["revenue"]), (2, Decimal("150")))
        self.assertEqual((s["30d"]["count"], s["30d"]["revenue"]), (3, Decimal("175")))
        self.assertEqual((s["total"]["count"], s["total"]["revenue"]), (4, Decimal("185")))
        self.assertEqual(s["top_products"][0]["name"], "A")
        self.assertEqual(s["average_ticket"], Decimal("46.25"))

    def test_empty(self):
        s = compute_sales_summary([])
        self.assertEqual(s["total"]["count"], 0)
        self.assertEqual(s["average_ticket"], Decimal("0"))


class FormattingTests(unittest.TestCase):
    def test_money(self):
        self.assertEqual(money(1234.5), "R$ 1.234,50")
        self.assertEqual(money("0"), "R$ 0,00")

    def test_slug(self):
        self.assertEqual(slugify("João Silva!!"), "joao-silva")
        self.assertEqual(slugify("💥"), "cliente")


if __name__ == "__main__":
    unittest.main()
