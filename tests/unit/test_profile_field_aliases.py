import pytest

from hr_ai.application.features.profile_update.tools import PROFILE_UPDATE, match_profile_field


@pytest.mark.parametrize(
    "message",
    [
        "change my nearest airport to lucknow",
        "change my nearest airport city to lucknow",
        "change my nearest major city with an airport to lucknow",
        "change my nearest major city name with an airport to lucknow",
    ],
)
def test_airport_update_phrasings(message: str) -> None:
    request = PROFILE_UPDATE.fullmatch(message)
    assert request is not None
    assert match_profile_field(
        request["field"], {"nearest_airport_city": "nearest major city with an airport"}
    ) == "nearest_airport_city"
    assert request["value"] == "lucknow"
