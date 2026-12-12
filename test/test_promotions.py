import json
from datetime import date, datetime
from pathlib import Path

import pytest

from backend.inventory_app import promotions


FIXTURES = json.loads((Path(__file__).parent / "fixtures" / "promotion_cases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", FIXTURES["cases"], ids=lambda case: case["id"])
def test_promotion_examples(case):
    data, expected = case["input"], case["expected"]
    if case["type"] == "comparison":
        comparison = json.loads(json.dumps(promotions.compare(**data), default=str))
        assert comparison["recommendation"] == expected["recommendation"]
        for offer, details in expected["offers"].items():
            assert {key: comparison["offers"][offer][key] for key in details} == details
        return

    today = datetime.fromisoformat(FIXTURES["defaults"]["as_of"]).date()
    products = []
    for product in data["products"]:
        lots = [
            {**lot, "expires_on": date.fromisoformat(lot["expires_on"]) if lot["expires_on"] else None}
            for lot in product["lots"]
        ]
        available = sum(lot["remaining_quantity"] for lot in lots if lot["expires_on"] is None or lot["expires_on"] >= today)
        products.append({"id": product["product_id"], "name": "", "long_unsold": product["long_unsold"],
                         "lots": lots, "sellable_quantity": available})
    candidates = json.loads(json.dumps(promotions.candidates(products), default=str))
    assert len(candidates) == len(expected["candidates"])
    for row, details in zip(candidates, expected["candidates"], strict=True):
        assert {key: row[key] for key in details} == details
