"""Parameterized, version-scoped Neo4j writes and read-only retrieval."""

import json
import os

from neo4j import GraphDatabase, unit_of_work
from neo4j.exceptions import DriverError, Neo4jError

from backend.ontology import TYPES, identity, validate_ontology


CONSTRAINTS = (
    'CREATE CONSTRAINT sensor_entity_scope IF NOT EXISTS FOR (n:OntologyEntity) REQUIRE (n.workspace_id, n.version_id, n.entity_id) IS UNIQUE',
    'CREATE CONSTRAINT sensor_version_scope IF NOT EXISTS FOR (n:OntologyVersion) REQUIRE (n.workspace_id, n.version_id) IS UNIQUE',
    'CREATE CONSTRAINT sensor_contains_scope IF NOT EXISTS FOR ()-[r:CONTAINS]-() REQUIRE (r.workspace_id, r.version_id, r.edge_id) IS UNIQUE',
    'CREATE CONSTRAINT sensor_has_sensor_scope IF NOT EXISTS FOR ()-[r:HAS_SENSOR]-() REQUIRE (r.workspace_id, r.version_id, r.edge_id) IS UNIQUE',
)


class GraphError(Exception):
    def __init__(self, code):
        self.code = code if code in {'neo4j_unavailable', 'graph_inconsistent', 'graph_write_failed', 'snapshot_mismatch', 'query_too_broad'} else 'graph_write_failed'
        super().__init__(self.code)


