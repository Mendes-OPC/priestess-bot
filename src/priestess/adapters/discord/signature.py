"""Verificação da assinatura Ed25519 das interações do Discord (seção 9 da arquitetura)."""

from datetime import datetime, timedelta

from nacl.exceptions import BadSignatureError
from nacl.signing import VerifyKey

MAX_AGE = timedelta(minutes=5)


class SignatureVerifier:
    def __init__(self, public_key_hex: str) -> None:
        self._key = VerifyKey(bytes.fromhex(public_key_hex))

    def verify(self, signature_hex: str, timestamp: str, body: bytes, now: datetime) -> bool:
        """True só se a assinatura cobre timestamp + corpo cru e o timestamp é recente.

        O limite de idade impede reenviar uma requisição capturada (replay) dias depois.
        """
        try:
            sent = datetime.fromtimestamp(int(timestamp), tz=now.tzinfo)
            if abs(now - sent) > MAX_AGE:
                return False
            self._key.verify(timestamp.encode() + body, bytes.fromhex(signature_hex))
        except (BadSignatureError, ValueError, OverflowError):
            return False
        return True
