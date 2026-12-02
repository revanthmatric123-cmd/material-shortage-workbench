"""Streamlit planner workflow for the bundled fictional demo."""

import csv
from datetime import date
from io import StringIO
from pathlib import Path

import streamlit as st

from shortage_engine import Expedite, calculate, estimated_cost, load_inputs, plan_receipts, po_receipts


DEMO_DIR = Path(__file__).resolve().parent / "data" / "demo"
START = date(2027, 1, 4)
DEMO_RECEIPT = date(2027, 1, 6)
FORM_KEYS = ("expedite_po", "expedite_qty", "expedite_date", "expedite_cost")


def comparison_rows(baseline, scenario=None):
    revised = {result.order.work_order_id: result for result in scenario or []}
    rows = []
    for base in baseline:
        order = base.order
        row = {
            "Work order": order.work_order_id,
            "Build date": order.build_date.isoformat(),
            "Build qty": order.build_qty,
            "Baseline on time": base.supported,
            "Baseline at risk": base.at_risk,
        }
        if scenario is not None:
            result = revised[order.work_order_id]
            row.update({
                "Scenario on time": result.supported,
                "Scenario at risk": result.at_risk,
                "Recovered": result.supported - base.supported,
            })
        rows.append(row)
    return rows


def comparison_csv(rows):
    output = StringIO()
    writer = csv.DictWriter(output, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def reset_scenario():
    for key in (*FORM_KEYS, "scenario"):
        st.session_state.pop(key, None)


def scenario_form(inventory, purchase_orders, bom, orders):
    st.subheader("Test an expedite")
    st.caption("Move part of one PO to an earlier date. Enter your own USD estimate.")
    with st.form("expedite"):
        columns = st.columns(4)
        with columns[0]:
            po_id = st.selectbox(
                "PO line", list(purchase_orders), index=list(purchase_orders).index("PO-102"),
                format_func=lambda po_id: f"{po_id} · {purchase_orders[po_id].component_id}",
                key=FORM_KEYS[0],
            )
        with columns[1]:
            units = st.number_input("Expedite quantity", value=40, step=1, key=FORM_KEYS[1])
        with columns[2]:
            receipt_date = st.date_input("New receipt date", value=DEMO_RECEIPT, key=FORM_KEYS[2])
        with columns[3]:
            cost = st.number_input(
                "Estimated cost (USD)", value=180.0, step=1.0, format="%.2f", key=FORM_KEYS[3]
            )
        submitted = st.form_submit_button("Run scenario", type="primary")
    if submitted:
        st.session_state.pop("scenario", None)
        try:
            if units is None or receipt_date is None or cost is None:
                raise ValueError("Enter a quantity, receipt date, and estimated cost.")
            expedite = Expedite(po_id, units, receipt_date, estimated_cost(str(cost)))
            receipts = plan_receipts(purchase_orders, START, expedite)
            results = calculate(inventory, bom, orders, receipts)
            st.session_state.scenario = (expedite, results)
        except ValueError as error:
            st.error(str(error))
    st.button("Reset scenario", on_click=reset_scenario)


def show_comparison(baseline, scenario, expedite):
    st.subheader("Work-order comparison")
    baseline_supported = sum(result.supported for result in baseline)
    if scenario is not None:
        metrics = st.columns(2)
        recovered = sum(result.supported for result in scenario) - baseline_supported
        metrics[0].metric("Assemblies recovered", recovered)
        metrics[1].metric("User-entered expedite estimate", f"${expedite.cost:,.2f}")
    rows = comparison_rows(baseline, scenario)
    st.dataframe(rows, hide_index=True, width="stretch")
    st.download_button(
        "Download comparison CSV", comparison_csv(rows), "work_order_comparison.csv",
        mime="text/csv", on_click="ignore",
    )


def show_details(baseline, scenario, inventory, purchase_orders):
    with st.expander("Inventory and PO drill-down", expanded=True):
        st.markdown("**Component coverage by build date**")
        st.dataframe([
            {
                "Plan": label,
                "Work order": result.order.work_order_id,
                "Build date": result.order.build_date.isoformat(),
                "Component": component,
                "Required": allocation.required,
                "Allocated": allocation.allocated,
                "Shortfall": allocation.shortfall,
                "Status": "Blocking" if allocation.shortfall else "Covered",
            }
            for label, results in (("Baseline", baseline), ("Scenario", scenario or []))
            for result in results
            for component, allocation in result.allocations.items()
        ], hide_index=True, width="stretch")
        st.markdown("**Purchase orders and opening inventory**")
        st.caption("Compare PO slippage with baseline component coverage to see which late PO affects the build.")
        st.dataframe([
            {
                "PO line": po.po_line_id,
                "Component": po.component_id,
                "Opening stock": inventory.get(po.component_id, 0),
                "Open PO qty": po.open_qty,
                "Original due": po.original_due_date.isoformat(),
                "Expected receipt": po.expected_receipt_date.isoformat(),
                "Slippage (days)": po.slippage_days,
            }
            for po in purchase_orders.values()
        ], hide_index=True, width="stretch")


def main():
    st.set_page_config(page_title="Material Shortage Workbench", layout="wide")
    st.title("Material Shortage Workbench")
    st.caption("Ridgeway Suspension Works · Fictional demo data")
    if not st.session_state.get("demo_loaded"):
        st.write("See which builds are short on materials and test how much production an expedite could recover.")
        if not st.button("Load demo", type="primary"):
            return
        st.session_state.demo_loaded = True

    inventory, purchase_orders, bom, orders = load_inputs(DEMO_DIR, START)
    baseline = calculate(inventory, bom, orders, plan_receipts(purchase_orders, START))

    st.subheader("Baseline decision summary")
    blocked = [result for result in baseline if result.at_risk]
    orders_metric, assemblies_metric = st.columns(2)
    orders_metric.metric("Work orders at risk", len(blocked))
    assemblies_metric.metric("Assemblies at risk", sum(result.at_risk for result in blocked))
    for result in blocked:
        components = ", ".join(f"{name} ({units} short)" for name, units in result.shortages.items())
        st.warning(f"{result.order.work_order_id} · {result.order.build_date} · {components}")

    comparison = st.container()
    scenario_form(inventory, purchase_orders, bom, orders)
    expedite, scenario = st.session_state.get("scenario", (None, None))
    with comparison:
        show_comparison(baseline, scenario, expedite)
        if expedite is not None:
            po = purchase_orders[expedite.po_line_id]
            st.markdown(f"**Projected receipts for {po.po_line_id} · {po.component_id}**")
            st.dataframe([
                {"Receipt date": receipt.receipt_date.isoformat(), "Quantity": receipt.quantity}
                for receipt in po_receipts(po, expedite)
            ], hide_index=True, width="stretch")

    show_details(baseline, scenario, inventory, purchase_orders)


if __name__ == "__main__":
    main()
