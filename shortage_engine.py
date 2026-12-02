"""Project material availability for work orders and compare one expedite."""

import argparse
import csv
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path


@dataclass(frozen=True)
class PurchaseOrder:
    po_line_id: str
    component_id: str
    open_qty: int
    original_due_date: date
    expected_receipt_date: date

    @property
    def slippage_days(self):
        return (self.expected_receipt_date - self.original_due_date).days


@dataclass(frozen=True)
class WorkOrder:
    work_order_id: str
    assembly_id: str
    build_date: date
    build_qty: int


@dataclass(frozen=True)
class Receipt:
    receipt_date: date
    component_id: str
    quantity: int


@dataclass(frozen=True)
class Expedite:
    po_line_id: str
    quantity: int
    receipt_date: date
    cost: Decimal


@dataclass(frozen=True)
class ComponentAllocation:
    required: int
    allocated: int

    @property
    def shortfall(self):
        return self.required - self.allocated


@dataclass(frozen=True)
class WorkOrderResult:
    order: WorkOrder
    supported: int
    shortages: dict[str, int]
    allocations: dict[str, ComponentAllocation] = field(default_factory=dict)

    @property
    def at_risk(self):
        return self.order.build_qty - self.supported


def calendar_date(value):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() == value:
            return parsed
    except ValueError:
        pass
    raise ValueError(f"expected a valid YYYY-MM-DD date, got {value!r}")


def quantity(value, minimum=1):
    if not value.isascii() or not value.isdecimal() or int(value) < minimum:
        raise ValueError(f"expected a whole quantity of at least {minimum}, got {value!r}")
    return int(value)


def estimated_cost(value):
    try:
        cost = Decimal(value)
    except InvalidOperation:
        raise ValueError(f"invalid estimated cost {value!r}") from None
    if not cost.is_finite() or cost < 0:
        raise ValueError("estimated cost must be finite and nonnegative")
    return cost


def read_rows(path, columns, key_columns, parse_row):
    """Read a CSV with unique nonblank keys and attach row context to errors."""
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle, strict=True)
        header = reader.fieldnames or []
        if len(header) != len(set(header)) or not set(columns).issubset(header):
            raise ValueError(f"{path}: expected unique headers including {', '.join(columns)}")
        rows = {}
        for row in reader:
            try:
                if None in row or any(value is None for value in row.values()):
                    raise ValueError("row does not match the header column count")
                values = {column: row[column].strip() for column in columns}
                for column, value in values.items():
                    if not value:
                        raise ValueError(f"{column} must not be blank")
                key = tuple(values[column] for column in key_columns)
                if key in rows:
                    raise ValueError(f"duplicate {' / '.join(key_columns)} {' / '.join(key)}")
                rows[key] = parse_row(**values)
            except ValueError as error:
                raise ValueError(f"{path}:{reader.line_num}: {error}") from None
    return rows


def load_inputs(data_dir, start_date):
    inventory = read_rows(
        data_dir / "inventory.csv", ("component_id", "on_hand_qty"), ("component_id",),
        lambda component_id, on_hand_qty: quantity(on_hand_qty, minimum=0),
    )
    purchase_orders = read_rows(
        data_dir / "purchase_orders.csv",
        ("po_line_id", "component_id", "open_qty", "original_due_date", "expected_receipt_date"),
        ("po_line_id",),
        lambda po_line_id, component_id, open_qty, original_due_date, expected_receipt_date:
            PurchaseOrder(po_line_id, component_id, quantity(open_qty),
                          calendar_date(original_due_date), calendar_date(expected_receipt_date)),
    )
    bom_rows = read_rows(
        data_dir / "bom.csv", ("assembly_id", "component_id", "qty_per_assembly"),
        ("assembly_id", "component_id"),
        lambda assembly_id, component_id, qty_per_assembly: quantity(qty_per_assembly),
    )
    work_orders = read_rows(
        data_dir / "work_orders.csv", ("work_order_id", "assembly_id", "build_date", "build_qty"),
        ("work_order_id",),
        lambda work_order_id, assembly_id, build_date, build_qty:
            WorkOrder(work_order_id, assembly_id, calendar_date(build_date), quantity(build_qty)),
    )

    bom = defaultdict(dict)
    for (assembly, component), units_per_assembly in bom_rows.items():
        bom[assembly][component] = units_per_assembly
    for po in purchase_orders.values():
        if po.expected_receipt_date < start_date:
            raise ValueError(f"{po.po_line_id}: expected receipt date precedes inventory start {start_date}")
    for order in work_orders.values():
        if order.assembly_id not in bom:
            raise ValueError(f"{order.work_order_id}: missing BOM for {order.assembly_id}")
        if order.build_date < start_date:
            raise ValueError(f"{order.work_order_id}: build date precedes inventory start {start_date}")

    return ({key[0]: units for key, units in inventory.items()},
            {key[0]: po for key, po in purchase_orders.items()}, bom, list(work_orders.values()))


def po_receipts(po, expedite=None):
    """Return the receipt portions for one PO after scenario validation."""
    if expedite is None or expedite.po_line_id != po.po_line_id:
        return [Receipt(po.expected_receipt_date, po.component_id, po.open_qty)]

    receipts = [Receipt(expedite.receipt_date, po.component_id, expedite.quantity)]
    remaining = po.open_qty - expedite.quantity
    if remaining:
        receipts.append(Receipt(po.expected_receipt_date, po.component_id, remaining))
    return receipts


