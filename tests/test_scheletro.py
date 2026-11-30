"""Test dello scheletro della Fase 0: il pacchetto si importa e la versione è dichiarata."""

import selecta


def test_pacchetto_importabile_con_versione() -> None:
    assert isinstance(selecta.__version__, str)
    assert selecta.__version__
