import json
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from backend.inventory_app import risk


FIXTURES = json.loads((Path(__file__).parent / "fixtures" / "risk_cases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", FIXTURES["cases"], ids=lambda case: case["id"])
def test_risk_examples(case):
    data, expected = case["input"], case["expected"]
    defaults = FIXTURES["defaults"]
    today = datetime.fromisoformat(data.get("as_of", defaults["as_of"])).date()
    start = today - timedelta(days=7)
    confirmed = sum(
        start <= date.fromisoformat(day) < today
        for day in data.get("confirmed_sales_dates", defaults["confirmed_sales_dates"])
    )
    observed = sum(quantity for day, quantity in data["sales_by_date"].items() if start <= date.fromisoformat(day) < today)

    lots = []
    for record in data["lots"]:
        lot = {**defaults["lot"], **record}
        lot["registered_on"] = date.fromisoformat(lot["registered_on"])
        lot["expires_on"] = date.fromisoformat(lot["expires_on"]) if lot["expires_on"] else None
        lots.append(lot)
    lots.sort(key=lambda row: (row["expires_on"] is None, row["expires_on"] or date.max, row.get("recorded_at_utc", ""), row["id"]))

    raw = risk.assess({}, lots, observed, confirmed, today)
    result = json.loads(json.dumps(raw, default=str))
    result_lots = {lot["id"]: lot for lot in result["lots"]}
    assert set(result_lots) == set(expected["lots"])
    for lot_id, expected_fields in expected["lots"].items():
        assert {name: result_lots[lot_id][name] for name in expected_fields} == expected_fields
    assert {name: result[name] for name in expected if name != "lots"} == {name: value for name, value in expected.items() if name != "lots"}
