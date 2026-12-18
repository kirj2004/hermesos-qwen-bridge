"""Strict marketplace fulfillment-model classification tests; no API calls."""

from crm_app.marketplace_fulfillment import resolve_fulfillment_model


def test_wb_fbs_model_comes_from_explicit_route_and_delivery_type():
    result = resolve_fulfillment_model(
        "wb",
        {"deliveryType": "fbs"},
        source_operation="GET /api/v3/orders",
    )

    assert result.fulfillment_model == "FBS"
    assert result.model_resolution == "EXACT"
    assert "deliveryType='fbs'" in result.model_evidence


def test_wb_supplier_warehouse_type_does_not_claim_a_specific_model():
    result = resolve_fulfillment_model(
        "wb",
        {"warehouseType": "Склад WB"},
        source_operation="GET /api/v1/supplier/orders",
    )

    assert result.fulfillment_model is None
    assert result.model_resolution == "AMBIGUOUS"
    assert "does not distinguish" in result.model_evidence


def test_wb_warehouse_alone_without_source_operation_is_unknown():
    result = resolve_fulfillment_model("wb", {"warehouseType": "Склад WB"})

    assert result.fulfillment_model is None
    assert result.model_resolution == "UNKNOWN"


def test_wb_dbs_delivery_variants_remain_distinct():
    edbs = resolve_fulfillment_model("wb", {"deliveryType": "edbs"})
    pickup_point = resolve_fulfillment_model("wb", {"deliveryType": "dbsPickupPoint"})

    assert edbs.fulfillment_model == "DBS"
    assert edbs.fulfillment_variant == "EDBS"
    assert pickup_point.fulfillment_model == "DBS"
    assert pickup_point.fulfillment_variant == "DBS_PICKUP_POINT"
    assert edbs.delivery_route is None
    assert pickup_point.delivery_route is None


def test_wb_unknown_model_value_is_retained_with_operation_lineage():
    result = resolve_fulfillment_model(
        "wb",
        {"deliveryType": "future-model"},
        source_operation="GET /api/v3/orders",
    )

    assert result.fulfillment_model is None
    assert result.model_resolution == "AMBIGUOUS"
    assert result.vendor_model_value == "future-model"
    assert result.source_operation == "GET /api/v3/orders"


def test_wb_model_conflict_is_ambiguous():
    result = resolve_fulfillment_model(
        "wb",
        {"deliveryType": "fbs"},
        source_operation="GET /api/v3/dbs/orders/new",
    )

    assert result.fulfillment_model is None
    assert result.model_resolution == "AMBIGUOUS"
    assert "FBS" in result.model_evidence and "DBS" in result.model_evidence


def test_wb_fbs_status_subroute_is_not_mistaken_for_order_list_model():
    result = resolve_fulfillment_model(
        "wb",
        {},
        source_operation="POST /api/v3/orders/status/history",
    )

    assert result.fulfillment_model is None
    assert result.model_resolution == "UNKNOWN"


def test_unverified_wb_delivery_method_alias_is_not_a_model_signal():
    result = resolve_fulfillment_model("wb", {"deliveryMethod": "FBW Express"})

    assert result.fulfillment_model is None
    assert result.model_resolution == "UNKNOWN"
    assert result.vendor_model_value == "FBW Express"


def test_ozon_fbs_route_does_not_assume_fbs_vs_realfbs():
    result = resolve_fulfillment_model(
        "ozon",
        {"posting_number": "redacted"},
        source_operation="POST /v4/posting/fbs/list",
    )

    assert result.fulfillment_model is None
    assert result.model_resolution == "AMBIGUOUS"
    assert "FBS and realFBS" in result.model_evidence


def test_ozon_seller_fbp_routes_preserve_fbp_model_context():
    posting = resolve_fulfillment_model(
        "ozon",
        {},
        source_operation="POST /v1/posting/fbp/get",
    )
    carrier_update = resolve_fulfillment_model(
        "ozon",
        {},
        source_operation="/v1/fbp/order/direct/tpl-dlv/edit",
    )

    assert posting.fulfillment_model == "FBP"
    assert posting.model_resolution == "CONTEXT_DERIVED"
    assert carrier_update.fulfillment_model == "FBP"
    assert carrier_update.model_resolution == "CONTEXT_DERIVED"


def test_ozon_explicit_realfbs_value_is_preserved():
    result = resolve_fulfillment_model("ozon", {"delivery_schema": "realFBS"})

    assert result.fulfillment_model == "realFBS"
    assert result.model_resolution == "EXACT"


def test_ozon_shared_fbs_route_conflicting_with_delivery_schema_is_ambiguous():
    result = resolve_fulfillment_model(
        "ozon",
        {"delivery_schema": "FBO"},
        source_operation="POST /v4/posting/fbs/list",
    )

    assert result.fulfillment_model is None
    assert result.model_resolution == "AMBIGUOUS"
    assert "conflicts" in result.model_evidence


def test_wb_dbw_and_click_collect_routes_are_distinct_model_signals():
    dbw = resolve_fulfillment_model("wb", {}, source_operation="GET /api/v3/dbw/orders/new")
    click_collect = resolve_fulfillment_model("wb", {}, source_operation="GET /api/v3/click-collect/orders/new")

    assert dbw.fulfillment_model == "DBW"
    assert dbw.model_resolution == "CONTEXT_DERIVED"
    assert click_collect.fulfillment_model == "IN_STORE_PICKUP"
    assert click_collect.model_resolution == "CONTEXT_DERIVED"


def test_yandex_business_order_keeps_model_source_platform_and_delivery_separate():
    result = resolve_fulfillment_model(
        "yam",
        {
            "programType": "EXPRESS",
            "sourcePlatform": "OZON",
            "delivery": {"type": "DELIVERY", "deliveryPartnerType": "MARKET"},
        },
        source_operation="POST /v1/businesses/{businessId}/orders",
    )

    assert result.fulfillment_model == "EXPRESS"
    assert result.source_platform == "OZON"
    assert result.delivery_route == "DELIVERY"
    assert result.fulfillment_variant is None
    assert "programType='EXPRESS'" in result.model_evidence


def test_yandex_campaign_fbs_placement_is_ambiguous():
    result = resolve_fulfillment_model("yam", {}, campaign_placement="FBS")

    assert result.fulfillment_model is None
    assert result.model_resolution == "AMBIGUOUS"
    assert "FBS or EXPRESS" in result.model_evidence


def test_unknown_values_never_default_to_a_marketplace_model():
    for marketplace in ("wb", "ozon", "yam"):
        result = resolve_fulfillment_model(marketplace, {"status": "DELIVERED"})
        assert result.fulfillment_model is None
        assert result.model_resolution == "UNKNOWN"