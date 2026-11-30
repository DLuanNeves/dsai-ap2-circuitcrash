from circuitcrash.domain.catalogo_missoes import CATALOGO_DIARIO, gerar_missoes_do_dia


def test_gerar_missoes_do_dia():
    # O sorteio sempre deve retornar 3 missões diferentes
    missoes = gerar_missoes_do_dia("2026-11-26")
    assert len(missoes) == 3

    # O catálogo deve ter uma quantidade mínima de missões (expandimos para 17)
    assert len(CATALOGO_DIARIO) >= 15

    # Verifica se todas as missões geradas têm os campos preenchidos
    for m in missoes:
        assert m.descricao is not None
        assert m.meta > 0
        assert m.recompensa_fagulhas > 0
        assert m.tipo is not None
        assert m.progresso_atual == 0
