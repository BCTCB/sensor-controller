import json
import subprocess
import sys
from xml.etree import ElementTree
from zipfile import ZipFile

from openpyxl import Workbook
import pytest

from backend.etl import ROOT, parse_workbook, split_ids, write_outputs


HEADERS = ['场站', '机组位号', '辅助系统', '子模块', '设备名称', '仪表/传感器ID', '单位', 'H']
BASE = ['Station', 'Unit', 'System', None, 'Device', 'Sensor_A', 'C', 0]


def workbook(tmp_path, rows=None, headers=None):
    wb = Workbook()
    ws = wb.active
    ws.title = 'Synthetic'
    ws.append(headers or HEADERS)
    for row in rows or [BASE]:
        ws.append(row)
    return wb, ws, tmp_path / 'synthetic.xlsx'


def saved(wb, path):
    wb.save(path)
    wb.close()
    return parse_workbook(path)


@pytest.mark.parametrize('header', ['仪表/传感器ID', '阀门/仪表ID', '仪表/器件ID', ' 仪表 ／ 传感器 ID '])
def test_aliases_and_moved_id_columns(tmp_path, header):
    headers = [header, '设备名称', '场站', '单位', '辅助系统', '机组位号', '子模块', 'H']
    wb, _, path = workbook(tmp_path, [[' A_1、a_1\n / \n 0 ', 'Device', 'Station', 'C', 'System', 'Unit', None, 0]], headers)
    result = saved(wb, path)
    assert result['summary']['path_count'] == 1
    assert result['summary']['id_count'] == 3
    assert result['summary']['pair_count'] == 3
    record = result['records'][0]
    assert record['normalized']['instrument_ids'] == ['A_1', 'a_1', '0']
    assert record['normalized']['alarm_h'] == 0
    assert record['cells']['A2']['value'] == ' A_1、a_1\n / \n 0 '
    assert record['cells']['A2']['field'] == 'instrument_id'
    assert result['pairs'][0]['sources'][0]['id_cells'] == ['A2']


@pytest.mark.parametrize('value,expected', [
    (None, []), (' / 、／\r\n ', []), (0, ['0']),
    ('A_1、 a_1\r\nA_1\n0', ['A_1', 'a_1', '0']),
    ('A/B', ['A/B']),
])
def test_split_ids_preserves_values(value, expected):
    assert split_ids(value) == expected


def test_only_vertical_merges_restore_context_and_blank_module_stays_blank(tmp_path):
    rows = [BASE[:], [None, None, None, None, None, 'Sensor_B'],
            [None, None, None, None, None, 'Sensor_C']]
    rows[0][3] = 'Module'
    wb, ws, path = workbook(tmp_path, rows)
    for col in ('A', 'B', 'C', 'E'):
        ws.merge_cells(f'{col}2:{col}4')
    ws.merge_cells('D2:D3')
    result = saved(wb, path)
    assert result['summary']['path_count'] == 2
    assert result['summary']['pair_count'] == 3
    assert result['records'][1]['normalized']['module'] == 'Module'
    assert result['records'][2]['normalized']['module'] is None
    assert result['records'][1]['cells']['D3']['value'] is None
    assert result['records'][1]['cells']['D3']['anchor'] == 'D2'
    assert result['records'][1]['cells']['D3']['merged_range'] == 'D2:D3'
    assert result['records'][2]['cells']['D4']['anchor'] == 'D4'


def test_unmerged_blanks_are_not_forward_filled_and_ids_are_not_lost(tmp_path):
    wb, _, path = workbook(tmp_path, [BASE, [None, 'Unit', 'System', None, 'Device', 'Sensor_B']])
    result = saved(wb, path)
    assert result['summary']['path_count'] == 1
    assert result['summary']['id_count'] == 2
    assert result['summary']['pair_count'] == 1
    assert result['records'][1]['normalized']['station'] is None
    assert any(issue['code'] == 'missing_path_fields' and issue['source']['row'] == 3 for issue in result['issues'])


