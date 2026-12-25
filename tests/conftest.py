import pytest

from releaselane import toolchain
from releaselane.lane import Lane


@pytest.fixture(scope="session", autouse=True)
def pinned_inputs():
    """Downloads once into the cache and checks every SHA-256 against the lock file."""
    toolchain.fetch_all()


@pytest.fixture
def lane(tmp_path):
    world = Lane(tmp_path / "state", "process")
    yield world
    for bench in world.ledger.read("SELECT name FROM benches"):
        world.deployer.sleep(bench["name"])
