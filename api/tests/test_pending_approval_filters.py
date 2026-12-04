import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location(
    "pending_filters", Path(__file__).resolve().parents[1] / "commercial/workflows/approvals/routers/pending_filters.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class PendingFiltersTest(unittest.TestCase):
    def test_search_and_filter_apply_before_pagination(self):
        approvals = [
            {"id": i, "submitted_at": f"2025-01-{i:02}", "expense": {"vendor": "Target" if i > 10 else "Other", "category": "Travel", "notes": "", "amount": i}}
            for i in range(1, 16)
        ]
        page, total = module.filter_pending_expenses(approvals, "target", "travel", 12, None, "amount", "asc", 1, 2)
        self.assertEqual(total, 4)
        self.assertEqual([a["id"] for a in page], [13, 14])

    def test_zero_max_and_invalid_sort(self):
        approvals = [{"submitted_at": "2025", "expense": {"amount": 1}}]
        self.assertEqual(module.filter_pending_expenses(approvals, None, None, None, 0, "amount", "asc", 0, 10), ([], 0))
        with self.assertRaises(ValueError):
            module.filter_pending_expenses(approvals, None, None, None, None, "bad", "asc", 0, 10)


if __name__ == "__main__":
    unittest.main()
