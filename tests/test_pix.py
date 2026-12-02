import unittest
from decimal import Decimal

from services.pix_generator import (
    PixError,
    build_pix_payload,
    build_txid,
    crc16_ccitt,
    describe_pix_payload,
    format_amount,
    normalize_pix_key,
    sanitize_text,
    validate_pix_payload,
)

UUID_KEY = "123e4567-e12b-12d1-a456-426655440000"


class CrcTests(unittest.TestCase):
    def test_known_vector(self):
        # Vetor de referência clássico do CRC16-CCITT (FALSE)
        self.assertEqual(crc16_ccitt("123456789"), "29B1")


class SanitizeTests(unittest.TestCase):
    def test_accents_and_limits(self):
        self.assertEqual(sanitize_text("José da Conceição & Cia", 25), "JOSE DA CONCEICAO CIA")
        self.assertEqual(len(sanitize_text("São Bernardo do Campo", 15)), 15)
        self.assertEqual(sanitize_text("!!!", 10, fallback="X"), "X")


class AmountTests(unittest.TestCase):
    def test_format(self):
        self.assertEqual(format_amount(1), "1.00")
        self.assertEqual(format_amount("149.9"), "149.90")
        self.assertEqual(format_amount(Decimal("10.005")), "10.01")

    def test_invalid(self):
        for bad in (0, -5, "abc"):
            with self.assertRaises(PixError):
                format_amount(bad)


class KeyTests(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(normalize_pix_key("123.456.789-09"), "12345678909")
        self.assertEqual(normalize_pix_key("12.345.678/0001-95"), "12345678000195")
        self.assertEqual(normalize_pix_key("Loja@Email.com"), "loja@email.com")
        self.assertEqual(normalize_pix_key("+5511999999999"), "+5511999999999")
        self.assertEqual(normalize_pix_key(UUID_KEY.upper()), UUID_KEY)

    def test_invalid(self):
        for bad in ("", "abc", "11-99999-9999"):
            with self.assertRaises(PixError):
                normalize_pix_key(bad)


class PayloadTests(unittest.TestCase):
    def make(self, **kw):
        base = dict(
            key=UUID_KEY,
            receiver_name="Studio Ágil Ltda",
            receiver_city="São Paulo",
            amount="149.90",
            txid="WL000001U123456",
        )
        base.update(kw)
        return build_pix_payload(**base)

    def test_payload_is_valid_and_consistent(self):
        payload = self.make()
        self.assertEqual(validate_pix_payload(payload), [])
        info = describe_pix_payload(payload)
        self.assertEqual(info["key"], UUID_KEY)
        self.assertEqual(info["name"], "STUDIO AGIL LTDA")
        self.assertEqual(info["city"], "SAO PAULO")
        self.assertEqual(info["amount"], "149.90")
        self.assertEqual(info["txid"], "WL000001U123456")
        self.assertTrue(payload.startswith("000201"))
        self.assertIn("br.gov.bcb.pix", payload)
        self.assertIn("5303986", payload)
        self.assertIn("5802BR", payload)

    def test_tampering_breaks_crc(self):
        payload = self.make()
        tampered = payload.replace("149.90", "1.90")
        self.assertTrue(any("CRC16" in e for e in validate_pix_payload(tampered)))

    def test_without_amount(self):
        payload = self.make(amount=None)
        self.assertEqual(validate_pix_payload(payload), [])
        self.assertIsNone(describe_pix_payload(payload)["amount"])

    def test_txid_builder(self):
        txid = build_txid(42, 123456789012345678)
        self.assertEqual(txid, "WL000042U345678")
        self.assertLessEqual(len(txid), 25)
        self.assertTrue(txid.isalnum())

    def test_bacen_manual_example_crc(self):
        # Exemplo do Manual do BR Code (sem o CRC final)
        body = (
            "00020126580014br.gov.bcb.pix0136123e4567-e12b-12d1-a456-426655440000"
            "5204000053039865802BR5913Fulano de Tal6008BRASILIA62070503***6304"
        )
        payload = body + crc16_ccitt(body)
        self.assertEqual(validate_pix_payload(payload), [])


if __name__ == "__main__":
    unittest.main()