def test_horizontal_merge_does_not_become_unit_context(tmp_path):
    wb, ws, path = workbook(tmp_path)
    ws.merge_cells('A2:B2')
    result = saved(wb, path)
    assert result['records'][0]['normalized']['unit'] is None
    assert result['summary']['error_count'] > 0


def test_dedup_uses_full_tuple_and_preserves_all_sources(tmp_path):
    rows = [BASE[:], BASE[:], BASE[:], BASE[:]]
    rows[2][2] = 'OtherSystem'
    rows[3][3] = 'Module'
    wb, _, path = workbook(tmp_path, rows)
    result = saved(wb, path)
    assert result['summary']['path_count'] == 3
    assert result['summary']['id_count'] == 1
    assert result['summary']['pair_count'] == 3
    assert len(result['records']) == 4
    assert len(result['pairs'][0]['sources']) == 2
    assert len(result['sensors'][0]['sources']) == 4
    assert result['paths'][0]['path'][3] is None


def test_idless_device_path_is_kept_separate_from_associated_path_metric(tmp_path):
    other = BASE[:]
    other[4:6] = ['OtherDevice', '/']
    wb, _, path = workbook(tmp_path, [BASE, other])
    result = saved(wb, path)
    assert result['summary']['path_count'] == 2
    assert result['summary']['associated_path_count'] == 1
    assert result['summary']['unlinked_path_count'] == 1
    assert len(result['paths']) == 2
    assert len(result['records']) == 2
    assert result['unlinked_paths'][0]['path'][4] == 'OtherDevice'
    assert result['unlinked_paths'][0]['sources'][0]['row'] == 3


def test_conflicting_sensor_attributes_keep_variants_and_sources(tmp_path):
    other = BASE[:]
    other[6:8] = ['K', 20]
    wb, _, path = workbook(tmp_path, [BASE, other])
    result = saved(wb, path)
    conflict = next(item for item in result['conflicts'] if item['field'] == 'alarm_h')
    assert [variant['value'] for variant in conflict['variants']] == [0, 20]
    assert [variant['sources'][0]['row'] for variant in conflict['variants']] == [2, 3]
    assert conflict['variants'][0]['sources'][0]['cells'] == ['H2']
    assert len(result['sensors'][0]['attributes']['alarm_h']) == 2
    assert result['records'][0]['normalized']['alarm_h'] == 0


