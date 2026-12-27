from importlib.metadata import version

import hookreel


def test_version_matches_package_metadata() -> None:
    assert hookreel.__version__ == version("hookreel")
