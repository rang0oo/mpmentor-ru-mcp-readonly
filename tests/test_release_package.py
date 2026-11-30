import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('release_package', ROOT / 'scripts/package_release.py')
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


def test_release_includes_readonly_runtime_and_installed_skill():
    files = {p.relative_to(ROOT).as_posix() for p in release.collect()}
    required = {'readonly_mcp/server.py', 'readonly_mcp/rnp.py', 'readonly_mcp/rnp.html',
                'readonly_mcp/business_dashboard.html', 'readonly_mcp/dashboard_interactions.js', 'readonly_mcp/dashboard_advertising.js', 'readonly_mcp/dashboard_campaigns.py',
                'readonly_mcp/dashboard_alerts.py', 'readonly_mcp/dashboard_alert_facts.py',
                'readonly_mcp/dashboard_alert_settings.py', 'readonly_mcp/dashboard_alerts_ui.js',
                'readonly_mcp/profit_forecast.py','readonly_mcp/business_valuation.py','readonly_mcp/valuation_inputs.py','readonly_mcp/valuation_analysis.py','readonly_mcp/business_import.py','readonly_mcp/business_import_files.py','readonly_mcp/dashboard_inventory.py', 'readonly_mcp/dashboard_matrix.py','readonly_mcp/dashboard_reference.js',
                'readonly_mcp/daily_orders.py','readonly_mcp/wb_order_prices.py',
                'readonly_mcp/dashboard_reference.css',
                'readonly_mcp/analytics.py', 'readonly_mcp/finance.py',
                'readonly_mcp/skills/product-rnp/SKILL.md', 'MANIFEST.in'}
    assert required <= files


def test_skill_zip_is_minimal_and_portable(tmp_path, monkeypatch):
    import zipfile
    monkeypatch.setattr(release, 'ROOT', ROOT)
    path = release.build_skill(tmp_path)
    with zipfile.ZipFile(path) as archive:
        assert set(archive.namelist()) == {'marketplaces-readonly/SKILL.md',
                                        'marketplaces-readonly/scripts/install.py'}
        assert archive.testzip() is None
        for name in archive.namelist():
            assert b'/Users/' not in archive.read(name)


def test_skill_can_bundle_exact_server_archive(tmp_path):
    import zipfile
    server = tmp_path / 'server.zip'
    with zipfile.ZipFile(server, 'w') as archive:
        archive.writestr('server/install.py', '# checked fixture')
    result = release.build_skill(tmp_path, server_archive=server)
    with zipfile.ZipFile(result) as archive:
        assert archive.testzip() is None
        assert archive.read('marketplaces-readonly/assets/server.zip') == server.read_bytes()


def test_release_includes_changelog_and_fallback_matches_version():
    files={p.relative_to(ROOT).as_posix() for p in release.collect()}
    assert 'CHANGELOG.md' in files
    script=(ROOT/'skills/marketplaces-readonly/scripts/install.py').read_text()
    assert 'archive/refs/tags/v'+release.read_version()+'.zip' in script

    from readonly_mcp import __version__
    assert __version__ == release.read_version()
