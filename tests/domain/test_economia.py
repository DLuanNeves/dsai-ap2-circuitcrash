from circuitcrash.domain.economia import LIMITE_DIARIO_FAGULHAS


def test_limite_diario_fagulhas():
    # Simula um jogador que já ganhou o limite diário
    ganho_hoje = LIMITE_DIARIO_FAGULHAS
    espaco_livre = LIMITE_DIARIO_FAGULHAS - ganho_hoje
    assert espaco_livre == 0

    # Simula um jogador que ganhou 350
    ganho_hoje = 350
    espaco_livre = LIMITE_DIARIO_FAGULHAS - ganho_hoje
    assert espaco_livre == 50
