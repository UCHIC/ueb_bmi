"""Tests for the ngen plugin files at the repo root (ngen-plugin.json, ngen_plugin/)."""
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / 'ngen_data_prep' / 'ueb_templates' / 'param.dat'


def template_labels():
    """The label tokens of param.dat, in file order (UEB reads the values by position)."""
    lines = TEMPLATE.read_text().splitlines()[1:]
    labels = lines[0::2]
    return [ln.split(':', 1)[0].strip() for ln in labels if ln.strip()]


def catalog():
    return json.loads((ROOT / 'ngen_plugin' / 'parameters.json').read_text())


def test_catalog_matches_template():
    cat = catalog()
    assert cat['model'] == 'ueb'
    labels = template_labels()
    assert len(labels) == 33
    assert list(cat['parameters']) == labels
    for name, entry in cat['parameters'].items():
        assert entry['config_key'] == name and entry['set_value'] == 'none'
        # UEB reads param.dat by position, so a missing key must stay an error: no defaults.
        assert 'config_default' not in entry


def test_catalog_reads_with_bmi_setup():
    bmi_setup = pytest.importorskip('bmi_setup')
    cat = bmi_setup.Catalog.read(ROOT / 'ngen_plugin' / 'parameters.json')
    assert len(cat.parameters) == 33


def test_template_values_parse_with_labeled_lines():
    bmi_setup = pytest.importorskip('bmi_setup')
    cfg = bmi_setup.LabeledLinesConfig.read(TEMPLATE, header_lines=1)
    assert cfg.keys() == template_labels()


def test_plugin_file_valid():
    schema = pytest.importorskip('ngen_bmi.plugins.schema')
    plugin = schema.load_plugin_file(ROOT / 'ngen-plugin.json')
    assert plugin.name == 'ueb' and plugin.bmi.type == 'bmi_c++'
    assert plugin.parameters.catalog == 'ngen_plugin/parameters.json'
    assert plugin.parameters.config_format.name == 'labeled_lines'
    assert plugin.parameters.config_format.header_lines == 1
    assert plugin.parameters.config_file.line == 2


def test_plugin_chain_provides_precipitation():
    """`plugin prepare --base R --feed cfe` maps the feed's precipitation input to SWIT."""
    plugin = json.loads((ROOT / 'ngen-plugin.json').read_text())
    assert plugin['chain']['provides'] == {
        'atmosphere_water__liquid_equivalent_precipitation_rate': 'SWIT'}


def test_plugin_prepare_command():
    plugin = json.loads((ROOT / 'ngen-plugin.json').read_text())
    cmd = plugin['prepare']['command']
    flat = [a for a in cmd if isinstance(a, str)]
    assert '--global' in flat
    assert flat[flat.index('--tminmax-output') + 1] == '${out}/forcings_tminmax.nc'
    assert ['--ids', '${ids}'] in cmd
    assert (ROOT / plugin['prepare']['requirements']).is_file()
    assert (ROOT / plugin['build']['command'][0]).is_file()


def test_wrapper_build_finds_headers_through_pkg_config():
    """pymt_ueb reads include folders from uebcxx.pc, which names Boost's (bmi_ueb.hxx needs it)."""
    env = json.loads((ROOT / 'ngen-plugin.json').read_text())['wrapper']['build_env']
    assert env['PKG_CONFIG_PATH'] == '${prefix}/lib/pkgconfig'
