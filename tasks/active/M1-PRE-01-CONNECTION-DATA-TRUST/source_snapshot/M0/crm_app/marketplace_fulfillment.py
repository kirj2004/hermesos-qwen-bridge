"""Evidence-backed fulfillment-model resolution for marketplace records.

Marketplace, upstream source platform, seller fulfillment model, model variant,
delivery route, and source operation are separate dimensions. Unknown and
ambiguous values are first-class results; there is no marketplace default.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class FulfillmentModelResolution:
    fulfillment_model: str | None
    model_resolution: str
    model_evidence: str | None
    source_platform: str | None
    delivery_route: str | None
    fulfillment_variant: str | None = None
    vendor_model_value: str | None = None
    source_operation: str | None = None


def _first_value(row: dict[str, Any], *keys: str) -> tuple[str | None, Any]:
    for key in keys:
        value = row.get(key)
        if value is not None and value != "":
            return key, value
    return None, None


def _normalize_model(marketplace: str, value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    folded = raw.casefold().replace("_", "").replace("-", "").replace(" ", "")

    if marketplace in {"wb", "wildberries"}:
        values = {
            "fbs": "FBS",
            "fbw": "FBW",
            "dbs": "DBS",
            "edbs": "DBS",
            "dbspickuppoint": "DBS",
            "dbw": "DBW",
        }
        first = raw.split(",", 1)[0].strip()
        return values.get(folded) or values.get(first.casefold().replace(" ", ""))

    if marketplace == "ozon":
        values = {
            "fbo": "FBO",
            "fbs": "FBS",
            "realfbs": "realFBS",
            "rfbs": "realFBS",
            "fbp": "FBP",
        }
        return values.get(folded)

    if marketplace in {"yam", "yandex", "yandex_market", "yandex market"}:
        values = {
            "fby": "FBY",
            "fbs": "FBS",
            "express": "EXPRESS",
            "dbs": "DBS",
            "laas": "LAAS",
        }
        return values.get(folded)
    return None


def _normalize_variant(marketplace: str, value: Any) -> str | None:
    if marketplace not in {"wb", "wildberries"} or not isinstance(value, str):
        return None
    folded = value.strip().casefold().replace("_", "").replace("-", "").replace(" ", "")
    return {
        "edbs": "EDBS",
        "dbspickuppoint": "DBS_PICKUP_POINT",
    }.get(folded)


def _is_wb_operation(source_operation: str | None, route_fragment: str) -> bool:
    if not source_operation:
        return False
    is_prefix = route_fragment.endswith("/")
    route = route_fragment.casefold().rstrip("/")
    for operation in source_operation.split(" | "):
        path = operation.strip().split()[-1].split("?", 1)[0].casefold().rstrip("/")
        if is_prefix:
            if path.startswith(route + "/"):
                return True
        elif path == route:
            return True
    return False


def _ozon_operation_model(source_operation: str | None) -> str | None:
    if not source_operation:
        return None
    operation = source_operation.casefold()
    if "/v3/posting/fbo/" in operation or "/v2/posting/fbo/" in operation:
        return "FBO"
    if (
        "/api/fbp/" in operation
        or "/v1/posting/fbp/" in operation
        or "/v1/fbp/" in operation
        or "api-fbp.ozon.ru" in operation
        or operation.startswith("fbp api ")
    ):
        return "FBP"
    return None


def resolve_fulfillment_model(
    marketplace: str,
    row: dict[str, Any],
    *,
    source_operation: str | None = None,
    campaign_placement: str | None = None,
) -> FulfillmentModelResolution:
    """Resolve a seller fulfillment model only from documented signals.

    ``source_operation`` must identify the vendor operation that produced the
    row. Ozon's shared ``/posting/fbs/`` family does not by itself distinguish
    FBS from realFBS. Yandex order-level ``programType`` is the exact signal;
    campaign ``placementType=FBS`` remains ambiguous because it covers EXPRESS.
    For Wildberries EDBS and pickup-point delivery are variants of DBS.
    """
    raw = row.get("raw") if isinstance(row.get("raw"), dict) else {}
    payload = {**raw, **row}
    market_key = marketplace.strip().casefold()
    exact: list[tuple[str, str | None, str, str]] = []
    ambiguous: list[str] = []
    unrecognized: list[str] = []
    signal_fields: tuple[str, ...] = ()

    if market_key in {"wb", "wildberries"}:
        # The pinned seller contract confirms `deliveryType`; similarly named
        # fields are not treated as equivalent without vendor evidence.
        signal_fields = ("deliveryType",)
        for field in signal_fields:
            value = payload.get(field)
            if value in (None, ""):
                continue
            model = _normalize_model("wb", value)
            variant = _normalize_variant("wb", value)
            if model:
                exact.append((model, variant, field, str(value)))
            else:
                unrecognized.append(f"{field}={value!r}")

        for field in ("delivery_type", "deliveryMethod", "delivery_method"):
            value = payload.get(field)
            if value not in (None, ""):
                unrecognized.append(f"{field}={value!r} (unverified model field)")

        if _is_wb_operation(source_operation, "/api/v3/dbw/orders/"):
            exact.append(("DBW", None, "operation", source_operation or ""))
        if _is_wb_operation(source_operation, "/api/v3/click-collect/orders/"):
            exact.append(("IN_STORE_PICKUP", None, "operation", source_operation or ""))
        if _is_wb_operation(source_operation, "/api/v3/dbs/") and not any(
            model == "DBS" for model, _variant, _field, _value in exact
        ):
            exact.append(("DBS", None, "operation", source_operation or ""))
        if _is_wb_operation(source_operation, "/api/v3/orders"):
            exact.append(("FBS", None, "operation", source_operation or ""))
        if _is_wb_operation(source_operation, "/api/v1/supplier/orders"):
            warehouse_type = payload.get("warehouseType")
            if warehouse_type not in (None, ""):
                ambiguous.append(
                    "Statistics warehouseType does not distinguish FBS, DBS, DBW, "
                    "Click&Collect, or FBW order context"
                )

    elif market_key == "ozon":
        # Only the canonical delivery_schema value is accepted as vendor
        # evidence. Generic names such as `model`, `scheme`, and
        # `sellingProgram` are not treated as Ozon contract fields here.
        signal_fields = ("delivery_schema",)
        for field in signal_fields:
            value = payload.get(field)
            if value in (None, ""):
                continue
            model = _normalize_model("ozon", value)
            if model:
                exact.append((model, None, field, str(value)))
            else:
                unrecognized.append(f"{field}={value!r}")
        operation_model = _ozon_operation_model(source_operation)
        if operation_model:
            exact.append((operation_model, None, "operation", source_operation or ""))
        elif source_operation and "/posting/fbs/" in source_operation.casefold():
            if not exact:
                ambiguous.append("shared FBS posting operation may contain FBS and realFBS")
            elif not any(model in {"FBS", "realFBS"} for model, _variant, _field, _value in exact):
                ambiguous.append("shared FBS posting operation conflicts with the explicit delivery_schema")

    elif market_key in {"yam", "yandex", "yandex_market", "yandex market"}:
        signal_fields = ("programType", "program_type")
        for field in signal_fields:
            value = payload.get(field)
            if value in (None, ""):
                continue
            model = _normalize_model("yam", value)
            if model:
                exact.append((model, None, field, str(value)))
            else:
                unrecognized.append(f"{field}={value!r}")

        placement = campaign_placement or payload.get("placementType") or payload.get("placement_type")
        placement_model = _normalize_model("yam", placement)
        if placement_model in {"FBY", "DBS", "LAAS"}:
            exact.append((placement_model, None, "campaign.placementType", str(placement)))
        elif placement_model == "FBS" and not any(
            model in {"FBS", "EXPRESS"} for model, _variant, _field, _value in exact
        ):
            ambiguous.append("campaign placementType=FBS represents FBS or EXPRESS")

    source_platform_value = payload.get("sourcePlatform") or payload.get("source_platform")
    source_platform = str(source_platform_value) if source_platform_value not in (None, "") else None

    # A route is a transport/delivery field. WB deliveryType/deliveryMethod
    # are model signals, so they are intentionally not copied into this field.
    delivery_route_value = None
    if market_key in {"yam", "yandex", "yandex_market", "yandex market"}:
        delivery = payload.get("delivery")
        if isinstance(delivery, dict):
            delivery_route_value = delivery.get("type")
    elif market_key == "ozon":
        delivery = payload.get("delivery_method")
        if isinstance(delivery, dict):
            delivery_route_value = delivery.get("name") or delivery.get("type")
    delivery_route = str(delivery_route_value) if delivery_route_value not in (None, "") else None

    vendor_model_value = None
    for field in signal_fields:
        value = payload.get(field)
        if value not in (None, ""):
            vendor_model_value = str(value)
            break
    if market_key in {"wb", "wildberries"} and vendor_model_value is None:
        for field in ("delivery_type", "deliveryMethod", "delivery_method"):
            value = payload.get(field)
            if value not in (None, ""):
                vendor_model_value = str(value)
                break

    unique_models = {model for model, _variant, _field, _value in exact}
    unique_variants = {variant for _model, variant, _field, _value in exact if variant}
    if len(unique_models) > 1 or len(unique_variants) > 1:
        evidence = "; ".join(
            f"{field}={value!r}→{model}{('/' + variant) if variant else ''}"
            for model, variant, field, value in exact
        )
        return FulfillmentModelResolution(
            None, "AMBIGUOUS", evidence, source_platform, delivery_route,
            None, vendor_model_value, source_operation,
        )
    if ambiguous or (unrecognized and exact):
        exact_note = "; ".join(
            f"{field}={value!r}→{model}{('/' + variant) if variant else ''}"
            for model, variant, field, value in exact
        )
        evidence = "; ".join(([exact_note] if exact_note else []) + ambiguous + unrecognized)
        return FulfillmentModelResolution(
            None, "AMBIGUOUS", evidence, source_platform, delivery_route,
            None, vendor_model_value, source_operation,
        )
    if exact:
        model, variant, field, value = exact[0]
        if field == "operation":
            evidence = f"operation={value}"
            resolution = "CONTEXT_DERIVED"
        else:
            evidence = f"{source_operation or 'payload'}#{field}={value!r}"
            resolution = "EXACT"
        if variant:
            evidence = f"{evidence}; variant={variant}"
        return FulfillmentModelResolution(
            model, resolution, evidence, source_platform, delivery_route,
            variant, value, source_operation,
        )
    if unrecognized:
        return FulfillmentModelResolution(
            None, "UNKNOWN", "; ".join(unrecognized), source_platform, delivery_route,
            None, vendor_model_value, source_operation,
        )
    return FulfillmentModelResolution(
        None, "UNKNOWN", None, source_platform, delivery_route,
        None, vendor_model_value, source_operation,
    )


def adapter_sales_model(resolution: FulfillmentModelResolution, marketplace: str) -> str | None:
    """Return the legacy adapter label without changing canonical dimensions."""
    model = resolution.fulfillment_model
    if model is None:
        return None
    market_key = marketplace.strip().casefold()
    if market_key in {"wb", "wildberries"}:
        if resolution.fulfillment_variant == "EDBS":
            return "edbs"
        if resolution.fulfillment_variant == "DBS_PICKUP_POINT":
            return "dbs_pickup_point"
        return {
            "FBW": "fbw",
            "FBS": "fbs",
            "DBS": "dbs",
            "DBW": "dbw",
            "IN_STORE_PICKUP": "c_and_c",
        }.get(model)
    if market_key == "ozon":
        return model.casefold()
    if market_key in {"yam", "yandex", "yandex_market", "yandex market"}:
        return model
    return None