def encoded(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def expected_counts(ontology):
    return {'entity_count': len(ontology['instances']),
            'device_count': sum(node['type'] == 'Device' for node in ontology['instances']),
            'sensor_count': sum(node['type'] == 'Sensor' for node in ontology['instances']),
            'associated_device_count': len({edge['source'] for edge in ontology['relations'] if edge['type'] == 'HAS_SENSOR'}),
            'has_sensor_count': sum(edge['type'] == 'HAS_SENSOR' for edge in ontology['relations']),
            'contains_count': sum(edge['type'] == 'CONTAINS' for edge in ontology['relations'])}


class Neo4jStore:
    def __init__(self):
        host, port = os.getenv('NEO4J_HOST', '127.0.0.1'), int(os.getenv('NEO4J_PORT', '17687'))
        self.driver = GraphDatabase.driver(f'bolt://{host}:{port}', auth=('neo4j', os.getenv('NEO4J_PASSWORD', '')),
                                          connection_timeout=3, connection_acquisition_timeout=3,
                                          max_transaction_retry_time=5)

    def close(self):
        self.driver.close()

    def _run(self, mode, callback, *args):
        try:
            with self.driver.session(database='neo4j') as session:
                return getattr(session, mode)(callback, *args)
        except (DriverError, Neo4jError, OSError):
            raise GraphError('neo4j_unavailable') from None

    @staticmethod
    def _counts(tx, workspace_id, version_id):
        scope = {'workspace_id': workspace_id, 'version_id': version_id}
        values = dict(tx.run('''MATCH (n:OntologyEntity {workspace_id:$workspace_id, version_id:$version_id})
            RETURN count(n) AS entity_count,
                   sum(CASE WHEN n.kind='Device' THEN 1 ELSE 0 END) AS device_count,
                   sum(CASE WHEN n.kind='Sensor' THEN 1 ELSE 0 END) AS sensor_count''', **scope).single())
        values.update(dict(tx.run('''MATCH (d:OntologyEntity {workspace_id:$workspace_id,version_id:$version_id,kind:'Device'})
            -[r:HAS_SENSOR {workspace_id:$workspace_id,version_id:$version_id}]->
            (:OntologyEntity {workspace_id:$workspace_id,version_id:$version_id,kind:'Sensor'})
            RETURN count(r) AS has_sensor_count, count(DISTINCT d) AS associated_device_count''', **scope).single()))
        values['contains_count'] = tx.run('''MATCH (:OntologyEntity {workspace_id:$workspace_id,version_id:$version_id})
            -[r:CONTAINS {workspace_id:$workspace_id,version_id:$version_id}]->
            (:OntologyEntity {workspace_id:$workspace_id,version_id:$version_id}) RETURN count(r) AS count''', **scope).single()['count']
        return {key: int(value or 0) for key, value in values.items()}

    def counts(self, workspace_id, version_id):
        return self._run('execute_read', self._counts, workspace_id, version_id)

    @staticmethod
    def _marker(tx, workspace_id, version_id, digest):
        marker = tx.run('''MATCH (v:OntologyVersion {workspace_id:$workspace_id,version_id:$version_id})
            RETURN v.digest AS digest''', workspace_id=workspace_id, version_id=version_id).single()
        if marker is None or marker['digest'] != digest:
            raise GraphError('graph_inconsistent')

    @unit_of_work(timeout=15)
    def _verify(self, tx, workspace_id, version_id, digest, counts):
        self._marker(tx, workspace_id, version_id, digest)
        if counts is not None and self._counts(tx, workspace_id, version_id) != counts:
            raise GraphError('graph_inconsistent')

    def verify(self, workspace_id, version_id, digest, counts=None):
        self._run('execute_read', self._verify, workspace_id, version_id, digest, counts)

    def _merge_relations(self, tx, workspace_id, version_id, ontology):
        # Only these two internal constants are interpolated; all user values are parameters.
        for kind in ('CONTAINS', 'HAS_SENSOR'):
            rows = [dict(edge, edge_id=identity('edge', [kind, edge['source'], edge['target']]), sources_json=encoded(edge['sources']))
                    for edge in ontology['relations'] if edge['type'] == kind]
            for start in range(0, len(rows), 200):
                tx.run(f'''UNWIND $rows AS row
                    MATCH (a:OntologyEntity {{workspace_id:$workspace_id,version_id:$version_id,entity_id:row.source}})
                    MATCH (b:OntologyEntity {{workspace_id:$workspace_id,version_id:$version_id,entity_id:row.target}})
                    MERGE (a)-[r:{kind} {{workspace_id:$workspace_id,version_id:$version_id,edge_id:row.edge_id}}]->(b)
                    SET r.sources_json=row.sources_json''', workspace_id=workspace_id, version_id=version_id, rows=rows[start:start + 200]).consume()

    @unit_of_work(timeout=30)
    def _write(self, tx, workspace_id, version_id, digest, ontology):
        existing = tx.run('''MATCH (v:OntologyVersion {workspace_id:$workspace_id,version_id:$version_id})
            RETURN v.digest AS digest''', workspace_id=workspace_id, version_id=version_id).single()
        if existing is not None and existing['digest'] != digest:
            raise GraphError('snapshot_mismatch')
        for kind in TYPES:
            rows = []
            for node in ontology['instances']:
                if node['type'] != kind:
                    continue
                path = node['identity'] if kind == 'Device' else [None] * 5
                rows.append({'id': node['id'], 'name': node['name'], 'kind': kind,
                             'identity_json': encoded(node['identity']), 'properties_json': encoded(node['properties']),
                             'sources_json': encoded(node['sources']), 'station': path[0], 'unit': path[1],
                             'system': path[2], 'module': path[3], 'device': path[4],
                             'module_is_null': path[3] is None, 'sensor_id': node['identity'] if kind == 'Sensor' else None})
            for start in range(0, len(rows), 200):
                tx.run(f'''UNWIND $rows AS row
                    MERGE (n:OntologyEntity {{workspace_id:$workspace_id,version_id:$version_id,entity_id:row.id}})
                    SET n:{kind}, n.kind=row.kind, n.name=row.name, n.identity_json=row.identity_json,
                        n.properties_json=row.properties_json, n.sources_json=row.sources_json,
                        n.station=row.station, n.unit=row.unit, n.system=row.system, n.module=row.module,
                        n.device=row.device, n.module_is_null=row.module_is_null, n.sensor_id=row.sensor_id''',
                       workspace_id=workspace_id, version_id=version_id, rows=rows[start:start + 200]).consume()
        self._merge_relations(tx, workspace_id, version_id, ontology)
        counts = self._counts(tx, workspace_id, version_id)
        if counts != expected_counts(ontology):
            raise GraphError('graph_inconsistent')
        tx.run('''MERGE (v:OntologyVersion {workspace_id:$workspace_id,version_id:$version_id})
            SET v.digest=$digest, v.counts_json=$counts''', workspace_id=workspace_id, version_id=version_id,
               digest=digest, counts=encoded(counts)).consume()
        return counts

    def write(self, workspace_id, version_id, digest, ontology):
        validate_ontology(ontology)
        for query in CONSTRAINTS:
            self._run('execute_write', lambda tx, statement=query: tx.run(statement).consume())
        return self._run('execute_write', self._write, workspace_id, version_id, digest, ontology)

    @unit_of_work(timeout=15)
    def _devices(self, tx, workspace_id, version_id, digest, filters, offset, limit):
        self._marker(tx, workspace_id, version_id, digest)
        parameters = dict(filters, workspace_id=workspace_id, version_id=version_id, offset=offset, limit=limit)
        match = '''MATCH (d:OntologyEntity:Device {workspace_id:$workspace_id,version_id:$version_id})
            WHERE ($system IS NULL OR d.system=$system) AND ($module IS NULL OR d.module=$module)
              AND ($module_is_null IS NULL OR d.module_is_null=$module_is_null)
              AND ($device IS NULL OR d.device=$device) AND ($device_id IS NULL OR d.entity_id=$device_id)'''
        total = tx.run(match + ' RETURN count(d) AS total', **parameters).single()['total']
        records = tx.run(match + ''' WITH d ORDER BY d.station,d.unit,d.system,d.module_is_null,d.module,d.device,d.entity_id
            SKIP $offset LIMIT $limit
            OPTIONAL MATCH (d)-[r:HAS_SENSOR {workspace_id:$workspace_id,version_id:$version_id}]->
                (s:OntologyEntity:Sensor {workspace_id:$workspace_id,version_id:$version_id})
            RETURN d.entity_id AS device_id, d.identity_json AS path,
                   collect(CASE WHEN s IS NULL THEN null ELSE
                       {id:s.sensor_id, entity_id:s.entity_id, properties:s.properties_json, sources:r.sources_json,
                        configuration_sources:s.sources_json} END) AS sensors
            ORDER BY device_id''', **parameters).data()
        for record in records:
            record['path'] = json.loads(record['path'])
            for sensor in record['sensors']:
                sensor['properties'] = json.loads(sensor['properties'])
                sensor['sources'] = json.loads(sensor['sources'])
                sensor['configuration_sources'] = json.loads(sensor['configuration_sources'])
            record['sensors'].sort(key=lambda item: item['id'])
        return {'total': total, 'devices': records}

    def devices(self, workspace_id, version_id, digest, filters, offset, limit):
        return self._run('execute_read', self._devices, workspace_id, version_id, digest, filters, offset, limit)

    @unit_of_work(timeout=15)
    def _paths(self, tx, workspace_id, version_id, digest):
        self._marker(tx, workspace_id, version_id, digest)
        rows = tx.run('''MATCH (d:OntologyEntity:Device {workspace_id:$workspace_id,version_id:$version_id})
            RETURN d.entity_id AS device_id, d.identity_json AS path ORDER BY device_id LIMIT 2001''',
                      workspace_id=workspace_id, version_id=version_id).data()
        if len(rows) > 2000:
            raise GraphError('query_too_broad')
        for row in rows:
            row['path'] = json.loads(row['path'])
        return rows

    def paths(self, workspace_id, version_id, digest):
        return self._run('execute_read', self._paths, workspace_id, version_id, digest)

    @unit_of_work(timeout=15)
    def _sources(self, tx, workspace_id, version_id, digest, sensor_id, device_id):
        self._marker(tx, workspace_id, version_id, digest)
        if sensor_id is None:
            rows = tx.run('''MATCH (d:OntologyEntity:Device {workspace_id:$workspace_id,version_id:$version_id,entity_id:$device_id})
                RETURN d.entity_id AS device_id, null AS sensor_id, d.sources_json AS sources''',
                          workspace_id=workspace_id, version_id=version_id, device_id=device_id).data()
            for row in rows:
                row['sources'] = json.loads(row['sources'])
            return rows
        rows = tx.run('''MATCH (d:OntologyEntity:Device {workspace_id:$workspace_id,version_id:$version_id})
            -[r:HAS_SENSOR {workspace_id:$workspace_id,version_id:$version_id}]->
            (s:OntologyEntity:Sensor {workspace_id:$workspace_id,version_id:$version_id})
            WHERE ($sensor_id IS NULL OR s.sensor_id=$sensor_id) AND ($device_id IS NULL OR d.entity_id=$device_id)
            RETURN d.entity_id AS device_id, s.sensor_id AS sensor_id, r.sources_json AS sources LIMIT 501''',
                      workspace_id=workspace_id, version_id=version_id, sensor_id=sensor_id, device_id=device_id).data()
        if len(rows) > 500:
            raise GraphError('query_too_broad')
        for row in rows:
            row['sources'] = json.loads(row['sources'])
        return rows

    def sources(self, workspace_id, version_id, digest, sensor_id, device_id):
        return self._run('execute_read', self._sources, workspace_id, version_id, digest, sensor_id, device_id)

    @unit_of_work(timeout=15)
    def _sensors(self, tx, workspace_id, version_id, digest):
        self._marker(tx, workspace_id, version_id, digest)
        rows = tx.run('''MATCH (s:OntologyEntity:Sensor {workspace_id:$workspace_id,version_id:$version_id})
            RETURN s.sensor_id AS sensor_id, s.entity_id AS entity_id, s.properties_json AS properties,
                   s.sources_json AS sources ORDER BY sensor_id LIMIT 5001''',
                      workspace_id=workspace_id, version_id=version_id).data()
        if len(rows) > 5000:
            raise GraphError('query_too_broad')
        for row in rows:
            row['properties'], row['sources'] = json.loads(row['properties']), json.loads(row['sources'])
        return rows

    def sensors(self, workspace_id, version_id, digest):
        return self._run('execute_read', self._sensors, workspace_id, version_id, digest)


def get_graph_store():
    value = Neo4jStore()
    try:
        yield value
    finally:
        value.close()
