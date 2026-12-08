"""Route-category regression tests for conditional finance cashflows."""


def test_rights_acquisition_can_include_a_conditional_royalty():
    from radar.commercial.cashflow_engine import ROUTE_CATEGORIES

    assert "royalty" in ROUTE_CATEGORIES["rights_acquisition"]
