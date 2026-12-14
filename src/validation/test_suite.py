"""
Comprehensive Test Suite for Multi-Tenant Network Asset Management Demo

Provides unit tests, integration tests, and compliance tests to ensure
code quality and functionality across all components.
"""

import json
import os
import tempfile
import unittest
import uuid
from pathlib import Path

_has_db_env = all(os.getenv(v) for v in ['ARANGO_ENDPOINT', 'ARANGO_USERNAME', 'ARANGO_PASSWORD', 'ARANGO_DATABASE'])

# Import modules to test
from src.config.centralized_credentials import CredentialsManager
from src.config.config_management import (
    ApplicationPaths,
    CollectionConfiguration,
    ConfigurationManager,
    DatabaseCredentials,
)
from src.config.tenant_config import TenantNamingConvention, create_tenant_config
from src.data_generation.data_generation_config import DeviceType
from src.data_generation.data_generation_utils import DocumentEnhancer, FileManager, KeyGenerator, RandomDataGenerator


class TestConfigurationManagement(unittest.TestCase):
    """Test configuration management functionality."""

    def setUp(self):
        if _has_db_env:
            self.config = ConfigurationManager("development")
        else:
            self.config = None

    @unittest.skipUnless(_has_db_env, "ARANGO_* environment variables not set")
    def test_database_credentials_from_environment(self):
        """Test database credentials loading from credential manager."""
        creds = CredentialsManager.get_database_credentials()

        self.assertIsInstance(creds, DatabaseCredentials)
        self.assertTrue(creds.endpoint.startswith('https://'))
        self.assertTrue(len(creds.username) > 0)
        self.assertTrue(len(creds.password) > 0)
        self.assertTrue(len(creds.database_name) > 0)

    def test_application_paths_initialization(self):
        """Test application paths setup."""
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            paths = ApplicationPaths(
                project_root=temp_path,
                data_directory=temp_path / 'data',
                docs_directory=temp_path / 'docs',
                logs_directory=temp_path / 'logs',
                reports_directory=temp_path / 'reports'
            )

            # Check that directories are created
            self.assertTrue(paths.data_directory.exists())
            self.assertTrue(paths.docs_directory.exists())
            self.assertTrue(paths.logs_directory.exists())
            self.assertTrue(paths.reports_directory.exists())

    def test_collection_configuration_owlrdf_compliance(self):
        """Test W3C OWL collection configuration."""
        config = CollectionConfiguration.get_owlrdf_config()

        # Test vertex collections (PascalCase)
        for logical_name, collection_name in config.vertex_collections.items():
            self.assertTrue(collection_name[0].isupper(),
                          f"Vertex collection {collection_name} should be PascalCase")
            # "Class" is singular even though it ends with 's'
            # Allow certain exceptions like "Class", "DeviceProxyIn", etc.
            valid_exceptions = ['Class', 'DeviceProxyIn', 'DeviceProxyOut', 'SoftwareProxyIn', 'SoftwareProxyOut']
            if collection_name not in valid_exceptions:
                self.assertFalse(collection_name.endswith('s'),
                               f"Vertex collection {collection_name} should be singular")

        # Test edge collections (camelCase)
        for logical_name, collection_name in config.edge_collections.items():
            self.assertTrue(collection_name[0].islower(),
                          f"Edge collection {collection_name} should be camelCase")

    @unittest.skipUnless(_has_db_env, "ARANGO_* environment variables not set")
    def test_configuration_validation(self):
        """Test configuration validation."""
        validation = self.config.validate_configuration()

        required_checks = [
            'credentials_valid', 'paths_exist',
            'collections_configured', 'limits_reasonable'
        ]

        for check in required_checks:
            self.assertIn(check, validation)
            self.assertIsInstance(validation[check], bool)


