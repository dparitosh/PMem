"""Plain HTTP is allowed only for private IP addresses, and only when ALLOW_INSECURE_INTERNAL_HTTP=true.

Also covers the service credential that replaces the on-behalf-of token, and the optional APIM key.
"""
import asyncio

import pytest

from backend.windchill_mcp import poller


def _env(**overrides):
    env = {
        'WINDCHILL_MCP_ENABLED': 'true',
        'WINDCHILL_MCP_URL': 'https://windchill.example.test/mcp',
        'EIF_PLM_SOURCE_ID': 'windchill-prod',
        'SPEED_EVENT_TOKEN': 't',
        'WINDCHILL_MCP_CHANGE_NUMBERS_FILE': 'changes.txt',
        'EIF_PLM_DATA_BASE': 'http://127.0.0.1:8019',
    }
    env.update(overrides)
    return env


@pytest.mark.parametrize('url', ['http://10.0.2.16/mcp', 'http://192.168.1.20:8080/mcp', 'http://172.16.5.9/mcp'])
def test_private_ip_http_is_allowed_only_with_the_flag(url):
    settings = poller.Settings.from_env(_env(WINDCHILL_MCP_URL=url, ALLOW_INSECURE_INTERNAL_HTTP='true'))
    assert settings.mcp_url == url
    assert settings.allow_internal_http is True


@pytest.mark.parametrize('url', ['http://10.0.2.16/mcp', 'http://192.168.1.20:8080/mcp'])
def test_private_ip_http_is_refused_without_the_flag(url):
    with pytest.raises(poller.SettingsError, match='is refused because keys are sent'):
        poller.Settings.from_env(_env(WINDCHILL_MCP_URL=url))


@pytest.mark.parametrize('url', [
    'http://windchill.example.test/mcp',   # host name, not trusted as internal
    'http://8.8.8.8/mcp',                  # public address
    'http://[2001:4860:4860::8888]/mcp',   # public IPv6
])
def test_public_or_named_http_is_refused_even_with_the_flag(url):
    with pytest.raises(poller.SettingsError, match='is refused because keys are sent'):
        poller.Settings.from_env(_env(WINDCHILL_MCP_URL=url, ALLOW_INSECURE_INTERNAL_HTTP='true'))


def test_private_http_is_also_allowed_for_the_eif_data_base_with_the_flag():
    settings = poller.Settings.from_env(_env(EIF_PLM_DATA_BASE='http://10.0.2.16:8019', ALLOW_INSECURE_INTERNAL_HTTP='true'))
    assert settings.data_base == 'http://10.0.2.16:8019'


def test_flag_must_be_exactly_true():
    with pytest.raises(poller.SettingsError):
        poller.Settings.from_env(_env(WINDCHILL_MCP_URL='http://10.0.2.16/mcp', ALLOW_INSECURE_INTERNAL_HTTP='yes'))


def test_apim_key_is_optional_and_omitted_from_headers_when_absent():
    settings = poller.Settings.from_env(_env())
    assert settings.apim_key == ''
    assert settings.mcp_headers('svc') == {'Authorization': 'Bearer svc'}


def test_apim_key_is_sent_only_when_configured():
    settings = poller.Settings.from_env(_env(WINDCHILL_MCP_APIM_KEY='k'))
    assert settings.mcp_headers('svc') == {'Authorization': 'Bearer svc', 'Ocp-Apim-Subscription-Key': 'k'}


def test_no_service_credential_means_no_provider():
    assert poller.build_token_provider({}) is None
    assert poller.build_token_provider({'WINDCHILL_MCP_SERVICE_TOKEN': '   '}) is None


def test_service_credential_is_returned_by_the_provider():
    provider = poller.build_token_provider({'WINDCHILL_MCP_SERVICE_TOKEN': 'svc-token'})
    assert provider is not None
    assert asyncio.run(provider()) == 'svc-token'


def test_mcp_managed_mode_runs_without_a_service_credential():
    provider = poller.build_token_provider({'WINDCHILL_MCP_AUTH': 'mcp-managed', 'WINDCHILL_MCP_AUTH_ACKNOWLEDGED': 'true'})
    assert provider is not None
    assert asyncio.run(provider()) == ''


