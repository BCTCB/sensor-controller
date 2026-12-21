"""Read a schema workbook without modifying it; export local, traceable records."""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date, datetime, time
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import unicodedata
from zipfile import BadZipFile

from dotenv import load_dotenv
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException


ROOT = Path(__file__).resolve().parents[1]
PATH_FIELDS = ('station', 'unit', 'system', 'module', 'device')
REQUIRED_HEADERS = {'station', 'unit', 'system', 'device', 'instrument_id'}
SENSOR_ATTRIBUTES = ('instrument', 'instrument_function', 'unit_name', 'range_min', 'range_max',
                     'alarm_l', 'alarm_h', 'alarm_ll', 'alarm_hh', 'signal_type', 'switch_logic')
# Header families were reviewed against the local csv-graph extractor.
# Values and IDs never undergo the header's whitespace/case normalization.
HEADER_ALIASES = {
    '场站': 'station', '机组位号': 'unit', '辅助系统': 'system', '子模块': 'module',
    '设备名称': 'device', '设备功能': 'device_function', '工艺走向': 'process_flow',
    '仪表/传感器': 'instrument', '仪表/传感器ID': 'instrument_id',
    '仪表/传感器功能': 'instrument_function',
    '阀门/仪表': 'instrument', '阀门/仪表ID': 'instrument_id', '阀门/仪表功能': 'instrument_function',
    '仪表/器件': 'instrument', '仪表/器件ID': 'instrument_id', '仪表/器件功能': 'instrument_function',
    '参数-故障关联关系': 'fault_logic', '逻辑': 'fault_logic',
    '单位': 'unit_name', '量程（最小）': 'range_min', '量程（最大）': 'range_max',
    'L': 'alarm_l', 'H': 'alarm_h', 'LL': 'alarm_ll', 'HH': 'alarm_hh',
    '信号类型': 'signal_type', '开关量逻辑': 'switch_logic', '备注': 'remark',
}


def _header(value):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(value or ''))).casefold()


ALIASES = {_header(key): value for key, value in HEADER_ALIASES.items()}


def _json_value(value):
    return value.isoformat() if isinstance(value, (date, datetime, time)) else value


def _clean(value):
    if isinstance(value, str):
        value = value.strip()
        return None if value in ('', '/', '／') else value
    return _json_value(value)


def _text(value):
    value = _clean(value)
    return None if value is None else str(value)


def split_ids(value):
    text = _text(value)
    if text is None:
        return []
    return list(dict.fromkeys(token for item in re.split(r'[\r\n、]+', text)
                              if (token := _text(item)) is not None))


def _equal(first, second):
    if isinstance(first, bool) != isinstance(second, bool):
        return False
    return first == second


def _distinct(values):
    output = []
    for value in values:
        if value is not None and not any(_equal(value, prior) for prior in output):
            output.append(value)
    return output


def _raw_cells(ws, row):
    return {cell.coordinate: {'value': _json_value(cell.value), 'data_type': cell.data_type}
            for cell in ws[row]}


def _has_content(ws, row):
    return any(cell.value is not None and (not isinstance(cell.value, str) or cell.value.strip())
               for cell in ws[row])


def _find_headers(ws):
    best = (0, 1, {})
    for row in range(1, min(ws.max_row, 50) + 1):
        mapping = {column: ALIASES.get(_header(ws.cell(row, column).value))
                   for column in range(1, ws.max_column + 1)}
        fields = set(mapping.values()) - {None}
        if REQUIRED_HEADERS <= fields:
            return row, mapping, set()
        if len(fields) > best[0]:
            best = (len(fields), row, mapping)
    _, row, mapping = best
    return row, mapping, REQUIRED_HEADERS - set(mapping.values())


def _add_attribute(entity, field, value, source, cells, raw):
    if value is None:
        return
    variants = entity['attributes'].setdefault(field, [])
    entry = next((entry for entry in variants if _equal(entry['value'], value)), None)
    if entry is None:
        entry = {'value': value, 'sources': []}
        variants.append(entry)
    entry['sources'].append(dict(source, cells=cells, anchors=[raw[cell]['anchor'] for cell in cells]))