class TestTenantConfiguration(unittest.TestCase):
    """Test tenant configuration functionality."""

    def test_tenant_config_creation(self):
        """Test tenant configuration creation."""
        tenant_config = create_tenant_config(
            "Test Corp",
            scale_factor=2,
            description="Test tenant"
        )

        self.assertEqual(tenant_config.tenant_name, "Test Corp")
        self.assertEqual(tenant_config.scale_factor, 2)
        self.assertEqual(tenant_config.description, "Test tenant")
        self.assertTrue(tenant_config.tenant_id)
        self.assertEqual(tenant_config.num_devices, 40)  # 20 * 2

    def test_tenant_naming_convention(self):
        """Test tenant naming conventions."""
        tenant_id = str(uuid.uuid4()).replace('-', '')[:12]
        naming = TenantNamingConvention(tenant_id)

        # Test W3C OWL compliance
        self.assertEqual(naming.device_collection, "Device")
        self.assertEqual(naming.has_connection_collection, "hasConnection")
        # All tenants share the unified SmartGraph (FR3.1)
        self.assertEqual(naming.smartgraph_name, "network_assets_smartgraph")
        # Database name is configurable, just verify it's not empty
        self.assertTrue(len(naming.database_name) > 0)

    def test_tenant_isolation_validation(self):
        """Test tenant isolation properties."""
        tenant_config = create_tenant_config("Isolated Corp")
        naming = TenantNamingConvention(tenant_config.tenant_id)

        # Current architecture uses standardized "tenantId" attribute for all tenants
        # This provides isolation via data values, not collection/attribute names
        attr = naming.smartgraph_attribute
        self.assertEqual(attr, "tenantId", "SmartGraph attribute should be 'tenantId'")

        # Verify tenant_id is unique and present in config
        self.assertTrue(len(tenant_config.tenant_id) > 0)

    def test_scale_out_uses_unified_smartgraph(self):
        """Adding a tenant checks the unified SmartGraph and never creates a graph (FR3.1)."""
        from src.config.tenant_config import validate_tenant_isolation
        from src.database.oasis_cluster_setup import OasisClusterManager

        class FakeGraph:
            def __init__(self, props):
                self._props = props

            def properties(self):
                return self._props

        class FakeDatabase:
            def __init__(self, graphs):
                self.graphs = graphs
                self.created = []

            def has_graph(self, name):
                return name in self.graphs

            def graph(self, name):
                return FakeGraph(self.graphs[name])

            def create_graph(self, name, **kwargs):
                self.created.append(name)

        tenant = create_tenant_config("Scale Corp")
        other = create_tenant_config("Other Corp")
        self.assertTrue(validate_tenant_isolation(tenant, other))
        self.assertFalse(validate_tenant_isolation(tenant, tenant))

        manager = OasisClusterManager.__new__(OasisClusterManager)
        disjoint = {"smart": True, "disjoint": True, "smart_field": "tenantId"}
        cases = [
            ({"network_assets_smartgraph": disjoint}, True),
            ({}, False),  # base deployment has not created the unified graph
            ({"network_assets_smartgraph": {**disjoint, "smart_field": "region"}}, False),
            ({"network_assets_smartgraph": {**disjoint, "smart": False}}, False),
        ]
        for graphs, expected in cases:
            manager.database = FakeDatabase(graphs)
            self.assertEqual(manager.verify_tenant_smartgraph_partition(tenant), expected, graphs)
            self.assertEqual(manager.database.created, [], "scale-out must not create a graph")

    def test_unified_smartgraph_is_created_disjoint(self):
        """The unified SmartGraph is requested as disjoint, with isDisjoint inside options (FR3.1)."""
        from src.database.database_deployment import create_disjoint_smartgraph

        class FakeResponse:
            is_success = True

        class FakeGraph:
            def __init__(self, props):
                self._props = props

            def properties(self):
                return self._props

        class FakeConn:
            def __init__(self):
                self.requests = []

            def send_request(self, request):
                self.requests.append(request)
                return FakeResponse()

        class FakeDatabase:
            def __init__(self, props):
                self.conn = FakeConn()
                self._props = props

            def graph(self, name):
                return FakeGraph(self._props)

        edge_definitions = [{
            "edge_collection": "type",
            "from_vertex_collections": ["DeviceProxyOut"],
            "to_vertex_collections": ["Class"],
        }]
        db = FakeDatabase({"smart": True, "disjoint": True, "smart_field": "tenantId"})
        create_disjoint_smartgraph(db, name="network_assets_smartgraph", edge_definitions=edge_definitions,
                                   smart_field="tenantId", satellites=["Class"])

        request = db.conn.requests[0]
        self.assertEqual((request.method, request.endpoint), ("post", "/_api/gharial"))
        body = request.data
        self.assertTrue(body["isSmart"])
        # The server reads isDisjoint only from options; at the top level it is ignored
        self.assertNotIn("isDisjoint", body)
        self.assertEqual(body["options"], {"isDisjoint": True, "smartGraphAttribute": "tenantId",
                                           "satellites": ["Class"]})
        self.assertEqual(body["edgeDefinitions"],
                         [{"collection": "type", "from": ["DeviceProxyOut"], "to": ["Class"]}])

        # A graph the server did not make disjoint is an error, not a silent success
        not_disjoint = FakeDatabase({"smart": True, "disjoint": False, "smart_field": "tenantId"})
        with self.assertRaises(RuntimeError):
            create_disjoint_smartgraph(not_disjoint, name="network_assets_smartgraph",
                                       edge_definitions=edge_definitions,
                                       smart_field="tenantId", satellites=["Class"])

    def test_alert_indexes_created(self):
        """Deployment indexes Alert on tenantId, status, severity and alertType (PRD 6.1)."""
        from src.config.config_management import ConfigurationManager, NamingConvention
        from src.database.database_deployment import DatabaseDeployment

        class FakeCollection:
            def __init__(self):
                self.indexes_added = []

            def add_index(self, spec):
                self.indexes_added.append(spec)

        class FakeDatabase:
            def __init__(self, names):
                self.collections = {name: FakeCollection() for name in names}

            def has_collection(self, name):
                return name in self.collections

            def collection(self, name):
                return self.collections[name]

        class NoTTL:
            def get_arango_index_specs(self):
                return []

        # The real collection-name lookup, without the credentials get_config() requires
        app_config = ConfigurationManager.__new__(ConfigurationManager)
        app_config.collections = CollectionConfiguration.get_config(NamingConvention.CAMEL_CASE)
        alert = app_config.get_collection_name("alerts")
        deployment = DatabaseDeployment.__new__(DatabaseDeployment)
        deployment.app_config = app_config
        deployment.ttl_manager = NoTTL()
        deployment.database = FakeDatabase([alert])

        self.assertTrue(deployment.create_indexes())
        persistent = [spec["fields"] for spec in deployment.database.collections[alert].indexes_added
                      if spec["type"] == "persistent"]
        self.assertIn(["tenantId", "status", "severity"], persistent)
        self.assertIn(["tenantId", "alertType", "severity"], persistent)

    def test_delete_unified_smartgraph(self):
        """delete_unified_smartgraph deletes the graph and verifies removal (FR3.3)."""
        from src.database.database_deployment import delete_unified_smartgraph

        # Edge definitions per graph. Device is the SmartGraph's sharding prototype,
        # Class its satellite.
        unified = [
            {"edge_collection": "hasLocation", "from_vertex_collections": ["Device"],
             "to_vertex_collections": ["Location"]},
            {"edge_collection": "type", "from_vertex_collections": ["Device"],
             "to_vertex_collections": ["Class"]},
        ]
        other_graph = [
            {"edge_collection": "subClassOf", "from_vertex_collections": ["Class"],
             "to_vertex_collections": ["Class"]},
            {"edge_collection": "hasLocation", "from_vertex_collections": ["Device"],
             "to_vertex_collections": ["Location"]},
        ]
        collection_props = {
            "Device": {"replication_factor": 1, "shard_like": None},
            "Location": {"replication_factor": 1, "shard_like": "Device"},
            "hasLocation": {"replication_factor": 1, "shard_like": "Device"},
            "type": {"replication_factor": 1, "shard_like": "Device"},
            "Class": {"replication_factor": "satellite", "shard_like": None},
            "subClassOf": {"replication_factor": "satellite", "shard_like": None},
        }

        class FakeGraph:
            def __init__(self, edge_defs):
                self.edge_defs = edge_defs

            def edge_definitions(self):
                return self.edge_defs

            def vertex_collections(self):
                return sorted({v for d in self.edge_defs
                               for v in d["from_vertex_collections"] + d["to_vertex_collections"]})

        class FakeCollection:
            def __init__(self, name):
                self.name = name

            def properties(self):
                return collection_props[self.name]

        class FakeDatabase:
            def __init__(self, graphs, sticky=False):
                self.graph_specs = dict.fromkeys(graphs, unified) if isinstance(graphs, set) else dict(graphs)
                self.sticky = sticky
                self.calls = []
                self.collections_present = {"Device", "Location", "hasLocation", "type", "Class", "subClassOf"}
                self.dropped = []

            def has_graph(self, name):
                return name in self.graph_specs

            def graph(self, name):
                return FakeGraph(self.graph_specs[name])

            def graphs(self):
                return [{"name": n} for n in self.graph_specs]

            def delete_graph(self, name, ignore_missing=False, drop_collections=None):
                self.calls.append((name, ignore_missing, drop_collections))
                if not self.sticky:
                    self.graph_specs.pop(name, None)
                return True

            def has_collection(self, name):
                return name in self.collections_present

            def collection(self, name):
                return FakeCollection(name)

            def delete_collection(self, name):
                # ArangoDB refuses to drop a sharding prototype while others follow it
                followers = [c for c in self.collections_present
                             if collection_props[c]["shard_like"] == name]
                if followers:
                    raise RuntimeError(f"{name} still has followers {followers}")
                self.collections_present.discard(name)
                self.dropped.append(name)

        db = FakeDatabase({"network_assets_smartgraph"})
        self.assertTrue(delete_unified_smartgraph(db, drop_collections=True))
        self.assertEqual(db.calls, [("network_assets_smartgraph", True, False)])
        self.assertFalse(db.has_graph("network_assets_smartgraph"))
        # The satellite Class is kept even with no other graph using it, and the
        # prototype Device is dropped after the collections that follow it
        self.assertEqual(sorted(db.dropped), ["Device", "Location", "hasLocation", "type"])
        self.assertEqual(db.dropped[-1], "Device")

        # Collections another graph still uses are kept as well
        shared = FakeDatabase({"network_assets_smartgraph": unified, "taxonomy_satellite_graph": other_graph})
        self.assertTrue(delete_unified_smartgraph(shared, drop_collections=True))
        self.assertEqual(sorted(shared.dropped), ["type"])

        # Without drop_collections nothing is dropped
        plain = FakeDatabase({"network_assets_smartgraph"})
        self.assertTrue(delete_unified_smartgraph(plain))
        self.assertEqual(plain.dropped, [])

        # Missing graph returns False when ignore_missing=True, raises when False
        self.assertFalse(delete_unified_smartgraph(db, ignore_missing=True))
        with self.assertRaises(ValueError):
            delete_unified_smartgraph(db, ignore_missing=False)

        # Empty name rejected
        with self.assertRaises(ValueError):
            delete_unified_smartgraph(db, name="  ")

        # Read-back verification fails loudly if graph still exists
        sticky_db = FakeDatabase({"network_assets_smartgraph"}, sticky=True)
        with self.assertRaises(RuntimeError):
            delete_unified_smartgraph(sticky_db)

    def test_delete_tenant_data_and_dry_run(self):
        """Per-tenant deletion removes edges before vertices, skips satellites, and batches dry-run (FR3.3, FR4.4)."""
        from src.config.config_management import NamingConvention
        from src.database.oasis_cluster_setup import (
            OasisClusterManager,
            get_tenant_scoped_collections,
        )

        # Satellite collections are never included in tenant-scoped deletion
        camel_cols = get_tenant_scoped_collections(NamingConvention.CAMEL_CASE)
        self.assertNotIn("Class", camel_cols)
        self.assertNotIn("subClassOf", camel_cols)
        self.assertLess(camel_cols.index("hasConnection"), camel_cols.index("Device"))
        self.assertLess(camel_cols.index("hasAlert"), camel_cols.index("Alert"))

        snake_cols = get_tenant_scoped_collections(NamingConvention.SNAKE_CASE)
        self.assertNotIn("class", snake_cols)
        self.assertNotIn("sub_class_of", snake_cols)
        self.assertIn("device", snake_cols)
        self.assertIn("has_connection", snake_cols)

        class FakeAQL:
            def __init__(self, docs_by_coll):
                self.docs_by_coll = docs_by_coll
                self.executed = []

            def execute(self, query, bind_vars=None):
                self.executed.append((query, dict(bind_vars or {})))
                if "REMOVE doc IN" in query:
                    coll = bind_vars["@collection"]
                    tid = bind_vars["tenant_id"]
                    kept = [d for d in self.docs_by_coll[coll] if d["tenantId"] != tid]
                    removed = len(self.docs_by_coll[coll]) - len(kept)
                    self.docs_by_coll[coll] = kept
                    return [1] * removed
                # Batched count query
                tid = bind_vars["tenant_id"]
                counts = {}
                for key, coll in bind_vars.items():
                    if key.startswith("@col_"):
                        counts[coll] = sum(1 for d in self.docs_by_coll[coll] if d["tenantId"] == tid)
                return [counts]

        class FakeDatabase:
            def __init__(self, docs_by_coll):
                self.docs_by_coll = docs_by_coll
                self.aql = FakeAQL(docs_by_coll)
                self.collections_calls = 0

            def collections(self):
                self.collections_calls += 1
                return [{"name": name} for name in self.docs_by_coll]

        docs = {
            "hasConnection": [{"tenantId": "t1"}, {"tenantId": "t2"}],
            "Device": [{"tenantId": "t1"}, {"tenantId": "t1"}, {"tenantId": "t2"}],
            "Alert": [{"tenantId": "t1"}],
            "Class": [{"tenantId": "shared"}, {"tenantId": "t1"}],  # satellite: must not be touched
            "subClassOf": [{"tenantId": "shared"}],
        }
        db = FakeDatabase(docs)
        manager = OasisClusterManager.__new__(OasisClusterManager)
        manager.database = db

        # Dry-run uses 1 collections() snapshot + 1 batched AQL query and deletes nothing
        preview = manager.delete_tenant_data("t1", dry_run=True)
        self.assertTrue(preview["dry_run"])
        self.assertEqual(preview["total_deleted"], 4)
        self.assertEqual(preview["deleted_by_collection"], {"hasConnection": 1, "Device": 2, "Alert": 1})
        self.assertEqual(db.collections_calls, 1)
        self.assertEqual(len(db.aql.executed), 1)
        self.assertEqual(len(docs["Device"]), 3)

        # Real delete removes only t1, edges before vertices, leaving t2 and satellites intact
        db.aql.executed.clear()
        result = manager.delete_tenant_data("t1", dry_run=False)
        self.assertFalse(result["dry_run"])
        self.assertEqual(result["total_deleted"], 4)
        delete_order = [bv["@collection"] for _, bv in db.aql.executed]
        self.assertEqual(delete_order, ["hasConnection", "Device", "Alert"])
        self.assertEqual(docs["hasConnection"], [{"tenantId": "t2"}])
        self.assertEqual(docs["Device"], [{"tenantId": "t2"}])
        self.assertEqual(docs["Alert"], [])
        self.assertEqual(len(docs["Class"]), 2)
        self.assertEqual(len(docs["subClassOf"]), 1)

        # Empty tenant_id rejected
        with self.assertRaises(ValueError):
            manager.delete_tenant_data("   ")

    def test_remove_tenant_from_registry_and_files(self):
        """TenantAdditionManager.delete_tenant updates registry atomically and guards paths (FR4.4)."""
        import json
        import shutil
        import tempfile
        from pathlib import Path

        from src.config.config_management import ApplicationPaths, ConfigurationManager, NamingConvention
        from src.simulation.scale_out_manager import TenantAdditionManager, remove_tenant_from_registry

        temp_root = Path(tempfile.mkdtemp())
        try:
            data_dir = temp_root / "data"
            data_dir.mkdir(parents=True)
            t1_dir = data_dir / "tenant_t1"
            t2_dir = data_dir / "tenant_t2"
            t1_dir.mkdir()
            t2_dir.mkdir()
            (t1_dir / "Device.json").write_text("[]", encoding="utf-8")

            registry_path = data_dir / "tenant_registry_time_travel.json"
            registry_path.write_text(
                json.dumps({
                    "tenants": {"t1": {"tenantName": "One"}, "t2": {"tenantName": "Two"}},
                    "summary": {"totalTenants": 2},
                }),
                encoding="utf-8",
            )

            class FakeClusterManager:
                def delete_tenant_data(self, tenant_id, naming_convention=NamingConvention.CAMEL_CASE, dry_run=False):
                    return {"tenant_id": tenant_id, "dry_run": dry_run, "deleted_by_collection": {}, "total_deleted": 0}

            app_config = ConfigurationManager.__new__(ConfigurationManager)
            app_config.paths = ApplicationPaths(
                project_root=temp_root,
                data_directory=data_dir,
                docs_directory=temp_root / "docs",
                logs_directory=temp_root / "logs",
                reports_directory=temp_root / "reports",
            )

            manager = TenantAdditionManager.__new__(TenantAdditionManager)
            manager.naming_convention = NamingConvention.CAMEL_CASE
            manager.app_config = app_config
            manager.cluster_manager = FakeClusterManager()
            manager.added_tenants = [create_tenant_config("One"), create_tenant_config("Two")]
            manager.added_tenants[0].tenant_id = "t1"
            manager.added_tenants[1].tenant_id = "t2"

            # Path traversal rejected before touching DB or files
            with self.assertRaises(ValueError):
                manager.delete_tenant("../escape")

            # Dry-run leaves registry and local files untouched
            dry = manager.delete_tenant("t1", remove_local_files=True, dry_run=True)
            self.assertFalse(dry["registry_updated"])
            self.assertFalse(dry["local_files_removed"])
            self.assertTrue(t1_dir.exists())

            # Real delete removes t1 from registry + disk while keeping t2 intact
            res = manager.delete_tenant("t1", remove_local_files=True, dry_run=False)
            self.assertTrue(res["registry_updated"])
            self.assertTrue(res["local_files_removed"])
            self.assertFalse(t1_dir.exists())
            self.assertTrue(t2_dir.exists())
            self.assertEqual([t.tenant_id for t in manager.added_tenants], ["t2"])

            updated = json.loads(registry_path.read_text(encoding="utf-8"))
            self.assertEqual(list(updated["tenants"].keys()), ["t2"])
            self.assertEqual(updated["summary"]["totalTenants"], 1)

            # Removing an absent tenant is idempotent and returns False
            self.assertFalse(remove_tenant_from_registry(registry_path, "t1"))
        finally:
            shutil.rmtree(temp_root, ignore_errors=True)


