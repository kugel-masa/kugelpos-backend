# Copyright 2026 masa@kugel
"""The settings schemas carry a value that names no store (issue #414).

Such a value applies to every store of the tenant. The document model held it,
but the response model required a store code, so every answer that had to show
one failed validation.
"""
from datetime import datetime

import pytest

from app.api.v1.schemas import SettingsMasterCreateRequest, SettingsMasterUpdateRequest
from app.api.v1.schemas_transformer import SchemasTransformerV1
from app.models.documents.settings_master_document import SettingsMasterDocument, SettingsValue


def test_the_response_shows_a_value_of_no_store():
    document = SettingsMasterDocument(
        name="MY_SETTING",
        default_value="default",
        values=[SettingsValue(value="every store"), SettingsValue(store_code="5678", value="one store")],
        created_at=datetime(2026, 1, 1),
    )

    response = SchemasTransformerV1().transform_settings_master(document)

    assert response.model_dump(by_alias=True)["values"] == [
        {"storeCode": None, "terminalNo": None, "value": "every store"},
        {"storeCode": "5678", "terminalNo": None, "value": "one store"},
    ]


@pytest.mark.parametrize("value", [{"value": "v"}, {"storeCode": None, "value": "v"}], ids=["omitted", "null"])
@pytest.mark.parametrize("request_model", [SettingsMasterCreateRequest, SettingsMasterUpdateRequest])
def test_a_null_store_code_reads_as_an_omitted_one(request_model, value):
    request = request_model.model_validate({"name": "MY_SETTING", "defaultValue": "default", "values": [value]})

    assert request.values[0].model_dump() == {"store_code": None, "terminal_no": None, "value": "v"}
