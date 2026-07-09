from modules.extraction.product_profiles import get_product_profile, registered_product_types


def test_auto_product_profiles_are_registered_and_scope_schemas():
    assert set(registered_product_types()) == {"personal_auto", "commercial_auto"}
    personal = get_product_profile("personal_auto")
    commercial = get_product_profile("commercial_auto")
    assert personal is not None and commercial is not None
    assert "compliance" not in personal.response_schema("full_policy")["properties"]
    assert "compliance" in commercial.response_schema("full_policy")["properties"]


def test_unregistered_products_are_not_certified_profiles():
    assert get_product_profile("workers_comp") is None