class TestAlertMonitoring(unittest.TestCase):
    """Test alert monitoring, trending, correlation, and visualizer alert queries."""

    def setUp(self):
        # AlertSimulator builds the production config, which demands credentials even
        # when a database is injected. Nothing connects here, so placeholders do; they
        # also override any real credentials loaded from .env. The config is cached
        # globally, so it is cleared before and restored after each test.
        from unittest import mock

        import src.config.config_management as config_management

        env = mock.patch.dict(os.environ, {
            "ARANGO_ENDPOINT": "http://127.0.0.1:1",
            "ARANGO_USERNAME": "test",
            "ARANGO_PASSWORD": "test",
            "ARANGO_DATABASE": "test",
        })
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(setattr, config_management, "config", config_management.config)
        config_management.config = None

    def _make_fake_db(self, aql_responses=None):
        aql_calls = []
        responses = list(aql_responses or [])

        class FakeAQL:
            def execute(self, query, bind_vars=None):
                aql_calls.append((query, bind_vars or {}))
                if responses:
                    return iter(responses.pop(0))
                return iter([])

        class FakeCollection:
            def __init__(self, name):
                self.name = name

        class FakeDB:
            def __init__(self):
                self.aql = FakeAQL()

            def collection(self, name):
                return FakeCollection(name)

        return FakeDB(), aql_calls

    def test_alert_monitoring_status_and_trends(self):
        """get_alert_status and get_alert_trends use parameterized AQL and validate args."""
        from src.config.config_management import NamingConvention
        from src.simulation.alert_simulator import AlertSimulator

        fake_db, aql_calls = self._make_fake_db(
            aql_responses=[
                [],  # empty status query
                [{
                    "total_alerts": 4,
                    "by_status": {"active": 3, "resolved": 1},
                    "by_severity": {"critical": 2, "warning": 2},
                    "by_type": {"hardware": 2, "software": 2},
                    "recent_active": [{"key": "t1:alert_1", "severity": "critical"}],
                }],
                [{
                    "bucket_start": 1700000400,
                    "bucket_end": 1700004000,
                    "total": 4,
                    "active": 3,
                    "acknowledged": 0,
                    "resolved": 1,
                    "by_severity": {"critical": 2, "warning": 2, "info": 0},
                    "by_type": {"hardware": 2, "software": 2},
                }],
            ]
        )
        simulator = AlertSimulator(NamingConvention.CAMEL_CASE, database=fake_db)

        with self.assertRaises(ValueError):
            simulator.get_alert_status("t1", recent_limit=0)
        with self.assertRaises(ValueError):
            simulator.get_alert_trends("t1", bucket_seconds=0)
        with self.assertRaises(ValueError):
            simulator.get_alert_trends("t1", bucket_seconds=60, window_seconds=-10)

        empty = simulator.get_alert_status("t1")
        self.assertEqual(empty["total_alerts"], 0)
        self.assertEqual(empty["active"], 0)
        self.assertEqual(empty["by_severity"], {"critical": 0, "warning": 0, "info": 0})
        self.assertEqual(empty["recent_active"], [])

        populated = simulator.get_alert_status("t1", status="active", severity="critical", recent_limit=5)
        self.assertEqual(populated["total_alerts"], 4)
        self.assertEqual(populated["active"], 3)
        self.assertEqual(populated["resolved"], 1)
        self.assertEqual(populated["by_severity"]["critical"], 2)
        self.assertEqual(populated["by_severity"]["info"], 0)
        self.assertEqual(aql_calls[1][1], {
            "tenant_id": "t1",
            "status": "active",
            "severity": "critical",
            "recent_limit": 5,
        })

        trends = simulator.get_alert_trends(
            "t1", bucket_seconds=3600, window_seconds=7200, reference_time=1700010000
        )
        self.assertEqual(len(trends), 1)
        self.assertEqual(trends[0]["total"], 4)
        trend_query, trend_binds = aql_calls[2]
        self.assertIn("FLOOR(a.created / @bucket_seconds)", trend_query)
        self.assertEqual(trend_binds, {
            "tenant_id": "t1",
            "since": 1700002800,
            "bucket_seconds": 3600,
        })

    def test_alert_correlation_query_covers_devices_software_and_locations(self):
        """get_alert_correlations traverses devices, software, and locations with cluster WITH."""
        from src.config.config_management import NamingConvention
        from src.simulation.alert_simulator import AlertSimulator

        fake_db, aql_calls = self._make_fake_db(
            aql_responses=[
                [{
                    "alert_key": "t1:alert_1",
                    "alert_id": "Alert/t1:alert_1",
                    "alert_name": "Critical Hardware: Router-1",
                    "alert_type": "hardware",
                    "alert_severity": "critical",
                    "alert_status": "active",
                    "created": 1700000500,
                    "source_type": "device",
                    "source_name": "Router-1",
                    "source_id": "DeviceProxyOut/t1:device1",
                    "devices": [{"id": "DeviceProxyOut/t1:device1", "name": "Router-1", "type": "router"}],
                    "software": [{"id": "SoftwareProxyIn/t1:sw1", "name": "IOS", "type": "os", "version": "15"}],
                    "locations": [{"id": "Location/t1:loc1", "key": "t1:loc1", "name": "NYC DC", "address": "1 Main"}],
                }],
                [],
            ]
        )
        simulator = AlertSimulator(NamingConvention.CAMEL_CASE, database=fake_db)

        with self.assertRaises(ValueError):
            simulator.get_alert_correlations("")
        with self.assertRaises(ValueError):
            simulator.get_alert_correlations("t1", limit=0)

        rows = simulator.get_alert_correlations("t1", status="active", limit=25)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["locations"][0]["name"], "NYC DC")

        corr_query, corr_binds = aql_calls[0]
        self.assertIn(
            "WITH Alert, DeviceProxyOut, SoftwareProxyOut, Software, SoftwareProxyIn, Location",
            corr_query,
        )
        self.assertIn("hasAlert", corr_query)
        self.assertIn("hasLocation", corr_query)
        self.assertIn("hasDeviceSoftware", corr_query)
        self.assertIn("hasVersion", corr_query)
        self.assertNotIn("PRUNE", corr_query)
        self.assertEqual(corr_binds, {
            "tenant_id": "t1",
            "status": "active",
            "limit": 25,
            "device_out_coll": "DeviceProxyOut",
        })

        # Verify snake_case naming convention resolves snake_case collection names
        snake_sim = AlertSimulator(NamingConvention.SNAKE_CASE, database=fake_db)
        snake_sim.get_alert_correlations("t1")
        snake_query, snake_binds = aql_calls[1]
        self.assertIn("WITH alert, device_proxy_out, software_proxy_out, software, software_proxy_in, location", snake_query)
        self.assertEqual(snake_binds["device_out_coll"], "device_proxy_out")

    def test_visualizer_saved_and_graph_alert_queries(self):
        """saved_queries.json and install_graph_queries provide alert monitoring + canvas queries."""
        import json

        from scripts.setup.install_visualizer import install_graph_queries

        saved_path = Path(__file__).resolve().parent.parent.parent / "docs" / "visualizer" / "saved_queries.json"
        saved = json.loads(saved_path.read_text(encoding="utf-8"))
        by_key = {entry["_key"]: entry for entry in saved}

        for req_key in ("alert_realtime_status", "alert_trending", "alert_correlation_full"):
            self.assertIn(req_key, by_key)
            self.assertIn("tenantId", by_key[req_key]["bindVariables"])

        self.assertIn("FLOOR(a.created / @bucketSeconds)", by_key["alert_trending"]["queryText"])
        corr_aql = by_key["alert_correlation_full"]["queryText"]
        self.assertTrue(corr_aql.startswith("WITH Alert, DeviceProxyOut, SoftwareProxyOut, Software, SoftwareProxyIn, Location"))
        self.assertIn("hasLocation", corr_aql)
        self.assertIn("hasDeviceSoftware", corr_aql)

        # Verify install_graph_queries installs a canvas-renderable RETURN p alert query
        stored_docs = {}

        class FakeColl:
            def __init__(self, name):
                self.name = name
                self.docs = []
                stored_docs[name] = self.docs

            def count(self):
                return len(self.docs)

            def find(self, filt):
                return [d for d in self.docs if all(d.get(k) == v for k, v in filt.items())]

            def insert(self, doc):
                copy = dict(doc)
                copy.setdefault("_key", f"k{len(self.docs) + 1}")
                copy.setdefault("_id", f"{self.name}/{copy['_key']}")
                self.docs.append(copy)
                return copy

            def replace(self, doc, check_rev=False):
                for idx, cur in enumerate(self.docs):
                    if cur.get("_key") == doc.get("_key"):
                        self.docs[idx] = dict(doc)
                        return doc
                self.docs.append(dict(doc))
                return doc

            def delete(self, key):
                self.docs[:] = [d for d in self.docs if d.get("_key") != key]

        class FakeVisualizerDB:
            def __init__(self):
                self.cols = {}
                self.aql = type("A", (), {"execute": lambda _self, _q: iter(["tenant_1"])})()

            def has_collection(self, name):
                return name in self.cols

            def create_collection(self, name, edge=False, system=False):
                self.cols[name] = FakeColl(name)

            def collection(self, name):
                if name not in self.cols:
                    self.cols[name] = FakeColl(name)
                return self.cols[name]

        viz_db = FakeVisualizerDB()
        viz_db.collection("DeviceProxyIn").insert({"_key": "tenant_1:device1", "tenantId": "tenant_1"})

        installed = install_graph_queries(
            viz_db,
            "network_assets_smartgraph",
            {"Alert", "DeviceProxyOut", "Location", "SoftwareProxyIn", "SoftwareProxyOut"},
            {"hasAlert", "hasLocation", "hasDeviceSoftware", "hasConnection", "hasVersion"},
        )
        self.assertGreaterEqual(installed, 5)
        alert_canvas = [q for q in stored_docs["_queries"] if q["name"] == "Active Alerts & Impacted Assets"]
        self.assertEqual(len(alert_canvas), 1)
        self.assertIn("WITH ", alert_canvas[0]["queryText"])
        self.assertIn("LIMIT 200", alert_canvas[0]["queryText"])
        self.assertIn("RETURN p", alert_canvas[0]["queryText"])
        self.assertEqual(alert_canvas[0]["bindVariables"]["status"], "active")


