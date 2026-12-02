import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from services.abuse_service import blocked_until
from services.coupon_service import apply_discount, check_coupon, is_valid_code, normalize_code
from services.mercadopago import MercadoPagoError, clamp_expiration, format_expiration, parse_pix_response, pick_approved
from services.transcript_service import render_transcript

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


class CouponTests(unittest.TestCase):
    def test_codes(self):
        self.assertEqual(normalize_code("  bemvindo10 "), "BEMVINDO10")
        self.assertTrue(is_valid_code("BEM-VINDO_10"))
        self.assertFalse(is_valid_code("ab"))
        self.assertFalse(is_valid_code("com espaco"))

    def test_percent_and_fixed(self):
        self.assertEqual(apply_discount("100.00", {"kind": "percent", "value": 10}), (Decimal("90.00"), Decimal("10.00")))
        self.assertEqual(apply_discount("100.00", {"kind": "fixed", "value": 30}), (Decimal("70.00"), Decimal("30.00")))

    def test_floor_and_cap(self):
        final, disc = apply_discount("50.00", {"kind": "fixed", "value": 500})
        self.assertEqual(final, Decimal("1.00"))
        final, _ = apply_discount("100.00", {"kind": "percent", "value": 100})
        self.assertEqual(final, Decimal("10.00"))  # teto de 90%
        self.assertEqual(apply_discount("1.00", {"kind": "fixed", "value": 5}), (Decimal("1.00"), Decimal("0")))

    def test_validation(self):
        ok = {"is_active": True, "used_count": 0, "max_uses": 2}
        self.assertIsNone(check_coupon(ok, "p1", NOW))
        self.assertIn("não encontrado", check_coupon(None, "p1", NOW))
        self.assertIn("desativado", check_coupon({**ok, "is_active": False}, "p1", NOW))
        self.assertIn("limite", check_coupon({**ok, "used_count": 2}, "p1", NOW))
        self.assertIn("expirou", check_coupon({**ok, "expires_at": (NOW - timedelta(hours=1)).isoformat()}, "p1", NOW))
        self.assertIn("não vale", check_coupon({**ok, "product_id": "p2"}, "p1", NOW))
        self.assertIsNone(check_coupon({**ok, "product_id": "p1"}, "p1", NOW))


class AbuseTests(unittest.TestCase):
    def _orders(self, n, by="u1", hours=2):
        return [{"status": "cancelled", "cancelled_by": by, "cancelled_at": (NOW - timedelta(hours=hours)).isoformat()} for _ in range(n)]

    def test_blocks_after_limit(self):
        self.assertIsNotNone(blocked_until(self._orders(3), "u1", 3, 24, NOW))
        self.assertIsNotNone(blocked_until(self._orders(3, by="system"), "u1", 3, 24, NOW))

    def test_not_blocked(self):
        self.assertIsNone(blocked_until(self._orders(2), "u1", 3, 24, NOW))
        self.assertIsNone(blocked_until(self._orders(5, by="staff9"), "u1", 3, 24, NOW))
        self.assertIsNone(blocked_until(self._orders(5, by="system_error"), "u1", 3, 24, NOW))
        self.assertIsNone(blocked_until(self._orders(5, hours=48), "u1", 3, 24, NOW))
        self.assertIsNone(blocked_until(self._orders(9), "u1", 0, 24, NOW))


class MercadoPagoTests(unittest.TestCase):
    def test_expiration_format(self):
        self.assertEqual(format_expiration(datetime(2026, 12, 2, 21, 0, tzinfo=timezone.utc)), "2026-12-02T18:00:00.000-03:00")

    def test_clamp(self):
        self.assertEqual(clamp_expiration(0, NOW), NOW + timedelta(hours=24))
        self.assertEqual(clamp_expiration(1, NOW), NOW + timedelta(hours=1))
        self.assertEqual(clamp_expiration(24 * 90, NOW), NOW + timedelta(days=29))

    def test_parse(self):
        ch = parse_pix_response({"id": 123, "point_of_interaction": {"transaction_data": {"qr_code": "0002", "qr_code_base64": "aGk="}}})
        self.assertEqual((ch.payment_id, ch.qr_code, ch.qr_png), ("123", "0002", b"hi"))
        with self.assertRaises(MercadoPagoError):
            parse_pix_response({"id": 1})

    def test_pick_approved(self):
        pays = [
            {"id": 1, "status": "pending", "transaction_amount": 50},
            {"id": 2, "status": "approved", "transaction_amount": 10},
            {"id": 3, "status": "approved", "transaction_amount": 49.99},
        ]
        self.assertEqual(pick_approved(pays, Decimal("50.00"))["id"], 3)
        self.assertIsNone(pick_approved(pays[:2], Decimal("50.00")))
        self.assertIsNone(pick_approved([], Decimal("5")))


class TranscriptTests(unittest.TestCase):
    def test_escapes(self):
        out = render_transcript(
            {"order_number": 7, "product_name": "<b>X</b>", "status": "paid", "amount": "9.90"},
            [{"author": "<script>", "bot": False, "created_at": NOW.isoformat(), "content": "oi\n<img>", "attachments": [], "embeds": []}],
            "Loja & Cia",
        )
        self.assertNotIn("<script>", out)
        self.assertNotIn("<img>", out)
        self.assertIn("Loja &amp; Cia", out)
        self.assertIn("#7", out)


if __name__ == "__main__":
    unittest.main()