def test_headers_need_not_be_first_row_and_physical_blank_rows_are_skipped(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.append(['Synthetic title'])
    ws.append([])
    ws.append(HEADERS)
    ws.append(BASE)
    ws.append([])
    ws.append([None, None, None, None, None, 'Other_ID'])
    for col in ('A', 'B', 'C', 'E'):
        ws.merge_cells(f'{col}4:{col}6')
    path = tmp_path / 'synthetic.xlsx'
    result = saved(wb, path)
    assert result['sheets'][0]['header_row'] == 3
    assert [record['source']['row'] for record in result['records']] == [4, 6]
    assert result['summary']['path_count'] == 1


def test_missing_headers_report_raw_unparsed_rows(tmp_path):
    wb, _, path = workbook(tmp_path, [['Device', 'ID']], ['设备名称', 'Wrong'])
    result = saved(wb, path)
    assert result['summary']['error_count'] > 0
    assert result['issues'][0]['code'] == 'missing_headers'
    assert result['sheets'][0]['unparsed_rows'][1]['cells']['B2']['value'] == 'ID'


def test_conflicting_header_aliases_do_not_silently_overwrite(tmp_path):
    wb, _, path = workbook(tmp_path, [BASE + ['Other_ID']], HEADERS + ['阀门/仪表ID'])
    result = saved(wb, path)
    assert result['records'][0]['normalized']['instrument_id'] is None
    issue = next(item for item in result['issues'] if item['code'] == 'ambiguous_field')
    assert issue['cells'] == ['F2', 'I2']
    assert result['summary']['error_count'] > 0


def test_formula_is_kept_raw_and_never_evaluated(tmp_path):
    row = BASE[:]
    row[7] = '=1+2'
    wb, _, path = workbook(tmp_path, [row])
    result = saved(wb, path)
    assert result['records'][0]['cells']['H2']['value'] == '=1+2'
    assert result['records'][0]['cells']['H2']['cached_value'] is None
    assert result['records'][0]['normalized']['alarm_h'] is None
    assert any(item['code'] == 'uncached_formula' for item in result['issues'])


def test_formula_uses_stored_cache_without_recalculating(tmp_path):
    row = BASE[:]
    row[7] = '=1+2'
    wb, _, path = workbook(tmp_path, [row])
    wb.save(path)
    wb.close()
    with ZipFile(path) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    document = ElementTree.fromstring(files['xl/worksheets/sheet1.xml'])
    ns = {'x': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
    document.find("x:sheetData/x:row/x:c[@r='H2']/x:v", ns).text = '999'
    files['xl/worksheets/sheet1.xml'] = ElementTree.tostring(document)
    with ZipFile(path, 'w') as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    result = parse_workbook(path)
    assert result['records'][0]['normalized']['alarm_h'] == 999
    assert result['records'][0]['cells']['H2']['value'] == '=1+2'
    assert result['records'][0]['cells']['H2']['cached_value'] == 999


def test_equal_header_alias_values_keep_both_cell_references(tmp_path):
    wb, _, path = workbook(tmp_path, [BASE + ['Sensor_A']], HEADERS + ['阀门/仪表ID'])
    result = saved(wb, path)
    assert result['summary']['error_count'] == 0
    assert result['summary']['id_count'] == 1
    assert result['pairs'][0]['sources'][0]['id_cells'] == ['F2', 'I2']


def test_raw_output_cannot_be_written_to_unignored_project_root():
    with pytest.raises(ValueError, match='ignored'):
        write_outputs({}, ROOT)


def test_cli_invalid_archive_has_no_traceback(tmp_path):
    path = tmp_path / 'invalid.xlsx'
    path.write_text('not an Excel archive')
    result = subprocess.run([sys.executable, '-m', 'backend.etl', str(path), '-o', str(tmp_path / 'output')],
                            capture_output=True, text=True)
    assert result.returncode == 2
    assert 'Traceback' not in result.stderr
    assert not (tmp_path / 'output').exists()


def test_numeric_zero_id_and_unknown_columns_keep_raw_values(tmp_path):
    row = BASE[:]
    row[5] = 0
    wb, _, path = workbook(tmp_path, [row + ['  original note  ']], HEADERS + [None])
    result = saved(wb, path)
    assert result['sensors'][0]['id'] == '0'
    assert result['records'][0]['cells']['I2']['value'] == '  original note  '
    assert result['records'][0]['cells']['I2']['field'] is None


def test_cli_mismatch_is_nonzero_and_does_not_remove_idless_records(tmp_path):
    other = BASE[:]
    other[4:6] = ['OtherDevice', None]
    wb, _, path = workbook(tmp_path, [BASE, other])
    wb.save(path)
    wb.close()
    output = tmp_path / 'output'
    result = subprocess.run([sys.executable, '-m', 'backend.etl', str(path), '-o', str(output),
                             '--expect', '1', '1', '1', '1'], capture_output=True, text=True)
    assert result.returncode == 1, result.stderr
    summary = json.loads(result.stdout)
    assert summary['path_count'] == 2
    assert summary['associated_path_count'] == 1
    assert len((output / 'records.jsonl').read_text().splitlines()) == 2
    report = json.loads((output / 'report.json').read_text())
    assert report['validation']['passed'] is False
    assert report['validation']['differences']['path_count'] == {'expected': 1, 'actual': 2}
    assert report['unlinked_paths'][0]['sources'][0]['row'] == 3


def test_cli_uses_workbook_environment_variable(tmp_path, monkeypatch):
    wb, _, path = workbook(tmp_path)
    wb.save(path)
    wb.close()
    monkeypatch.setenv('SENSOR_WORKBOOK', str(path))
    result = subprocess.run([sys.executable, '-m', 'backend.etl', '-o', str(tmp_path / 'output'),
                             '--expect', '1', '1', '1', '1'], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)['error_count'] == 0