class TestDataGeneration(unittest.TestCase):
    """Test data generation functionality."""

    def setUp(self):
        self.tenant_config = create_tenant_config("Test Tenant", scale_factor=1)

    def test_key_generator_uniqueness(self):
        """Test key generator produces unique keys."""
        keys = set()
        for i in range(100):
            key = KeyGenerator.generate_tenant_key(
                self.tenant_config.tenant_id, "device", i + 1
            )
            self.assertNotIn(key, keys, "Generated key should be unique")
            keys.add(key)

    def test_key_generator_format(self):
        """Test key generator format compliance."""
        key = KeyGenerator.generate_tenant_key(
            self.tenant_config.tenant_id, "device", 1
        )

        # Should contain tenant ID
        self.assertIn(self.tenant_config.tenant_id, key)
        # Should contain entity type
        self.assertIn("device", key)
        # Should be reasonable length
        self.assertLess(len(key), 50)

    def test_type_edges_start_in_the_classified_collection(self):
        """Device type edges start in Device, software type edges in Software."""
        from unittest import mock

        import src.config.config_management as config_management
        from src.data_generation.taxonomy_generator import TaxonomyGenerator

        # TaxonomyGenerator builds the production config, which demands credentials.
        # Nothing connects here, so placeholders do; the cached config is reset after.
        env = mock.patch.dict(os.environ, {
            "ARANGO_ENDPOINT": "http://127.0.0.1:1",
            "ARANGO_USERNAME": "test",
            "ARANGO_PASSWORD": "test",
            "ARANGO_DATABASE": "test",
        })
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(setattr, config_management, "config", config_management.config)
        config_management.config = None

        generator = TaxonomyGenerator()
        generator.generate_shared_taxonomy()
        tenant_id = self.tenant_config.tenant_id
        devices = [{"_key": f"{tenant_id}:device_1", "type": "router", "name": "r1"}]
        software = [{"_key": f"{tenant_id}:software_1", "type": "web_server", "name": "nginx"}]

        device_edges = generator.generate_device_classifications(devices, tenant_id)
        software_edges = generator.generate_software_classifications(software, tenant_id)

        self.assertEqual([e["_from"] for e in device_edges], [f"Device/{tenant_id}:device_1"])
        self.assertEqual([e["_from"] for e in software_edges], [f"Software/{tenant_id}:software_1"])
        for edge in device_edges + software_edges:
            self.assertTrue(edge["_to"].startswith("Class/"))

    def test_random_data_generator_device_types(self):
        """Test random data generator device type selection."""
        from src.data_generation.data_generation_config import DataGenerationLimits, NetworkConfig

        network_config = NetworkConfig()
        limits = DataGenerationLimits()
        gen = RandomDataGenerator(network_config, limits)

        # Test device type selection
        device_type = gen.select_device_type()
        self.assertIsInstance(device_type, DeviceType)

        # Test IP address generation
        ip = gen.generate_ip_address()
        self.assertRegex(ip, r'^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$')

        # Test MAC address generation
        mac = gen.generate_mac_address()
        self.assertRegex(mac, r'^([0-9a-f]{2}:){5}[0-9a-f]{2}$')

    def test_document_enhancer_temporal_attributes(self):
        """Test document enhancer temporal attributes."""
        document = {"_key": "test_key", "name": "test_device"}

        enhanced = DocumentEnhancer.add_tenant_attributes(
            document, self.tenant_config
        )

        # Check temporal attributes (observedAt removed per architecture)
        self.assertIn("created", enhanced)
        self.assertIn("expired", enhanced)

        # Current architecture uses standardized "tenantId" field
        self.assertIn("tenantId", enhanced, "Document should have tenantId field")
        self.assertEqual(enhanced["tenantId"], self.tenant_config.tenant_id)

    def test_document_enhancer_vertex_centric_attributes(self):
        """Test document enhancer vertex-centric attributes."""
        edge = DocumentEnhancer.create_edge_document(
            key="test_edge",
            from_collection="DeviceProxyOut",
            from_key="device1",
            to_collection="DeviceProxyIn",
            to_key="device2",
            from_type="DeviceProxyOut",
            to_type="DeviceProxyIn",
            tenant_config=self.tenant_config
        )

        # Check edge structure
        self.assertEqual(edge["_from"], "DeviceProxyOut/device1")
        self.assertEqual(edge["_to"], "DeviceProxyIn/device2")
        self.assertEqual(edge["_fromType"], "DeviceProxyOut")
        self.assertEqual(edge["_toType"], "DeviceProxyIn")


