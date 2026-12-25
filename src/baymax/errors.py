class BaymaxError(Exception):
    """Falha com uma mensagem que pode ser mostrada ao jogador."""


class RiotError(BaymaxError):
    pass


class CoachError(BaymaxError):
    pass


class CredentialError(CoachError):
    """Falta uma credencial do Claude."""
