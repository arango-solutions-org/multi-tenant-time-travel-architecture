"""
Multi-Tenant Temporal Graph Generator

Implements consistent time travel pattern across ALL collections:
- Device: DeviceProxyIn <-> Device <-> DeviceProxyOut (existing)
- Software: SoftwareProxyIn <-> Software <-> SoftwareProxyOut (NEW)
- Generic 'version' collection for all time travel relationships
- W3C OWL naming conventions
- Multi-tenant disjoint SmartGraphs
"""

import datetime
import json
import logging
import random
import uuid
from typing import Any, Dict, List, Tuple

# Import centralized configuration
from src.config.config_management import NamingConvention, get_config, initialize_logging
from src.config.tenant_config import TenantConfig, TenantNamingConvention, create_tenant_config
from src.data_generation.alert_generator import AlertGenerator
from src.data_generation.data_generation_utils import (
    DeviceConfigurationManager,
    DocumentEnhancer,
    FileManager,
    KeyGenerator,
    LocationDataProvider,
    RandomDataGenerator,
    SmartGraphConfigGenerator,
)
from src.data_generation.taxonomy_generator import TaxonomyGenerator

logger = logging.getLogger(__name__)


class AssetGenerator:
    """Multi-tenant generator with consistent time travel patterns."""

    def __init__(self, tenant_config: TenantConfig, environment: str = "production",
                 naming_convention: NamingConvention = NamingConvention.CAMEL_CASE,
                 taxonomy_generator: TaxonomyGenerator = None):
        self.tenant_config = tenant_config
        self.naming_convention = naming_convention
        self.app_config = get_config(environment, naming_convention)
        self.naming = TenantNamingConvention(tenant_config.tenant_id)

        from src.data_generation.data_generation_config import DataGenerationLimits, NetworkConfig
        self.network_config = NetworkConfig()
        self.limits = DataGenerationLimits()
        self.random_gen = RandomDataGenerator(self.network_config, self.limits)
        self.config_manager = DeviceConfigurationManager(self.random_gen)
        self.location_provider = LocationDataProvider()

        initialize_logging()

        self.taxonomy_generator = taxonomy_generator or TaxonomyGenerator(naming_convention)
        self.logger = logging.getLogger(__name__)

    # === LOCATION COLLECTION (unchanged) ===
    def generate_locations(self) -> List[Dict[str, Any]]:
        """Generate W3C OWL compliant location data."""
        self.logger.info(f"Generating {self.tenant_config.num_locations} locations for tenant {self.tenant_config.tenant_name}")

        locations = []

        for i in range(self.tenant_config.num_locations):
            loc_data = self.location_provider.get_location_data(i)

            location = {
                "_key": KeyGenerator.generate_tenant_key(
                    self.tenant_config.tenant_id, "location", i + 1
                ),
                "name": f"{self.tenant_config.tenant_name} - {loc_data['name']}",
                "streetAddress": loc_data["address"],
                "geoLocation": {
                    "type": "Point",
                    "coordinates": [loc_data["lon"], loc_data["lat"]]
                }
            }

            location = DocumentEnhancer.add_tenant_attributes(location, self.tenant_config)
            locations.append(location)

        self.logger.info(f"Generated {len(locations)} location entities")
        return locations

    # === DEVICE TIME TRAVEL (existing pattern) ===
    def generate_device_proxies(self) -> Tuple[List[Dict], List[Dict]]:
        """Generate DeviceProxyIn and DeviceProxyOut collections."""
        self.logger.info(f"Generating {self.tenant_config.num_devices} device proxies for tenant {self.tenant_config.tenant_name}")

        device_proxy_ins = []
        device_proxy_outs = []

        for i in range(self.tenant_config.num_devices):
            device_type = self.random_gen.select_device_type()
            model = self.random_gen.generate_model_name(device_type)
            proxy_key = KeyGenerator.generate_tenant_key(
                self.tenant_config.tenant_id, "device", i + 1
            )

            # DeviceProxyIn - no temporal attributes, only tenant key
            device_proxy_in = {
                "_key": proxy_key,
                "name": f"{self.tenant_config.tenant_name} {device_type.value} {model} proxy in",
                "type": device_type.value
            }
            device_proxy_in = DocumentEnhancer.add_tenant_attributes(device_proxy_in, self.tenant_config, is_proxy=True)
            device_proxy_ins.append(device_proxy_in)

            # DeviceProxyOut - no temporal attributes, only tenant key
            device_proxy_out = {
                "_key": proxy_key,
                "name": f"{self.tenant_config.tenant_name} {device_type.value} {model} proxy out",
                "type": device_type.value
            }
            device_proxy_out = DocumentEnhancer.add_tenant_attributes(device_proxy_out, self.tenant_config, is_proxy=True)
            device_proxy_outs.append(device_proxy_out)

        self.logger.info(f"Generated {len(device_proxy_ins)} DeviceProxyIn and {len(device_proxy_outs)} DeviceProxyOut entities")
        return device_proxy_ins, device_proxy_outs

    def generate_device_configurations(self, device_proxy_ins: List[Dict]) -> Tuple[List[Dict], List[Dict]]:
        """Generate versioned Device configurations."""
        self.logger.info(f"Generating device configurations with {self.tenant_config.num_config_changes} historical versions")

        devices = []
        versions = []

        for i, device_proxy_in in enumerate(device_proxy_ins):
            device_type_str = device_proxy_in["type"]
            from src.data_generation.data_generation_config import DeviceType
            device_type = DeviceType(device_type_str)

            os_version = self.random_gen.select_os_version(device_type)
            model = self.random_gen.generate_model_name(device_type)
            proxy_key = device_proxy_in["_key"]

            # Generate current configuration
            current_device_key = KeyGenerator.generate_tenant_key(
                self.tenant_config.tenant_id, "device", i + 1, 0
            )
            current_created = datetime.datetime.now()

            current_config = {
                "_key": current_device_key,
                "name": f"{self.tenant_config.tenant_name} {device_type.value} {model}",
                "type": device_type.value,
                "model": model,
                "serialNumber": str(uuid.uuid4()),
                "ipAddress": self.random_gen.generate_ip_address(),
                "macAddress": self.random_gen.generate_mac_address(),
                "operatingSystem": os_version.split(" ")[0],
                "osVersion": os_version,
                "hostName": self.random_gen.generate_hostname(self.tenant_config.tenant_id, i + 1),
                "firewallRules": self.network_config.DEFAULT_FIREWALL_RULES.copy()
            }
            current_config = DocumentEnhancer.add_tenant_attributes(
                current_config, self.tenant_config, current_created
            )
            devices.append(current_config)

            # Create version edges for current configuration
            current_versions = self._create_version_edges(
                "device", proxy_key, current_device_key, current_created
            )
            versions.extend(current_versions)

            # Generate historical configurations
            historical_devices, historical_versions = self._generate_historical_device_configurations(
                current_config, proxy_key, i + 1
            )
            devices.extend(historical_devices)
            versions.extend(historical_versions)

        self.logger.info(f"Generated {len(devices)} device configurations and {len(versions)} device version edges")
        return devices, versions

    def _create_version_edges(self, entity_type: str, proxy_key: str, entity_key: str,
                            timestamp: datetime.datetime) -> List[Dict[str, Any]]:
        """Create version edges for any entity type (Device or Software) time travel."""
        if entity_type == "device":
            proxy_in_collection = self.app_config.get_collection_name("device_ins")
            proxy_out_collection = self.app_config.get_collection_name("device_outs")
            entity_collection = self.app_config.get_collection_name("devices")
            proxy_in_type = "DeviceProxyIn"
            proxy_out_type = "DeviceProxyOut"
            entity_type_name = "Device"
        elif entity_type == "software":
            proxy_in_collection = self.app_config.get_collection_name("software_ins")
            proxy_out_collection = self.app_config.get_collection_name("software_outs")
            entity_collection = self.app_config.get_collection_name("software")
            proxy_in_type = "SoftwareProxyIn"
            proxy_out_type = "SoftwareProxyOut"
            entity_type_name = "Software"
        else:
            raise ValueError(f"Unsupported entity type: {entity_type}")

        version_in = DocumentEnhancer.create_edge_document(
            key=KeyGenerator.generate_version_key(f"{entity_type}-in", entity_key),
            from_collection=proxy_in_collection,
            from_key=proxy_key,
            to_collection=entity_collection,
            to_key=entity_key,
            from_type=proxy_in_type,
            to_type=entity_type_name,
            tenant_config=self.tenant_config,
            timestamp=timestamp
        )

        version_out = DocumentEnhancer.create_edge_document(
            key=KeyGenerator.generate_version_key(f"{entity_type}-out", entity_key),
            from_collection=entity_collection,
            from_key=entity_key,
            to_collection=proxy_out_collection,
            to_key=proxy_key,
            from_type=entity_type_name,
            to_type=proxy_out_type,
            tenant_config=self.tenant_config,
            timestamp=timestamp
        )

        return [version_in, version_out]

    def _generate_historical_device_configurations(self, current_config: Dict[str, Any],
                                                 proxy_key: str, device_index: int) -> Tuple[List[Dict], List[Dict]]:
        """Generate historical device configurations with proper temporal attributes."""
        historical_devices = []
        historical_versions = []

        for change_no in range(self.tenant_config.num_config_changes):
            previous_config = self.config_manager.apply_device_configuration_change(current_config)
            key = KeyGenerator.generate_tenant_key(
                self.tenant_config.tenant_id, "device", device_index, change_no + 1
            )
            previous_config["_key"] = key

            # Ensure proper W3C OWL property naming
            if "hostname" in previous_config:
                previous_config["hostName"] = previous_config.pop("hostname")
            elif "_key" in previous_config:
                tenant_id = previous_config["_key"].split("_")[0]
                previous_config["hostName"] = self.random_gen.generate_random_hostname(tenant_id)

            # Set temporal timestamps
            created = datetime.datetime.now() - datetime.timedelta(
                days=random.randint(change_no*5+1, (change_no+1)*5)
            )
            expired = previous_config["created"]  # Historical records expire when replaced

            previous_config = DocumentEnhancer.add_tenant_attributes(
                previous_config, self.tenant_config, created, expired
            )
            historical_devices.append(previous_config)

            # Create version edges for historical configuration
            historical_version_edges = self._create_version_edges("device", proxy_key, key, created)
            for edge in historical_version_edges:
                edge["expired"] = expired
            historical_versions.extend(historical_version_edges)

            current_config = previous_config

        return historical_devices, historical_versions

    # === SOFTWARE TIME TRAVEL ===
    def generate_software_proxies(self) -> Tuple[List[Dict], List[Dict]]:
        """Generate SoftwareProxyIn and SoftwareProxyOut collections (no temporal attributes)."""
        self.logger.info(f"Generating {self.tenant_config.num_software} software proxies for tenant {self.tenant_config.tenant_name}")

        software_proxy_ins = []
        software_proxy_outs = []

        for i in range(self.tenant_config.num_software):
            software_type = self.random_gen.select_software_type()
            software_version = self.random_gen.select_software_version(software_type)
            proxy_key = KeyGenerator.generate_tenant_key(
                self.tenant_config.tenant_id, "software", i + 1
            )

            # SoftwareProxyIn - no temporal attributes, only tenant key
            software_proxy_in = {
                "_key": proxy_key,
                "name": f"{self.tenant_config.tenant_name} {software_version.split(' ')[0]}",
                "type": software_type.value,
                "version": software_version
            }
            software_proxy_in = DocumentEnhancer.add_tenant_attributes(
                software_proxy_in, self.tenant_config, is_proxy=True
            )
            software_proxy_ins.append(software_proxy_in)

            # SoftwareProxyOut - no temporal attributes, only tenant key
            software_proxy_out = {
                "_key": proxy_key,
                "name": f"{self.tenant_config.tenant_name} {software_version.split(' ')[0]}",
                "type": software_type.value,
                "version": software_version
            }
            software_proxy_out = DocumentEnhancer.add_tenant_attributes(
                software_proxy_out, self.tenant_config, is_proxy=True
            )
            software_proxy_outs.append(software_proxy_out)

        self.logger.info(f"Generated {len(software_proxy_ins)} SoftwareProxyIn and {len(software_proxy_outs)} SoftwareProxyOut entities")
        return software_proxy_ins, software_proxy_outs

    def generate_software_configurations(self, software_proxy_ins: List[Dict]) -> Tuple[List[Dict], List[Dict]]:
        """Generate versioned Software configurations (NO configurationHistory array)."""
        self.logger.info(f"Generating software configurations with {self.tenant_config.num_config_changes} historical versions")

        software = []
        versions = []

        for i, software_proxy_in in enumerate(software_proxy_ins):
            software_type_str = software_proxy_in["type"]
            from src.data_generation.data_generation_config import SoftwareType
            software_type = SoftwareType(software_type_str)

            software_version = software_proxy_in["version"]
            proxy_key = software_proxy_in["_key"]

            # Generate current configuration (FLATTENED - no configurationHistory array)
            current_software_key = KeyGenerator.generate_tenant_key(
                self.tenant_config.tenant_id, "software", i + 1, 0
            )
            current_created = datetime.datetime.now()

            current_config = {
                "_key": current_software_key,
                "name": software_proxy_in["name"],
                "type": software_type.value,
                "version": software_version,
                # Flattened configuration - no configurationHistory array
                "portNumber": self.random_gen.generate_software_port(),
                "isEnabled": True
            }
            current_config = DocumentEnhancer.add_tenant_attributes(
                current_config, self.tenant_config, current_created
            )
            software.append(current_config)

            # Create version edges for current configuration
            current_versions = self._create_version_edges(
                "software", proxy_key, current_software_key, current_created
            )
            versions.extend(current_versions)

            # Generate historical configurations (flattened, no array)
            historical_software, historical_versions = self._generate_historical_software_configurations(
                current_config, proxy_key, i + 1
            )
            software.extend(historical_software)
            versions.extend(historical_versions)

        self.logger.info(f"Generated {len(software)} software configurations and {len(versions)} software version edges")
        return software, versions


    def _generate_historical_software_configurations(self, current_config: Dict[str, Any],
                                                   proxy_key: str, software_index: int) -> Tuple[List[Dict], List[Dict]]:
        """Generate historical software configurations with proper temporal attributes."""
        historical_software = []
        historical_versions = []

        for change_no in range(self.tenant_config.num_config_changes):
            previous_config = self.config_manager.apply_software_configuration_change(current_config)
            key = KeyGenerator.generate_tenant_key(
                self.tenant_config.tenant_id, "software", software_index, change_no + 1
            )
            previous_config["_key"] = key

            # Ensure W3C OWL property naming
            if "port" in previous_config:
                previous_config["portNumber"] = previous_config.pop("port")
            if "enabled" in previous_config:
                previous_config["isEnabled"] = previous_config.pop("enabled")

            # Set temporal timestamps
            created = datetime.datetime.now() - datetime.timedelta(
                days=random.randint(change_no*5+1, (change_no+1)*5)
            )
            expired = previous_config["created"]  # Historical records expire when replaced

            previous_config = DocumentEnhancer.add_tenant_attributes(
                previous_config, self.tenant_config, created, expired
            )
            historical_software.append(previous_config)

            # Create version edges for historical configuration
            historical_version_edges = self._create_version_edges("software", proxy_key, key, created)
            for edge in historical_version_edges:
                edge["expired"] = expired
            historical_versions.extend(historical_version_edges)

            current_config = previous_config

        return historical_software, historical_versions

    # === RELATIONSHIP EDGES ===
    def generate_connections(self, device_proxy_ins: List[Dict], device_proxy_outs: List[Dict]) -> List[Dict[str, Any]]:
        """Generate hasConnection edges ensuring better network connectivity."""
        self.logger.info("Generating hasConnection edges with improved connectivity")

        connections = []
        used_pairs = set()

        # Ensure we have enough unique pairs possible
        max_possible_connections = len(device_proxy_outs) * (len(device_proxy_ins) - 1)  # Exclude self-connections
        target_connections = min(self.tenant_config.num_connections, max_possible_connections)

        attempts = 0
        while len(connections) < target_connections and attempts < self.limits.MAX_GENERATION_RETRIES:
            from_device = self.random_gen.select_random_item(device_proxy_outs)
            to_device = self.random_gen.select_random_item(device_proxy_ins)

            # Prevent self loops and duplicate connections
            connection_pair = (from_device["_key"], to_device["_key"])
            if from_device["_key"] != to_device["_key"] and connection_pair not in used_pairs:
                connection_key = KeyGenerator.generate_connection_key(
                    self.tenant_config.tenant_id, len(connections) + 1
                )

                connection_attrs = {
                    "connectionType": self.random_gen.select_connection_type().value,
                    "bandwidthCapacity": self.random_gen.generate_bandwidth(),
                    "networkLatency": self.random_gen.generate_latency()
                }

                connection = DocumentEnhancer.create_edge_document(
                    key=connection_key,
                    from_collection=self.app_config.get_collection_name("device_outs"),  # DeviceProxyOut
                    from_key=from_device["_key"],
                    to_collection=self.app_config.get_collection_name("device_ins"),  # DeviceProxyIn
                    to_key=to_device["_key"],
                    from_type="DeviceProxyOut",
                    to_type="DeviceProxyIn",
                    tenant_config=self.tenant_config,
                    extra_attributes=connection_attrs
                )

                connections.append(connection)
                used_pairs.add(connection_pair)

            attempts += 1

        self.logger.info(f"Generated {len(connections)} hasConnection edges")
        return connections

    def generate_has_location_edges(self, device_proxy_outs: List[Dict], locations: List[Dict]) -> List[Dict[str, Any]]:
        """Generate hasLocation edges (Device -> Location relationships)."""
        self.logger.info("Generating hasLocation edges")

        has_locations = []

        for device in device_proxy_outs:
            location = self.random_gen.select_random_item(locations)
            key = KeyGenerator.generate_has_location_key(
                self.tenant_config.tenant_id, len(has_locations) + 1
            )

            has_location = DocumentEnhancer.create_edge_document(
                key=key,
                from_collection=self.app_config.get_collection_name("device_outs"),  # DeviceProxyOut
                from_key=device["_key"],
                to_collection=self.app_config.get_collection_name("locations"),  # Location
                to_key=location["_key"],
                from_type="DeviceProxyOut",
                to_type="Location",
                tenant_config=self.tenant_config
            )

            has_locations.append(has_location)

        self.logger.info(f"Generated {len(has_locations)} hasLocation edges")
        return has_locations

    def generate_has_device_software_edges(self, device_proxy_outs: List[Dict],
                                         software_proxy_ins: List[Dict]) -> List[Dict[str, Any]]:
        """Generate hasDeviceSoftware edges ensuring all software entities are connected."""
        self.logger.info("Generating hasDeviceSoftware edges with improved connectivity")

        has_device_software = []
        connected_software = set()

        # Filter out routers (they don't run additional software)
        non_router_devices = [d for d in device_proxy_outs if d["type"] != "router"]

        if not non_router_devices:
            self.logger.warning("No non-router devices available for software connections")
            return has_device_software

        # PHASE 1: Ensure every software entity gets at least one connection
        for i, software_proxy in enumerate(software_proxy_ins):
            device = self.random_gen.select_random_item(non_router_devices)
            key = KeyGenerator.generate_has_software_key(
                self.tenant_config.tenant_id, len(has_device_software) + 1
            )

            has_device_software_edge = DocumentEnhancer.create_edge_document(
                key=key,
                from_collection=self.app_config.get_collection_name("device_outs"),  # DeviceProxyOut
                from_key=device["_key"],
                to_collection=self.app_config.get_collection_name("software_ins"),  # SoftwareProxyIn
                to_key=software_proxy["_key"],
                from_type="DeviceProxyOut",
                to_type="SoftwareProxyIn",
                tenant_config=self.tenant_config
            )

            has_device_software.append(has_device_software_edge)
            connected_software.add(software_proxy["_key"])

        # PHASE 2: Add additional connections to reach target count
        attempts = 0
        target_additional = max(0, self.tenant_config.num_has_software - len(software_proxy_ins))

        while len(has_device_software) < len(software_proxy_ins) + target_additional and attempts < self.limits.MAX_GENERATION_RETRIES:
            device = self.random_gen.select_random_item(non_router_devices)
            software_proxy = self.random_gen.select_random_item(software_proxy_ins)

            # Create unique edge key to avoid duplicates
            edge_signature = f"{device['_key']}->{software_proxy['_key']}"
            existing_signatures = {f"{e['_from'].split('/')[1]}->{e['_to'].split('/')[1]}" for e in has_device_software}

            if edge_signature not in existing_signatures:
                key = KeyGenerator.generate_has_software_key(
                    self.tenant_config.tenant_id, len(has_device_software) + 1
                )

                has_device_software_edge = DocumentEnhancer.create_edge_document(
                    key=key,
                    from_collection=self.app_config.get_collection_name("device_outs"),  # DeviceProxyOut
                    from_key=device["_key"],
                    to_collection=self.app_config.get_collection_name("software_ins"),  # SoftwareProxyIn
                    to_key=software_proxy["_key"],
                    from_type="DeviceProxyOut",
                    to_type="SoftwareProxyIn",
                    tenant_config=self.tenant_config
                )

                has_device_software.append(has_device_software_edge)

            attempts += 1

        self.logger.info(f"Generated {len(has_device_software)} hasDeviceSoftware edges")
        self.logger.info(f"Connected {len(connected_software)} software entities (100% coverage)")
        return has_device_software

    # === MAIN GENERATION METHOD ===
    def generate_all_data(self) -> Dict[str, Any]:
        """Generate complete network asset data with time travel patterns."""
        self.logger.info(f"Starting data generation for tenant: {self.tenant_config.tenant_name} (Scale: {self.tenant_config.scale_factor}x)")

        # Generate all data collections
        locations = self.generate_locations()
        device_proxy_ins, device_proxy_outs = self.generate_device_proxies()
        devices, device_versions = self.generate_device_configurations(device_proxy_ins)
        software_proxy_ins, software_proxy_outs = self.generate_software_proxies()
        software, software_versions = self.generate_software_configurations(software_proxy_ins)

        # Generate relationship edges
        connections = self.generate_connections(device_proxy_ins, device_proxy_outs)
        has_locations = self.generate_has_location_edges(device_proxy_outs, locations)
        has_device_software = self.generate_has_device_software_edges(device_proxy_outs, software_proxy_ins)

        # ARCHITECTURE COMPLIANCE: hasConnection edges only between DeviceProxyOut and DeviceProxyIn
        # Historical entities connected via hasVersion edges (proper temporal relationships)
        # Software entities connected via hasDeviceSoftware and hasVersion edges

        # Combine all version edges (unified collection)
        all_versions = device_versions + software_versions

        # Generate per-tenant type classifications (referencing the shared taxonomy)
        self.logger.info("Generating device/software classifications against shared taxonomy")
        device_type_edges = self.taxonomy_generator.generate_device_classifications(devices, self.tenant_config.tenant_id)
        software_type_edges = self.taxonomy_generator.generate_software_classifications(software, self.tenant_config.tenant_id)
        all_type_edges = device_type_edges + software_type_edges

        data_collections = {
            "devices": devices,
            "device_ins": device_proxy_ins,
            "device_outs": device_proxy_outs,
            "locations": locations,
            "software": software,
            "software_ins": software_proxy_ins,
            "software_outs": software_proxy_outs,
            "connections": connections,
            "has_locations": has_locations,
            "has_device_software": has_device_software,
            "versions": all_versions,
            "types": all_type_edges,
        }

        # Write data files using centralized file management
        FileManager.write_tenant_data_files(self.tenant_config, data_collections, self.app_config)

        # Generate and write SmartGraph configuration
        smartgraph_config = SmartGraphConfigGenerator.generate_config(self.tenant_config)
        tenant_data_path = self.app_config.paths.get_tenant_data_path(self.tenant_config.tenant_id)
        config_file = tenant_data_path / self.app_config.get_file_name("smartgraph_config")
        FileManager.write_json_file(config_file, smartgraph_config)

        total_documents = sum(len(data) for data in data_collections.values())
        self.logger.info(f"Completed data generation: {total_documents} total documents")

        self.logger.info(f"[DONE] Generated {total_documents} documents")
        self.logger.info(f"   Device entities: {len(devices)} devices, {len(device_proxy_ins)} DeviceProxyIn, {len(device_proxy_outs)} DeviceProxyOut")
        self.logger.info(f"   Software entities: {len(software)} software, {len(software_proxy_ins)} SoftwareProxyIn, {len(software_proxy_outs)} SoftwareProxyOut")
        self.logger.info(f"   Location entities: {len(locations)} locations")
        self.logger.info(f"   Type classifications: {len(all_type_edges)} (referencing shared taxonomy)")
        self.logger.info(f"   Relationship edges: {len(connections)} hasConnection, {len(has_locations)} hasLocation, {len(has_device_software)} hasDeviceSoftware")
        self.logger.info(f"   Version edges: {len(all_versions)} version (unified - {len(device_versions)} device + {len(software_versions)} software)")

        return {
            "tenant_config": self.tenant_config,
            "data_counts": {key: len(data) for key, data in data_collections.items()},
            "smartgraph_config": smartgraph_config,
            "data_directory": self.naming.data_directory
        }


