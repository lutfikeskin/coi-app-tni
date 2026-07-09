import pyarrow as pa

from views.edit_dialog import history_changes_dataframe


def test_history_changes_dataframe_serializes_collection_values_for_arrow():
    dataframe = history_changes_dataframe(
        [
            {
                "field": "insured_name",
                "old_value": "Old Insured",
                "new_value": "New Insured",
            },
            {
                "field": "vehicles",
                "old_value": [("VINOLD123456", "2019", "Ford")],
                "new_value": [("VINNEW123456", "2020", "Ford")],
            },
        ]
    )

    assert dataframe["old_value"].tolist() == [
        "Old Insured",
        "[('VINOLD123456', '2019', 'Ford')]",
    ]
    assert dataframe["new_value"].tolist() == [
        "New Insured",
        "[('VINNEW123456', '2020', 'Ford')]",
    ]
    pa.Table.from_pandas(dataframe)
