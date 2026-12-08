"""Generic contract every registered dataset must satisfy (future datasets are picked up automatically)."""
import io

import pytest
from openpyxl import load_workbook

from onboarding import registry, templates
from onboarding.registry import Column, Dataset, RegistryError, parse_value


def datasets():
    return registry.all_datasets()


def test_phase1_datasets_registered():
    keys = {d.key for d in datasets()}
    assert {'academic_year', 'classes_sections', 'subjects', 'holidays'} <= keys


@pytest.mark.parametrize('ds', datasets(), ids=lambda d: d.key)
def test_dataset_satisfies_contract(ds, org_a):
    assert registry.validate_contract(ds) == []
    # example row parses with the generic rules
    for col in ds.columns:
        value, err = parse_value(col, str(col.example))
        assert err is None, (col.name, err)
        if col.required:
            assert value is not None
    # dependencies are planned or registered keys
    for dep in (*ds.depends_on, *ds.soft_depends_on):
        assert dep in registry.PLANNED_KEYS or registry.get(dep)
    # tenant-scoped helpers work on an empty school
    assert ds.existing_count(org_a) == 0
    lookups = ds.lookup_values(org_a)
    assert isinstance(lookups, dict)
    for col in ds.columns:
        if col.lookup:
            assert col.lookup in lookups, f'{ds.key}.{col.name}: lookup list missing from lookup_values()'
    # template generation
    content, _, _ = templates.build_workbook([ds], org_a)
    wb = load_workbook(io.BytesIO(content))
    assert ds.sheet_name in wb.sheetnames
    header = [c.value for c in wb[ds.sheet_name][1]]
    assert header == [templates.header_text(c) for c in ds.columns]
    csv_bytes, _, _ = templates.csv_template(ds)
    assert csv_bytes.startswith(b'\xef\xbb\xbf')


def test_registry_order_respects_dependencies():
    order = [d.key for d in registry.all_datasets()]
    assert order.index('academic_year') < order.index('classes_sections') < order.index('subjects')


def test_register_rejects_bad_dataset():
    class Bad(Dataset):
        key = 'Bad Key'
        columns = ()
    with pytest.raises(RegistryError):
        registry.register(Bad())


def test_register_rejects_duplicate_key():
    with pytest.raises(RegistryError):
        registry.register(registry.get('subjects'))


def test_parse_value_types():
    assert parse_value(Column('a', 'A', type='int'), '1001.0') == (1001, None)
    assert parse_value(Column('a', 'A', type='int'), 'x')[1]
    assert parse_value(Column('a', 'A', type='bool'), 'YES') == (True, None)
    assert parse_value(Column('a', 'A', type='date'), '31/03/2026')[0].isoformat() == '2026-03-31'
    assert parse_value(Column('a', 'A', type='date'), 'tomorrow')[1]
    assert parse_value(Column('a', 'A', type='choice', choices=('core',)), 'CORE') == ('core', None)
    assert parse_value(Column('a', 'A', type='text', max_length=3), 'abcd')[1]
