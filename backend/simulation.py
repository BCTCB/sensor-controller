"""Deterministic demo readings and explicit threshold comparisons; no control outputs."""

from datetime import timedelta, timezone
from decimal import Decimal, InvalidOperation
import random
import re

from sqlalchemy import select

from backend.db import SimulationReading, SimulationRun, SimulationSensor, utcnow


LIMIT = Decimal('1000000000000000000')
SCALE = Decimal('0.00000001')
THRESHOLDS = (('LL', 'alarm_ll'), ('L', 'alarm_l'), ('H', 'alarm_h'), ('HH', 'alarm_hh'))


def aware(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def number(value):
    if value is None or (isinstance(value, str) and value.strip() in {'', '/', '-', '—'}):
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        raise ValueError('invalid_number')
    try:
        result = Decimal(str(value).strip())
        if not result.is_finite() or abs(result) > LIMIT or result != result.quantize(SCALE):
            raise ValueError('invalid_number')
        return result
    except (InvalidOperation, ValueError):
        raise ValueError('invalid_number') from None


def kind(properties):
    return {'模拟量': 'analog', '开关量': 'switch', 'analog': 'analog', 'switch': 'switch'}.get(properties.get('signal_type'))


def switch_states(sensor_id, properties):
    logic = properties.get('switch_logic')
    if not isinstance(logic, str):
        return None
    parts = re.split('[;；]', logic)
    if any(re.search('[:：]', part) for part in parts):
        parts = [match[1] for part in parts if len(match := re.split('[:：]', part.strip(), maxsplit=1)) == 2
                 and match[0].strip() == sensor_id]
        if len(parts) != 1:
            return None
    text = ''.join(parts).strip()
    match = re.fullmatch(r'0\s*=\s*([^,，;；]+)\s*[,，]\s*1\s*=\s*([^,，;；]+)', text)
    if match is None:
        return None
    return {0: match[1].strip(), 1: match[2].strip()}


def generate_value(sensor_id, properties, seed, tick):
    rng = random.Random(f'{seed}:{tick}:{sensor_id}')
    signal = kind(properties)
    if signal == 'switch':
        if switch_states(sensor_id, properties) is None:
            return {'value': None, 'quality': 'config_missing', 'detail': 'switch_logic_unrecognized'}
        return {'value': Decimal(rng.randrange(2)), 'quality': 'good', 'detail': 'generated_switch'}
    if signal is None:
        return {'value': None, 'quality': 'config_missing', 'detail': 'signal_type_unrecognized'}
    try:
        lower, upper = number(properties.get('range_min')), number(properties.get('range_max'))
        if lower is None or upper is None:
            return {'value': None, 'quality': 'config_missing', 'detail': 'range_missing'}
        if lower > upper:
            raise ValueError('range_reversed')
    except ValueError:
        return {'value': None, 'quality': 'config_invalid', 'detail': 'range_invalid'}
    fraction = Decimal(rng.randrange(1000001)) / Decimal(1000000)
    value = (lower + (upper - lower) * fraction).quantize(SCALE)
    return {'value': min(upper, max(lower, value)), 'quality': 'good', 'detail': 'generated_analog'}


def compare_value(sensor_id, properties, value, quality, stale, boundary):
    result = {'status': None, 'level': None, 'exceedance': None, 'boundary': boundary,
              'thresholds': None, 'missing_thresholds': [], 'state_label': None}
    if quality != 'good' or value is None:
        result['status'] = {'missing': 'reading_missing', 'bad': 'reading_bad', 'config_missing': 'configuration_missing',
                            'config_invalid': 'configuration_invalid', None: 'no_reading'}.get(quality, 'reading_bad')
        return result
    if stale:
        result['status'] = 'stale'
        return result
    signal = kind(properties)
    if signal == 'switch':
        states = switch_states(sensor_id, properties)
        if states is None:
            result['status'] = 'switch_logic_missing'
        elif value not in (0, 1):
            result['status'] = 'switch_value_invalid'
        else:
            result.update(status='switch_state', state_label=states[int(value)])
        return result
    if signal is None:
        result['status'] = 'signal_type_missing'
        return result
    try:
        limits = {name: number(properties.get(field)) for name, field in THRESHOLDS}
        ordered = [item for item in limits.values() if item is not None]
        if ordered != sorted(ordered):
            raise ValueError('threshold_order')
    except ValueError:
        result['status'] = 'configuration_invalid'
        return result
    result['thresholds'] = {key: float(item) if item is not None else None for key, item in limits.items()}
    result['missing_thresholds'] = [key for key, item in limits.items() if item is None]
    if not ordered:
        result['status'] = 'thresholds_missing'
        return result
    for level in ('HH', 'LL', 'H', 'L'):
        threshold = limits[level]
        if threshold is None:
            continue
        exceeded = value > threshold if level in ('H', 'HH') else value < threshold
        if exceeded or (boundary == 'inclusive' and value == threshold):
            result.update(status='exceeded', level=level, exceedance=float(abs(value - threshold)))
            return result
    result['status'] = 'within_configured_limits'
    return result


def sensor_rows(db, run):
    return list(db.scalars(select(SimulationSensor).where(SimulationSensor.run_id == run.id,
                          SimulationSensor.workspace_id == run.workspace_id, SimulationSensor.version_id == run.version_id)
                          .order_by(SimulationSensor.sensor_id)))


def reading(db, run, sensor_id, value, quality, timestamp, detail):
    row = SimulationReading(workspace_id=run.workspace_id, version_id=run.version_id, run_id=run.id,
                            sensor_id=sensor_id, value=value, quality=quality, observed_at=aware(timestamp), detail=detail,
                            is_simulated=True)
    db.add(row)
    return row


def tick_run(db, run_id, now=None):
    """Serialize a whole batch with its counter/schedule; rollback leaves no partial tick."""
    now = aware(now or utcnow())
    run = db.scalar(select(SimulationRun).where(SimulationRun.id == run_id).with_for_update()
                    .execution_options(populate_existing=True))
    if run is None:
        raise ValueError('run_not_found')
    if run.status != 'running' or aware(run.next_at) > now:
        return {'written': 0, 'tick': run.tick, 'status': run.status}
    sensors = sensor_rows(db, run)
    for sensor in sensors:
        override = run.overrides.get(sensor.sensor_id)
        if override:
            value = {'value': number(override.get('value')), 'quality': override['quality'], 'detail': 'simulation_override'}
        else:
            value = generate_value(sensor.sensor_id, sensor.properties, run.seed, run.tick)
        reading(db, run, sensor.sensor_id, timestamp=now, **value)
    run.tick += 1
    run.last_batch_at, run.next_at = now, now + timedelta(seconds=run.interval_seconds)
    db.flush()
    return {'written': len(sensors), 'tick': run.tick, 'status': run.status}
