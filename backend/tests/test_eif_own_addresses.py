"""EIF's own addresses follow EIF_SERVICE_HOST: one address, entered once, used by every EIF tool."""
import pytest

from backend.eif_platform import service_urls
from backend.Services.oslc_service import _default_base_url
from backend.windchill_mcp import poller

BASE = {'WINDCHILL_MCP_ENABLED': 'true', 'WINDCHILL_MCP_URL': 'https://wc.example.test/mcp',
        'EIF_PLM_SOURCE_ID': 'windchill-prod', 'SPEED_EVENT_TOKEN': 'event-t', 'GRAPH_READ_TOKEN': 'read-t'}


@pytest.mark.parametrize('host,expected', [('', '127.0.0.1'), ('0.0.0.0', '127.0.0.1'), ('10.0.2.16', '10.0.2.16'), ('::', '127.0.0.1')])
def test_peer_host_is_where_the_services_listen(host, expected):
    assert service_urls.peer_host({'EIF_SERVICE_HOST': host}) == expected


def test_own_and_public_addresses_follow_host_and_base_port():
    env = {'EIF_SERVICE_HOST': '10.0.2.16', 'EIF_LOCAL_SERVICE_BASE_PORT': '9010', 'EIF_LOCAL_SERVICE_HOST': 'eif.example.test'}
    assert service_urls.own_service_url('data-pipeline', env) == 'http://10.0.2.16:9019'
    assert service_urls.own_service_url('agentic', env) == 'http://10.0.2.16:9012'
    assert service_urls.public_service_url('oslc', env) == 'http://eif.example.test:9015'
    assert service_urls.own_service_url('oslc', {'EIF_SERVICE_HOST': 'fd00::5'}) == 'http://[fd00::5]:8015'


def test_poller_derives_empty_or_missing_addresses_from_the_service_host():
    # The customer case: services on a private address, EIF_AGENTIC_BASE left empty, no insecure-http switch.
    settings = poller.Settings.from_env({**BASE, 'EIF_SERVICE_HOST': '10.0.2.16', 'EIF_AGENTIC_BASE': '', 'EIF_PLM_DATA_BASE': ''})
    assert settings.agentic_base == 'http://10.0.2.16:8012'
    assert settings.oslc_base == 'http://10.0.2.16:8015'
    assert poller.Settings.from_env(BASE).agentic_base == 'http://127.0.0.1:8012'


def test_filled_in_address_wins_and_foreign_plain_http_stays_refused():
    settings = poller.Settings.from_env({**BASE, 'EIF_SERVICE_HOST': '10.0.2.16', 'EIF_AGENTIC_BASE': 'https://agents.example.test'})
    assert settings.agentic_base == 'https://agents.example.test'
    # Plain http to another private address than EIF's own still needs the explicit switch.
    with pytest.raises(poller.SettingsError, match='EIF_PLM_DATA_BASE'):
        poller.Settings.from_env({**BASE, 'EIF_SERVICE_HOST': '10.0.2.16', 'EIF_PLM_DATA_BASE': 'http://10.0.2.99:8019'})


def test_oslc_links_default_to_the_address_other_computers_use(monkeypatch):
    monkeypatch.setenv('EIF_SERVICE_HOST', '0.0.0.0')
    monkeypatch.setenv('EIF_LOCAL_SERVICE_HOST', '10.0.2.16')
    monkeypatch.delenv('EIF_LOCAL_SERVICE_BASE_PORT', raising=False)
    assert _default_base_url() == 'http://10.0.2.16:8015'