def generate_demo(tenant_count: int = 8, environment: str = "production", naming_convention: NamingConvention = NamingConvention.CAMEL_CASE):
    """Generate multi-tenant demo data."""

    convention_name = "camelCase" if naming_convention == NamingConvention.CAMEL_CASE else "snake_case"
    logger.info(f"Multi-Tenant Network Asset Generation ({convention_name})")
    logger.info("=" * 60)
    logger.info("Time travel patterns:")
    logger.info("   - Device: DeviceProxyIn <-> Device <-> DeviceProxyOut")
    logger.info("   - Software: SoftwareProxyIn <-> Software <-> SoftwareProxyOut (NEW)")
    logger.info("   - Generic 'version' collection for all time travel relationships")
    logger.info("   - Consistent temporal queries across all entities")
    logger.info(f"   - Naming convention: {convention_name}")
    logger.info(f"   - Tenant count: {tenant_count}")
    logger.info("")

    app_config = get_config(environment, naming_convention)

    # Create tenant configurations
    tenant_names = [
        "Acme Corp",
        "Global Enterprises",
        "TechStart Inc",
        "Enterprise Solutions",
        "CloudSync Systems",
        "DataFlow Corp",
        "NetWork Industries",
        "Digital Dynamics"
    ]

    # Generate the specified number of tenants
    tenant_configs = []
    for i in range(tenant_count):
        tenant_name = tenant_names[i % len(tenant_names)]
        if i >= len(tenant_names):
            tenant_name = f"{tenant_name} {i // len(tenant_names) + 1}"

        scale_factor = 1 + (i % 3)  # Vary scale factors: 1, 2, 3, 1, 2, 3...
        tenant_configs.append(create_tenant_config(
            tenant_name,
            scale_factor=scale_factor,
            description=f"Multi-tenant demo organization #{i+1} with scale factor {scale_factor}"
        ))

    results = {}
    total_documents = 0

    # Generate shared taxonomy ONCE (satellite collections, shared across tenants)
    taxonomy_gen = TaxonomyGenerator(naming_convention)
    taxonomy_data = taxonomy_gen.generate_shared_taxonomy()
    taxonomy_gen.save_shared_taxonomy(taxonomy_data)
    total_documents += len(taxonomy_data["classes"]) + len(taxonomy_data["subclass_edges"])

    # Generate per-tenant data (type edges reference the shared taxonomy keys)
    alert_generator = AlertGenerator(naming_convention)

    for tenant_config in tenant_configs:
        generator = AssetGenerator(tenant_config, environment, naming_convention,
                                   taxonomy_generator=taxonomy_gen)
        tenant_result = generator.generate_all_data()
        results[tenant_config.tenant_id] = tenant_result
        total_documents += sum(tenant_result["data_counts"].values())

        # Generate alert data for this tenant
        logger.info(f"[ALERT] Generating alerts for tenant: {tenant_config.tenant_name}")
        tenant_data_dir = app_config.paths.get_tenant_data_path(tenant_config.tenant_id)

        try:
            alert_documents, hasAlert_edges = alert_generator.generate_alert_data(
                tenant_data_dir,
                active_ratio=0.7  # 70% active alerts, 30% resolved
            )
            alert_generator.save_alert_data(tenant_data_dir, alert_documents, hasAlert_edges)

            # Update document counts
            results[tenant_config.tenant_id]["data_counts"]["Alert"] = len(alert_documents)
            results[tenant_config.tenant_id]["data_counts"]["hasAlert"] = len(hasAlert_edges)
            total_documents += len(alert_documents) + len(hasAlert_edges)

        except Exception as e:
            logger.warning(f"[WARNING] Failed to generate alerts for tenant {tenant_config.tenant_name}: {e}")
            # Continue with other tenants even if alert generation fails

    # Generate centralized tenant registry
    tenant_registry = {
        "tenants": {
            config.tenant_id: {
                "tenantName": config.tenant_name,
                "tenantStatus": config.status.value,
                "databaseName": config.database_name,
                "smartGraphName": "network_assets_smartgraph",
                "smartGraphAttribute": config.smartgraph_attribute,
                "dataDirectory": app_config.paths.get_tenant_data_path(config.tenant_id).as_posix(),
                "scaleFactor": config.scale_factor,
                "createdAt": config.created_at.isoformat(),
                "tenantDescription": config.description
            }
            for config in tenant_configs
        },
        "summary": {
            "totalTenants": len(tenant_configs),
            "totalDocuments": total_documents,
            "sharedDatabase": app_config.credentials.database_name,
            "generatedAt": datetime.datetime.now().isoformat(),
            "environment": environment,
            "owlCompliant": True,
            "timeTravel": {
                "enabled": True,
                "consistentPattern": True,
                "deviceTimeTravel": "DeviceProxyIn <-> Device <-> DeviceProxyOut",
                "softwareTimeTravel": "SoftwareProxyIn <-> Software <-> SoftwareProxyOut",
                "unifiedVersionCollection": True,
                "softwareConfigurationHistory": "Removed - flattened to versioned documents"
            }
        }
    }

    registry_path = app_config.paths.data_directory / "tenant_registry_time_travel.json"
    with open(registry_path, "w") as f:
        json.dump(tenant_registry, f, indent=2)

    logger.info("\n[SUCCESS] Data generation completed!")
    logger.info(f"[DATA] Generated {total_documents} documents across {len(tenant_configs)} tenants")
    logger.info(f" Registry: {registry_path}")
    logger.info("-> Time Travel: Consistent pattern across Device and Software")
    logger.info("[EDIT] Software: Removed configurationHistory array, now uses version edges")

    return results


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Generate multi-tenant network asset data")
    parser.add_argument("--tenants", type=int, default=4,
                       help="Number of tenants to generate (default: 4)")
    parser.add_argument("--naming", choices=["camelCase"], default="camelCase",
                       help="Naming convention for collections and properties (camelCase only)")
    parser.add_argument("--environment", choices=["production", "development"], default="production",
                       help="Environment configuration (default: production)")

    args = parser.parse_args()

    # Convert naming argument to enum
    naming_convention = NamingConvention.CAMEL_CASE if args.naming == "camelCase" else NamingConvention.SNAKE_CASE

    results = generate_demo(args.tenants, args.environment, naming_convention)
    print(f"\n[DONE] Ready for deployment with {args.naming} naming convention!")
