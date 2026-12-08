"""The PLM event endpoint must declare its bearer credential so Swagger sends it."""
from fastapi import FastAPI

from backend.data_pipeline_service import speed_router
from backend.eif_platform.openapi_contract import describe_security

PATH = '/api/v1/pipeline/speed/plm/sources/{source_id}/events'


def test_plm_event_operation_declares_the_bearer_scheme():
    app = FastAPI()
    # The router carries its own /pipeline/speed prefix; the service mounts it under /api/v1.
    app.include_router(speed_router.router, prefix='/api/v1')
    document = describe_security(app.openapi(), app.routes)
    operation = document['paths'][PATH]['post']
    # Exactly the two accepted credentials: no empty alternative, which would make the key optional in Swagger.
    assert operation['security'] == [{'BearerKey': []}, {'ApiKey': []}]
    assert 'BearerKey' in document['components']['securitySchemes']