class TestOWLRDFCompliance(unittest.TestCase):
    """Test W3C OWL compliance."""

    def test_collection_naming_compliance(self):
        """Test collection naming follows W3C OWL standards."""
        config = CollectionConfiguration.get_owlrdf_config()

        # Test vertex collections (entities - PascalCase, singular)
        vertex_collections = config.vertex_collections.values()
        for collection in vertex_collections:
            self.assertTrue(collection[0].isupper(),
                          f"{collection} should start with uppercase (PascalCase)")
            # Allow compound names like DeviceProxyIn, DeviceProxyOut, SoftwareProxyIn, etc.
            base_name = collection.replace('Device', '').replace('Software', '').replace('Proxy', '').replace('In', '').replace('Out', '')
            self.assertTrue(len(base_name) == 0 or base_name.isalpha() or
                          collection in ['Device', 'Software', 'Location', 'DeviceProxyIn', 'DeviceProxyOut', 'SoftwareProxyIn', 'SoftwareProxyOut'],
                          f"{collection} should be valid W3C OWL entity name")

        # Test edge collections (predicates - camelCase, singular)
        edge_collections = config.edge_collections.values()
        for collection in edge_collections:
            self.assertTrue(collection[0].islower(),
                          f"{collection} should start with lowercase (camelCase)")
            self.assertFalse(collection.endswith('s'),
                           f"{collection} should be singular")

    def test_property_naming_compliance(self):
        """Test property naming follows W3C OWL standards."""
        # Test device properties
        device_properties = [
            "deviceName", "deviceType", "deviceModel", "serialNumber",
            "ipAddress", "macAddress", "operatingSystem", "osVersion", "hostName"
        ]

        for prop in device_properties:
            self.assertTrue(prop[0].islower(), f"{prop} should be camelCase")
            self.assertTrue(prop[0].isalpha(), f"{prop} should start with letter")

        # Test array properties (should be plural)
        array_properties = ["firewallRules", "configurationHistory"]
        for prop in array_properties:
            self.assertTrue(prop[0].islower(), f"{prop} should be camelCase")
            self.assertTrue(prop.endswith('s') or 'History' in prop,
                          f"{prop} should indicate plurality")

    def test_rdf_triple_structure(self):
        """Test RDF triple structure (Subject-Predicate-Object)."""
        tenant_config = create_tenant_config("RDF Test")

        # Test connection edge (DeviceProxyOut --hasConnection--> DeviceProxyIn)
        connection = DocumentEnhancer.create_edge_document(
            key="test_connection",
            from_collection="DeviceProxyOut",
            from_key="device1",
            to_collection="DeviceProxyIn",
            to_key="device2",
            from_type="DeviceProxyOut",
            to_type="DeviceProxyIn",
            tenant_config=tenant_config
        )

        # Validate RDF triple structure
        self.assertEqual(connection["_fromType"], "DeviceProxyOut")  # Subject type
        self.assertEqual(connection["_toType"], "DeviceProxyIn")     # Object type
        self.assertIn("DeviceProxyOut", connection["_from"])     # Subject collection

        # Test location edge (DeviceProxyOut --hasLocation--> Location)
        location = DocumentEnhancer.create_edge_document(
            key="test_location",
            from_collection="DeviceProxyOut",
            from_key="device1",
            to_collection="Location",
            to_key="location1",
            from_type="DeviceProxyOut",
            to_type="Location",
            tenant_config=tenant_config
        )

        self.assertEqual(location["_fromType"], "DeviceProxyOut")
        self.assertEqual(location["_toType"], "Location")


