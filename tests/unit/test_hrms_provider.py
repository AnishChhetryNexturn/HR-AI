import pytest

from app.domain.ports.hrms_provider import HRMSProvider


def test_hrms_provider_is_abstract():

    with pytest.raises(TypeError):
        HRMSProvider()