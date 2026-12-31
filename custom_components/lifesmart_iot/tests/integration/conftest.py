"""集成测试共用夹具。"""

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.lifesmart_iot.core.const import DOMAIN


@pytest.fixture
async def setup_services(hass: HomeAssistant):
    """经真实 async_setup 加载集成（不挂任何 entry）。"""
    assert await async_setup_component(hass, DOMAIN, {})
