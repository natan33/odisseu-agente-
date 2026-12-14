from odisseu_agente.normalizacao_vara import revisar_numero_vara
from odisseu_agente.pacote import conferencia_final

def test_casos():
    assert revisar_numero_vara("1 - ª").numero == "1ª"
    assert revisar_numero_vara("03ª Vara Cível").numero == "3ª"
    assert revisar_numero_vara("Juízo Titular I - 2ª Vara Cível").numero == "2ª"
    assert revisar_numero_vara("0 -").situacao == "vazio"
    r = revisar_numero_vara("1ª / 2ª Vara")
    assert r.situacao == "ambiguo" and r.numero == ""
    assert revisar_numero_vara("").situacao == "vazio"


def _codigos(itens):
    return {i["codigo"] for i in itens}


def test_conferencia_bloqueia_vara_ambigua_e_zero():
    minuta = "Habilitação. Intimações exclusivamente ao advogado, art. 272."
    r = conferencia_final(minuta, "0000001-59.2026.8.05.0001",
                          "1ª / 2ª Vara", "OAB/BA 12.345")
    assert "vara_ambigua" in _codigos(r["erros"])
    r = conferencia_final(minuta, "0000001-59.2026.8.05.0001",
                          "0 -", "OAB/BA 12.345")
    assert "vara_sem_numero" in _codigos(r["erros"])


def test_conferencia_aceita_vara_normalizada_citada():
    minuta = ("Habilitação perante a 3ª Vara Cível. "
              "Intimações exclusivamente ao advogado, art. 272.")
    r = conferencia_final(minuta, "0000001-59.2026.8.05.0001",
                          "03ª Vara Cível", "OAB/BA 12.345")
    assert "vara_nao_citada" not in _codigos(r["avisos"])
    assert not ({"vara_ambigua", "vara_sem_numero"} & _codigos(r["erros"]))
