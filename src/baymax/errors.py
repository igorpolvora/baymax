class BaymaxError(Exception):
    """Falha com uma mensagem que pode ser mostrada ao jogador."""


class RiotError(BaymaxError):
    pass


class RiotRequestError(RiotError):
    """A Riot recusou este pedido, mas outros ainda podem funcionar."""


class RiotLimitError(RiotError):
    """O limite de chamadas da chave acabou por enquanto."""

    def __init__(self, message: str, seconds: float):
        super().__init__(message)
        self.seconds = seconds


class CoachError(BaymaxError):
    pass


class CredentialError(CoachError):
    """Falta uma chave do Gemini."""