def parse_workbook(workbook_path, sheet_mappings=None):
    path = Path(workbook_path).expanduser().resolve()
    content = path.read_bytes()
    result = {'schema_version': 1, 'source': {'path': str(path), 'sha256': hashlib.sha256(content).hexdigest()},
              'sheets': [], 'records': [], 'paths': [], 'sensors': [], 'pairs': [],
              'issues': [], 'conflicts': [], 'unlinked_paths': []}
    paths, sensors, pairs = {}, {}, {}
    # Normal mode exposes merge ranges. A second read retrieves stored formula results;
    # neither read evaluates formulae or saves the source file.
    wb = load_workbook(BytesIO(content), read_only=False, data_only=False, keep_links=False)
    cached = load_workbook(BytesIO(content), read_only=False, data_only=True, keep_links=False)
    try:
        if sheet_mappings is not None and not isinstance(sheet_mappings, dict):
            raise ValueError('sheet mappings must be an object')
        overrides = sheet_mappings or {}
        if set(overrides) - set(wb.sheetnames):
            raise ValueError('mapping references an unknown sheet')
        for sheet_index, ws in enumerate(wb.worksheets, 1):
            header_row, mapping, missing = _find_headers(ws)
            if ws.title in overrides:
                override = overrides[ws.title]
                if not isinstance(override, dict) or set(override) - {'header_row', 'columns'}:
                    raise ValueError('invalid sheet mapping')
                header_row = override.get('header_row', header_row)
                if type(header_row) is not int or not 1 <= header_row <= ws.max_row:
                    raise ValueError('invalid header row')
                mapping = {column: ALIASES.get(_header(ws.cell(header_row, column).value))
                           for column in range(1, ws.max_column + 1)}
                if not isinstance(override.get('columns', {}), dict):
                    raise ValueError('columns must be an object')
                for column, field in override.get('columns', {}).items():
                    column = int(column)
                    if not 1 <= column <= ws.max_column or (field is not None and field not in HEADER_ALIASES.values()):
                        raise ValueError('invalid column or canonical field')
                    mapping[column] = field
                missing = REQUIRED_HEADERS - set(mapping.values())
            sheet = {'index': sheet_index, 'name': ws.title, 'state': ws.sheet_state,
                     'header_row': header_row if not missing else None,
                     'columns': [{'column': column, 'header': _json_value(ws.cell(header_row, column).value),
                                  'field': mapping.get(column)} for column in range(1, ws.max_column + 1)],
                     'merged_ranges': sorted(str(item) for item in ws.merged_cells.ranges),
                     'blank_rows': [], 'row_count': 0}
            result['sheets'].append(sheet)
            if missing:
                result['issues'].append({'code': 'missing_headers', 'severity': 'error',
                                         'source': {'sheet': ws.title}, 'fields': sorted(missing)})
                sheet['unparsed_rows'] = [{'row': row, 'cells': _raw_cells(ws, row)}
                                          for row in range(1, ws.max_row + 1) if _has_content(ws, row)]
                continue
            columns = defaultdict(list)
            for column, field in mapping.items():
                if field is not None:
                    columns[field].append(column)
            for field, indexes in columns.items():
                if len(indexes) > 1:
                    result['issues'].append({'code': 'duplicate_header_alias', 'severity': 'warning',
                                             'source': {'sheet': ws.title, 'row': header_row},
                                             'field': field, 'columns': indexes})
            merged = {}
            for area in ws.merged_cells.ranges:
                if area.min_col == area.max_col and area.min_row < area.max_row:
                    for row in range(area.min_row, area.max_row + 1):
                        merged[row, area.min_col] = area
                elif area.max_row > header_row:
                    result['issues'].append({'code': 'horizontal_merge_not_expanded', 'severity': 'warning',
                                             'source': {'sheet': ws.title}, 'range': str(area)})
            for row in range(header_row + 1, ws.max_row + 1):
                if not _has_content(ws, row):
                    sheet['blank_rows'].append(row)
                    continue
                source = {'sheet_index': sheet_index, 'sheet': ws.title, 'row': row}
                raw, effective = {}, {}
                for column in range(1, ws.max_column + 1):
                    cell = ws.cell(row, column)
                    area = merged.get((row, column))
                    anchor = ws.cell(area.min_row, column) if area else cell
                    value = anchor.value
                    entry = {'value': _json_value(cell.value), 'data_type': cell.data_type,
                             'header': _json_value(ws.cell(header_row, column).value),
                             'field': mapping.get(column), 'anchor': anchor.coordinate}
                    if area:
                        entry.update(merged_range=str(area), anchor_value=_json_value(anchor.value))
                    if anchor.data_type == 'f':
                        value = cached[ws.title][anchor.coordinate].value
                        entry.update(formula=anchor.value, cached_value=_json_value(value))
                        if value is None:
                            severity = 'error' if mapping.get(column) in REQUIRED_HEADERS else 'warning'
                            result['issues'].append({'code': 'uncached_formula', 'severity': severity,
                                                     'source': source, 'cell': cell.coordinate,
                                                     'anchor': anchor.coordinate})
                    raw[cell.coordinate] = entry
                    effective[column] = _clean(value)
                normalized = {}
                field_cells = {field: [ws.cell(row, column).coordinate for column in indexes]
                               for field, indexes in columns.items()}
                for field, indexes in columns.items():
                    values = _distinct([effective[column] for column in indexes])
                    normalized[field] = values[0] if len(values) == 1 else None
                    if len(values) > 1:
                        result['issues'].append({'code': 'ambiguous_field', 'severity': 'error',
                                                 'source': source, 'field': field,
                                                 'cells': field_cells[field], 'values': values})
                for field in PATH_FIELDS:
                    normalized[field] = _text(normalized.get(field))
                normalized['instrument_id'] = _text(normalized.get('instrument_id'))
                normalized['instrument_ids'] = split_ids(normalized['instrument_id'])
                key = tuple(normalized[field] for field in PATH_FIELDS)
                missing_path = [field for field in PATH_FIELDS if field != 'module' and normalized[field] is None]
                record = {'source': source, 'cells': raw, 'normalized': normalized,
                          'path': list(key) if not missing_path else None}
                result['records'].append(record)
                sheet['row_count'] += 1
                reference = dict(source, id_cells=field_cells['instrument_id'],
                                 path_cells={field: field_cells.get(field, []) for field in PATH_FIELDS})
                if missing_path:
                    result['issues'].append({'code': 'missing_path_fields', 'severity': 'error',
                                             'source': source, 'fields': missing_path})
                else:
                    device = paths.setdefault(key, {'path': list(key), 'sources': [], 'attributes': {}})
                    device['sources'].append(reference)
                    _add_attribute(device, 'device_function', normalized.get('device_function'),
                                   source, field_cells.get('device_function', []), raw)
                if not normalized['instrument_ids']:
                    result['issues'].append({'code': 'row_without_id', 'severity': 'warning',
                                             'source': source, 'cells': field_cells['instrument_id']})
                for instrument_id in normalized['instrument_ids']:
                    sensor = sensors.setdefault(instrument_id, {'id': instrument_id, 'sources': [], 'attributes': {}})
                    sensor['sources'].append(reference)
                    for field in SENSOR_ATTRIBUTES:
                        _add_attribute(sensor, field, normalized.get(field), source, field_cells.get(field, []), raw)
                    if not missing_path:
                        pair = pairs.setdefault((key, instrument_id),
                                                {'path': list(key), 'id': instrument_id, 'sources': []})
                        pair['sources'].append(reference)
        result['paths'] = list(paths.values())
        result['sensors'] = list(sensors.values())
        result['pairs'] = list(pairs.values())
        associated = {key for key, _ in pairs}
        result['unlinked_paths'] = [entry for key, entry in paths.items() if key not in associated]
        for entity_type, entries in (('device', result['paths']), ('sensor', result['sensors'])):
            for entity in entries:
                for field, variants in entity['attributes'].items():
                    if len(variants) > 1:
                        result['conflicts'].append({'entity_type': entity_type,
                                                    'identity': entity.get('id', entity.get('path')),
                                                    'field': field, 'variants': variants})
        result['summary'] = {'sheet_count': len(wb.worksheets), 'row_count': len(result['records']),
                             'path_count': len(paths), 'associated_path_count': len(associated),
                             'unlinked_path_count': len(result['unlinked_paths']), 'id_count': len(sensors),
                             'pair_count': len(pairs), 'conflict_count': len(result['conflicts']),
                             'error_count': sum(item['severity'] == 'error' for item in result['issues']),
                             'warning_count': sum(item['severity'] == 'warning' for item in result['issues'])}
        return result
    finally:
        wb.close()
        cached.close()


