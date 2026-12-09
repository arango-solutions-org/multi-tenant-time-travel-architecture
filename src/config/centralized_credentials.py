"""
Centralized Credentials Manager

Eliminates hardwired database credentials and provides centralized access
to all connection parameters. Uses memory reference for ArangoDB Oasis cluster.
"""

import os
from dataclasses import dataclass
from typing import Dict

from dotenv import load_dotenv

load_dotenv()


@dataclass
class DatabaseCredentials:
    """Database connection credentials."""
    endpoint: str
    username: str
    password: str
    database_name: str

    @property
    def connection_params(self) -> Dict[str, str]:
        """Get connection parameters for ArangoDB client."""
        return {
            "hosts": self.endpoint,
            "username": self.username,
            "password": self.password
        }


class CredentialsManager:
    """Centralized credentials management with environment variable support."""

    @classmethod
    def get_database_credentials(cls, environment: str = "production") -> DatabaseCredentials:
        """
        Get database credentials from environment variables.
        
        Required environment variables:
        - ARANGO_ENDPOINT: ArangoDB endpoint URL
        - ARANGO_USERNAME: Database username  
        - ARANGO_PASSWORD: Database password
        - ARANGO_DATABASE: Database name
        """
        endpoint = os.getenv('ARANGO_ENDPOINT')
        username = os.getenv('ARANGO_USERNAME')
        password = os.getenv('ARANGO_PASSWORD')
        database_name = os.getenv('ARANGO_DATABASE')

        if not all([endpoint, username, password, database_name]):
            raise ValueError(
                "Missing required environment variables. Please set:\n"
                "- ARANGO_ENDPOINT (e.g., https://your-cluster.arangodb.cloud:8529)\n"
                "- ARANGO_USERNAME (e.g., root)\n"
                "- ARANGO_PASSWORD (your database password)\n"
                "- ARANGO_DATABASE (e.g., network_assets_demo)"
            )

        return DatabaseCredentials(
            endpoint=endpoint,
            username=username,
            password=password,
            database_name=database_name
        )

    @classmethod
    def get_database_params(cls, environment: str = "production") -> Dict[str, str]:
        """Get parameters for database connection."""
        creds = cls.get_database_credentials(environment)
        return {
            "username": creds.username,
            "password": creds.password
        }


def get_collection_name(logical_name: str) -> str:
    """
    Get camelCase compliant collection name.
    
    Convenience wrapper around ConfigurationManager.get_collection_name()
    for use in database utilities where a config manager instance is not
    readily available.
    """
    from src.config.config_management import NamingConvention, get_config
    config = get_config("production", NamingConvention.CAMEL_CASE)
    return config.get_collection_name(logical_name)
