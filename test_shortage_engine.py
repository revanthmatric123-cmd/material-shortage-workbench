import csv
import shutil
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from shortage_engine import (
    ComponentAllocation, Expedite, PurchaseOrder, Receipt, WorkOrder, calculate, load_inputs,
    plan_receipts, write_shortages,
)


DEMO = Path(__file__).parent / "data" / "demo"
START = date(2027, 1, 4)
BUILD = date(2027, 1, 6)
LATE = date(2027, 1, 8)


class DemoTests(unittest.TestCase):
    def setUp(self):
        self.inventory, self.purchase_orders, self.bom, self.orders = load_inputs(DEMO, START)

    def project(self, expedite=None):
        receipts = plan_receipts(self.purchase_orders, START, expedite)
        return calculate(self.inventory, self.bom, self.orders, receipts)[0]

    def test_baseline_and_shortage_csv(self):
        result = self.project()
        self.assertEqual(result.order.work_order_id, "WO-001")
        self.assertEqual((result.supported, result.at_risk), (0, 40))
        self.assertEqual(result.shortages, {"BUSHING": 40})
        self.assertEqual(self.purchase_orders["PO-101"].slippage_days, 12)
        self.assertEqual(self.purchase_orders["PO-102"].slippage_days, 2)
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "shortages.csv"
            write_shortages(report, [result])
            with report.open(newline="", encoding="utf-8") as handle:
                self.assertEqual(list(csv.DictReader(handle)), [{
                    "work_order_id": "WO-001",
                    "build_date": "2027-01-06",
                    "blocking_component": "BUSHING",
                    "component_units_short": "40",
                }])

    def test_component_allocations_include_covered_and_blocking_parts(self):
        baseline = self.project()
        self.assertEqual(baseline.allocations, {
            "BRACKET": ComponentAllocation(required=40, allocated=40),
            "BUSHING": ComponentAllocation(required=40, allocated=0),
        })
        scenario = self.project(Expedite("PO-102", 20, BUILD, Decimal("90")))
        self.assertEqual(scenario.allocations["BUSHING"],
                         ComponentAllocation(required=40, allocated=20))

    def test_expedite_20(self):
        result = self.project(Expedite("PO-102", 20, BUILD, Decimal("90")))
        self.assertEqual((result.supported, result.at_risk), (20, 20))
        self.assertEqual(result.shortages, {"BUSHING": 20})

    def test_expedite_40_preserves_remaining_receipt(self):
        expedite = Expedite("PO-102", 40, BUILD, Decimal("180"))
        result = self.project(expedite)
        self.assertEqual((result.supported, result.at_risk), (40, 0))
        self.assertEqual(result.shortages, {})
        receipts = plan_receipts(self.purchase_orders, START, expedite)
        self.assertEqual([receipt for receipt in receipts if receipt.component_id == "BUSHING"],
                         [Receipt(BUILD, "BUSHING", 40), Receipt(LATE, "BUSHING", 60)])
        self.assertEqual(self.project().supported, 0)

    def test_oversized_expedite(self):
        with self.assertRaisesRegex(ValueError, "PO-102.*open quantity"):
            self.project(Expedite("PO-102", 101, BUILD, Decimal("180")))

    def test_invalid_csv_inputs(self):
        cases = [
            ("inventory.csv", "BUSHING,0", "BUSHING,0\nBUSHING,1", "duplicate component_id"),
            ("work_orders.csv", "2027-01-06", "2027-02-30", "valid YYYY-MM-DD date"),
            ("work_orders.csv", "SUSPENSION-ASSEMBLY", "UNKNOWN", "missing BOM"),
        ]
        for filename, original, replacement, message in cases:
            with self.subTest(message=message), tempfile.TemporaryDirectory() as directory:
                data = Path(directory) / "inputs"
                shutil.copytree(DEMO, data)
                path = data / filename
                path.write_text(path.read_text().replace(original, replacement))
                with self.assertRaisesRegex(ValueError, message):
                    load_inputs(data, START)


class AllocationTests(unittest.TestCase):
    def test_earlier_work_order_keeps_priority_over_later_receipt(self):
        orders = [WorkOrder("WO-002", "KIT", LATE, 10), WorkOrder("WO-001", "KIT", BUILD, 10)]
        results = calculate({"PART": 6}, {"KIT": {"PART": 1}}, orders,
                            [Receipt(LATE, "PART", 7)])
        self.assertEqual([(result.order.work_order_id, result.supported) for result in results],
                         [("WO-001", 6), ("WO-002", 3)])
        self.assertEqual(results[1].shortages, {"PART": 7})

    def test_same_day_uses_id_order_and_rounds_down(self):
        orders = [WorkOrder("WO-002", "KIT", BUILD, 2), WorkOrder("WO-001", "KIT", BUILD, 2)]
        results = calculate({"PART": 3}, {"KIT": {"PART": 2}}, orders, [])
        self.assertEqual([(result.order.work_order_id, result.supported) for result in results],
                         [("WO-001", 1), ("WO-002", 0)])
        self.assertEqual(results[0].shortages, {"PART": 1})

    def test_expedite_one_of_two_blockers_recovers_nothing(self):
        orders = [WorkOrder("WO-001", "KIT", BUILD, 10)]
        bom = {"KIT": {"A": 1, "B": 1}}
        purchase_orders = {"PO-A": PurchaseOrder("PO-A", "A", 10, BUILD, LATE)}
        baseline = calculate({}, bom, orders, plan_receipts(purchase_orders, START))[0]
        expedite = Expedite("PO-A", 10, BUILD, Decimal("20"))
        scenario = calculate({}, bom, orders, plan_receipts(purchase_orders, START, expedite))[0]
        self.assertEqual(baseline.shortages, {"A": 10, "B": 10})
        self.assertEqual(scenario.shortages, {"B": 10})
        self.assertEqual((baseline.at_risk, scenario.at_risk), (10, 10))
        self.assertEqual(scenario.supported - baseline.supported, 0)


if __name__ == "__main__":
    unittest.main()
