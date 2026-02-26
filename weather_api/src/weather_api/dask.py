import logging
import socket
from dask.distributed import Client, LocalCluster, TimeoutError


logger = logging.getLogger(__name__)


def is_dask_cluster_running(
    scheduler_tcp: str = 'tcp://localhost', 
    scheduler_port: int = 8786, 
    timeout: str = '2s'
) -> Client | None:
    """
    Checks if a Dask cluster is running at the specified address.

    Returns a connected Client object if a cluster is found, otherwise None.
    """
    scheduler_address = f'{scheduler_tcp}:{scheduler_port}'
    try:
        client = Client(scheduler_address, timeout=timeout)
        logger.error(f"Connected to existing Dask cluster at {scheduler_address}")
        return client
    except (OSError, socket.timeout, TimeoutError, RuntimeError):
        logger.error(f"No Dask cluster found running at {scheduler_address}")
        return None


def create_dask_cluster(scheduler_port: int = 8786, **kwargs) -> Client:
    """
    Create Dask cluster on specified port
    """
    logger.error("Creating a new LocalCluster")
    cluster = LocalCluster(scheduler_port=scheduler_port, **kwargs)
    client = Client(cluster)
    logger.error(f"New cluster created on port: {scheduler_port}")
    return client

def get_new_or_existing_dask_client(
    scheduler_tcp: str = 'tcp://localhost', 
    scheduler_port: int = 8786, 
    timeout: str = '2s',
    **kwargs
) -> Client:
    """
    Get Dask Cluster either new or existing on specified port.
    """
    client = is_dask_cluster_running(scheduler_tcp=scheduler_tcp, scheduler_port=scheduler_port, timeout=timeout)
    if client:
        logging.error(f"using existing dask cluster on {scheduler_port=}")
    if not client:
        logging.error(f"creating new dask cluster on {scheduler_port=}")
        client = create_dask_cluster(scheduler_port=scheduler_port, **kwargs)
    
    logging.error(f"dask cluster dashboard: {client.dashboard_link}")
    return client