def test_mcp_managed_mode_is_refused_without_the_acknowledgement():
    with pytest.raises(poller.SettingsError, match='WINDCHILL_MCP_AUTH_ACKNOWLEDGED=true'):
        poller.build_token_provider({'WINDCHILL_MCP_AUTH': 'mcp-managed'})


def test_mcp_managed_mode_is_refused_when_the_acknowledgement_is_not_exactly_true():
    with pytest.raises(poller.SettingsError):
        poller.build_token_provider({'WINDCHILL_MCP_AUTH': 'mcp-managed', 'WINDCHILL_MCP_AUTH_ACKNOWLEDGED': 'yes'})


def test_mcp_managed_mode_sends_no_windchill_authorization_header():
    settings = poller.Settings.from_env(_env(WINDCHILL_MCP_APIM_KEY='k'))
    assert settings.mcp_headers('') == {'Ocp-Apim-Subscription-Key': 'k'}


def test_service_token_mode_is_the_default_and_still_needs_the_credential():
    assert poller.build_token_provider({'WINDCHILL_MCP_AUTH': 'service-token'}) is None


def test_unknown_auth_mode_is_refused():
    with pytest.raises(poller.SettingsError, match='service-token or mcp-managed'):
        poller.build_token_provider({'WINDCHILL_MCP_AUTH': 'anonymous'})


def _resolver(monkeypatch, mapping):
    """Replace DNS with a fixed table; a name missing from the table does not resolve."""
    import socket

    def fake(host, port, *args, **kwargs):
        if host not in mapping:
            raise socket.gaierror(f'no such host {host}')
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (address, 0)) for address in mapping[host]]
    monkeypatch.setattr(socket, 'getaddrinfo', fake)


def test_host_name_resolving_only_to_private_addresses_is_allowed_with_the_flag(monkeypatch):
    _resolver(monkeypatch, {'windchill.corp.internal': ['10.0.2.20', '10.0.2.21']})
    settings = poller.Settings.from_env(_env(WINDCHILL_MCP_URL='http://windchill.corp.internal:5600/mcp', ALLOW_INSECURE_INTERNAL_HTTP='true'))
    assert settings.mcp_url == 'http://windchill.corp.internal:5600/mcp'


def test_host_name_with_one_public_address_is_refused(monkeypatch):
    _resolver(monkeypatch, {'windchill.corp.internal': ['10.0.2.20', '20.40.60.80']})
    with pytest.raises(poller.SettingsError, match='is refused because keys are sent'):
        poller.Settings.from_env(_env(WINDCHILL_MCP_URL='http://windchill.corp.internal/mcp', ALLOW_INSECURE_INTERNAL_HTTP='true'))


def test_host_name_that_does_not_resolve_is_refused(monkeypatch):
    _resolver(monkeypatch, {})
    with pytest.raises(poller.SettingsError, match='is refused because keys are sent'):
        poller.Settings.from_env(_env(WINDCHILL_MCP_URL='http://windchill.missing.internal/mcp', ALLOW_INSECURE_INTERNAL_HTTP='true'))


def test_host_name_is_refused_without_the_flag_even_if_private(monkeypatch):
    _resolver(monkeypatch, {'windchill.corp.internal': ['10.0.2.20']})
    with pytest.raises(poller.SettingsError, match='is refused because keys are sent'):
        poller.Settings.from_env(_env(WINDCHILL_MCP_URL='http://windchill.corp.internal/mcp'))


def test_the_public_azure_name_from_the_sample_is_refused_with_the_flag(monkeypatch):
    _resolver(monkeypatch, {'azdtlabs.southindia.cloudapp.azure.com': ['104.211.10.5']})
    with pytest.raises(poller.SettingsError, match='is refused because keys are sent'):
        poller.Settings.from_env(_env(WINDCHILL_MCP_URL='http://azdtlabs.southindia.cloudapp.azure.com:5600/Windchill/servlet/odata/v8/mcp', ALLOW_INSECURE_INTERNAL_HTTP='true'))
