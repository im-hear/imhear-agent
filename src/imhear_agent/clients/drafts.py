"""Pure Spring v1 draft mapping. Authentication and transport stay with the caller."""

from collections.abc import Mapping

from imhear_agent.schemas import Draft, TradingRequest


def draft_body(request: TradingRequest) -> dict[str, str]:
    """Project complete terms only, without account, user query or decision data."""
    request = TradingRequest.model_validate(request)
    if request.input_prompt() is not None:
        raise ValueError("Incomplete draft request")
    terms = request.model_dump(include={"side", "order_type", "limit_price"}, exclude_none=True)
    return {"symbol": request.context.symbol, "quantity": str(request.quantity), **terms}


def parse_draft(request: TradingRequest, data: Mapping[str, object]) -> Draft:
    """Bind the server draft to the requested terms and expose only the draft projection."""
    expected = draft_body(request)
    if (
        not isinstance(data, Mapping)
        or type(data.get("version")) is not int
        or data["version"] != 1
        or data.get("status") != "DRAFT"
        or any(data.get(key) != value for key, value in expected.items())
        or data.get("limitPrice") != request.limit_price
    ):
        raise ValueError("Unexpected Spring draft response")
    return Draft.model_validate(
        {
            "draftId": data.get("draftId"),
            "side": request.side,
            "quantity": request.quantity,
            "orderType": request.order_type,
            "limitPrice": request.limit_price,
        }
    )
