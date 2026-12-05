import pytest

from sra import db, ingest, synth, tools


@pytest.fixture(scope="session")
def con(tmp_path_factory):
    root = tmp_path_factory.mktemp("sra")
    synth.generate(root / "raw", n_nodes=80, seed=11)
    c = db.connect(root / "test.db")
    ingest.load_all(root / "raw", con=c)
    from sra.scoring import score_nodes
    score_nodes(c)
    tools.use_connection(c)
    yield c
    c.close()
