# Material Shortage Workbench

At fictional Ridgeway Suspension Works, a planner needs 40 suspension assemblies on January 6. PO-101 is 12 calendar days late, but 60 brackets are already on hand. PO-102 is two days late and there are zero bushings on hand. Bringing forward 40 bushings from PO-102 makes all 40 assemblies materially feasible on the build date at an estimated expedite cost of $180.

## Run the planner app

From the project directory, install Streamlit and launch the app:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

1. Select **Load demo**. WO-001 has 40 assemblies at risk. In **Inventory and PO drill-down**, compare the covered brackets from opening stock with the 40-unit bushing shortfall.
2. In **Test an expedite**, run the prefilled PO-102 scenario. Moving 40 units to January 6 for an estimated $180 recovers all 40 assemblies and leaves 60 bushings due January 8. Try 20 units to recover 20 assemblies and leave 80 bushings due January 8.
3. Select **Download comparison CSV** to export the work-order quantities shown in the comparison table. Select **Reset scenario** to clear the scenario and restore the demo form defaults.

## Run the CLI demo

From the project directory with Python 3.10 or newer, run the following commands. The engine uses only the Python standard library. Open the four input files in `data/demo/` and the generated `baseline_shortages.csv` in Excel to inspect the data.

```sh
python3 shortage_engine.py --help
python3 shortage_engine.py
python3 shortage_engine.py --expedite PO-102 20 2027-01-06 90
python3 shortage_engine.py --expedite PO-102 40 2027-01-06 180
python3 -B -m unittest -v
```

The $90 cost for the 20-unit scenario is an illustrative input. The CLI displays estimated cost and recovered assemblies so the planner can weigh the tradeoff.

| WO-001 scenario | On time | At risk | Recovered vs. baseline | Bushings still due Jan. 8 |
| --- | ---: | ---: | ---: | ---: |
| Baseline | 0 | 40 | 0 | 100 |
| Expedite 20 | 20 | 20 | 20 | 80 |
| Expedite 40 | 40 | 0 | 40 | 60 |

Each run writes the baseline shortage report. The demo report has one row, showing WO-001 on 2027-01-06 with 40 bushings short. Scenario results and work-order totals appear in the terminal. Use `--data-dir`, `--start-date`, and `--shortage-report` to run with a different set of inputs or output path.

## Model assumptions

- One plant pools stock by component. Each assembly uses a single-level BOM with positive whole-unit quantities. An absent inventory row means zero opening stock, and an explicit zero is valid.
- Opening inventory is available at the start of 2027-01-04 by default. Supply arrives on the expected receipt date before any builds that day. Original due dates measure slippage in calendar days. Expected receipts and builds must be on or after the opening inventory date.
- The simplified material allocation policy reserves full component requirements by build date, then by work order ID. Any unmet demand keeps its priority against future receipts, including when a different component holds up the same work order. Later receipts can cover that demand but do not change its original on-time result.
- The component supporting the fewest whole assemblies determines work-order support. Each blocking component gets a CSV row, while assemblies at risk are counted once per work order. On-time support measures material availability and assumes production capacity is available.
- A scenario moves one positive quantity from one PO to an earlier receipt date on or after the inventory start date. Any remainder keeps the baseline expected date. Cost is user-supplied in USD.
