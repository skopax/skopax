from skopax.investigator.runner import RunConfig


def test_a_run_keeps_its_prompt_cache_for_an_hour_by_default():
    # given
    config = RunConfig('claude-sonnet-5-5', 'low', 10)

    # then
    assert config.cache_ttl == '1h'


def test_a_run_can_still_ask_for_the_short_cache():
    # given
    config = RunConfig('claude-sonnet-5-5', 'low', 10, cache_ttl=None)

    # then
    assert config.cache_ttl is None
