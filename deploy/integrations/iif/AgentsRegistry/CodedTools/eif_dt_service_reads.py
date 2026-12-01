"""Function adapters for existing PMem catalog and CEIM read APIs."""
import re

from AgentsRegistry.CodedTools.eif_dt_graph import run_agentic_tool


def eif_dt_list_catalog_products(limit: int = 25) -> dict:
    """List a bounded page of governed catalog product versions."""
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError('Select a limit from 1 to 50')
    return run_agentic_tool('dt-data-product-interaction', 'data.catalog.products', {'limit': limit})


def eif_dt_read_catalog_product(product_id: str) -> dict:
    """Read the retained versions for one catalog product ID."""
    if not isinstance(product_id, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', product_id):
        raise ValueError('Select a catalog product ID')
    result = run_agentic_tool('dt-data-product-interaction', 'data.catalog.product', {'product_id': product_id})
    if result.get('product_id') != product_id:
        raise ValueError('Catalog response changed the selected product')
    return result


def eif_dt_read_ceim_contract() -> dict:
    """Read the shared engineering information contract."""
    return run_agentic_tool('ceim-mapper', 'ceim.contract', {})
