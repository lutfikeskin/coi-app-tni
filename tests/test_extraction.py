from policyextract.pipeline.extraction_assembly import apply_auto_liability_rules


class TestExtractionLogic:
    def test_apply_auto_liability_csl_dominance(self):
        """Verify CSL Supremacy rule prunes split limits."""
        coverages = [
            {
                "family": "auto_liability",
                "limit_structure": "csl",
                "combined_single_limit": 1000000,
            },
            {
                "family": "auto_liability",
                "limit_structure": "split",
                "per_person": 100000,
                "per_accident": 300000,
            },
            {
                "family": "general_liability",
                "limit_structure": "per_occurrence",
                "per_occurrence": 1000000,
            },
        ]

        apply_auto_liability_rules(coverages, "commercial_auto")

        assert len(coverages) == 2
        families = [c["family"] for c in coverages]
        structures = [c["limit_structure"] for c in coverages]

        assert "auto_liability" in families
        assert "general_liability" in families
        assert "split" not in structures
        assert "csl" in structures

    def test_apply_auto_liability_ignore_non_auto(self):
        """Verify logic doesn't touch GL policies."""
        coverages = [
            {"family": "auto_liability", "limit_structure": "split"},
            {"family": "general_liability", "limit_structure": "per_occurrence"},
        ]

        apply_auto_liability_rules(coverages, "general_liability")

        assert len(coverages) == 2