def plan_receipts(purchase_orders, start_date, expedite=None):
    """Create projected receipts, splitting the selected PO for an expedite."""
    if expedite:
        po = purchase_orders.get(expedite.po_line_id)
        if po is None:
            raise ValueError(f"unknown PO line {expedite.po_line_id!r}")
        if not 1 <= expedite.quantity <= po.open_qty:
            raise ValueError(f"{po.po_line_id}: expedite quantity must be between 1 and {po.open_qty} (open quantity)")
        if not start_date <= expedite.receipt_date < po.expected_receipt_date:
            raise ValueError(f"{po.po_line_id}: expedite date must be on or after {start_date} "
                             f"and before {po.expected_receipt_date}")

    receipts = [receipt for po in purchase_orders.values() for receipt in po_receipts(po, expedite)]
    return sorted(receipts, key=lambda receipt: receipt.receipt_date)


def calculate(inventory, bom, work_orders, receipts):
    """Snapshot material support on each build date in allocation order."""
    balances = defaultdict(int, inventory)
    remaining_receipts = iter(receipts)
    receipt = next(remaining_receipts, None)
    results = []
    for order in sorted(work_orders, key=lambda order: (order.build_date, order.work_order_id)):
        while receipt is not None and receipt.receipt_date <= order.build_date:
            balances[receipt.component_id] += receipt.quantity
            receipt = next(remaining_receipts, None)

        supported = order.build_qty
        shortages = {}
        allocations = {}
        for component, units_per_assembly in sorted(bom[order.assembly_id].items()):
            required = order.build_qty * units_per_assembly
            allocated = min(required, max(0, balances[component]))
            allocation = ComponentAllocation(required, allocated)
            allocations[component] = allocation
            if allocation.shortfall:
                shortages[component] = allocation.shortfall
            supported = min(supported, allocated // units_per_assembly)
            # A negative balance reserves future receipts for earlier unmet demand.
            balances[component] -= required

        results.append(WorkOrderResult(order, supported, shortages, allocations))
    return results


def write_shortages(path, results):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(("work_order_id", "build_date", "blocking_component", "component_units_short"))
        for result in results:
            for component, units in result.shortages.items():
                writer.writerow((result.order.work_order_id, result.order.build_date, component, units))


def print_comparison(baseline, scenario=None):
    print("\nWork order / build date       Build  Base on time  Base at risk", end="")
    print("  Exp. on time  Exp. at risk  Recovered" if scenario is not None else "")

    def print_row(label, build, base_supported, base_risk, expedited=None):
        print(f"{label:<29} {build:>5} {base_supported:>13} {base_risk:>13}", end="")
        if expedited is not None:
            supported, risk = expedited
            print(f" {supported:>13} {risk:>13} {supported - base_supported:>10}", end="")
        print()

    scenario_results = {} if scenario is None else {
        result.order.work_order_id: (result.supported, result.at_risk) for result in scenario
    }
    for result in baseline:
        order = result.order
        print_row(f"{order.work_order_id} / {order.build_date}", order.build_qty,
                  result.supported, result.at_risk, scenario_results.get(order.work_order_id))
    expedited_totals = None
    if scenario is not None:
        expedited_totals = (sum(result.supported for result in scenario),
                            sum(result.at_risk for result in scenario))
    print_row("Total", sum(result.order.build_qty for result in baseline),
              sum(result.supported for result in baseline),
              sum(result.at_risk for result in baseline), expedited_totals)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data/demo"),
                        help="directory containing the four CSV inputs (default: data/demo)")
    parser.add_argument("--start-date", default="2027-01-04",
                        help="inventory snapshot date, YYYY-MM-DD (default: 2027-01-04)")
    parser.add_argument("--shortage-report", type=Path, default=Path("baseline_shortages.csv"),
                        help="baseline CSV output path (default: baseline_shortages.csv)")
    parser.add_argument("--expedite", nargs=4, metavar=("PO_LINE_ID", "QTY", "DATE", "COST"),
                        action="append", help="one partial or full expedite with estimated USD cost")
    args = parser.parse_args(argv)
    try:
        start_date = calendar_date(args.start_date)
        inventory, purchase_orders, bom, work_orders = load_inputs(args.data_dir, start_date)
        baseline = calculate(inventory, bom, work_orders, plan_receipts(purchase_orders, start_date))
        scenario = None
        if args.expedite:
            if len(args.expedite) != 1:
                raise ValueError("supply --expedite at most once")
            po_line_id, units, receipt_date, cost = args.expedite[0]
            expedite = Expedite(po_line_id, quantity(units), calendar_date(receipt_date),
                                estimated_cost(cost))
            receipts = plan_receipts(purchase_orders, start_date, expedite)
            scenario = calculate(inventory, bom, work_orders, receipts)

        input_paths = [args.data_dir / name for name in
                       ("inventory.csv", "purchase_orders.csv", "bom.csv", "work_orders.csv")]
        if any(args.shortage_report.resolve() == path.resolve() or
               (args.shortage_report.exists() and args.shortage_report.samefile(path))
               for path in input_paths):
            raise ValueError("shortage report must use a different path from the inputs")
        write_shortages(args.shortage_report, baseline)
    except (OSError, ValueError, csv.Error) as error:
        parser.error(str(error))

    print("PO slippage (calendar days)")
    for po in purchase_orders.values():
        print(f"  {po.po_line_id} {po.component_id}: {po.slippage_days:+d} days "
              f"({po.original_due_date} -> {po.expected_receipt_date})")
    if scenario is not None:
        po = purchase_orders[expedite.po_line_id]
        print(f"\nExpedite {po.po_line_id}: {expedite.quantity} units on {expedite.receipt_date}, "
              f"estimated cost ${expedite.cost:,.2f}")
        print(f"  {po.open_qty - expedite.quantity} units remain on {po.expected_receipt_date}")
    print_comparison(baseline, scenario)
    print(f"\nBaseline shortage CSV: {args.shortage_report}")


if __name__ == "__main__":
    main()
