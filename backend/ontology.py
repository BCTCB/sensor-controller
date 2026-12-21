from copy import deepcopy
import json
from uuid import NAMESPACE_URL, uuid5


TYPES = ('Station', 'Unit', 'System', 'Module', 'Device', 'Sensor')
CONTAINS = {('Station', 'Unit'), ('Unit', 'System'), ('System', 'Module'),
            ('System', 'Device'), ('Module', 'Device')}


def identity(kind, value):
    return str(uuid5(NAMESPACE_URL, json.dumps([kind, value], ensure_ascii=False, separators=(',', ':'))))


def build_payload(parsed):
    nodes, edges, conflicts = {}, {}, []

    def node(kind, key, name, sources, attributes=None):
        identifier = identity(kind, key)
        value = nodes.setdefault(identifier, {'id': identifier, 'type': kind, 'name': name,
                                              'identity': key, 'properties': {}, 'sources': []})
        for source in sources:
            if source not in value['sources']:
                value['sources'].append(deepcopy(source))
        for field, variants in (attributes or {}).items():
            if len(variants) == 1:
                value['properties'][field] = deepcopy(variants[0]['value'])
            elif variants:
                value['properties'][field] = None
                conflicts.append({'id': identity('conflict', [identifier, field]), 'entity_id': identifier,
                                  'entity_type': kind, 'entity_name': name, 'field': field,
                                  'variants': deepcopy(variants)})
        return identifier

    def edge(kind, source, target, sources):
        key = (kind, source, target)
        value = edges.setdefault(key, {'type': kind, 'source': source, 'target': target, 'sources': []})
        for item in sources:
            if item not in value['sources']:
                value['sources'].append(deepcopy(item))

    for entry in parsed['paths']:
        path, sources = entry['path'], entry['sources']
        parent = None
        for index, kind in enumerate(TYPES[:5]):
            if kind == 'Module' and path[index] is None:
                continue
            key = path if kind == 'Device' else path[:index + 1]
            current = node(kind, key, path[index], sources, entry['attributes'] if kind == 'Device' else None)
            if parent is not None:
                edge('CONTAINS', parent, current, sources)
            parent = current
    for entry in parsed['sensors']:
        node('Sensor', entry['id'], entry['id'], entry['sources'], entry['attributes'])
    for entry in parsed['pairs']:
        edge('HAS_SENSOR', identity('Device', entry['path']), identity('Sensor', entry['id']), entry['sources'])
    ontology = {'types': [{'name': kind, 'kind': 'type_definition'} for kind in TYPES],
                'relation_types': [{'name': 'CONTAINS', 'allowed': [list(pair) for pair in sorted(CONTAINS)]},
                                   {'name': 'HAS_SENSOR', 'allowed': [['Device', 'Sensor']]}],
                'instances': list(nodes.values()), 'relations': list(edges.values())}
    validate_ontology(ontology)
    return {'ontology': ontology, 'conflicts': conflicts, 'issues': deepcopy(parsed['issues']),
            'source': deepcopy(parsed['source']), 'source_summary': deepcopy(parsed['summary']),
            'source_records': deepcopy(parsed['records'])}


def validate_ontology(ontology):
    nodes = {node['id']: node for node in ontology['instances']}
    if len(nodes) != len(ontology['instances']) or any(node['type'] not in TYPES for node in nodes.values()):
        raise ValueError('invalid ontology instances')
    for edge in ontology['relations']:
        if edge['source'] not in nodes or edge['target'] not in nodes:
            raise ValueError('missing relation endpoint')
        pair = (nodes[edge['source']]['type'], nodes[edge['target']]['type'])
        if not ((edge['type'] == 'CONTAINS' and pair in CONTAINS)
                or (edge['type'] == 'HAS_SENSOR' and pair == ('Device', 'Sensor'))):
            raise ValueError('invalid ontology relation')


def materialize(payload, resolutions):
    ontology = deepcopy(payload['ontology'])
    nodes = {node['id']: node for node in ontology['instances']}
    for conflict in payload['conflicts']:
        choice = resolutions.get(conflict['id'])
        if choice is not None:
            value = ([entry['value'] for entry in conflict['variants']] if choice.get('strategy') == 'retain_all'
                     else conflict['variants'][choice['variant_index']]['value'])
            nodes[conflict['entity_id']]['properties'][conflict['field']] = deepcopy(value)
    validate_ontology(ontology)
    return ontology
