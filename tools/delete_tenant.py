#!/usr/bin/env python3
"""
Tenant & SmartGraph Deletion Utility (FR3.3, FR4.4)

Removes a single tenant's data partition (shared DB collections, tenant registry
entry, and optional local data directory) without affecting other tenants or the
shared satellite taxonomy, or deletes the unified SmartGraph.

Usage:
    PYTHONPATH=. python3 tools/delete_tenant.py --tenant-id <id> --dry-run
    PYTHONPATH=. python3 tools/delete_tenant.py --tenant-id <id> [--keep-files] [--yes]
    PYTHONPATH=. python3 tools/delete_tenant.py --delete-smartgraph [--drop-collections] [--yes]
"""

import argparse
import json
import logging
import sys

from src.config.config_management import NamingConvention
from src.database.oasis_cluster_setup import OasisClusterManager
from src.simulation.scale_out_manager import TenantAdditionManager

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Delete a single tenant partition or the unified SmartGraph (FR3.3, FR4.4)."
    )
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument(
        "--tenant-id",
        help="Tenant ID whose documents, registry entry, and local files will be removed.",
    )
    target.add_argument(
        "--delete-smartgraph",
        action="store_true",
        help="Delete the unified disjoint SmartGraph (network_assets_smartgraph).",
    )
    parser.add_argument(
        "--naming",
        choices=["camelCase", "snake_case"],
        default="camelCase",
        help="Collection naming convention (default: camelCase).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Count documents that would be deleted without modifying the database or files.",
    )
    parser.add_argument(
        "--keep-files",
        action="store_true",
        help="Keep data/tenant_<id>/ on disk when deleting a tenant.",
    )
    parser.add_argument(
        "--drop-collections",
        action="store_true",
        help="Also drop non-satellite collections when used with --delete-smartgraph.",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Skip interactive confirmation prompt.",
    )
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    naming = (
        NamingConvention.CAMEL_CASE
        if args.naming == "camelCase"
        else NamingConvention.SNAKE_CASE
    )

    if args.delete_smartgraph:
        if args.dry_run:
            logger.error("[ERROR] --dry-run is only supported with --tenant-id")
            return 2
        if not args.yes:
            prompt = (
                "Delete unified SmartGraph"
                + (" AND drop collections" if args.drop_collections else "")
                + "? (y/N): "
            )
            if input(prompt).strip().lower() not in ("y", "yes"):
                logger.info("Deletion cancelled.")
                return 0
        cluster = OasisClusterManager()
        if not cluster.connect() or not cluster.create_shared_database():
            logger.error("[ERROR] Could not connect to ArangoDB cluster")
            return 1
        deleted = cluster.delete_unified_smartgraph(
            drop_collections=args.drop_collections,
            ignore_missing=True,
        )
        logger.info(
            "[DONE] Unified SmartGraph deleted."
            if deleted
            else "[INFO] Unified SmartGraph was not present."
        )
        return 0

    manager = TenantAdditionManager(naming_convention=naming)
    if not manager.connect_to_database():
        logger.error("[ERROR] Could not connect to ArangoDB cluster")
        return 1

    if not args.dry_run and not args.yes:
        preview = manager.delete_tenant(args.tenant_id, dry_run=True)
        total = preview["database"]["total_deleted"]
        logger.info(
            f"Tenant '{args.tenant_id}' has {total} documents in the database."
        )
        if input(f"Delete tenant '{args.tenant_id}'? (y/N): ").strip().lower() not in ("y", "yes"):
            logger.info("Deletion cancelled.")
            return 0

    result = manager.delete_tenant(
        args.tenant_id,
        remove_local_files=not args.keep_files,
        dry_run=args.dry_run,
    )
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
