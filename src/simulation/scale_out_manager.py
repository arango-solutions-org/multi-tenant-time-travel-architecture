"""
Scale-Out Manager for Multi-Tenant Network Asset Management

Provides capabilities for:
1. Adding new tenants to existing database
2. Adding database servers to cluster
3. Rebalancing shards across servers
4. Demonstrating horizontal scale-out scenarios

This module enables live demonstration of multi-tenant scale-out capabilities
without disrupting existing tenant operations.
"""

import datetime
import json
import logging
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from arango import ArangoClient

# Import project modules
from src.config.centralized_credentials import CredentialsManager
from src.config.config_management import NamingConvention, get_config
from src.config.tenant_config import TenantConfig, TenantNamingConvention, create_tenant_config
from src.data_generation.asset_generator import AssetGenerator
from src.database.oasis_cluster_setup import OasisClusterManager

logger = logging.getLogger(__name__)


def remove_tenant_from_registry(registry_path: Path, tenant_id: str) -> bool:
    """
    Atomically remove ``tenant_id`` from ``tenant_registry_time_travel.json`` (FR4.4).

    Returns:
        bool: True if the tenant entry existed and was removed, False if the
        registry file does not exist or did not contain ``tenant_id``.
    """
    if not isinstance(tenant_id, str) or not tenant_id.strip():
        raise ValueError("tenant_id must be a non-empty string")
    if not registry_path.exists():
        return False

    with open(registry_path, encoding="utf-8") as f:
        registry = json.load(f)

    tenants = registry.get("tenants")
    if not isinstance(tenants, dict) or tenant_id not in tenants:
        return False

    del tenants[tenant_id]
    if isinstance(registry.get("summary"), dict):
        registry["summary"]["totalTenants"] = len(tenants)

    fd, tmp_path = tempfile.mkstemp(dir=registry_path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp_file:
            json.dump(registry, tmp_file, indent=2)
        os.replace(tmp_path, registry_path)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise

    logger.info(f"[DONE] Removed tenant '{tenant_id}' from registry {registry_path}")
    return True


@dataclass
class ScaleOutMetrics:
    """Metrics for tracking scale-out operations."""
    operation_start: datetime.datetime
    operation_end: Optional[datetime.datetime] = None
    tenants_before: int = 0
    tenants_after: int = 0
    documents_before: int = 0
    documents_after: int = 0
    servers_before: int = 0
    servers_after: int = 0
    shards_rebalanced: int = 0
    operation_type: str = ""
    success: bool = False

    def get_duration_seconds(self) -> float:
        """Get operation duration in seconds."""
        if self.operation_end:
            return (self.operation_end - self.operation_start).total_seconds()
        return 0.0

    def get_summary(self) -> Dict[str, Any]:
        """Get summary of scale-out metrics."""
        return {
            "operation_type": self.operation_type,
            "duration_seconds": self.get_duration_seconds(),
            "tenants_added": self.tenants_after - self.tenants_before,
            "documents_added": self.documents_after - self.documents_before,
            "servers_added": self.servers_after - self.servers_before,
            "shards_rebalanced": self.shards_rebalanced,
            "success": self.success,
            "start_time": self.operation_start.isoformat(),
            "end_time": self.operation_end.isoformat() if self.operation_end else None
        }


class TenantAdditionManager:
    """Manages addition of new tenants to existing database."""

    def __init__(self, naming_convention: NamingConvention = NamingConvention.CAMEL_CASE):
        self.naming_convention = naming_convention
        self.app_config = get_config("production", naming_convention)

        # Database connection
        creds = CredentialsManager.get_database_credentials()
        self.client = ArangoClient(hosts=creds.endpoint)
        self.database = None
        self.creds = creds

        # Cluster manager for SmartGraph operations
        self.cluster_manager = OasisClusterManager()

        # Track added tenants
        self.added_tenants: List[TenantConfig] = []

    def connect_to_database(self) -> bool:
        """Connect to existing database."""
        try:
            logger.info("[CONNECT] Connecting to existing database for tenant addition...")
            self.database = self.client.db(
                self.creds.database_name,
                **CredentialsManager.get_database_params()
            )

            # Test connection and get current state
            collections = self.database.collections()
            logger.info(f"[CONNECT] Connected successfully - {len(collections)} collections found")

            # Connect cluster manager
            if not self.cluster_manager.connect():
                return False

            # Set cluster manager database
            self.cluster_manager.database = self.database

            return True

        except Exception as e:
            logger.error(f"Failed to connect to database: {str(e)}")
            return False

    def get_current_tenants(self) -> List[str]:
        """Get list of current tenant IDs from database."""
        try:
            # Query for existing tenant IDs by looking at smartgraph attributes
            device_collection = self.app_config.get_collection_name("Device")
            if not device_collection or not self.database.has_collection(device_collection):
                return []

            collection = self.database.collection(device_collection)

            # Get unique tenant attributes (smartgraph partitioning keys)
            aql = f"""
            FOR doc IN {device_collection}
                COLLECT tenant_attr = doc.{self._get_tenant_attribute_field()}
                RETURN tenant_attr
            """

            cursor = self.database.aql.execute(aql)
            tenant_attrs = list(cursor)

            # Extract tenant IDs from tenant attributes
            tenant_ids = []
            for attr in tenant_attrs:
                if attr and isinstance(attr, str):
                    # Extract tenant ID from attribute like "tenant_abc123_attr"
                    if attr.startswith("tenant_") and attr.endswith("_attr"):
                        tenant_id = attr[7:-5]  # Remove "tenant_" and "_attr"
                        tenant_ids.append(tenant_id)

            return tenant_ids

        except Exception as e:
            logger.warning(f"Could not determine current tenants: {str(e)}")
            return []

    def _get_tenant_attribute_field(self) -> str:
        """Get the standardized tenant attribute field name."""
        # Now using a consistent tenantId field across all documents
        return "tenantId"

    def create_new_tenant(self, tenant_name: str, scale_factor: int = 1,
                         description: str = "") -> TenantConfig:
        """Create a new tenant configuration."""
        return create_tenant_config(
            tenant_name=tenant_name,
            scale_factor=scale_factor,
            description=description or f"Scale-out tenant: {tenant_name}"
        )

    def generate_tenant_data(self, tenant_config: TenantConfig) -> bool:
        """Generate data for a new tenant."""
        try:
            logger.info(f"\n[GENERATE] Generating data for new tenant: {tenant_config.tenant_name}")
            logger.info(f"   Tenant ID: {tenant_config.tenant_id}")
            logger.info(f"   Scale factor: {tenant_config.scale_factor}")

            # Create generator for this tenant
            generator = AssetGenerator(
                tenant_config,
                environment="production",
                naming_convention=self.naming_convention
            )

            # Generate all data
            result = generator.generate_all_data()

            if result:
                data_counts = result.get("data_counts", {})
                total_docs = sum(data_counts.values())
                logger.info(f"   [DONE] Generated {total_docs} documents")
                logger.info(f"   Data directory: {result.get('data_directory', 'Unknown')}")
                return True
            else:
                logger.error("Failed to generate data")
                return False

        except Exception as e:
            logger.error(f"Failed to generate tenant data: {str(e)}")
            return False

    def deploy_tenant_to_database(self, tenant_config: TenantConfig) -> bool:
        """Deploy a new tenant's data to the existing database."""
        try:
            logger.info(f"\n[DEPLOY] Deploying tenant to database: {tenant_config.tenant_name}")

            # Load tenant data files
            tenant_data_path = self.app_config.paths.get_tenant_data_path(tenant_config.tenant_id)
            if not tenant_data_path.exists():
                logger.error(f"Tenant data directory not found: {tenant_data_path}")
                return False

            # Get file mappings for collections
            file_mappings = self._get_file_mappings()

            total_loaded = 0

            # Load each collection's data
            for filename, collection_name in file_mappings.items():
                file_path = tenant_data_path / filename
                if file_path.exists():
                    with open(file_path) as f:
                        data = json.load(f)

                    if data:
                        collection = self.database.collection(collection_name)
                        result = collection.insert_many(data, overwrite=False)  # Don't overwrite existing

                        doc_count = len(data)
                        total_loaded += doc_count
                        logger.info(f"   [DONE] {collection_name}: {doc_count} documents")
                    else:
                        logger.info(f"   [INFO] {collection_name}: empty file")
                else:
                    logger.warning(f"   {filename}: file not found")

            logger.info(f"   [TOTAL] Loaded {total_loaded} documents for tenant {tenant_config.tenant_id}")

            # Tenants are partitions of the unified SmartGraph (FR3.1): no
            # per-tenant graph is created, only the shared one is checked
            if self.cluster_manager.verify_tenant_smartgraph_partition(tenant_config):
                logger.info("   [GRAPH] Tenant partitioned in unified SmartGraph")
            else:
                logger.warning("Unified SmartGraph check failed for tenant")

            return True

        except Exception as e:
            logger.error(f"Failed to deploy tenant to database: {str(e)}")
            return False

    def _get_file_mappings(self) -> Dict[str, str]:
        """Get mapping of data files to collection names."""
        return {
            "Device.json": self.app_config.get_collection_name("Device"),
            "DeviceProxyIn.json": self.app_config.get_collection_name("DeviceProxyIn"),
            "DeviceProxyOut.json": self.app_config.get_collection_name("DeviceProxyOut"),
            "Software.json": self.app_config.get_collection_name("Software"),
            "SoftwareProxyIn.json": self.app_config.get_collection_name("SoftwareProxyIn"),
            "SoftwareProxyOut.json": self.app_config.get_collection_name("SoftwareProxyOut"),
            "Location.json": self.app_config.get_collection_name("Location"),
            "hasConnection.json": self.app_config.get_collection_name("hasConnection"),
            "hasLocation.json": self.app_config.get_collection_name("hasLocation"),
            "hasDeviceSoftware.json": self.app_config.get_collection_name("hasDeviceSoftware"),
            "hasVersion.json": self.app_config.get_collection_name("hasVersion")
        }

    def add_tenant(self, tenant_name: str, scale_factor: int = 1,
                   description: str = "") -> Tuple[bool, TenantConfig]:
        """Add a complete new tenant to the existing database."""
        try:
            logger.info(f"\n{'='*60}")
            logger.info(f"ADDING NEW TENANT: {tenant_name}")
            logger.info(f"{'='*60}")

            # Create tenant configuration
            tenant_config = self.create_new_tenant(tenant_name, scale_factor, description)

            # Generate tenant data
            if not self.generate_tenant_data(tenant_config):
                return False, tenant_config

            # Deploy to database
            if not self.deploy_tenant_to_database(tenant_config):
                return False, tenant_config

            # Track added tenant
            self.added_tenants.append(tenant_config)

            logger.info(f"\n[SUCCESS] Tenant '{tenant_name}' added successfully!")
            logger.info(f"   Tenant ID: {tenant_config.tenant_id}")
            logger.info(f"   Scale factor: {tenant_config.scale_factor}")
            logger.info(f"   SmartGraph: {TenantNamingConvention(tenant_config.tenant_id).smartgraph_name} (partition tenantId={tenant_config.tenant_id})")

            return True, tenant_config

        except Exception as e:
            logger.error(f"Failed to add tenant: {str(e)}")
            return False, tenant_config

    def delete_tenant(
        self,
        tenant_id: str,
        remove_local_files: bool = True,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """
        Remove a single tenant's partition data, registry entry, and local files (FR3.3, FR4.4).

        Leaves all other tenants and shared satellite taxonomy collections intact.
        """
        if not isinstance(tenant_id, str) or not tenant_id.strip():
            raise ValueError("tenant_id must be a non-empty string")

        # Guard against path traversal before resolving tenant_<id> under data_directory
        data_dir = self.app_config.paths.data_directory.resolve()
        tenant_dir = self.app_config.paths.get_tenant_data_path(tenant_id).resolve()
        if tenant_dir.parent != data_dir:
            raise ValueError(
                f"Invalid tenant_id '{tenant_id}': resolved path escapes data directory"
            )

        db_result = self.cluster_manager.delete_tenant_data(
            tenant_id,
            naming_convention=self.naming_convention,
            dry_run=dry_run,
        )

        registry_path = self.app_config.paths.data_directory / "tenant_registry_time_travel.json"
        registry_updated = False
        local_files_removed = False

        if not dry_run:
            registry_updated = remove_tenant_from_registry(registry_path, tenant_id)
            if remove_local_files and tenant_dir.exists():
                shutil.rmtree(tenant_dir)
                local_files_removed = True
                logger.info(f"[DONE] Removed local tenant data directory: {tenant_dir}")
            self.added_tenants = [t for t in self.added_tenants if t.tenant_id != tenant_id]

        return {
            "tenant_id": tenant_id,
            "dry_run": dry_run,
            "database": db_result,
            "registry_updated": registry_updated,
            "local_files_removed": local_files_removed,
        }

    def add_multiple_tenants(self, tenant_specs: List[Dict[str, Any]]) -> List[Tuple[bool, TenantConfig]]:
        """Add multiple tenants in sequence."""
        results = []

        logger.info(f"\n{'='*60}")
        logger.info(f"ADDING MULTIPLE TENANTS: {len(tenant_specs)} tenants")
        logger.info(f"{'='*60}")

        for i, spec in enumerate(tenant_specs, 1):
            logger.info(f"\n[TENANT {i}/{len(tenant_specs)}]")

            success, tenant_config = self.add_tenant(
                tenant_name=spec.get("name", f"Tenant {i}"),
                scale_factor=spec.get("scale_factor", 1),
                description=spec.get("description", "")
            )

            results.append((success, tenant_config))

            if success:
                logger.info(f"[PROGRESS] {i}/{len(tenant_specs)} tenants added successfully")
            else:
                logger.error(f"Failed to add tenant {i}/{len(tenant_specs)}")

        successful = sum(1 for success, _ in results if success)
        logger.info(f"\n[SUMMARY] Added {successful}/{len(tenant_specs)} tenants successfully")

        return results

    def get_tenant_addition_summary(self) -> Dict[str, Any]:
        """Get summary of tenant addition operations."""
        return {
            "tenants_added": len(self.added_tenants),
            "tenant_details": [
                {
                    "tenant_id": config.tenant_id,
                    "tenant_name": config.tenant_name,
                    "scale_factor": config.scale_factor,
                    "created_at": config.created_at.isoformat(),
                    "description": config.description
                }
                for config in self.added_tenants
            ],
            "naming_convention": self.naming_convention.value,
            "database": self.creds.database_name
        }


class DatabaseServerManager:
    """Manages database server addition and cluster scaling."""

    def __init__(self):
        creds = CredentialsManager.get_database_credentials()
        self.client = ArangoClient(hosts=creds.endpoint)
        self.database = None
        self.creds = creds

    def connect_to_cluster(self) -> bool:
        """Connect to ArangoDB cluster."""
        try:
            logger.info("[CONNECT] Connecting to ArangoDB cluster for server management...")

            # Connect to system database for cluster operations
            self.sys_db = self.client.db('_system', **CredentialsManager.get_database_params())

            # Connect to target database
            self.database = self.client.db(
                self.creds.database_name,
                **CredentialsManager.get_database_params()
            )

            logger.info("[CONNECT] Connected to cluster successfully")
            return True

        except Exception as e:
            logger.error(f"Failed to connect to cluster: {str(e)}")
            return False

    def get_cluster_info(self) -> Dict[str, Any]:
        """Get current cluster information."""
        try:
            # Note: In ArangoDB Oasis, detailed cluster management is typically
            # handled through the Oasis web interface. This provides basic info.

            cluster_info = {
                "timestamp": datetime.datetime.now().isoformat(),
                "database": self.creds.database_name,
                "collections": {},
                "total_documents": 0,
                "server_info": {}
            }

            # Get collection information
            collections = self.database.collections()
            for collection in collections:
                if not collection['name'].startswith('_'):  # Skip system collections
                    coll = self.database.collection(collection['name'])
                    count = coll.count()
                    cluster_info["collections"][collection['name']] = {
                        "document_count": count,
                        "type": collection['type']
                    }
                    cluster_info["total_documents"] += count

            # Get basic server information
            version_info = self.sys_db.version()
            cluster_info["server_info"] = {
                "version": version_info if isinstance(version_info, str) else version_info.get('version', 'Unknown'),
                "license": version_info.get('license', 'Unknown') if isinstance(version_info, dict) else 'Unknown'
            }

            return cluster_info

        except Exception as e:
            logger.error(f"Failed to get cluster info: {str(e)}")
            return {"error": str(e)}

    def get_scaling_recommendations(self, target_server_count: int = 2) -> Dict[str, Any]:
        """
        Get recommendations for manual server addition.
        
        Note: In ArangoDB Oasis, server addition is performed through
        the web interface. This provides analysis to support manual operations.
        """
        logger.info(f"\n[ANALYZE] Analyzing cluster for manual addition of {target_server_count} database server(s)")
        logger.info("[INFO] Server addition is performed manually via ArangoDB Oasis web interface")

        # Get current cluster state
        cluster_info = self.get_cluster_info()

        recommendations_result = {
            "operation": "server_addition_analysis",
            "target_servers": target_server_count,
            "timestamp": datetime.datetime.now().isoformat(),
            "current_state": cluster_info,
            "manual_steps": [
                "1. Access ArangoDB Oasis web interface",
                "2. Navigate to cluster scaling options",
                "3. Add desired number of servers",
                "4. Monitor automatic shard redistribution",
                "5. Verify cluster health and performance"
            ],
            "expected_benefits": [
                "Increased storage capacity",
                "Improved query performance through parallelization",
                "Better fault tolerance with more replicas",
                "Enhanced horizontal scaling capability"
            ],
            "pre_addition_metrics": {
                "collections": len(cluster_info.get('collections', {})),
                "total_documents": cluster_info.get('total_documents', 0),
                "current_server_info": cluster_info.get('server_info', {})
            }
        }

        logger.info("[ANALYSIS] Server addition analysis completed")
        logger.info(f"   Target servers to add: {target_server_count}")
        logger.info(f"   Current collections: {len(cluster_info.get('collections', {}))}")
        logger.info(f"   Total documents: {cluster_info.get('total_documents', 0):,}")
        logger.info("   Ready for manual server addition via Oasis interface")

        return recommendations_result


class ShardRebalancingManager:
    """Manages shard rebalancing across database servers."""

    def __init__(self):
        creds = CredentialsManager.get_database_credentials()
        self.client = ArangoClient(hosts=creds.endpoint)
        self.database = None
        self.creds = creds

    def connect_to_cluster(self) -> bool:
        """Connect to ArangoDB cluster."""
        try:
            self.database = self.client.db(
                self.creds.database_name,
                **CredentialsManager.get_database_params()
            )
            return True
        except Exception as e:
            logger.error(f"Failed to connect: {str(e)}")
            return False

    def get_shard_distribution(self) -> Dict[str, Any]:
        """Get current shard distribution information."""
        try:
            logger.info("[ANALYZE] Analyzing current shard distribution...")

            collections = self.database.collections()
            shard_info = {
                "timestamp": datetime.datetime.now().isoformat(),
                "database": self.creds.database_name,
                "collections": {},
                "total_shards": 0
            }

            for collection in collections:
                if not collection['name'].startswith('_'):  # Skip system collections
                    coll = self.database.collection(collection['name'])

                    # Get collection properties (includes shard information in cluster)
                    properties = coll.properties()

                    shard_info["collections"][collection['name']] = {
                        "type": collection['type'],
                        "document_count": coll.count(),
                        "shard_count": properties.get('numberOfShards', 1),
                        "replication_factor": properties.get('replicationFactor', 1)
                    }

                    shard_info["total_shards"] += properties.get('numberOfShards', 1)

            logger.info(f"   [DONE] Analyzed {len(shard_info['collections'])} collections")
            logger.info(f"   Total shards: {shard_info['total_shards']}")

            return shard_info

        except Exception as e:
            logger.error(f"Failed to get shard distribution: {str(e)}")
            return {"error": str(e)}

    def simulate_shard_rebalancing(self) -> Dict[str, Any]:
        """
        Simulate shard rebalancing across servers.
        
        Note: In ArangoDB Oasis, shard rebalancing is typically automatic
        or managed through the web interface.
        """
        logger.info("\n[SIMULATE] Simulating shard rebalancing operation")

        # Get current shard distribution
        shard_info = self.get_shard_distribution()

        if "error" in shard_info:
            return shard_info

        # Simulate rebalancing process
        rebalancing_result = {
            "operation": "shard_rebalancing_simulation",
            "timestamp": datetime.datetime.now().isoformat(),
            "current_distribution": shard_info,
            "rebalancing_actions": [
                "Analyze current shard distribution across servers",
                "Identify uneven shard distribution patterns",
                "Calculate optimal shard placement strategy",
                "Move shards to achieve balanced distribution",
                "Update cluster routing information",
                "Verify data consistency after rebalancing"
            ],
            "expected_improvements": [
                "Even distribution of data across all servers",
                "Balanced query load across cluster nodes",
                "Improved overall cluster performance",
                "Better resource utilization"
            ],
            "collections_affected": list(shard_info.get("collections", {}).keys()),
            "total_shards": shard_info.get("total_shards", 0),
            "estimated_duration": "5-15 minutes depending on data size"
        }

        logger.info("[SIMULATION] Shard rebalancing simulation completed")
        logger.info(f"   Collections to rebalance: {len(rebalancing_result['collections_affected'])}")
        logger.info(f"   Total shards: {rebalancing_result['total_shards']}")

        return rebalancing_result

    def analyze_shard_distribution(self) -> Dict[str, Any]:
        """Analyze and return detailed shard distribution information."""
        try:
            logger.info("\n[ANALYSIS] Analyzing shard distribution and balance...")

            # Get base shard information
            shard_info = self.get_shard_distribution()

            if "error" in shard_info:
                return shard_info

            # Add analysis metrics
            analysis = {
                "timestamp": datetime.datetime.now().isoformat(),
                "database": self.creds.database_name,
                "shard_distribution": shard_info,
                "balance_metrics": {
                    "total_collections": len(shard_info.get("collections", {})),
                    "total_shards": shard_info.get("total_shards", 0),
                    "average_shards_per_collection": 0,
                    "shard_distribution_summary": {}
                },
                "recommendations": []
            }

            collections = shard_info.get("collections", {})
            if collections:
                total_shards = sum(coll.get("shard_count", 1) for coll in collections.values())
                analysis["balance_metrics"]["average_shards_per_collection"] = total_shards / len(collections)

                # Analyze distribution
                shard_counts = {}
                for coll_name, coll_info in collections.items():
                    shard_count = coll_info.get("shard_count", 1)
                    if shard_count not in shard_counts:
                        shard_counts[shard_count] = 0
                    shard_counts[shard_count] += 1

                analysis["balance_metrics"]["shard_distribution_summary"] = shard_counts

                # Generate recommendations
                if total_shards > 20:
                    analysis["recommendations"].append("Consider shard rebalancing for large cluster")
                if len(shard_counts) > 3:
                    analysis["recommendations"].append("Uneven shard distribution detected")
                else:
                    analysis["recommendations"].append("Shard distribution appears balanced")

            logger.info(f"   [ANALYSIS] Complete - {analysis['balance_metrics']['total_collections']} collections analyzed")
            logger.info(f"   [SHARDS] Total: {analysis['balance_metrics']['total_shards']}")

            for rec in analysis["recommendations"]:
                logger.info(f"   [RECOMMENDATION] {rec}")

            return analysis

        except Exception as e:
            logger.error(f"Failed to analyze shard distribution: {str(e)}")
            return {"error": str(e)}


def main():
    """Main function for testing scale-out capabilities."""
    import argparse

    logging.basicConfig(level=logging.INFO, format="%(message)s")

    parser = argparse.ArgumentParser(description="Multi-tenant scale-out management")
    parser.add_argument("--operation", choices=["add-tenant", "add-tenants", "server-info", "shard-info"],
                       default="add-tenant", help="Scale-out operation to perform")
    parser.add_argument("--tenant-name", default="Scale-Out Demo Corp",
                       help="Name for new tenant")
    parser.add_argument("--scale-factor", type=int, default=1,
                       help="Scale factor for tenant data generation")
    parser.add_argument("--naming", choices=["camelCase", "snake_case"], default="camelCase",
                       help="Naming convention")

    args = parser.parse_args()

    # Convert naming argument to enum
    naming_convention = NamingConvention.CAMEL_CASE if args.naming == "camelCase" else NamingConvention.SNAKE_CASE

    if args.operation == "add-tenant":
        # Add single tenant
        manager = TenantAdditionManager(naming_convention)

        if not manager.connect_to_database():
            sys.exit(1)

        success, tenant_config = manager.add_tenant(
            args.tenant_name,
            args.scale_factor
        )

        if success:
            logger.info("\n[SUCCESS] Tenant addition completed successfully!")
            summary = manager.get_tenant_addition_summary()
            logger.info(f"Summary: {json.dumps(summary, indent=2)}")
        else:
            logger.error("\n[ERROR] Tenant addition failed!")
            sys.exit(1)

    elif args.operation == "add-tenants":
        # Add multiple tenants
        tenant_specs = [
            {"name": "Retail Chain Corp", "scale_factor": 2, "description": "Large retail chain"},
            {"name": "Manufacturing Inc", "scale_factor": 1, "description": "Manufacturing company"},
            {"name": "Tech Startup", "scale_factor": 1, "description": "Technology startup"}
        ]

        manager = TenantAdditionManager(naming_convention)

        if not manager.connect_to_database():
            sys.exit(1)

        results = manager.add_multiple_tenants(tenant_specs)
        successful = sum(1 for success, _ in results if success)

        logger.info(f"\n[FINAL] Added {successful}/{len(tenant_specs)} tenants successfully")

    elif args.operation == "server-info":
        # Get server information
        server_manager = DatabaseServerManager()

        if not server_manager.connect_to_cluster():
            sys.exit(1)

        cluster_info = server_manager.get_cluster_info()
        logger.info("\nCluster Information:")
        logger.info(json.dumps(cluster_info, indent=2))

        # Get scaling recommendations
        recommendations = server_manager.get_scaling_recommendations(2)
        logger.info("\nServer Addition Recommendations:")
        logger.info(json.dumps(recommendations, indent=2))

    elif args.operation == "shard-info":
        # Get shard information and simulate rebalancing
        shard_manager = ShardRebalancingManager()

        if not shard_manager.connect_to_cluster():
            sys.exit(1)

        shard_info = shard_manager.get_shard_distribution()
        logger.info("\nShard Distribution:")
        logger.info(json.dumps(shard_info, indent=2))

        # Simulate rebalancing
        rebalancing = shard_manager.simulate_shard_rebalancing()
        logger.info("\nShard Rebalancing Simulation:")
        logger.info(json.dumps(rebalancing, indent=2))


if __name__ == "__main__":
    main()
