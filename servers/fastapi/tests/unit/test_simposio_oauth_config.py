from utils.get_env import (
    DEFAULT_SIMPOSIO_OAUTH_ISSUER,
    get_simposio_oauth_issuer,
)


def test_issuer_is_built_in():
    assert get_simposio_oauth_issuer() == DEFAULT_SIMPOSIO_OAUTH_ISSUER
