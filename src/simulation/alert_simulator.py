#!/usr/bin/env python3
"""
Alert Simulation System

Simulates real-time alert generation and resolution for demonstration purposes.
Demonstrates alert lifecycle: generation -> acknowledgment -> resolution -> TTL aging.

Author: Scalable Multi-Tenant Temporal Graph Reference Implementation
"""

import logging
import random
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

# Add project root to path for imports
project_root = Path(__file__).parent.parent.parent
sys.path.insert(0, str(project_root))

from arango import ArangoClient

from src.config.centralized_credentials import CredentialsManager
from src.config.config_management import NamingConvention, get_config
from src.config.generation_constants import GenerationConstants
from src.data_generation.alert_generator import AlertSeverity, AlertStatus, AlertType
from src.ttl.ttl_constants import NEVER_EXPIRES, TTLConstants
from src.utils.alert_naming import create_alert_name

logger = logging.getLogger(__name__)


class AlertSimulator:
    """Simulate real-time alert generation and lifecycle management."""

    def __init__(
        self,
        naming_convention: NamingConvention = NamingConvention.CAMEL_CASE,
        database: Any = None,
    ):
        self.naming_convention = naming_convention
        self.app_config = get_config("production", naming_convention)

        if database is not None:
            self.client = None
            self.database = database
        else:
            # Database connection
            creds = CredentialsManager.get_database_credentials()
            self.client = ArangoClient(hosts=creds.endpoint)
            self.database = self.client.db(
                creds.database_name,
                username=creds.username,
                password=creds.password
            )

        # Collection references
        self.alerts_collection = self.database.collection(self.app_config.get_collection_name("alerts"))
        self.hasAlert_collection = self.database.collection(self.app_config.get_collection_name("has_alerts"))
        self.device_proxy_collection = self.database.collection(self.app_config.get_collection_name("device_outs"))
        self.software_proxy_collection = self.database.collection(self.app_config.get_collection_name("software_outs"))

    def generate_critical_hardware_alert(self, tenant_id: str) -> Dict[str, Any]:
        """Generate a critical hardware alert for demonstration."""
        # Find a random device proxy for this tenant
        device_proxies = list(self.device_proxy_collection.find({"tenantId": tenant_id}))
        if not device_proxies:
            raise ValueError(f"No device proxies found for tenant: {tenant_id}")

        device_proxy = random.choice(device_proxies)

        # Generate critical alert
        # Generate SmartGraph-compatible alert key with tenantId prefix
        alert_key = f"{tenant_id}:alert_critical_{uuid.uuid4().hex[:8]}"
        alert_id = f"{self.app_config.get_collection_name('alerts')}/{alert_key}"

        created_time = int(datetime.now().timestamp())

        # Generate alert name using centralized utility
        device_name = device_proxy.get('name', 'Unknown device')
        alert_name = create_alert_name("critical", "hardware", device_name, "device")
        alert_doc = {
            "_key": alert_key,
            "_id": alert_id,
            "tenantId": tenant_id,
            "name": alert_name,
            "alertType": AlertType.HARDWARE.value,
            "severity": AlertSeverity.CRITICAL.value,
            "status": AlertStatus.ACTIVE.value,
            "message": f"CRITICAL: {device_proxy.get('name', 'Unknown device')} CPU temperature reached 92 deg C",
            "created": created_time,
            "expired": NEVER_EXPIRES,
            "metadata": {
                "temperature": 92,
                "threshold": 80,
                "device_name": device_proxy.get('name'),
                "device_type": device_proxy.get('type', 'unknown'),
                "sensor": "cpu_temp_1"
            }
        }

        # Create hasAlert relationship (SmartGraph will auto-generate _key)
        hasAlert_edge = {
            # "_key": edge_key,  # REMOVED: Let SmartGraph auto-generate proper edge keys
            "_from": device_proxy["_id"],
            "_to": alert_id,
            "tenantId": tenant_id,
            "relationshipType": "generated_by",
            "created": created_time,
            "expired": NEVER_EXPIRES
        }

        # Insert into database
        self.alerts_collection.insert(alert_doc)
        self.hasAlert_collection.insert(hasAlert_edge)

        return {
            "alert": alert_doc,
            "edge": hasAlert_edge,
            "source_device": device_proxy.get('name', 'Unknown')
        }

    def generate_software_performance_alert(self, tenant_id: str) -> Dict[str, Any]:
        """Generate a software performance alert for demonstration."""
        # Find a random software proxy for this tenant
        software_proxies = list(self.software_proxy_collection.find({"tenantId": tenant_id}))
        if not software_proxies:
            raise ValueError(f"No software proxies found for tenant: {tenant_id}")

        software_proxy = random.choice(software_proxies)

        # Generate performance warning
        # Generate SmartGraph-compatible alert key with tenantId prefix
        alert_key = f"{tenant_id}:alert_perf_{uuid.uuid4().hex[:8]}"
        alert_id = f"{self.app_config.get_collection_name('alerts')}/{alert_key}"

        created_time = int(datetime.now().timestamp())

        # Generate alert name using centralized utility
        software_name = software_proxy.get('name', 'Unknown software')
        alert_name = create_alert_name("warning", "performance", software_name, "software")
        alert_doc = {
            "_key": alert_key,
            "_id": alert_id,
            "tenantId": tenant_id,
            "name": alert_name,
            "alertType": AlertType.PERFORMANCE.value,
            "severity": AlertSeverity.WARNING.value,
            "status": AlertStatus.ACTIVE.value,
            "message": f"Performance degraded: {software_proxy.get('name', 'Unknown software')} response time 2.8s",
            "created": created_time,
            "expired": NEVER_EXPIRES,
            "metadata": {
                "response_time": 2.8,
                "threshold": 1.0,
                "software_name": software_proxy.get('name'),
                "software_type": software_proxy.get('type', 'unknown'),
                "request_count": 1200
            }
        }

        # Create hasAlert relationship (SmartGraph will auto-generate _key)
        hasAlert_edge = {
            # "_key": edge_key,  # REMOVED: Let SmartGraph auto-generate proper edge keys
            "_from": software_proxy["_id"],
            "_to": alert_id,
            "tenantId": tenant_id,
            "relationshipType": "generated_by",
            "created": created_time,
            "expired": NEVER_EXPIRES
        }

        # Insert into database
        self.alerts_collection.insert(alert_doc)
        self.hasAlert_collection.insert(hasAlert_edge)

        return {
            "alert": alert_doc,
            "edge": hasAlert_edge,
            "source_software": software_proxy.get('name', 'Unknown')
        }

    def generate_connectivity_alert(self, tenant_id: str) -> Dict[str, Any]:
        """Generate a connectivity alert for demonstration."""
        # Find a random device proxy for this tenant
        device_proxies = list(self.device_proxy_collection.find({"tenantId": tenant_id}))
        if not device_proxies:
            raise ValueError(f"No device proxies found for tenant: {tenant_id}")

        device_proxy = random.choice(device_proxies)

        # Generate connectivity alert
        # Generate SmartGraph-compatible alert key with tenantId prefix
        alert_key = f"{tenant_id}:alert_conn_{uuid.uuid4().hex[:8]}"
        alert_id = f"{self.app_config.get_collection_name('alerts')}/{alert_key}"

        created_time = int(datetime.now().timestamp())

        # Generate alert name using centralized utility
        device_name = device_proxy.get('name', 'Unknown device')
        alert_name = create_alert_name("critical", "connectivity", device_name, "device")
        alert_doc = {
            "_key": alert_key,
            "_id": alert_id,
            "tenantId": tenant_id,
            "name": alert_name,
            "alertType": AlertType.CONNECTIVITY.value,
            "severity": AlertSeverity.CRITICAL.value,
            "status": AlertStatus.ACTIVE.value,
            "message": f"Connection lost: {device_proxy.get('name', 'Unknown device')} interface eth0 down",
            "created": created_time,
            "expired": NEVER_EXPIRES,
            "metadata": {
                "device_name": device_proxy.get('name'),
                "interface": "eth0",
                "connection_type": "ethernet",
                "target_ip": f"{GenerationConstants().IP_SUBNET_BASE}.1.1",
                "last_seen": created_time - 30
            }
        }

        # Create hasAlert relationship (SmartGraph will auto-generate _key)
        hasAlert_edge = {
            # "_key": edge_key,  # REMOVED: Let SmartGraph auto-generate proper edge keys
            "_from": device_proxy["_id"],
            "_to": alert_id,
            "tenantId": tenant_id,
            "relationshipType": "generated_by",
            "created": created_time,
            "expired": NEVER_EXPIRES
        }

        # Insert into database
        self.alerts_collection.insert(alert_doc)
        self.hasAlert_collection.insert(hasAlert_edge)

        return {
            "alert": alert_doc,
            "edge": hasAlert_edge,
            "source_device": device_proxy.get('name', 'Unknown')
        }

    def resolve_alert(self, alert_key: str, tenant_id: str) -> Dict[str, Any]:
        """Resolve an active alert and trigger TTL aging."""
        # Find the alert
        alert = self.alerts_collection.get(alert_key)
        if not alert:
            raise ValueError(f"Alert not found: {alert_key}")

        if alert["tenantId"] != tenant_id:
            raise ValueError(f"Alert {alert_key} does not belong to tenant {tenant_id}")

        if alert["status"] != AlertStatus.ACTIVE.value:
            raise ValueError(f"Alert {alert_key} is not active (status: {alert['status']})")

        # Calculate resolution time and TTL
        resolved_time = int(datetime.now().timestamp())

        # Use demo TTL if available, otherwise production TTL
        # FIXED: Use DEMO_TTL_EXPIRE_SECONDS directly instead of converting minutes
        if hasattr(TTLConstants, 'DEMO_TTL_EXPIRE_SECONDS'):
            ttl_expire_at = resolved_time + TTLConstants.DEMO_TTL_EXPIRE_SECONDS
        else:
            ttl_expire_at = resolved_time + (30 * 24 * 60 * 60)  # 30 days

        # Update alert document using replace (more reliable than update for this collection)
        alert_doc = self.alerts_collection.get(alert_key)
        alert_doc.update({
            "status": AlertStatus.RESOLVED.value,
            "expired": resolved_time,
            "ttlExpireAt": ttl_expire_at,
            "resolution_notes": "Resolved via simulation"
        })
        updated_alert = self.alerts_collection.replace(alert_doc)

        # Update hasAlert relationship using replace method
        hasAlert_edges = list(self.hasAlert_collection.find({"_to": alert["_id"]}))
        for edge in hasAlert_edges:
            edge_doc = self.hasAlert_collection.get(edge["_key"])
            edge_doc.update({
                "expired": resolved_time,
                "ttlExpireAt": ttl_expire_at
            })
            self.hasAlert_collection.replace(edge_doc)

        return {
            "alert_key": alert_key,
            "resolved_time": resolved_time,
            "ttl_expire_at": ttl_expire_at,
            "message": alert["message"]
        }

    def get_tenant_alerts(self, tenant_id: str, status: Optional[str] = None) -> List[Dict]:
        """Get alerts for a specific tenant."""
        query_filter = {"tenantId": tenant_id}
        if status:
            query_filter["status"] = status

        alerts = list(self.alerts_collection.find(query_filter))

        # Sort by created time (newest first)
        alerts.sort(key=lambda x: x["created"], reverse=True)

        return alerts

    def get_alert_summary(self, tenant_id: str) -> Dict[str, Any]:
        """Get alert summary statistics for a tenant."""
        all_alerts = self.get_tenant_alerts(tenant_id)

        summary = {
            "total_alerts": len(all_alerts),
            "active": len([a for a in all_alerts if a["status"] == "active"]),
            "resolved": len([a for a in all_alerts if a["status"] == "resolved"]),
            "by_severity": {
                "critical": len([a for a in all_alerts if a["severity"] == "critical"]),
                "warning": len([a for a in all_alerts if a["severity"] == "warning"]),
                "info": len([a for a in all_alerts if a["severity"] == "info"])
            },
            "by_type": {}
        }

        # Count by alert type
        for alert in all_alerts:
            alert_type = alert["alertType"]
            summary["by_type"][alert_type] = summary["by_type"].get(alert_type, 0) + 1

        return summary

    def get_alert_status(
        self,
        tenant_id: Optional[str] = None,
        status: Optional[str] = None,
        severity: Optional[str] = None,
        recent_limit: int = 10,
    ) -> Dict[str, Any]:
        """Query real-time alert status and breakdowns via AQL."""
        if recent_limit <= 0:
            raise ValueError(f"recent_limit must be positive, got {recent_limit}")

        alert_coll = self.app_config.get_collection_name("alerts")
        query = f"""
        LET matching = (
            FOR a IN {alert_coll}
                FILTER (@tenant_id == null OR a.tenantId == @tenant_id)
                FILTER (@status == null OR a.status == @status)
                FILTER (@severity == null OR a.severity == @severity)
                RETURN a
        )
        LET byStatus = (
            FOR a IN matching
                COLLECT s = (a.status != null ? a.status : "unknown") WITH COUNT INTO c
                RETURN {{ key: s, count: c }}
        )
        LET bySeverity = (
            FOR a IN matching
                COLLECT sev = (a.severity != null ? a.severity : "unknown") WITH COUNT INTO c
                RETURN {{ key: sev, count: c }}
        )
        LET byType = (
            FOR a IN matching
                COLLECT t = (a.alertType != null ? a.alertType : "unknown") WITH COUNT INTO c
                RETURN {{ key: t, count: c }}
        )
        LET recentActive = (
            FOR a IN matching
                FILTER a.status == "active"
                SORT a.created DESC
                LIMIT @recent_limit
                RETURN {{
                    key: a._key,
                    id: a._id,
                    tenantId: a.tenantId,
                    name: a.name,
                    alertType: a.alertType,
                    severity: a.severity,
                    status: a.status,
                    message: a.message,
                    created: a.created
                }}
        )
        RETURN {{
            total_alerts: LENGTH(matching),
            by_status: ZIP(byStatus[*].key, byStatus[*].count),
            by_severity: ZIP(bySeverity[*].key, bySeverity[*].count),
            by_type: ZIP(byType[*].key, byType[*].count),
            recent_active: recentActive
        }}
        """
        bind_vars = {
            "tenant_id": tenant_id,
            "status": status,
            "severity": severity,
            "recent_limit": recent_limit,
        }
        rows = list(self.database.aql.execute(query, bind_vars=bind_vars))
        raw = rows[0] if rows else {}
        by_status = raw.get("by_status") or {}
        by_severity_raw = raw.get("by_severity") or {}
        by_type = raw.get("by_type") or {}

        return {
            "tenant_id": tenant_id,
            "total_alerts": raw.get("total_alerts", 0),
            "active": by_status.get("active", 0),
            "acknowledged": by_status.get("acknowledged", 0),
            "resolved": by_status.get("resolved", 0),
            "by_status": by_status,
            "by_severity": {
                "critical": by_severity_raw.get("critical", 0),
                "warning": by_severity_raw.get("warning", 0),
                "info": by_severity_raw.get("info", 0),
            },
            "by_type": by_type,
            "recent_active": raw.get("recent_active") or [],
        }

    def get_alert_trends(
        self,
        tenant_id: Optional[str] = None,
        bucket_seconds: int = 3600,
        window_seconds: Optional[int] = None,
        reference_time: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """Aggregate alert counts into chronological time buckets for trend analysis."""
        if bucket_seconds <= 0:
            raise ValueError(f"bucket_seconds must be positive, got {bucket_seconds}")
        if window_seconds is not None and window_seconds <= 0:
            raise ValueError(f"window_seconds must be positive, got {window_seconds}")

        since: Optional[int] = None
        if window_seconds is not None:
            now_ts = int(reference_time if reference_time is not None else time.time())
            since = now_ts - window_seconds

        alert_coll = self.app_config.get_collection_name("alerts")
        query = f"""
        FOR a IN {alert_coll}
            FILTER (@tenant_id == null OR a.tenantId == @tenant_id)
            FILTER (@since == null OR a.created >= @since)
            FILTER a.created != null
            LET bucketStart = FLOOR(a.created / @bucket_seconds) * @bucket_seconds
            COLLECT bucket = bucketStart INTO items
            SORT bucket ASC
            LET alerts = items[*].a
            LET typeCounts = (
                FOR x IN alerts
                    COLLECT t = (x.alertType != null ? x.alertType : "unknown") WITH COUNT INTO c
                    RETURN {{ t: t, c: c }}
            )
            RETURN {{
                bucket_start: bucket,
                bucket_end: bucket + @bucket_seconds,
                total: LENGTH(alerts),
                active: LENGTH(FOR x IN alerts FILTER x.status == "active" RETURN 1),
                acknowledged: LENGTH(FOR x IN alerts FILTER x.status == "acknowledged" RETURN 1),
                resolved: LENGTH(FOR x IN alerts FILTER x.status == "resolved" RETURN 1),
                by_severity: {{
                    critical: LENGTH(FOR x IN alerts FILTER x.severity == "critical" RETURN 1),
                    warning: LENGTH(FOR x IN alerts FILTER x.severity == "warning" RETURN 1),
                    info: LENGTH(FOR x IN alerts FILTER x.severity == "info" RETURN 1)
                }},
                by_type: ZIP(typeCounts[*].t, typeCounts[*].c)
            }}
        """
        bind_vars = {
            "tenant_id": tenant_id,
            "since": since,
            "bucket_seconds": bucket_seconds,
        }
        return list(self.database.aql.execute(query, bind_vars=bind_vars))

    def get_alert_correlations(
        self,
        tenant_id: str,
        status: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        """Correlate alerts across source devices, software, host devices, and locations."""
        if not tenant_id:
            raise ValueError("tenant_id must be non-empty")
        if limit <= 0:
            raise ValueError(f"limit must be positive, got {limit}")

        alert_coll = self.app_config.get_collection_name("alerts")
        has_alert_coll = self.app_config.get_collection_name("has_alerts")
        device_out_coll = self.app_config.get_collection_name("device_outs")
        software_out_coll = self.app_config.get_collection_name("software_outs")
        software_coll = self.app_config.get_collection_name("software")
        software_in_coll = self.app_config.get_collection_name("software_ins")
        location_coll = self.app_config.get_collection_name("locations")
        has_location_coll = self.app_config.get_collection_name("has_locations")
        has_dev_sw_coll = self.app_config.get_collection_name("has_device_software")
        has_version_coll = self.app_config.get_collection_name("versions")

        with_colls = ", ".join([
            alert_coll,
            device_out_coll,
            software_out_coll,
            software_coll,
            software_in_coll,
            location_coll,
        ])
        query = f"""
        WITH {with_colls}
        FOR alert IN {alert_coll}
            FILTER alert.tenantId == @tenant_id
            FILTER (@status == null OR alert.status == @status)
            SORT alert.created DESC
            LIMIT @limit
            FOR source, edge IN 1..1 INBOUND alert {has_alert_coll}
                FILTER edge.tenantId == @tenant_id
                LET isDevice = IS_SAME_COLLECTION(@device_out_coll, source)
                LET hostDevices = isDevice
                    ? [source]
                    : (
                        FOR dev IN 3..3 INBOUND source {has_version_coll}, {has_dev_sw_coll}
                            OPTIONS {{ order: "bfs", uniqueVertices: "global" }}
                            FILTER IS_SAME_COLLECTION(@device_out_coll, dev)
                            FILTER dev.tenantId == @tenant_id
                            RETURN DISTINCT dev
                    )
                LET locations = (
                    FOR dev IN hostDevices
                        FOR loc IN 1..1 OUTBOUND dev {has_location_coll}
                            FILTER loc.tenantId == @tenant_id
                            RETURN DISTINCT {{
                                id: loc._id,
                                key: loc._key,
                                name: loc.name,
                                address: loc.streetAddress
                            }}
                )
                LET relatedSoftware = isDevice
                    ? (
                        FOR sw IN 1..1 OUTBOUND source {has_dev_sw_coll}
                            FILTER sw.tenantId == @tenant_id
                            RETURN DISTINCT {{
                                id: sw._id,
                                name: sw.name,
                                type: sw.type,
                                version: sw.version
                            }}
                    )
                    : [
                        {{
                            id: source._id,
                            name: source.name,
                            type: source.type,
                            version: source.version
                        }}
                    ]
                RETURN {{
                    alert_key: alert._key,
                    alert_id: alert._id,
                    alert_name: alert.name,
                    alert_type: alert.alertType,
                    alert_severity: alert.severity,
                    alert_status: alert.status,
                    created: alert.created,
                    source_type: isDevice ? "device" : "software",
                    source_name: source.name,
                    source_id: source._id,
                    devices: (
                        FOR dev IN hostDevices
                            RETURN {{ id: dev._id, name: dev.name, type: dev.type }}
                    ),
                    software: relatedSoftware,
                    locations: locations
                }}
        """
        bind_vars = {
            "tenant_id": tenant_id,
            "status": status,
            "limit": limit,
            "device_out_coll": device_out_coll,
        }
        return list(self.database.aql.execute(query, bind_vars=bind_vars))

    def run_alert_simulation_demo(self, tenant_id: str, num_alerts: int = 5) -> List[Dict]:
        """Run a complete alert simulation demonstration."""
        logger.info(f"\n{'='*60}")
        logger.info(f"ALERT SIMULATION DEMO - Tenant: {tenant_id}")
        logger.info(f"{'='*60}")

        generated_alerts = []

        # Generate different types of alerts
        alert_generators = [
            ("Critical Hardware Alert", self.generate_critical_hardware_alert),
            ("Software Performance Alert", self.generate_software_performance_alert),
            ("Connectivity Alert", self.generate_connectivity_alert)
        ]

        for i in range(num_alerts):
            alert_type, generator_func = random.choice(alert_generators)

            logger.info(f"\n[{i+1}/{num_alerts}] Generating {alert_type}...")

            try:
                result = generator_func(tenant_id)
                generated_alerts.append(result)

                alert = result["alert"]
                logger.info(f"   [DONE] Alert created: {alert['_key']}")
                logger.info(f"   [INFO] Message: {alert['message']}")
                logger.info(f"   [ALERT] Severity: {alert['severity']}")
                logger.info(f"   [DATE] Created: {datetime.fromtimestamp(alert['created']).strftime('%Y-%m-%d %H:%M:%S')}")

                # Randomly resolve some alerts for demonstration
                if random.random() < 0.3:  # 30% chance to resolve immediately
                    logger.info("   [FIX] Resolving alert for demonstration...")
                    resolution = self.resolve_alert(alert["_key"], tenant_id)
                    logger.info(f"   [DONE] Alert resolved - TTL expires at {datetime.fromtimestamp(resolution['ttl_expire_at']).strftime('%Y-%m-%d %H:%M:%S')}")

            except Exception as e:
                logger.error(f"Error generating alert: {e}")

            time.sleep(1)  # Brief pause for demo effect

        # Show final summary
        logger.info(f"\n{'='*60}")
        logger.info("ALERT SIMULATION SUMMARY")
        logger.info(f"{'='*60}")

        summary = self.get_alert_summary(tenant_id)
        logger.info(f"Total Alerts Generated: {len(generated_alerts)}")
        logger.info("Current Alert Status:")
        logger.info(f"  - Active: {summary['active']}")
        logger.info(f"  - Resolved: {summary['resolved']}")
        logger.info("Alert Severity Distribution:")
        for severity, count in summary['by_severity'].items():
            if count > 0:
                logger.info(f"  - {severity.title()}: {count}")

        return generated_alerts


def main():
    """Demo the alert simulation system."""
    import argparse

    logging.basicConfig(level=logging.INFO, format="%(message)s")

    parser = argparse.ArgumentParser(description="Simulate alert generation and lifecycle")
    parser.add_argument("--tenant-id", required=True, help="Tenant ID to generate alerts for")
    parser.add_argument("--naming", choices=["camelCase", "snake_case"], default="camelCase")
    parser.add_argument("--num-alerts", type=int, default=5, help="Number of alerts to generate")
    parser.add_argument("--type", choices=["hardware", "software", "connectivity"], help="Specific alert type to generate")

    args = parser.parse_args()

    naming = NamingConvention.CAMEL_CASE if args.naming == "camelCase" else NamingConvention.SNAKE_CASE
    simulator = AlertSimulator(naming)

    if args.type:
        print(f"[INFO] Generating {args.type} alert for tenant: {args.tenant_id}")

        if args.type == "hardware":
            result = simulator.generate_critical_hardware_alert(args.tenant_id)
        elif args.type == "software":
            result = simulator.generate_software_performance_alert(args.tenant_id)
        elif args.type == "connectivity":
            result = simulator.generate_connectivity_alert(args.tenant_id)

        print(f"[SUCCESS] Alert generated: {result['alert']['_key']}")
        print(f"[MESSAGE] {result['alert']['message']}")
    else:
        simulator.run_alert_simulation_demo(args.tenant_id, args.num_alerts)


if __name__ == "__main__":
    main()