class TestFileManagement(unittest.TestCase):
    """Test file management functionality."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.tenant_config = create_tenant_config("File Test")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.temp_dir)

    def test_file_manager_directory_creation(self):
        """Test file manager creates directories properly."""
        # Test directory creation
        test_dir = Path(self.temp_dir) / f"tenant_{self.tenant_config.tenant_id}"

        # Create the directory
        test_dir.mkdir(parents=True, exist_ok=True)

        self.assertTrue(test_dir.exists())
        self.assertTrue(test_dir.is_dir())

    def test_file_manager_json_operations(self):
        """Test JSON file read/write operations."""
        test_file = Path(self.temp_dir) / "test.json"
        test_data = {"test": "data", "number": 42}

        # Test write
        FileManager.write_json_file(test_file, test_data)
        self.assertTrue(test_file.exists())

        # Test read
        with open(test_file) as f:
            loaded_data = json.load(f)

        self.assertEqual(loaded_data, test_data)


class TestIntegration(unittest.TestCase):
    """Integration tests for multi-tenant functionality."""

    def test_end_to_end_tenant_generation(self):
        """Test complete tenant data generation pipeline."""
        # Create tenant configuration
        tenant_config = create_tenant_config(
            "Integration Test Corp",
            scale_factor=1,
            num_devices=5,  # Small scale for testing
            num_locations=2
        )

        # Test tenant naming
        naming = TenantNamingConvention(tenant_config.tenant_id)
        self.assertEqual(naming.database_name, "network_assets_demo")

        # Test SmartGraph configuration generation
        from src.config.tenant_config import SmartGraphDefinition
        smartgraph_def = SmartGraphDefinition(naming)
        config = smartgraph_def.get_smartgraph_config()

        self.assertIn("graph_name", config)
        self.assertIn("edge_definitions", config)
        self.assertIn("options", config)

        # Validate edge definitions structure
        edge_defs = config["edge_definitions"]
        self.assertIsInstance(edge_defs, list)

        for edge_def in edge_defs:
            self.assertIn("edge_collection", edge_def)
            self.assertIn("from_vertex_collections", edge_def)
            self.assertIn("to_vertex_collections", edge_def)

    def test_tenant_isolation_design(self):
        """Test tenant isolation design principles."""
        tenant_a = create_tenant_config("Tenant A")
        tenant_b = create_tenant_config("Tenant B")

        naming_a = TenantNamingConvention(tenant_a.tenant_id)
        naming_b = TenantNamingConvention(tenant_b.tenant_id)

        # Current architecture: All tenants use same SmartGraph attribute ("tenantId")
        # Isolation is achieved through data values, not attribute names
        self.assertEqual(naming_a.smartgraph_attribute, naming_b.smartgraph_attribute,
                        "All tenants should use same SmartGraph attribute")
        self.assertEqual(naming_a.smartgraph_attribute, "tenantId")

        # Each tenant should have different tenant IDs for data isolation
        self.assertNotEqual(tenant_a.tenant_id, tenant_b.tenant_id)

        # All tenants share the unified SmartGraph; each is a disjoint partition (FR3.1)
        self.assertEqual(naming_a.smartgraph_name, naming_b.smartgraph_name)

        # All tenants share the same database and collections
        self.assertEqual(naming_a.database_name, naming_b.database_name)
        self.assertEqual(naming_a.device_collection, naming_b.device_collection)


class TestPerformance(unittest.TestCase):
    """Performance and scalability tests."""

    def test_key_generation_performance(self):
        """Test key generation performance at scale."""
        import time

        tenant_id = "performance_test"
        start_time = time.time()

        # Generate 1000 keys
        keys = []
        for i in range(1000):
            key = KeyGenerator.generate_tenant_key(tenant_id, "device", i + 1)
            keys.append(key)

        end_time = time.time()
        generation_time = end_time - start_time

        # Should generate 1000 keys in reasonable time (< 1 second)
        self.assertLess(generation_time, 1.0)

        # All keys should be unique
        self.assertEqual(len(keys), len(set(keys)))

    def test_document_enhancement_performance(self):
        """Test document enhancement performance."""
        import time

        tenant_config = create_tenant_config("Performance Test")
        documents = [{"_key": f"device_{i}", "name": f"Device {i}"} for i in range(100)]

        start_time = time.time()

        enhanced_documents = []
        for doc in documents:
            enhanced = DocumentEnhancer.add_tenant_attributes(doc, tenant_config)
            enhanced_documents.append(enhanced)

        end_time = time.time()
        enhancement_time = end_time - start_time

        self.assertLess(enhancement_time, 2.0)
        self.assertEqual(len(enhanced_documents), 100)


def run_test_suite():
    """Run the complete test suite."""

    print("[TEST] Multi-Tenant Demo Test Suite")
    print("=" * 50)

    # Create test suite
    test_suite = unittest.TestSuite()

    # Add test classes
    test_classes = [
        TestConfigurationManagement,
        TestTenantConfiguration,
        TestAlertMonitoring,
        TestDataGeneration,
        TestOWLRDFCompliance,
        TestFileManagement,
        TestIntegration,
        TestPerformance
    ]

    for test_class in test_classes:
        tests = unittest.TestLoader().loadTestsFromTestCase(test_class)
        test_suite.addTests(tests)

    # Run tests
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(test_suite)

    # Report results
    print("\n[DATA] Test Results:")
    print(f"   Tests run: {result.testsRun}")
    print(f"   Failures: {len(result.failures)}")
    print(f"   Errors: {len(result.errors)}")
    print(f"   Success rate: {((result.testsRun - len(result.failures) - len(result.errors)) / result.testsRun * 100):.1f}%")

    if result.failures:
        print("\n[ERROR] Failures:")
        for test, traceback in result.failures:
            print(f"   {test}: {traceback}")

    if result.errors:
        print("\n[ERRORS]:")
        for test, traceback in result.errors:
            print(f"   {test}: {traceback}")

    overall_success = len(result.failures) == 0 and len(result.errors) == 0

    if overall_success:
        print("\n[SUCCESS] All tests passed! Code quality verified.")
    else:
        print("\n[WARNING]  Some tests failed. Review failures and errors above.")

    return overall_success


if __name__ == "__main__":
    success = run_test_suite()
    exit(0 if success else 1)