def write_outputs(result, output_dir, expected=None):
    directory = Path(output_dir).expanduser().resolve()
    if directory.is_relative_to(ROOT) and directory.relative_to(ROOT).parts[:1] not in [
        ('.local',), ('data',), ('imports',), ('exports',), ('reports',),
    ]:
        raise ValueError('Inside the project, use an ignored .local/, data/, imports/, exports/ or reports/ directory')
    directory.mkdir(parents=True, exist_ok=True)
    keys = ('sheet_count', 'path_count', 'id_count', 'pair_count')
    differences = {key: {'expected': value, 'actual': result['summary'][key]}
                   for key, value in zip(keys, expected or ()) if result['summary'][key] != value}
    validation = {'expected': dict(zip(keys, expected)) if expected is not None else None,
                  'differences': differences, 'passed': not differences and result['summary']['error_count'] == 0}
    report = {key: result[key] for key in ('schema_version', 'source', 'summary', 'sheets',
                                          'issues', 'conflicts', 'unlinked_paths')}
    report['validation'] = validation
    catalog = {key: result[key] for key in ('schema_version', 'source', 'paths', 'sensors', 'pairs')}
    for name, data in [('catalog.json', catalog), ('report.json', report), ('summary.json', result['summary'])]:
        (directory / name).write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    with (directory / 'records.jsonl').open('w', encoding='utf-8') as handle:
        for record in result['records']:
            handle.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + '\n')
    return validation


def main(argv=None):
    load_dotenv(ROOT / '.env')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('workbook', nargs='?', default=os.getenv(
        'SENSOR_WORKBOOK', str(ROOT.parent / '泰安schema_v3-最终版 20260626_2.xlsx')))
    parser.add_argument('-o', '--output-dir', default=str(ROOT / '.local/etl/1.2'))
    parser.add_argument('--expect', nargs=4, type=int, metavar=('SHEETS', 'PATHS', 'IDS', 'PAIRS'))
    args = parser.parse_args(argv)
    try:
        result = parse_workbook(args.workbook)
        validation = write_outputs(result, args.output_dir, args.expect)
    except (OSError, ValueError, KeyError, BadZipFile, InvalidFileException) as error:
        parser.exit(2, f'ETL failed: {error}\n')
    print(json.dumps(result['summary'], ensure_ascii=False))
    return 0 if validation['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
