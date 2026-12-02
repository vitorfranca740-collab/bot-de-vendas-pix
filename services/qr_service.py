"""QR Code do Pix (opcional). Usa `segno` (Python puro, não precisa de Pillow).

Se a biblioteca não estiver instalada ou falhar, o bot continua funcionando só com o
Pix Copia e Cola.
"""
from __future__ import annotations

import io
import logging

log = logging.getLogger("wl.qr")

try:  # pragma: no cover - depende do ambiente
    import segno
except ImportError:  # pragma: no cover
    segno = None


def make_qr_png(payload: str, scale: int = 8, border: int = 2) -> bytes | None:
    """Gera o PNG do QR Code do payload Pix. Retorna None se não for possível."""
    if segno is None:
        return None
    try:
        qr = segno.make_qr(payload, error="m")
        buffer = io.BytesIO()
        qr.save(buffer, kind="png", scale=scale, border=border)
        return buffer.getvalue()
    except Exception:  # noqa: BLE001
        log.warning("Falha ao gerar QR Code do Pix.", exc_info=True)
        return None
